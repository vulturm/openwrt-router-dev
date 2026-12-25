"""deploy() from start to end against the fake router of test_rollback.py, with a fake clock."""

import contextlib
import fcntl
import hashlib
import io
import tarfile
import unittest
from unittest import mock

from devkit.router import backup, deploy, restart, rollback
from devkit.core.config import Build, Profile, Router, Settings, UserError
from devkit.build.images import Image
from selftests.test_rollback import DUAL_BOOT, GUARD, OLD_FIRMWARE, VERDICT, FakeRouterCase

ONE_PARTITION = Router("lab", "root@192.0.2.10")
IMAGE_THERE = "tmp/openwrt-router-dev.bin"
FIRMWARE = b"firmware" * 100


def settings_archive(files=1):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for number in range(files):
            member = tarfile.TarInfo(f"etc/config/file{number}")
            member.size = 6
            tar.addfile(member, io.BytesIO(b"secret"))
    return out.getvalue()


class DeployCase(FakeRouterCase):
    def setUp(self):
        super().setUp()
        self.router.put("proc/meminfo", "MemTotal: 400000 kB\nMemAvailable: 90000 kB\n")
        self.router.put("about-image", '{"supported_devices": ["example,board"]}')
        self.save_as_settings(settings_archive())
        self.settings = Settings(Build(), {}, {}, {}, root=self.temp)
        self.image = Image("n1", "main", "new.bin", hashlib.sha256(FIRMWARE).hexdigest(), "abc123", "a change",
                           "2026-01-31 12:00", self.temp)
        self.image.path.write_bytes(FIRMWARE)
        self.image_has_firmware()
        self.replace(backup, "newest", lambda settings, router: self.temp)
        self.output = io.StringIO()
        self.now = 0
        self.events = []        # what happens to the router: one at each sleep() of restart.py
        self.replace(deploy, "connect", lambda router: self.router)
        self.replace(restart, "clock", lambda: self.now)
        self.replace(restart, "sleep", self.sleep)

    def replace(self, module, name, value):
        patch = mock.patch.object(module, name, value)
        patch.start()
        self.addCleanup(patch.stop)

    def sleep(self, seconds):
        self.now += seconds
        if self.events:
            self.events.pop(0)()

    def save_as_settings(self, data):
        (self.router.root / "settings.tar.gz").write_bytes(data)

    def image_has_firmware(self, *names):
        lines = [".", *(f"./{name}" for name in names)]
        (self.temp / "firmware-files.txt").write_text("\n".join(lines) + "\n")

    # Events

    def goes_away(self):
        self.router.remove("etc/openwrt_release")

    def starts(self, boot_id, partition, revision):
        for path in (IMAGE_THERE, VERDICT):
            (self.router.root / path).unlink(missing_ok=True)
        self.router.put("proc/sys/kernel/random/boot_id", boot_id + "\n")
        self.router.put("etc/openwrt_release", f"DISTRIB_REVISION='{revision}'\n")
        self.router.start_from(partition)
        if partition == "2":     # a flash area of its own, with only the files that sysupgrade keeps
            (self.router.root / OLD_FIRMWARE).unlink(missing_ok=True)

    def new_image_starts(self):
        self.starts("boot-1", "2", "r2-new")

    def old_firmware_starts(self):
        self.starts("boot-2", "1", "r1-old")

    # Actions and checks

    def deploy(self, router=DUAL_BOOT, yes=True, **options):
        with contextlib.redirect_stdout(self.output):
            deploy.deploy(self.settings, router, self.image, yes=yes, **options)

    def fails(self, pattern, error=UserError, **kwargs):
        with self.assertRaisesRegex(UserError, pattern) as caught:
            self.deploy(**kwargs)
        self.assertIs(type(caught.exception), error)

    def assert_nothing_left(self):
        self.assertEqual(self.router.calls("start-stop-daemon"), [])
        self.assertEqual([path.name for path in (self.router.root / "tmp").iterdir()], ["sysinfo"])
        self.assert_no_guard()

    def backups(self):
        return list((self.temp / "workspace/backups").glob("lab/*"))


class BeforeTheWrite(DeployCase):
    def test_check_only(self):
        self.deploy(check_only=True)
        self.assertIn("nothing was written", self.output.getvalue())
        self.assertEqual(len(self.router.calls("sysupgrade -T")), 1)
        self.assert_nothing_left()

    def test_refused_confirmation(self):
        with mock.patch("builtins.input", return_value="n") as asked:
            self.fails("nothing was written", yes=False)
        question = asked.call_args[0][0]
        for text in ("lab", "main/n1", "returns to the old firmware by itself"):
            self.assertIn(text, question)
        self.assert_nothing_left()

    def test_question_without_a_way_back(self):
        with mock.patch("builtins.input", return_value="n") as asked:
            self.fails("nothing was written", yes=False, router=ONE_PARTITION)
        self.assertIn("NO automatic return", asked.call_args[0][0])
        self.assertIn("physical access", self.output.getvalue())

    def test_firmware_that_the_image_lacks(self):
        self.router.put_firmware("IPQ8074/q6_fw.b00", "IPQ8074/q6_fw.mdt", "IPQ8074/Notice.txt", "board-2.bin")
        self.image_has_firmware("board-2.bin")
        self.fails("has firmware that is not in the image: IPQ8074/q6_fw. .*--allow-missing-firmware")
        self.assert_nothing_left()
        self.deploy(check_only=True, allow_missing_firmware=True)
        self.assertIn("WARN  lab has firmware that is not in the image", self.output.getvalue())

    def test_the_same_firmware_in_other_pieces(self):
        self.router.put_firmware("q6_fw.b00", "q6_fw.b08")
        self.image_has_firmware("q6_fw.b00", "q6_fw.b01")
        self.deploy(check_only=True)
        self.assertNotIn("firmware that is not", self.output.getvalue())

    def test_image_with_no_firmware_at_all(self):
        self.router.put_firmware("q6_fw.b00")
        self.fails("not in the image: q6_fw")

    def test_image_without_a_list_of_firmware(self):
        (self.temp / "firmware-files.txt").unlink()
        self.deploy(check_only=True)
        self.assertIn("not known which firmware", self.output.getvalue())

    def test_copy_damaged_on_the_way(self):
        self.router.damages_files = True
        self.fails("is damaged")
        self.assertEqual(self.router.calls("sysupgrade -T"), [])
        self.assert_nothing_left()

    def test_image_the_router_refuses(self):
        self.router.put("refuses")
        self.fails("refuses this image.*Image check failed")
        self.assert_nothing_left()

    def test_image_for_another_board(self):
        self.router.put("about-image", '{"supported_devices": ["other,board"]}')
        self.fails("is for other,board, and lab is example,board")
        self.assert_nothing_left()

    def test_image_that_names_no_board(self):
        for about in ("", "{}", "[]", "garbage"):
            self.router.put("about-image", about)
            self.fails("does not say which routers")
            self.backups()[0].unlink()      # the next one comes within the same second
            self.assert_nothing_left()

    def test_router_that_is_busy(self):
        (self.router.root / "proc/77").mkdir()
        for command, said in ((["/bin/sh", "/sbin/sysupgrade", "x.bin"], "sysupgrade is already running"),
                              (["/bin/sh", f"{self.router.root}/{GUARD}"], "still trying the image")):
            self.router.put("proc/77/cmdline", "\0".join(command) + "\0")
            self.fails(said)
            self.assertEqual(self.router.calls("write"), [])

    def test_guard_of_an_earlier_deploy_about_to_start(self):
        self.router.put(GUARD)
        self.router.put("proc/uptime", "60.0 9.0\n")
        self.fails("still trying the image")

    def test_guard_left_over_long_ago_is_replaced(self):
        self.router.put(GUARD)
        self.deploy(check_only=True)
        self.assert_nothing_left()

    def test_router_that_restarted_while_the_question_waited(self):
        def answer(question):
            self.router.put("proc/sys/kernel/random/boot_id", "boot-5\n")
            return "y"

        with mock.patch("builtins.input", answer):
            self.fails("since the checks", yes=False)
        self.assert_nothing_left()

    def test_warns_without_a_full_backup(self):
        self.replace(backup, "newest", lambda settings, router: None)
        self.deploy(check_only=True)
        self.assertIn("./dev backup lab", self.output.getvalue())

    def test_no_write_without_a_good_copy_of_the_settings(self):
        whole = settings_archive()
        for archive in (b"", b"garbage", whole[:-12], settings_archive(files=0)):
            self.save_as_settings(archive)
            self.fails("nothing was written")
        self.router.put("backup-fails")
        self.fails("nothing was written")
        self.assertEqual(self.backups(), [])
        self.assertEqual(self.router.calls("write"), [])
        self.assert_nothing_left()

    def test_copy_of_the_settings_is_private(self):
        self.deploy(check_only=True)
        backup, = self.backups()
        self.assertEqual(backup.read_bytes(), (self.router.root / "settings.tar.gz").read_bytes())
        modes = [oct(path.stat().st_mode & 0o777) for path in (backup, backup.parent, backup.parent.parent)]
        self.assertEqual(modes, ["0o600", "0o700", "0o700"])

    def test_not_enough_memory(self):
        self.router.put("proc/meminfo", "MemAvailable: 5000 kB\n")
        self.fails("4 MB of memory free")
        self.assert_nothing_left()

    def test_image_changed_on_disk(self):
        self.image.path.write_bytes(b"other")
        self.fails("changed since it was built")
        self.assertEqual(self.router.calls(), [])

    def test_guard_that_cannot_be_installed(self):
        self.router.put("keeps-nothing")
        self.fails("automatic return")
        self.assert_nothing_left()

    def test_illegal_check_address(self):
        for method in ("none", "linksys-dual-boot"):
            self.fails("not an address", router=Router("lab", "x", rollback=method, check="a;reboot"))
        self.assert_nothing_left()

    def test_one_deploy_at_a_time(self):
        locks = self.temp / "workspace/locks"
        locks.mkdir(parents=True)
        with open(locks / "192.0.2.10", "w") as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            self.fails("another deploy")
        self.assertEqual(self.router.calls(), [])

    def test_sysupgrade_that_does_not_start(self):
        self.router.put("start-exit", "1")
        self.fails("did not start")
        self.assertFalse(self.router.has(IMAGE_THERE))
        self.assert_no_guard()


class YourScripts(DeployCase):
    def setUp(self):
        super().setUp()
        profile = Profile("main", repo="https://example.org/a", hooks="hooks")
        self.settings = Settings(Build(), {}, {"main": profile}, {}, root=self.temp)
        self.script("before-deploy/10_first")
        self.script("after-deploy/10_last")

    def script(self, name, code="true"):
        file = self.temp / "hooks" / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f'#!/bin/sh\necho "{name} $DEV_ROUTER_HOST $DEV_IMAGE" >> ran\n{code}\n')
        file.chmod(0o755)

    def ran(self):
        file = self.temp / "ran"
        return [line.split()[0] for line in file.read_text().splitlines()] if file.exists() else []

    def test_before_and_after(self):
        self.events = [self.goes_away, self.new_image_starts, self.router.run_guard]
        self.deploy()
        self.assertEqual(self.ran(), ["before-deploy/10_first", "after-deploy/10_last"])
        self.assertIn(f"root@192.0.2.10 {self.image.path}", (self.temp / "ran").read_text())

    def test_none_of_them_with_check(self):
        self.deploy(check_only=True)
        self.assertEqual(self.ran(), [])

    def test_a_failure_before_the_write_stops_it(self):
        self.script("before-deploy/20_fails", "exit 4")
        self.script("before-deploy/30_never")
        self.fails("20_fails failed with exit code 4")
        self.assertEqual(self.ran(), ["before-deploy/10_first", "before-deploy/20_fails"])
        self.assert_nothing_left()

    def test_not_after_an_image_that_went_back(self):
        self.router.put("ping-fails")
        with self.assertRaises(UserError):
            self.deploy()
        self.assertNotIn("after-deploy/10_last", self.ran())


class TheWrite(DeployCase):
    def test_everything_in_order(self):
        self.events = [self.goes_away, self.new_image_starts, self.router.run_guard]
        self.deploy()
        steps = ("sysupgrade -b", "write /tmp/openwrt-router-dev.bin", "sysupgrade -T", f"write {rollback.GUARD}",
                 "sysupgrade -l", "start-stop-daemon -S -b -x /sbin/sysupgrade -- ")
        calls = self.router.calls()
        positions = [calls.index(self.router.calls(step)[0]) for step in steps]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("OK    lab is back and reaches 192.0.2.1", self.output.getvalue())
        self.assertNotIn("WARN", self.output.getvalue())

    def test_dropped_connection_at_the_start_removes_nothing(self):
        def still_there():
            self.assertTrue(self.router.has(GUARD))
            self.assertTrue(self.router.has(IMAGE_THERE))

        self.router.put("start-exit", "255")
        self.events = [still_there, self.new_image_starts, self.router.run_guard]
        self.deploy()
        self.assertEqual(self.events, [])

    def test_never_restarts(self):
        self.fails("never restarted", error=restart.NeverRestarted)
        self.assertFalse(self.router.has(IMAGE_THERE))
        self.assert_no_guard()


class Connect(unittest.TestCase):
    def test_host_that_is_not_one(self):
        for host in ("", "-oProxyCommand=x"):
            with self.assertRaisesRegex(UserError, "set host"):
                deploy.connect(Router("lab", host))


if __name__ == "__main__":
    unittest.main()
