import contextlib
import fcntl
import io
import json
import os
import subprocess
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

from devkit.router import backup, flash
from devkit.core.config import Build, Router, Settings, UserError
from devkit.core.machine import Machine

ROUTER = Router("lab", "root@192.0.2.10")

# Stands in for ssh: runs the last argument here, with the router's paths under $ROOT,
# and records it. $DROP_AT cuts the connection at the command that contains it.
SSH = r"""
for script; do :; done
case $script in
	*'# Runs on the router'*) exec sh -c "$script" ;;
esac
echo "$script" >> "$LOG"
case $script in *"$DROP_AT"*) printf half; exit 255 ;; esac
exec sh -c "$(echo "$script" | sed "s#\([ <]\)/\(dev\|proc\|sys\|etc\|tmp\)/#\1$ROOT/\2/#g")"
"""


class Backup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.root = self.temp / "router"
        self.settings = Settings(Build(), {}, {}, {}, self.temp / "project")
        self.folder = self.settings.workspace / "backups" / "lab"
        self.mtd_table = ["dev:    size   erasesize  name"]
        self.file("proc/self/status", "Name:\tsh\nUid:\t0\t0\t0\t0\n")
        self.file("proc/mtd", "")
        self.file("proc/cmdline", "console=ttyMSM0\n")
        self.file("etc/openwrt_release", "DISTRIB_ID='OpenWrt'\n")
        self.command("ssh", SSH)
        for name in ("fw_printenv", "ubinfo", "dmesg"):
            self.command(name, f"echo {name} $*")
        environment = {"ROOT": str(self.root), "LOG": str(self.temp / "log"), "DROP_AT": "never",
                       "PATH": f"{self.temp}/bin:{os.environ['PATH']}"}
        patch = mock.patch.dict(os.environ, environment)
        patch.start()
        self.addCleanup(patch.stop)

    def command(self, name, script):
        path = self.temp / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)

    def file(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path

    def mtd(self, number, name, data, stated_size=None, node="ro", **facts):
        size = len(data) if stated_size is None else stated_size
        self.mtd_table.append(f'mtd{number}: {size:08x} 00020000 "{name}"')
        self.file("proc/mtd", "\n".join(self.mtd_table) + "\n")
        self.file(f"dev/mtd{number}{node}", data)
        for key, value in {"type": "nand", "erasesize": 131072, **facts}.items():
            self.file(f"sys/class/mtd/mtd{number}/{key}", f"{value}\n")

    def emmc(self, disk, data, kind="MMC"):
        self.file(f"dev/{disk}", data)
        self.file(f"sys/block/{disk}/size", f"{len(data) // 512}\n")
        if kind:
            self.file(f"sys/block/{disk}/device/type", f"{kind}\n")

    def each_checksum_changes(self, times):
        """The router's first `times` checksums do not match what was copied."""
        self.command("sha256sum", f"""
echo x >> {self.temp}/sums
[ $(grep -c x {self.temp}/sums) -gt {times} ] || {{ echo 0000 -; exit; }}
exec /usr/bin/sha256sum""")

    def backup(self, expect=0):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(backup.backup(self.settings, ROUTER), expect)
        return out.getvalue()

    def refuse(self, reason):
        """It stops with this reason and leaves nothing behind."""
        with self.assertRaisesRegex(UserError, reason), contextlib.redirect_stdout(io.StringIO()):
            backup.backup(self.settings, ROUTER)
        self.assertEqual(list(self.folder.glob("*")), [])

    def saved(self, incomplete=False):
        """The one folder there is, and its manifest entries by source."""
        [folder] = self.folder.iterdir()
        self.assertEqual(folder.name.endswith("-flash.incomplete"), incomplete, folder.name)
        entries = json.loads((folder / "manifest.json").read_text())["files"]
        return folder, {entry["source"]: entry for entry in entries}


class WholeFlash(Backup):
    def test_not_while_a_deploy_writes(self):
        locks = self.settings.workspace / "locks"
        locks.mkdir(parents=True)
        with open(locks / ROUTER.host.split("@")[-1], "w") as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            self.refuse("another deploy or backup")

    def test_everything_is_saved_and_can_be_checked(self):
        data = os.urandom(3 << 20)
        self.mtd(0, "0:sbl1", data, bad_blocks=0, ecc_failures=0)
        self.mtd(17, "0:art", b"calibration")
        said = self.backup()
        folder, entries = self.saved()
        self.assertEqual((folder / "mtd0-0_sbl1.bin").read_bytes(), data)
        self.assertEqual((folder / "mtd17-0_art.bin").read_bytes(), b"calibration")
        self.assertEqual(entries["/dev/mtd0ro"]["state"], "ok")
        self.assertEqual(entries["/dev/mtd0ro"]["facts"]["bad_blocks"], "0")
        self.assertEqual((folder / "u-boot-environment.txt").read_text(), "fw_printenv\n")
        self.assertIn("no model.txt", said)
        subprocess.run(["sha256sum", "--strict", "-c", "SHA256SUMS"], cwd=folder, check=True, capture_output=True)
        listed = len((folder / "SHA256SUMS").read_text().splitlines())
        self.assertEqual(listed, len(list(folder.iterdir())) - 1)

    def test_only_the_owner_can_read_it(self):
        self.mtd(0, "a", b"x")
        self.backup()
        backups = self.folder.parent
        for path in (backups, *backups.rglob("*")):
            self.assertEqual(path.stat().st_mode & 0o777, 0o700 if path.is_dir() else 0o600, path)

    def test_only_known_commands_run_on_the_router(self):
        self.mtd(0, "a", b"x", ecc_failures=0)
        self.emmc("mmcblk0", b"x" * 512)
        self.backup()
        allowed = r"^(cat /[\w/.*-]+|sha256sum < /dev/\w+|fw_printenv|ubinfo -a|dmesg)$"
        for line in (self.temp / "log").read_text().splitlines():
            self.assertRegex(line, allowed)

    def test_the_list_needs_no_command_but_the_shell(self):
        self.mtd(0, "a", b"x")
        script = "PATH=/nowhere\n" + flash.FLASH_LIST.read_text()
        done = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, env={"ROOT": str(self.root)})
        self.assertIn('/proc/mtd|mtd0: 00000001 00020000 "a"', done.stdout)
        self.assertTrue(done.stdout.endswith("end|\n"))
        self.assertEqual(done.stderr, "")

    def test_without_the_ro_node(self):
        self.mtd(0, "a", b"x", node="")
        self.backup()
        self.assertIn("/dev/mtd0", self.saved()[1])

    def test_only_md5sum(self):
        self.mtd(0, "a", b"x")
        real = flash._read_facts
        with mock.patch.object(flash, "_read_facts", lambda *args: {**real(*args), "sum": ["md5sum"]}):
            self.backup()
        self.assertIn("md5sum < /dev/mtd0ro", (self.temp / "log").read_text())
        self.saved()

    def test_emmc(self):
        self.emmc("mmcblk0", b"d" * 2048)
        self.emmc("mmcblk0boot0", b"b" * 512, kind="")
        self.emmc("mmcblk0rpmb", b"r" * 512, kind="")
        self.emmc("mmcblk1", b"s" * 512, kind="SD")
        self.emmc("sda", b"u" * 512, kind="")
        self.file("sys/block/mmcblk0/mmcblk0p1/start", "34\n")
        self.file("sys/block/mmcblk0/mmcblk0p1/size", "2\n")
        self.file("sys/block/mmcblk0/mmcblk0p1/uevent", "DEVNAME=mmcblk0p1\nPARTNAME=0:SBL1\n")
        said = self.backup()
        folder, entries = self.saved()
        self.assertEqual({p.name for p in folder.glob("*.bin")}, {"mmcblk0.bin", "mmcblk0boot0.bin"})
        self.assertEqual(entries["/dev/mmcblk0"]["facts"]["partitions"],
                         [{"id": "mmcblk0p1", "name": "0:SBL1", "start_sector": "34", "sectors": "2"}])
        for skipped in ("mmcblk0rpmb", "mmcblk1", "sda"):
            self.assertIn(f"{skipped} is not saved", said)


class Trouble(Backup):
    def test_a_partition_in_use_may_change(self):
        self.mtd(22, "rootfs", b"x")
        self.file("sys/class/ubi/ubi0/mtd_num", "22\n")
        self.each_checksum_changes(2)
        self.assertIn("mtd22 rootfs: changed", self.backup())
        self.assertEqual(self.saved()[1]["/dev/mtd22ro"]["state"], "changed")

    def test_the_second_try_is_enough(self):
        self.mtd(22, "rootfs", b"x")
        self.each_checksum_changes(1)
        self.backup()
        self.assertEqual(self.saved()[1]["/dev/mtd22ro"]["state"], "ok")

    def test_a_change_without_a_user_is_a_failure(self):
        self.mtd(1, "0:art", b"x")
        self.each_checksum_changes(2)
        self.assertIn("NOT complete", self.backup(expect=1))
        folder, entries = self.saved(incomplete=True)
        self.assertEqual(entries["/dev/mtd1ro"]["file"], "mtd1-0_art.bin.partial")
        self.assertTrue((folder / "mtd1-0_art.bin.partial").exists())
        self.assertIsNone(backup.newest(self.settings, ROUTER))

    def test_an_unreadable_partition_does_not_stop_the_rest(self):
        self.mtd(0, "gone", b"x")
        self.mtd(1, "good", b"y")
        (self.root / "dev/mtd0ro").unlink()
        self.backup(expect=1)
        _, entries = self.saved(incomplete=True)
        self.assertEqual((entries["/dev/mtd0"]["state"], entries["/dev/mtd1ro"]["state"]), ("failed", "ok"))
        self.assertIn("could not read", entries["/dev/mtd0"]["note"])

    def test_a_short_read(self):
        self.mtd(0, "a", b"x" * 10, stated_size=20)
        self.assertIn("10 bytes arrived instead of 20", self.backup(expect=1))

    def read_with_ecc_failures(self, **facts):
        self.mtd(0, "a", b"x", ecc_failures=3, **facts)
        counter = self.root / "sys/class/mtd/mtd0/ecc_failures"
        self.command("sha256sum", f"echo 5 > {counter}; exec /usr/bin/sha256sum")

    def test_ecc_failures_are_a_failure(self):
        self.read_with_ecc_failures(bad_blocks=0)
        self.assertIn("returned 2 errors", self.backup(expect=1))

    def test_ecc_failures_with_bad_blocks(self):
        self.read_with_ecc_failures(bad_blocks=1)
        self.assertIn("2 read errors that could not be corrected; its 1 bad blocks may be", self.backup())
        self.assertEqual(self.saved()[1]["/dev/mtd0ro"]["state"], "ok")

    def test_a_lost_connection(self):
        self.mtd(0, "a", b"x")
        self.mtd(1, "b", b"y")
        for command in ("cat /dev/mtd1ro", "sha256sum < /dev/mtd1ro"):
            with self.subTest(command), mock.patch.dict(os.environ, {"DROP_AT": command}):
                with self.assertRaisesRegex(UserError, "connection .* was lost"), contextlib.redirect_stdout(io.StringIO()):
                    backup.backup(self.settings, ROUTER)
                [folder] = self.folder.iterdir()
                self.assertTrue(folder.name.endswith(".incomplete"))
                self.assertIsNone(backup.newest(self.settings, ROUTER))
                folder.rename(self.temp / command.split()[0])

    def test_damage_on_this_disk(self):
        self.mtd(0, "a", b"x")
        real = backup._write_manifest

        def write_and_damage(folder, *args):
            real(folder, *args)
            (folder / "mtd0-a.bin").write_bytes(b"y")

        with mock.patch.object(backup, "_write_manifest", write_and_damage), \
                self.assertRaisesRegex(UserError, "damaged on this disk"), contextlib.redirect_stdout(io.StringIO()):
            backup.backup(self.settings, ROUTER)
        self.assertIsNone(backup.newest(self.settings, ROUTER))


class Refusals(Backup):
    def test_not_root(self):
        self.mtd(0, "a", b"x")
        self.file("proc/self/status", "Uid:\t0\t1000\t0\t0\n")
        self.refuse("not root")
        self.file("proc/self/status", "Name: sh\n")
        self.refuse("cannot tell whether")

    def test_unreachable(self):
        self.command("ssh", "echo timed out >&2; exit 255")
        self.refuse("cannot log in to lab.*timed out")

    def test_not_a_shell(self):
        self.command("ssh", "echo 'Router> unknown command'")
        self.refuse("normal shell")

    def test_no_flash(self):
        self.refuse("no flash")

    def test_a_strange_mtd_line(self):
        self.mtd(0, "a", b"x")
        self.file("proc/mtd", "mtd0: what\n")
        self.refuse("cannot understand")

    def test_mtd_without_its_table(self):
        self.mtd(0, "a", b"x")
        (self.root / "proc/mtd").unlink()
        self.refuse("/proc/mtd cannot be read")

    def test_disk_full(self):
        self.mtd(0, "a", b"x")
        usage = namedtuple("usage", "free")(1000)
        with mock.patch.object(backup.shutil, "disk_usage", return_value=usage):
            self.refuse("make room first")

    def test_bad_host(self):
        for host in ("", "-oProxyCommand=x"):
            with self.subTest(host), self.assertRaisesRegex(UserError, "set host"):
                backup.backup(self.settings, Router("lab", host))


class InUse(Backup):
    def devices(self):
        facts = flash._read_facts(Machine(ROUTER.host), ROUTER)
        with contextlib.redirect_stdout(io.StringIO()):
            return {d.id: d for d in flash._mtd_devices(facts) + flash._emmc_devices(facts)}

    def test_partitions_that_overlap(self):
        """As on a Linksys MX4200, where rootfs is the end of kernel."""
        self.mtd(20, "devinfo", b"x", stated_size=0x40000, offset=0x100000)
        self.mtd(21, "kernel", b"x", stated_size=0x9600000, offset=0x1000000)
        self.mtd(22, "rootfs", b"x", stated_size=0x9000000, offset=0x1600000)
        self.mtd(23, "alt_kernel", b"x", stated_size=0x9600000, offset=0xa600000)
        self.file("sys/class/ubi/ubi0/mtd_num", "22\n")
        found = self.devices()
        self.assertEqual(found["mtd21"].facts["overlaps"], ["mtd22"])
        self.assertNotIn("overlaps", found["mtd23"].facts)
        self.assertEqual({id_ for id_, d in found.items() if d.in_use}, {"mtd21", "mtd22"})

    def test_nested_offsets_count_from_the_parent(self):
        self.mtd(0, "u-boot", b"x", stated_size=0x10000, offset=0)
        self.mtd(1, "firmware", b"x", stated_size=0x100000, offset=0x10000)
        self.mtd(2, "rootfs_data", b"x", stated_size=0x8000, offset=0)
        (self.root / "sys/class/mtd/mtd1/mtd2").mkdir()
        self.file("proc/mounts", "/dev/mtdblock2 /overlay jffs2 rw 0 0\n")
        found = self.devices()
        self.assertEqual({id_ for id_, d in found.items() if d.in_use}, {"mtd1", "mtd2"})
        self.assertNotIn("overlaps", found["mtd0"].facts)

    def test_a_partition_listed_inside_itself(self):
        self.mtd(0, "u-boot", b"x", stated_size=0x10000, offset=0)
        self.mtd(1, "kernel", b"x", stated_size=0x10000, offset=0x10000)
        for number in (0, 1):
            (self.root / f"sys/class/mtd/mtd{number}/mtd{number}").mkdir()
        self.assertNotIn("overlaps", self.devices()["mtd0"].facts)

    def test_unknown_offsets_claim_nothing(self):
        self.mtd(0, "a", b"x")
        self.mtd(1, "b", b"x")
        self.assertNotIn("overlaps", self.devices()["mtd0"].facts)

    def test_emmc(self):
        self.emmc("mmcblk0", b"x" * 512)
        self.emmc("mmcblk0boot0", b"x" * 512)
        self.assertFalse(self.devices()["mmcblk0"].in_use)
        for source in ("/dev/mmcblk0p20", "/dev/loop0", "/dev/root"):
            self.file("proc/mounts", f"proc /proc proc rw 0 0\n{source} / ext4 rw 0 0\n")
            found = self.devices()
            self.assertEqual((found["mmcblk0"].in_use, found["mmcblk0boot0"].in_use), (True, False), source)


class Newest(Backup):
    def test_newest(self):
        self.assertIsNone(backup.newest(self.settings, ROUTER))
        for name in ("20260101-100000-flash", "20260102-100000-flash", "20260103-100000-flash.incomplete"):
            (self.folder / name).mkdir(parents=True)
        (self.folder / "20260104-100000.tar.gz").touch()      # settings that deploy saved
        self.assertEqual(backup.newest(self.settings, ROUTER).name, "20260102-100000-flash")


if __name__ == "__main__":
    unittest.main()
