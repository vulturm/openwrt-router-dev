import contextlib
import io
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from devkit.router import collect
from devkit.core.config import Build, Router, Settings, UserError

MTD = """dev:    size   erasesize  name
mtd21: 00600000 00020000 "kernel"
mtd22: 0b400000 00020000 "rootfs"
mtd23: 00600000 00020000 "alt_kernel"
mtd24: 0b400000 00020000 "alt_rootfs"
"""

# The commands of a router. Each one that touches the other partition is recorded in $ROOT/calls.
COMMANDS = {
    "ssh": 'for script; do :; done; exec sh -c "$script"',     # runs its last argument here
    "dmesg": "echo '[1.0] DEBUG: fine'; echo '[2.0] BUG: scheduling while atomic'",
    "logread": "echo hello",
    "uptime": "echo up",
    "free": "echo free",
    "ps": "echo processes",
    "pidof": "exit 1",
    "ubiattach": 'echo "ubiattach $*" >> $ROOT/calls; d=$ROOT/sys/class/ubi/ubi7; mkdir $d; echo $2 > $d/mtd_num',
    "ubidetach": 'echo "ubidetach $*" >> $ROOT/calls',
    "mount": 'echo "mount $1 $2 $3 $4 $5" >> $ROOT/calls; cp -r $ROOT/other/. "$6"',
    "umount": 'echo umount >> $ROOT/calls; rm -r "$1"/*',
}


class Collect(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.router_root = self.temp / "router"
        self.settings = Settings(Build(), {}, {}, {}, self.temp / "project")
        for name, script in COMMANDS.items():
            self.command(name, script)
        self.file("tmp/keep", "")
        self.file("proc/mtd", MTD)
        self.file("proc/modules", "ath11k 1 0 - Live\n")
        self.file("etc/openwrt_release", "DISTRIB_ID='OpenWrt'\n")
        self.file("etc/config/wireless", "option key SECRET\n")
        self.file("sys/class/ubi/ubi0/mtd_num", "22\n")
        environment = {"ROOT": str(self.router_root), "PATH": f"{self.temp}/bin:{os.environ['PATH']}"}
        patch = mock.patch.dict(os.environ, environment)
        patch.start()
        self.addCleanup(patch.stop)

    def command(self, name, script):
        path = self.temp / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)

    def file(self, name, text):
        path = self.router_root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def calls(self):
        path = self.router_root / "calls"
        return path.read_text().splitlines() if path.exists() else []

    def collect(self, other_partition=False):
        """Returns the new folder and what was printed."""
        router = Router("lab", "root@192.0.2.10", "linksys-dual-boot")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(collect.collect(self.settings, router, other_partition), 0)
        self.assertEqual([p.name for p in (self.router_root / "tmp").iterdir()], ["keep"], "left something in /tmp")
        [folder] = (self.settings.workspace / "logs" / "lab").iterdir()
        return folder, out.getvalue()

    def test_script_syntax(self):
        subprocess.run(["sh", "-n", collect.SCRIPT], check=True)

    def test_logs_and_summary(self):
        self.file("sys/fs/pstore/dmesg-ramoops-0", "Kernel panic - not syncing\x1b[2J\n")
        self.file("root/pstore/old/console", "x\n")
        self.file("root/openwrt-router-dev-failed.log", "x\n")
        folder, said = self.collect()
        files = {str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file()}
        self.assertEqual(files, {
            "dmesg.txt", "logread.txt", "release.txt", "uptime.txt", "memory.txt", "processes.txt", "modules.txt",
            "pstore/dmesg-ramoops-0", "root-pstore/old/console", "root/openwrt-router-dev-failed.log"})
        self.assertIn("'BUG:' in dmesg.txt: [2.0] BUG: scheduling", said)
        self.assertIn("'Kernel panic' in pstore/dmesg-ramoops-0", said)
        self.assertNotIn("\x1b", said)
        self.assertIn(f"10 files, 11 lines, in {folder}", said)

    def test_only_the_owner_can_read_them(self):
        self.file("root/pstore/console", "x\n")
        folder, _ = self.collect()
        logs = self.settings.workspace / "logs"
        for path in (logs, *logs.rglob("*")):
            self.assertEqual(path.stat().st_mode & 0o777, 0o700 if path.is_dir() else 0o600, path)

    def test_links_are_not_followed(self):
        wireless = self.router_root / "etc/config/wireless"
        self.file("root/pstore/real", "x\n")
        (self.router_root / "root/pstore/link").symlink_to(wireless)
        (self.router_root / "root/x-failed.log").symlink_to(wireless)
        folder, _ = self.collect()
        self.assertFalse(any("SECRET" in p.read_text() for p in folder.rglob("*") if p.is_file()))

    def test_one_failure_does_not_lose_the_others(self):
        self.command("logread", "echo part; exit 1")
        folder, said = self.collect()
        self.assertIn("logread.txt is not complete", said)
        self.assertEqual((folder / "logread.txt").read_text(), "part\n")
        self.assertTrue((folder / "modules.txt").exists())

    def test_no_crash_signs(self):
        self.command("dmesg", "echo DEBUG: fine")
        self.assertIn("no crash signs", self.collect()[1])


class OtherPartition(Collect):
    """Runs the tests above again, and these."""

    def collect(self, other_partition=True):
        return super().collect(other_partition)

    def setUp(self):
        super().setUp()
        self.file("other/upper/etc/config/wireless", "SECRET")
        self.other_log = self.file("other/upper/root/a-failed.log", "x\n")

    def test_logs_and_summary(self):
        self.file("other/upper/root/pstore/console", "Internal error: Oops\n")
        folder, said = self.collect()
        self.assertIn("'Oops' in other-partition/pstore/console", said)
        self.assertTrue((folder / "other-partition/a-failed.log").exists())
        self.assertEqual(self.calls(), [
            "ubiattach -m 24", "mount -t ubifs -o ro ubi7:rootfs_data", "umount", "ubidetach -m 24"])
        self.assertTrue(self.other_log.exists())

    def test_the_other_way_round(self):
        self.file("sys/class/ubi/ubi0/mtd_num", "24\n")
        self.collect()
        self.assertEqual(self.calls()[0], "ubiattach -m 22")

    def test_not_asked_for(self):
        self.collect(other_partition=False)
        self.assertEqual(self.calls(), [])

    def assert_skipped(self, reason):
        self.assertIn(reason, self.collect()[1])
        self.assertEqual(self.calls(), [])

    def test_both_attached(self):
        self.file("sys/class/ubi/ubi1/mtd_num", "24\n")
        self.assert_skipped("cannot tell for certain")

    def test_neither_attached(self):
        self.file("sys/class/ubi/ubi0/mtd_num", "5\n")
        self.assert_skipped("cannot tell for certain")

    def test_other_names(self):
        self.file("proc/mtd", MTD.replace("alt_rootfs", "rootfs2"))
        self.assert_skipped("cannot tell for certain")

    def test_the_same_name_twice(self):
        self.file("proc/mtd", MTD + 'mtd30: 0b400000 00020000 "alt_rootfs"\n')
        self.assert_skipped("cannot tell for certain")

    def test_unfinished_deploy(self):
        self.file("etc/openwrt-router-dev-guard.sh", "")
        self.assert_skipped("a deploy is not finished")

    def test_attach_fails(self):
        self.command("ubiattach", "exit 1")
        self.assertIn("could not attach mtd24", self.collect()[1])
        self.assertEqual(self.calls(), [])

    def test_mount_fails(self):
        self.command("mount", "exit 1")
        self.assertIn("could not mount", self.collect()[1])
        self.assertEqual(self.calls(), ["ubiattach -m 24", "ubidetach -m 24"])

    def test_interrupted_while_mounted(self):
        self.command("mount", COMMANDS["mount"] + "; kill -TERM $PPID")
        script = "OTHER_PARTITION=yes\n" + collect.SCRIPT.read_text()
        done = subprocess.run(["sh", "-c", script], capture_output=True)
        self.assertEqual(done.stdout, b"")
        self.assertEqual(self.calls()[-2:], ["umount", "ubidetach -m 24"])
        self.assertEqual([p.name for p in (self.router_root / "tmp").iterdir()], ["keep"])
        self.assertTrue(self.other_log.exists())


class Errors(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.settings = Settings(Build(), {}, {}, {}, self.folder)

    def collect(self, answer=None, host="root@192.0.2.10"):
        with mock.patch.object(collect.subprocess, "run", side_effect=[answer]), \
                contextlib.redirect_stdout(io.StringIO()):
            return collect.collect(self.settings, Router("lab", host))

    def test_other_partition_of_a_router_that_has_none(self):
        with self.assertRaisesRegex(UserError, "no other partition"):
            collect.collect(self.settings, Router("lab", "root@192.0.2.10"), other_partition=True)

    def test_unreachable(self):
        with self.assertRaisesRegex(UserError, "cannot log in to lab.*timed out"):
            self.collect(subprocess.CompletedProcess([], 255, b"", b"timed out"))
        self.assertFalse(self.settings.workspace.exists())

    def test_hangs(self):
        with self.assertRaisesRegex(UserError, "in 5 minutes"):
            self.collect(subprocess.TimeoutExpired("ssh", 300))

    def test_router_cannot_pack(self):
        with self.assertRaisesRegex(UserError, "free space"):
            self.collect(subprocess.CompletedProcess([], 1, b"", b"mktemp: no space"))

    def test_not_an_archive(self):
        with self.assertRaisesRegex(UserError, "nothing readable"):
            self.collect(subprocess.CompletedProcess([], 0, b"hello", b""))

    def test_bad_host(self):
        for host in ("", "-oProxyCommand=x"):
            with self.subTest(host), self.assertRaisesRegex(UserError, "set host"):
                self.collect(host=host)

    def archive(self, *members):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:gz") as tar:
            for name, kind, content in members:
                info = tarfile.TarInfo(name)
                info.type, info.size, info.linkname = kind, len(content), "/etc/passwd"
                tar.addfile(info, io.BytesIO(content))
        return data.getvalue()

    def extract(self, archive):
        inside = self.folder / "inside"
        inside.mkdir()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            collect._extract(archive, inside)
        self.assertEqual(list(self.folder.iterdir()), [inside])
        return [p.name for p in inside.rglob("*")], out.getvalue()

    def test_dangerous_members_are_left_out(self):
        files, said = self.extract(self.archive(
            ("link", tarfile.SYMTYPE, b""), ("hard", tarfile.LNKTYPE, b""), ("fifo", tarfile.FIFOTYPE, b""),
            ("/absolute", tarfile.REGTYPE, b"x"), ("../up", tarfile.REGTYPE, b"x"), ("./good", tarfile.REGTYPE, b"x")))
        self.assertEqual(files, ["good"])
        self.assertEqual(said.count("left out"), 5)

    def test_a_cut_archive_keeps_what_arrived(self):
        archive = self.archive(("first", tarfile.REGTYPE, b"x"), ("second", tarfile.REGTYPE, os.urandom(200_000)))
        files, said = self.extract(archive[:len(archive) // 2])
        self.assertIn("first", files)
        self.assertIn("not complete", said)


if __name__ == "__main__":
    unittest.main()
