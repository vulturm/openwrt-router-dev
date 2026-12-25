"""Nothing here touches a real plug or router: the plug is a script that writes down what it was told."""

import contextlib
import fcntl
import importlib.machinery
import importlib.util
import io
import json
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from devkit.core.config import ROOT, Build, Router, Settings, UserError
from devkit.doctor import checks
from devkit.router import power, restart
from selftests.test_deploy import DeployCase
from selftests.test_rollback import DUAL_BOOT

PLUG = """#!/bin/sh
[ "$1" = status ] && { cat relay; exit; }
echo "$1" >> told
[ -e "refuses-$1" ] && { echo "the plug is stuck" >&2; exit 1; }
echo "$1" > relay
"""


class PowerCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "plug").write_text(PLUG)
        (self.root / "plug").chmod(0o755)
        (self.root / "relay").write_text("on\n")
        self.router = Router("lab", "root@192.0.2.10", power=f"{self.root}/plug")
        self.settings = Settings(Build(), {"lab": self.router}, {}, {}, root=self.root)
        self.output = io.StringIO()
        self.now = 0
        self.alive = lambda: False
        self.busy = mock.Mock()
        self.machine = mock.Mock(host=self.router.host)
        self.replace("clock", lambda: self.now)
        self.replace("sleep", self.sleep)
        self.replace("connect", lambda router: self.machine)
        self.replace("_shows_life", lambda machine: self.alive())
        self.replace("_refuse_if_busy", self.busy)

    def replace(self, name, value):
        patch = mock.patch.object(power, name, value)
        patch.start()
        self.addCleanup(patch.stop)

    def sleep(self, seconds):
        self.now += seconds

    def power(self, action, yes=True, **options):
        with contextlib.redirect_stdout(self.output):
            return power.run(self.settings, self.router, action, yes=yes, **options)

    def refused(self, said, action="cycle", **options):
        with self.assertRaisesRegex(UserError, said):
            self.power(action, **options)
        self.assertEqual(self.told(), [])

    def told(self):
        file = self.root / "told"
        return file.read_text().split() if file.exists() else []


class Switch(PowerCase):
    def test_cycle_after_a_long_silence(self):
        self.power("cycle")
        self.assertEqual(self.told(), ["off", "on"])
        self.assertGreaterEqual(self.now, power.SILENT_MINUTES * 60)

    def test_off(self):
        self.power("off")
        self.assertEqual(self.told(), ["off"])

    def test_status_changes_nothing(self):
        self.power("status")
        self.assertIn("lab is on", self.output.getvalue())
        self.assertIn("not blocked", self.output.getvalue())
        self.assertEqual(self.told(), [])

    def test_on_again_even_if_off_failed(self):
        (self.root / "refuses-off").touch()
        with self.assertRaisesRegex(UserError, "the plug is stuck"):
            self.power("cycle")
        self.assertEqual(self.told(), ["off", "on"])

    def test_on_again_after_ctrl_c(self):
        def sleep(seconds):
            if self.told():
                raise KeyboardInterrupt
            self.now += seconds

        self.replace("sleep", sleep)
        with self.assertRaises(KeyboardInterrupt):
            self.power("cycle")
        self.assertEqual(self.told(), ["off", "on"])

    def test_plug_that_does_not_switch_on_again(self):
        (self.root / "refuses-on").touch()
        with self.assertRaisesRegex(UserError, "WITHOUT POWER"):
            self.power("cycle")
        self.assertEqual(self.told(), ["off"] + ["on"] * power.ON_TRIES)

    def test_no_command_or_a_wrong_one(self):
        self.router = Router("lab", "root@192.0.2.10")
        self.refused("no power command is set")
        self.router = Router("lab", "root@192.0.2.10", power="/nowhere/plug")
        self.refused("cannot run the power command")


class Refuses(PowerCase):
    def test_router_that_answers(self):
        self.alive = lambda: True
        self.refused("still answers")
        self.refused("still answers", "off")

    def test_router_that_comes_back_meanwhile(self):
        self.alive = lambda: self.now > 300
        self.refused("still answers")

    def test_router_that_comes_back_during_the_question(self):
        def answer(question):
            self.alive = lambda: True
            return "y"

        with mock.patch("builtins.input", answer):
            self.refused("answers again", yes=False)

    def test_blocked_by_hand(self):
        self.power("block")
        self.refused("blocked by hand")
        self.refused("blocked by hand", "off")
        self.refused("blocked by hand", even_if_up=True)
        self.power("unblock")
        self.power("cycle")
        self.assertEqual(self.told(), ["off", "on"])

    def test_blocked_while_it_waited(self):
        def sleep(seconds):
            self.now += seconds
            power.block(self.settings, self.router, power.BY_HAND)

        self.replace("sleep", sleep)
        self.refused("blocked by hand")

    def test_another_name_of_the_same_router(self):
        power.block(self.settings, Router("other", "admin@192.0.2.10"), power.BY_HAND)
        self.refused("blocked by hand")

    def test_on_is_never_refused(self):
        self.alive = lambda: True
        self.power("block")
        self.power("on")
        self.assertEqual(self.told(), ["on"])

    def test_while_another_command_works_on_it(self):
        locks = self.root / "workspace/locks"
        locks.mkdir(parents=True)
        with open(locks / "192.0.2.10", "w") as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            self.refused("another deploy")

    def test_answer_no(self):
        with mock.patch("builtins.input", return_value="n"):
            self.refused("not touched", yes=False)

    def test_even_if_up(self):
        self.alive = lambda: True
        self.busy.side_effect = UserError("a sysupgrade is already running")
        self.refused("sysupgrade", even_if_up=True)
        self.busy.side_effect = None
        self.power("cycle", even_if_up=True)
        self.assertEqual(self.told(), ["off", "on"])
        self.assertEqual(self.now, power.OFF_SECONDS)


class Busy(unittest.TestCase):
    def test_a_router_that_cannot_be_asked_counts_as_busy(self):
        machine = mock.Mock()
        machine.out.side_effect = subprocess.TimeoutExpired("ssh", 40)
        with self.assertRaisesRegex(UserError, "cannot log in to lab"):
            power._refuse_if_busy(machine, DUAL_BOOT)

    def test_ping_or_ssh_is_life(self):
        for ping, ssh in ((True, False), (False, True), (False, False)):
            with mock.patch.object(power, "_answers_ping", lambda address: ping):
                machine = mock.Mock(host="root@192.0.2.10", ok=lambda script, timeout: ssh)
                self.assertEqual(power._shows_life(machine), ping or ssh)


class DeployBlocks(DeployCase):
    def why(self):
        return power.why_blocked(self.settings, DUAL_BOOT)

    def test_from_the_write_until_the_router_is_back(self):
        seen = []

        def look():
            seen.append(self.why())
            self.goes_away()

        self.assertEqual(self.why(), "")
        self.events = [look, self.new_image_starts, self.router.run_guard]
        self.deploy()
        self.assertIn("a deploy", seen[0])
        self.assertEqual(self.why(), "")

    def test_interrupted(self):
        def ctrl_c():
            raise KeyboardInterrupt

        self.events = [ctrl_c]
        with self.assertRaises(KeyboardInterrupt):
            self.deploy()
        self.assertIn("a deploy", self.why())

    def test_free_again_after_a_failure(self):
        self.events = [self.goes_away]
        self.fails("did not come back")
        self.assertEqual(self.why(), "")

    def test_not_blocked_if_nothing_was_written(self):
        self.fails("never restarted", error=restart.NeverRestarted)
        self.assertEqual(self.why(), "")
        self.router.put("start-exit", "1")
        self.now = 0
        for backup in self.backups():
            backup.unlink()
        self.fails("did not start")
        self.assertEqual(self.why(), "")

    def test_a_block_by_hand_stays(self):
        power.block(self.settings, DUAL_BOOT, power.BY_HAND)
        self.events = [self.goes_away, self.new_image_starts, self.router.run_guard]
        self.deploy()
        self.assertIn("by hand", self.why())


class Doctor(PowerCase):
    def test_plug(self):
        report = checks.Report("it")
        checks.power_command(report, self.settings, self.router)
        self.assertIn("the plug answers: on", report.lines[0][1])
        self.assertFalse(report.failed)
        self.assertEqual(self.told(), [])


class TplinkHs100(unittest.TestCase):
    """The example against a fake plug on this machine."""

    def setUp(self):
        path = str(ROOT / "config/power/tplink-hs100")
        loader = importlib.machinery.SourceFileLoader("tplink", path)
        self.tplink = importlib.util.module_from_spec(importlib.util.spec_from_loader("tplink", loader))
        with mock.patch.object(sys, "dont_write_bytecode", True):
            loader.exec_module(self.tplink)
        self.relay, self.stuck = 1, False
        self.server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.server.close)
        self.tplink.PORT = self.server.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        with contextlib.suppress(OSError):
            while True:
                client, _ = self.server.accept()
                with client, client.makefile("rb") as questions:
                    length = int.from_bytes(questions.read(4), "big")
                    asked = json.loads(self.tplink.decrypt(questions.read(length)))["system"]
                    if "set_relay_state" in asked and not self.stuck:
                        self.relay = asked["set_relay_state"]["state"]
                    said = {name: {"err_code": 0, "relay_state": self.relay} for name in asked}
                    data = self.tplink.encrypt(json.dumps({"system": said}).encode())
                    client.sendall(len(data).to_bytes(4, "big") + data)

    def say(self, action):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.tplink.main("127.0.0.1", action)
        return out.getvalue().strip()

    def test_on_off_status(self):
        self.assertEqual([self.say(action) for action in ("status", "off", "status", "on")], ["on", "off", "off", "on"])

    def test_plug_that_does_not_obey(self):
        self.stuck = True
        with self.assertRaisesRegex(SystemExit, "still on"):
            self.say("off")

    def test_known_first_bytes(self):
        self.assertEqual(self.tplink.encrypt(b'{"system"')[:4].hex(), "d0f281f8")


if __name__ == "__main__":
    unittest.main()
