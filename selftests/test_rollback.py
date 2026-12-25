"""The guard and its installation, run for real in a directory that stands for the router."""

import os
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from devkit.router import facts, rollback
from devkit.core.config import Router, UserError
from devkit.build.images import Image
from devkit.core.machine import Machine

DUAL_BOOT = Router("lab", "root@192.0.2.10", rollback="linksys-dual-boot")
GUARD = "etc/openwrt-router-dev-guard.sh"
BOOTS = "etc/openwrt-router-dev-guard.boots"
OLD_FIRMWARE = "lib/upgrade/openwrt-router-dev-guard.old"
KEEP = "lib/upgrade/keep.d/openwrt-router-dev-guard"
VERDICT = "tmp/openwrt-router-dev.verdict"
MTD = '''dev:    size   erasesize  name
mtd21: 00800000 00020000 "kernel"
mtd22: 09000000 00020000 "rootfs"
mtd23: 00800000 00020000 "alt_kernel"
mtd24: 09000000 00020000 "alt_rootfs"
'''
RC_LOCAL = "# mine\necho hello\nexit 0\n"

# The router's commands, reduced to what the scripts use. $ROOT is the directory;
# a test makes one fail by creating a file such as $ROOT/ping-fails.
STUBS = {
    "fw_printenv": 'cat "$ROOT/boot_part"',
    "fw_setenv": '[ ! -e "$ROOT/setenv-fails" ] && echo "$2" > "$ROOT/boot_part"',
    "ping": '[ ! -e "$ROOT/ping-fails" ]',
    "ip": 'cat "$ROOT/routes"',
    "logread": "echo from-logread",
    "dmesg": "echo from-dmesg",
    "sleep": ":",
    "sync": ":",
    "reboot": ":",
    "logger": ":",
    "uname": 'if [ "$1" = -r ]; then echo 6.18.1; else echo "#0 SMP Mon Jan 5"; fi',
    "df": 'echo "Filesystem 1K-blocks Used Available Use% Mounted on"; echo "tmpfs 200000 0 100000 0% /tmp"',
    "fwtool": 'cat "$ROOT/about-image" > "$3"',
    "start-stop-daemon": '[ ! -e "$ROOT/start-exit" ] || exit "$(cat "$ROOT/start-exit")"',
    "sysupgrade": """case $1 in
        -l) [ -e "$ROOT/keeps-nothing" ] || cat "$ROOT"/lib/upgrade/keep.d/*;;
        -T) [ ! -e "$ROOT/refuses" ] || { echo "Image check failed." >&2; exit 1; };;
        -b) [ ! -e "$ROOT/backup-fails" ] && cp "$ROOT/settings.tar.gz" "$2";;
    esac""",
}


class FakeRouter(Machine):
    """Runs every script on this machine, with the router's directories moved under `root`."""

    def __init__(self, root):
        super().__init__("root@192.0.2.10")
        self.root = root
        self.damages_files = False
        for directory in ("bin", "etc/init.d", "etc/rc.d", "root", "tmp/sysinfo", "lib/upgrade/keep.d", "proc/sys/kernel/random"):
            (root / directory).mkdir(parents=True)
        for name, body in STUBS.items():
            command = root / "bin" / name
            command.write_text(f'#!/bin/sh\necho "{name} $*" >> "$ROOT/log"\n{body}\n')
            command.chmod(0o755)
        self.put("log")
        self.start_from("1")
        self.put("proc/mtd", MTD)
        self.put("proc/mounts", "/dev/root /rom squashfs ro 0 0\noverlayfs:/overlay / overlay rw 0 0\n")
        self.put("proc/uptime", "1234.56 99.0\n")
        self.put("proc/sys/kernel/random/boot_id", "boot-0\n")
        self.put("etc/openwrt_release", "DISTRIB_REVISION='r1-old'\n")
        self.put("etc/init.d/done", "[ -f /etc/rc.local ] && sh /etc/rc.local\n")
        self.put("etc/rc.d/S95done")
        self.put("tmp/sysinfo/board_name", "example,board\n")
        self.put("routes", "default via 192.0.2.1 dev br-lan \n192.0.2.0/24 dev br-lan \n")
        self.put("etc/rc.local", RC_LOCAL)

    def start_from(self, partition):
        self.put("boot_part", partition + "\n")
        self.really_runs(partition)

    def really_runs(self, partition):
        mtd = {"1": 22, "2": 24}[partition]
        self.put("proc/cmdline", f"init=/sbin/init ubi.mtd={mtd},2048 ubi.block=0,0 root=/dev/ubiblock0_0\n")

    def put(self, path, text=""):
        (self.root / path).write_text(text)

    def put_firmware(self, *names):
        for name in names:
            file = self.root / "rom/lib/firmware" / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch()

    def get(self, path):
        return (self.root / path).read_text()

    def has(self, path):
        return (self.root / path).exists()

    def remove(self, path):
        (self.root / path).unlink()

    def calls(self, command=""):
        """The commands that ran, in order, or only those that start with `command`."""
        return [line for line in self.get("log").splitlines() if line.startswith(command)]

    def argv(self, script):
        moved = re.sub(r"(?<![\w./}])/(etc|tmp|root|rom|lib|proc|sys|overlay|dev(?!/null))\b", rf"{self.root}/\1", script)
        return ["env", f"ROOT={self.root}", f"PATH={self.root}/bin:{os.environ['PATH']}", "sh", "-c", moved]

    def out(self, script, **kwargs):
        """The answer as a router gives it, with its own paths."""
        return super().out(script, **kwargs).replace(str(self.root), "")

    def write(self, path, data, mode="644"):
        with open(self.root / "log", "a") as log:
            log.write(f"write {path}\n")
        super().write(path, data[:-1] if self.damages_files else data, mode)

    def run_guard(self):
        return self.run(self.get(GUARD), check=False)


class FakeRouterCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.router = FakeRouter(self.temp / "router")
        self.image = Image("n1", "main", "new.bin", "", "abc123", "a change", "2026-01-31 12:00", self.temp)
        (self.temp / "packages.manifest").write_text("base-files - 1\nuboot-envtools - 2025.1\n")

    def plan(self, router=DUAL_BOOT):
        return rollback.plan(self.router, router, facts.running(self.router), self.image)

    def assert_no_guard(self):
        for path in (GUARD, BOOTS, KEEP, OLD_FIRMWARE):
            self.assertFalse(self.router.has(path), path)
        self.assertEqual(self.router.get("etc/rc.local"), RC_LOCAL)


class GuardInTheNewImage(FakeRouterCase):
    def setUp(self):
        super().setUp()
        rollback.arm(self.router, self.plan())
        self.router.remove(OLD_FIRMWARE)    # sysupgrade does not carry it over
        self.router.start_from("2")
        self.router.put("log")

    def test_good_network_keeps_the_image(self):
        self.router.run_guard()
        self.assertEqual(self.router.get("boot_part"), "2\n")
        self.assertEqual(self.router.get(VERDICT), "kept\n")
        self.assertEqual(len(self.router.calls("ping")), 6)
        self.assertEqual(self.router.calls("reboot"), [])
        self.assert_no_guard()

    def test_no_network_returns_to_the_old_partition(self):
        self.router.put("ping-fails")
        self.router.run_guard()
        self.assertEqual(len(self.router.calls("ping")), 60)
        self.assertEqual(self.router.get("boot_part"), "1\n")
        calls = self.router.calls()
        self.assertLess(calls.index("fw_setenv boot_part 1"), calls.index("reboot "))
        self.assertEqual(self.router.get("root/openwrt-router-dev-failed.log"), "from-logread\nfrom-dmesg\n")
        self.assertEqual(self.router.get(VERDICT), "failed\n")
        self.assert_no_guard()

    def test_on_the_old_partition_it_only_removes_itself(self):
        self.router.put("boot_part", "1\n")
        self.router.run_guard()
        self.assertEqual(self.router.calls("ping") + self.router.calls("fw_setenv") + self.router.calls("reboot"), [])
        self.assert_no_guard()

    def test_the_bootloader_fell_back_without_saying_so(self):
        self.router.put(OLD_FIRMWARE)
        self.router.run_guard()
        self.assertEqual(self.router.get("boot_part"), "1\n")
        self.assertEqual(self.router.get(VERDICT), "old\n")
        self.assertEqual(self.router.calls("ping"), [])
        self.assert_no_guard()

    def test_no_restart_when_the_partition_cannot_be_switched(self):
        self.router.put("ping-fails")
        self.router.put("setenv-fails")
        self.assertEqual(self.router.run_guard().returncode, 1)
        self.assertEqual(self.router.calls("reboot"), [])
        self.assertTrue(self.router.has(GUARD), "the next power cycle must try again")

    def test_an_image_that_keeps_restarting_is_given_up(self):
        self.router.put(BOOTS, "3\n")
        self.router.run_guard()
        self.assertEqual(self.router.get("boot_part"), "1\n")
        self.assert_no_guard()

    def test_an_unreadable_partition_does_not_skip_the_trial(self):
        self.router.put("boot_part")
        self.router.put("ping-fails")
        self.router.run_guard()
        self.assertEqual(self.router.get("boot_part"), "1\n")

    def test_rc_local_starts_it_in_the_background(self):
        # The hook runs the installed file, so its paths must be moved there too.
        guard = self.router.root / GUARD
        guard.write_text(self.router.argv(guard.read_text())[-1])
        run_as_is = [*self.router.argv("")[:-2], self.router.root / "etc/rc.local"]
        subprocess.run(run_as_is, check=True, capture_output=True)
        deadline = time.monotonic() + 10
        while self.router.has(GUARD) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.router.get(VERDICT), "kept\n")


class Arm(FakeRouterCase):
    def refused(self, pattern, router=DUAL_BOOT):
        with self.assertRaisesRegex(UserError, pattern):
            rollback.arm(self.router, self.plan(router))
        self.assert_no_guard()

    def test_shell_syntax(self):
        for script in (Path(rollback.__file__).parent / "router").glob("*.sh"):
            subprocess.run(["sh", "-n", script], check=True)

    def test_installs_the_guard(self):
        rollback.arm(self.router, self.plan())
        first_line, rest = self.router.get("etc/rc.local").split("\n", 1)
        self.assertIn("openwrt-router-dev-guard.sh", first_line)
        self.assertEqual(rest, RC_LOCAL)
        self.assertIn("\nOLD=1\nCHECK=192.0.2.1\n", self.router.get(GUARD))
        self.assertTrue(os.access(self.router.root / GUARD, os.X_OK))

    def test_twice_is_the_same_as_once(self):
        rollback.arm(self.router, self.plan())
        once = self.router.get("etc/rc.local")
        rollback.arm(self.router, self.plan())
        self.assertEqual(self.router.get("etc/rc.local"), once)

    def test_disarm_removes_it(self):
        rollback.arm(self.router, self.plan())
        self.assertTrue(rollback.disarm(self.router))
        self.assert_no_guard()

    def test_works_without_rc_local(self):
        self.router.remove("etc/rc.local")
        rollback.arm(self.router, self.plan())
        self.assertIn("openwrt-router-dev-guard.sh", self.router.get("etc/rc.local"))

    def test_sysupgrade_that_would_drop_the_guard(self):
        self.router.put("keeps-nothing")
        self.refused("nothing was written")

    def test_unknown_partition(self):
        for value in ("", "3\n"):
            self.router.put("boot_part", value)
            self.router.put("proc/cmdline", "")
            self.refused("boot_part")

    def test_boot_part_that_names_the_partition_not_running(self):
        self.router.really_runs("2")
        for method in ("none", "linksys-dual-boot"):
            self.refused("replace the firmware that works", Router("lab", "x", rollback=method))

    def test_unreadable_bootloader_settings(self):
        stub = self.router.root / "bin/fw_printenv"
        stub.write_text('#!/bin/sh\necho "Warning: Bad CRC, using default environment" >&2\necho 1\n')
        self.refused("bad CRC")

    def test_firmware_in_memory_is_nothing_to_return_to(self):
        self.router.put("proc/mounts", "tmpfs / tmpfs rw 0 0\n")
        self.refused("does not run from its flash")

    def test_rc_local_that_is_never_run(self):
        self.router.remove("etc/rc.d/S95done")
        self.refused("does not run /etc/rc.local")

    def test_image_that_could_not_switch_back(self):
        (self.temp / "packages.manifest").write_text("base-files - 1\n")
        self.refused("no uboot-envtools")

    def test_marker_that_would_reach_the_new_image(self):
        stub = self.router.root / "bin/sysupgrade"
        stub.write_text(f'#!/bin/sh\ncat "$ROOT"/lib/upgrade/keep.d/*; echo "$ROOT/{OLD_FIRMWARE}"\n')
        self.refused("would keep")

    def test_address_that_does_not_answer_even_now(self):
        self.router.put("ping-fails")
        self.refused("cannot ping 192.0.2.1")

    def test_no_gateway(self):
        self.router.put("routes")
        self.refused("no default gateway")

    def test_illegal_address(self):
        for address in ("x; reboot", "-f"):
            self.refused("not an address", Router("lab", "x", rollback="linksys-dual-boot", check=address))

    def test_rollback_none_touches_nothing(self):
        self.assertIsNone(self.plan(Router("lab", "root@192.0.2.10")))
        self.assertEqual(self.router.calls("write"), [])


class ValidAddress(unittest.TestCase):
    def test_good(self):
        for address in ("192.0.2.1", "2001:db8::1", "gw.example.com", "gw"):
            self.assertTrue(rollback.valid_address(address), address)

    def test_bad(self):
        for address in ("", "-f", "192.0.2.999", "a b", "a;reboot", "$(reboot)", "fe80::1%x;reboot", "gw\n", "a..b", "a'b"):
            self.assertFalse(rollback.valid_address(address), address)


if __name__ == "__main__":
    unittest.main()
