"""take() and restore() with the real scripts, against a directory that stands for the router."""

import contextlib
import io
import os
import subprocess
import tarfile
import unittest

from devkit.core.config import Router, UserError
from devkit.router import firmware, layout, rollback, snapshot
from selftests.test_deploy import DeployCase
from selftests.test_firmware import fit_kernel, squashfs
from selftests.test_rollback import DUAL_BOOT

KERNEL, ROOTFS = fit_kernel(), squashfs()


class SnapshotCase(DeployCase):
    def setUp(self):
        super().setUp()
        root = self.router.root
        for path in ("dev", "overlay/upper/etc/config",
                     "overlay/upper/etc/uci-defaults", "overlay/upper/etc/rc.d", "etc/config", "etc/uci-defaults",
                     "sys/class/ubi/ubi0", "sys/class/ubi/ubi0_0", "sys/class/ubi/ubi0_1"):
            (root / path).mkdir(parents=True, exist_ok=True)
        (root / "dev/mtd21ro").write_bytes(KERNEL + b"\xff" * 5000)
        (root / "dev/mtd23ro").write_bytes(b"another kernel")
        (root / "dev/ubi0_0").write_bytes(ROOTFS + bytes(3000))
        self.router.put("sys/class/ubi/ubi0/mtd_num", "22\n")
        self.router.put("sys/class/ubi/ubi0_0/name", "rootfs\n")
        self.router.put("sys/class/ubi/ubi0_1/name", "rootfs_data\n")
        self.router.put("overlay/upper/etc/config/network", "my network")
        self.router.put("overlay/upper/etc/rc.local", "# at that time\nexit 0\n")
        os.symlink("../init.d/mine", root / "overlay/upper/etc/rc.d/S99mine")
        # Only root can make the character devices that mark deleted files, so find says them here.
        self.router.put("marks", "./etc/uci-defaults/10_first\n./etc/rc.d/S50off\n")
        self.command("find", """case "$*" in *"-type c") cat "$ROOT/marks";; *) exec /usr/bin/find "$@";; esac""")
        self.router.put_firmware("wifi/q6.bin")
        self.command("uci", "exit 1")
        self.command("apk", "echo 'uboot-envtools 1'")
        self.replace(snapshot, "connect", lambda router: self.router)
        self.replace(layout.LinksysTwoSystems, "restored_on", ("example,board",))

    def command(self, name, body):
        path = self.router.root / "bin" / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def take(self, name="one"):
        with contextlib.redirect_stdout(self.output):
            snapshot.take(self.settings, DUAL_BOOT, name)
        return self.temp / "workspace/snapshots/lab" / name

    def refuses(self, pattern):
        with self.assertRaisesRegex(UserError, pattern):
            self.take()
        folder = self.temp / "workspace/snapshots/lab"
        self.assertEqual(list(folder.glob("*")) if folder.exists() else [], [])

    def restore(self, router=DUAL_BOOT, **options):
        with contextlib.redirect_stdout(self.output):
            return snapshot.restore(self.settings, router, "one", yes=True, **options)


class Take(SnapshotCase):
    def test_what_is_kept(self):
        folder = self.take()
        self.assertEqual(firmware.unpack((folder / "sysupgrade.bin").read_bytes()), (KERNEL, ROOTFS))
        self.assertEqual((folder / "deleted.txt").read_text(), "/etc/uci-defaults/10_first\n/etc/rc.d/S50off")
        with tarfile.open(folder / "changes.tar") as tar:
            self.assertIn("./etc/config/network", tar.getnames())
        self.assertEqual((folder / "firmware-files.txt").read_text(), "./wifi/q6.bin\n")
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        self.assertIn("not among the kept images", self.output.getvalue())

    def test_only_reads(self):
        self.take()
        changed = [call for call in self.router.calls() if call.startswith(("write", "sysupgrade", "fw_setenv", "start-stop"))]
        self.assertEqual(changed, [])
        self.assertEqual([path.name for path in (self.router.root / "tmp").iterdir()], ["sysinfo"])

    def test_from_the_other_partition(self):
        self.router.start_from("2")
        self.router.put("sys/class/ubi/ubi0/mtd_num", "24\n")
        self.refuses("no FIT kernel")       # the test has none there, so it did look there

    def test_damaged_kernel(self):
        damaged = bytearray(KERNEL)
        damaged[3000] ^= 4
        (self.router.root / "dev/mtd21ro").write_bytes(damaged)
        self.refuses("does not match its own checksum")

    def test_two_reads_that_differ(self):
        self.command("sha256sum", "echo 0000 -")
        self.refuses("two reads")

    def test_a_deploy_that_has_not_ended(self):
        self.router.put("etc/openwrt-router-dev-guard.sh")
        self.refuses("still trying")

    def test_running_from_memory(self):
        self.router.put("proc/mounts", "tmpfs / tmpfs rw 0 0\n")
        self.refuses("does not run from its flash")

    def test_unknown_layout(self):
        self.router.put("proc/mtd", 'mtd0: 00800000 00020000 "firmware"\n')
        self.refuses("do not know the flash layout")

    def test_two_partitions_of_the_same_name(self):
        self.router.put("proc/mtd", self.router.get("proc/mtd") + 'mtd30: 00800000 00020000 "kernel"\n')
        self.refuses("cannot tell for certain")

    def test_no_settings_in_the_copy(self):
        (self.router.root / "overlay/upper/etc/config/network").unlink()
        (self.router.root / "overlay/upper/etc/config").rmdir()
        self.refuses("no settings in it")

    def test_never_replaces_a_snapshot(self):
        self.take()
        with self.assertRaisesRegex(UserError, "already a snapshot"):
            self.take()


class Restore(SnapshotCase):
    def test_everything_in_order(self):
        self.take()
        self.events = [self.goes_away, self.new_image_starts, self.router.run_guard]
        self.restore()
        [started] = self.router.calls("start-stop-daemon")
        self.assertIn("-- -f /tmp/openwrt-router-dev-other-settings.tar.gz /tmp/openwrt-router-dev.bin",
                      started.replace(str(self.router.root), ""))
        self.assertIn("is back and reaches", self.output.getvalue())

    def test_settings_that_the_new_system_gets(self):
        folder = self.take()
        plan = rollback.Plan("1", "2", "192.0.2.1")
        archive = snapshot._settings_archive((folder / "changes.tar").read_bytes(), "/etc/rc.d/S50off\n/etc/uci-defaults/x\n",
                                             rollback.files_for_new_image(plan))
        target = self.temp / "new"
        target.mkdir()
        subprocess.run(["tar", "-xz", "-C", target], input=archive, check=True)
        self.assertEqual((target / "etc/config/network").read_text(), "my network")
        self.assertEqual(os.readlink(target / "etc/rc.d/S99mine"), "../init.d/mine")
        self.assertEqual((target / "etc/rc.local").read_text(), f"{rollback.HOOK}\n# at that time\nexit 0\n")
        self.assertIn("OLD=1", (target / rollback.GUARD.lstrip("/")).read_text())
        self.assertEqual((target / snapshot.DELETE_SCRIPT).read_text(), "rm -rf /etc/rc.d/S50off\nexit 0\n")
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            names = tar.getnames()
        self.assertEqual(len(names), len(set(names)))

    def test_rc_local_that_the_snapshot_does_not_have(self):
        (self.router.root / "overlay/upper/etc/rc.local").unlink()
        folder = self.take()
        archive = snapshot._settings_archive((folder / "changes.tar").read_bytes(), "",
                                             rollback.files_for_new_image(rollback.Plan("1", "2", "192.0.2.1")))
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            self.assertEqual(tar.extractfile("etc/rc.local").read().decode(), f"{rollback.HOOK}\nexit 0\n")

    def test_unusual_names_are_never_deleted(self):
        with contextlib.redirect_stdout(self.output):
            script = snapshot._delete_script("/etc/a;reboot\n/etc/../bin\n/\n/etc/$(x)\n")
        self.assertEqual(script, b"exit 0\n")

    def test_check_only(self):
        self.take()
        self.replace(layout.LinksysTwoSystems, "restored_on", ())
        self.restore(check_only=True)
        self.assertIn("nothing was written", self.output.getvalue())
        self.assert_nothing_left()

    def test_model_on_which_it_was_never_tried(self):
        self.take()
        self.replace(layout.LinksysTwoSystems, "restored_on", ())
        with self.assertRaisesRegex(UserError, "not tried on example,board"):
            self.restore()
        self.assert_nothing_left()

    def test_damaged_snapshot(self):
        folder = self.take()
        with open(folder / "changes.tar", "ab") as file:
            file.write(b"x")
        with self.assertRaisesRegex(UserError, "changes.tar is damaged"):
            self.restore()

    def test_snapshot_of_another_router(self):
        self.take()
        with self.assertRaisesRegex(UserError, "other has no snapshot named one"):
            self.restore(router=Router("other", "root@192.0.2.10", rollback="linksys-dual-boot"))


if __name__ == "__main__":
    unittest.main()
