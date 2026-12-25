import contextlib
import io
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

from devkit.build import patches
from devkit.core.config import ROOT, Build, Profile, Settings, UserError
from devkit.core.machine import source_dir

LINES = [f"line {n}\n" for n in range(1, 21)]
KERNEL = "target/linux/generic"
IW = "package/network/utils/iw"
MAC80211 = "package/kernel/mac80211"


def patch_for(file, context, old, new, at=9):
    """One changed line with three lines around it, as if at line `at` + 3."""
    before, after = context[:3], context[3:]
    body = "".join([*(" " + line for line in before), "-" + old, "+" + new, *(" " + line for line in after)])
    return f"--- a/{file}\n+++ b/{file}\n@@ -{at},7 +{at},7 @@\n{body}"


AROUND = LINES[8:11] + LINES[12:15]
EXACT = patch_for("file.c", AROUND, "line 12\n", "changed\n")
OFFSET = patch_for("file.c", AROUND, "line 12\n", "changed\n", at=7)
FUZZ = patch_for("file.c", ["other\n", *AROUND[1:]], "line 12\n", "changed\n")
FAILING = patch_for("file.c", AROUND, "no such line\n", "changed\n")


def git(where, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *who, *args], cwd=where, check=True, capture_output=True)


@unittest.skipUnless(shutil.which("patch"), "patch is not installed")
class Case(unittest.TestCase):
    """A small OpenWrt tree: a kernel and iw, each with one source file, file.c."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "my project"
        self.tree = self.root / "workspace/src/main"
        self.write(".config", 'CONFIG_TARGET_BOARD="demo"\nCONFIG_TARGET_SUBTARGET="generic"\n')
        self.write("target/linux/demo/Makefile", "BOARD:=demo\nKERNEL_PATCHVER:=6.12\nKERNEL_TESTING_PATCHVER:=6.18\n")
        self.write(f"{KERNEL}/kernel-6.12", "LINUX_VERSION-6.12 = .7\n")
        self.archive("linux-6.12.7.tar.xz")
        self.package(IW, "iw-6.9.tar.gz")
        self.settings = Settings(Build(), {}, {}, {}, self.root)

    def write(self, path, text):
        path = self.tree / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def archive(self, name):
        (self.tree / "dl").mkdir(exist_ok=True)
        content = "".join(LINES).encode()
        with tarfile.open(self.tree / "dl" / name, f"w:{name.rpartition('.')[2]}") as tar:
            entry = tarfile.TarInfo("source-1/file.c")
            entry.size = len(content)
            tar.addfile(entry, io.BytesIO(content))

    def package(self, path, archive, makefile="$(eval $(call BuildPackage))\n"):
        self.write(f"{path}/Makefile", makefile)
        self.write(f"tmp/info/.packageinfo-{path.removeprefix('package/').replace('/', '_')}",
                   f"Package: x\nSource: {archive}\n\nPackage: y\nSource: {archive}\n")
        self.archive(archive)

    def commit_upstream(self):
        """What is here now is origin/main; later writes are the user's changes."""
        self.write(".gitignore", "/dl\n/tmp\n/.config\n")
        git(self.tree, "init", "-q", "-b", "main")
        git(self.tree, "add", "-A")
        git(self.tree, "commit", "-q", "-m", "x")
        git(self.tree, "update-ref", "refs/remotes/origin/main", "HEAD")

    def check(self):
        before = self.contents()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = patches.check(self.settings, Profile("main", repo="x", branch="main"))
        self.assertEqual(self.contents(), before, "the tree was changed")
        self.assertEqual(self.leftovers(), [])
        return code, re.sub(r"(?m)^\d\d:\d\d:\d\d  ", "", out.getvalue())

    def contents(self):
        return {p: p.read_bytes() for p in self.tree.rglob("*") if p.is_file() and ".git" not in p.parts}

    def leftovers(self):
        return list((self.root / "workspace").glob("patches.*"))


class Verdicts(Case):
    def test_exact(self):
        self.write(f"{KERNEL}/hack-6.12/1.patch", EXACT)
        code, said = self.check()
        self.assertEqual(code, 0)
        self.assertIn("kernel 6.12.7", said)
        self.assertIn("all 1 patches apply exactly (0 at another line", said)

    def test_an_offset_is_only_counted(self):
        self.write(f"{KERNEL}/hack-6.12/1.patch", OFFSET)
        code, said = self.check()
        self.assertEqual(code, 0)
        self.assertIn("all 1 patches apply exactly (1 at another line", said)

    def test_fuzz(self):
        self.write(f"{KERNEL}/hack-6.12/1.patch", FUZZ)
        code, said = self.check()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  {KERNEL}/hack-6.12/1.patch: applies only with fuzz to file.c", said)
        self.assertIn("0 of 1 patches rejected, 1 with fuzz", said)

    def test_failing(self):
        self.write(f"{KERNEL}/hack-6.12/1.patch", FAILING)
        self.write(f"{KERNEL}/hack-6.12/2.patch", EXACT)
        code, said = self.check()
        self.assertEqual(code, 1)
        self.assertIn(f"FAIL  {KERNEL}/hack-6.12/1.patch: rejected by file.c", said)
        self.assertIn("1 of 2 patches rejected, 0 with fuzz", said)

    def test_patch_for_a_missing_file(self):
        self.write(f"{KERNEL}/hack-6.12/1.patch", EXACT.replace("file.c", "drivers/gone.c"))
        self.assertIn("1.patch: rejected by drivers/gone.c", self.check()[1])

    def test_patch_that_is_already_applied(self):
        self.write(f"{KERNEL}/hack-6.12/1.patch", EXACT)
        self.write(f"{KERNEL}/hack-6.12/2.patch", EXACT)
        self.assertIn("2.patch: rejected by file.c", self.check()[1])


class Order(Case):
    def test_kernel_directories_follow_each_other(self):
        steps = [f"{KERNEL}/backport-6.12", f"{KERNEL}/pending-6.12", f"{KERNEL}/hack-6.12", "target/linux/demo/patches"]
        text = "line 12\n"
        for number, directory in enumerate(steps):
            self.write(f"{directory}/1.patch", patch_for("file.c", AROUND, text, f"step {number}\n"))
            text = f"step {number}\n"
        self.write(f"{KERNEL}/hack/1.patch", FAILING)        # not used: there is one for this kernel
        code, said = self.check()
        self.assertEqual(code, 0, said)
        self.assertIn("all 4 patches", said)

    def test_files_are_copied_first(self):
        self.write("target/linux/demo/files-6.12/drivers/new.c", "".join(LINES))
        self.write(f"{KERNEL}/backport-6.12/1.patch", EXACT.replace("file.c", "drivers/new.c"))
        self.assertEqual(self.check()[0], 0)

    def test_names_sort_as_bytes(self):
        self.write(f"{KERNEL}/hack-6.12/a.patch", patch_for("file.c", AROUND, "B was here\n", "a too\n"))
        self.write(f"{KERNEL}/hack-6.12/B.patch", patch_for("file.c", AROUND, "line 12\n", "B was here\n"))
        self.assertEqual(self.check()[0], 0)

    def test_series_file(self):
        self.write(f"{KERNEL}/hack-6.12/series", "# the only one\nused.patch # yes\n")
        self.write(f"{KERNEL}/hack-6.12/used.patch", EXACT)
        self.write(f"{KERNEL}/hack-6.12/unused.patch", FAILING)
        self.assertIn("all 1 patches", self.check()[1])

    def test_subdirectories_in_the_order_of_the_makefile(self):
        makefile = "define Build/Patch\n" + "".join(
            f"\t$(call PatchDir,$(PKG_BUILD_DIR),$(PATCH_DIR)/{name},{name}/)\n" for name in ("subsys", "ath")) + "endef\n"
        self.package(MAC80211, "backports-7.2.tar.gz", makefile)
        self.write(f"{MAC80211}/patches/subsys/1.patch", patch_for("file.c", AROUND, "line 12\n", "subsys\n"))
        self.write(f"{MAC80211}/patches/ath/1.patch", patch_for("file.c", AROUND, "subsys\n", "ath\n"))
        self.write(f"{MAC80211}/patches/unused/1.patch", FAILING)
        code, said = self.check()
        self.assertEqual(code, 0, said)
        self.assertIn("all 2 patches", said)


class SourcePath(unittest.TestCase):
    def test_every_kind(self):
        here = Settings(Build(), {}, {}, {}, Path("/project"))
        remote = Settings(Build("user@192.0.2.20", "work"), {}, {}, {}, Path("/project"))
        cloned, relative, absolute = Profile("main", repo="x"), Profile("m", source="owrt"), Profile("m", source="/owrt")
        self.assertEqual(source_dir(here, cloned), "/project/workspace/src/main")
        self.assertEqual(source_dir(remote, cloned), "~/work/src/main")
        self.assertEqual(source_dir(here, relative), "/project/owrt")
        self.assertEqual(source_dir(remote, relative), "~/owrt")
        self.assertEqual(source_dir(remote, absolute), "/owrt")


class Scope(Case):
    def test_only_what_changed_since_the_remote_branch(self):
        self.package("package/libs/other", "other-1.tar.gz")
        self.write("package/libs/other/patches/1.patch", FAILING)
        self.commit_upstream()
        self.write(f"{IW}/patches/1.patch", EXACT)
        code, said = self.check()
        self.assertEqual(code, 0, said)
        self.assertIn("changed since origin/main", said)
        self.assertIn(IW, said)
        self.assertNotIn("package/libs/other", said)

    def test_the_usual_ones_when_nothing_changed(self):
        self.write(f"{KERNEL}/hack-6.12/1.patch", EXACT)
        self.commit_upstream()
        said = self.check()[1]
        self.assertIn("no patched package differs from origin/main", said)
        self.assertIn(f"{MAC80211} not checked: it is not in this tree", said)

    def test_the_usual_ones_without_a_remote_branch(self):
        self.write(f"{KERNEL}/hack-6.12/1.patch", EXACT)
        self.assertIn("cannot compare with origin/main", self.check()[1])


class NotChecked(Case):
    def iw_changed(self):
        self.write(f"{KERNEL}/hack-6.12/1.patch", EXACT)
        self.commit_upstream()
        self.write(f"{IW}/patches/1.patch", FAILING)

    def assert_iw_not_checked(self, reason):
        code, said = self.check()
        self.assertEqual(code, 0)
        self.assertRegex(said, f"WARN  {IW} not checked: .*{reason}")

    def test_archive_that_is_not_downloaded(self):
        self.iw_changed()
        (self.tree / "dl/iw-6.9.tar.gz").unlink()
        self.assert_iw_not_checked("dl/iw-6.9.tar.gz is not downloaded")

    def test_package_that_openwrt_has_not_looked_at(self):
        self.iw_changed()
        shutil.rmtree(self.tree / "tmp")
        self.assert_iw_not_checked("not noted its archive")

    def test_makefile_newer_than_the_last_build(self):
        self.iw_changed()
        os.utime(self.tree / IW / "Makefile", (time.time() + 60,) * 2)
        self.assert_iw_not_checked("changed after the last build")

    def test_makefile_with_its_own_way(self):
        self.iw_changed()
        for makefile in ("define Build/Patch\n\t./mine\nendef\n", "PATCH_DIR:=./patches-$(X)\n",
                         "$(call PatchDir,$(PKG_BUILD_DIR),$(PATCH_DIR)/$(X),x/)\n"):
            with self.subTest(makefile):
                self.package(IW, "iw-6.9.tar.gz", makefile)
                self.assert_iw_not_checked("its Makefile")

    def test_broken_archive(self):
        self.iw_changed()
        (self.tree / "dl/iw-6.9.tar.gz").write_text("not an archive")
        code, said = self.check()
        self.assertIn("not checked: dl/iw-6.9.tar.gz could not be unpacked", said)

    def test_testing_kernel(self):
        self.iw_changed()
        self.write(".config", 'CONFIG_TARGET_BOARD="demo"\nCONFIG_TESTING_KERNEL=y\n')
        self.assertIn(f"kernel not checked: there is no {KERNEL}/kernel-6.18", self.check()[1])

    def test_nothing_at_all(self):
        (self.tree / "dl/linux-6.12.7.tar.xz").unlink()
        with self.assertRaisesRegex(UserError, "nothing could be checked"):
            self.check()

    def test_no_source(self):
        shutil.rmtree(self.tree)
        with self.assertRaisesRegex(UserError, "run ./dev build main"):
            self.check()


class CtrlC(Case):
    def test_removes_the_temporary_directory(self):
        for number in range(3000):
            self.write(f"{KERNEL}/hack-6.12/{number:04}.patch", FAILING)
        code = ("import sys; from pathlib import Path; from devkit.build import patches; from devkit.core.config import *; "
                "patches.check(Settings(Build(), {}, {}, {}, Path(sys.argv[1])), Profile('main', repo='x', branch='main'))")
        for whom in (os.killpg, os.kill):       # the whole terminal, or only python, as with an ssh connection that ends
            with self.subTest(whom.__name__):
                process = subprocess.Popen([sys.executable, "-c", code, str(self.root)], cwd=ROOT, text=True,
                                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
                while "rejected" not in process.stdout.readline():
                    self.assertIsNone(process.poll())
                self.assertEqual(len(self.leftovers()), 1)
                whom(process.pid, signal.SIGINT)
                process.communicate(timeout=20)
                self.assertNotEqual(process.returncode, 0)
                self.assertEqual(self.leftovers(), [])


if __name__ == "__main__":
    unittest.main()
