"""Builds a tiny fake OpenWrt tree from a local git repo, with the real scripts and the real make."""

import contextlib
import io
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from devkit.build import build
from devkit.core.config import ROOT, Build, Profile, Settings, UserError

MAKEFILE = """
IMAGES := bin/targets/x86/64
all: $(IMAGES)/openwrt-x86-64-sysupgrade.bin

$(IMAGES)/openwrt-x86-64-sysupgrade.bin: code
	@echo ' make[2] -C package/hello compile'
	sh ./code
	mkdir -p $(IMAGES)
	cp code $@
	echo 'hello - 1.0' > $(IMAGES)/openwrt-x86-64.manifest

defconfig:
	grep -v GONE .config > .config.new; mv .config.new .config
"""
FEEDS = """#!/bin/sh
echo "$1" >> feeds-calls
mkdir -p package/feeds
"""
IGNORED = "/bin\n/dl\n/.config*\n/feeds.conf\n/feeds-calls\n/package/feeds\n"


def git(where, *args):
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *identity, *args], cwd=where, check=True, capture_output=True, text=True).stdout.strip()


class BuildCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "upstream"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts/feeds").write_text(FEEDS)
        (self.repo / "scripts/feeds").chmod(0o755)
        (self.repo / "Makefile").write_text(MAKEFILE)
        (self.repo / ".gitignore").write_text(IGNORED)
        self.first = self.commit("true # first")
        (self.root / "my.config").write_text("CONFIG_A=y\n")
        self.profile = Profile("main", repo=str(self.repo), config=("my.config",))
        self.settings = Settings(Build(min_free_gb=0, jobs=2), {}, {}, {}, root=self.root)
        self.tree = self.root / "workspace/src/main"
        self.series_tree = self.root / "workspace/src/main.series"
        self.output = io.StringIO()

    def commit(self, code, where=None):
        where = where or self.repo
        (where / "code").write_text(code + "\n")
        git(where, "add", "-A")
        git(where, "commit", "-q", "-m", f"code: {code}")
        return git(where, "rev-parse", "--short=12", "HEAD")

    def build(self, profile=None, **options):
        with contextlib.redirect_stdout(self.output):
            return build.build(self.settings, profile or self.profile, **options)

    def resolve(self, commits, profile=None):
        return build.resolve(self.settings, profile or self.profile, commits)

    def refused(self, expected, kind=UserError, **options):
        with self.assertRaisesRegex(kind, expected) as caught:
            self.build(**options)
        return caught.exception

    def add_command(self, name, script):
        """Put a command before the real one of that name."""
        folder = self.root / "commands"
        folder.mkdir(exist_ok=True)
        (folder / name).write_text(f"#!/bin/sh\n{script}\n")
        (folder / name).chmod(0o755)
        changed = mock.patch.dict(os.environ, PATH=f"{folder}:{os.environ['PATH']}")
        changed.start()
        self.addCleanup(changed.stop)


class NormalBuild(BuildCase):
    def test_first_build_keeps_everything(self):
        image = self.build()
        self.assertEqual(image.path.read_text(), "true # first\n")
        self.assertEqual((image.dir / ".config").read_text(), "CONFIG_A=y\n")
        self.assertEqual((image.dir / "packages.manifest").read_text(), "hello - 1.0\n")
        self.assertEqual((image.commit, image.subject), (self.first, "code: true # first"))
        self.assertRegex(image.name, rf"^\d{{8}}-\d{{4}}-{self.first}$")
        self.assertRegex(image.built, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        self.assertTrue((self.tree / "dl").samefile(self.root / "workspace/dl"))
        self.assertEqual(list((self.root / "workspace/run").iterdir()), [])

    def test_firmware_files_are_read_from_the_image(self):
        self.commit("""rm -rf x; mkdir -p x/sysupgrade-a staging_dir/host/bin; echo squashfs > x/sysupgrade-a/root
echo '[ "$1" = -l ] && grep -q squashfs "$2" && printf "squashfs-root/etc\\nsquashfs-root/lib/firmware/q6.bin\\n"' \\
  > staging_dir/host/bin/unsquashfs4
chmod +x staging_dir/host/bin/unsquashfs4""")
        makefile = (self.repo / "Makefile").read_text().replace("cp code $@", "tar -cf $@ -C x sysupgrade-a")
        (self.repo / "Makefile").write_text(makefile)
        (self.repo / ".gitignore").write_text(IGNORED + "/x\n/staging_dir\n")
        git(self.repo, "commit", "-qam", "a real image")
        image = self.build()
        self.assertEqual((image.dir / "firmware-files.txt").read_text(), ".\n./q6.bin\n")

    def test_another_kind_of_image_has_no_list_of_firmware(self):
        self.assertFalse((self.build().dir / "firmware-files.txt").exists())

    def test_unchanged_rebuild_keeps_the_same_image_and_feeds(self):
        first, second = self.build(), self.build()
        self.assertEqual(first.sha256, second.sha256)
        self.assertNotEqual(first.name, second.name)
        self.assertEqual((self.tree / "feeds-calls").read_text(), "update\ninstall\n")

    def test_update_takes_the_new_commit(self):
        self.build()
        second = self.commit("true # second")
        self.assertEqual(self.build(update=False).commit, self.first)
        self.assertEqual(self.build().commit, second)
        self.assertEqual((self.tree / "feeds-calls").read_text(), "update\ninstall\n" * 2)

    def test_rewritten_remote_branch_is_followed(self):
        self.build()
        git(self.repo, "commit", "-q", "--amend", "-m", "rewritten")
        self.assertEqual(self.build().subject, "rewritten")

    def test_the_branch_of_the_profile(self):
        git(self.repo, "checkout", "-q", "-b", "other")
        other = self.commit("true # other")
        git(self.repo, "checkout", "-q", "main")
        self.assertEqual(self.build(Profile("main", repo=str(self.repo), branch="other", config=("my.config",))).commit, other)
        with self.assertRaisesRegex(UserError, "no branch named nope"):
            self.build(Profile("main", repo=str(self.repo), branch="nope", config=("my.config",)))

    def test_uncommitted_changes_are_refused_or_built_as_they_are(self):
        self.build()
        (self.tree / "code").write_text("true # mine\n")
        self.refused("uncommitted changes.*--no-update")
        self.assertEqual((self.tree / "code").read_text(), "true # mine\n")
        image = self.build(update=False)
        self.assertEqual(image.commit, f"{self.first}+changes")
        self.assertEqual(image.path.read_text(), "true # mine\n")

    def test_local_commits_are_refused(self):
        self.build()
        mine = self.commit("true # mine", where=self.tree)
        self.refused("commits that are not on the remote")
        git(self.tree, "checkout", "-q", "--detach", "origin/main")
        self.refused("commits that are not on the remote")
        self.assertEqual(git(self.tree, "rev-parse", "--short=12", "main"), mine)

    def test_an_interrupted_checkout_does_not_block_the_next_build(self):
        self.build()
        (self.tree / "code").write_text("half written\n")
        (self.root / "workspace/state/main/checkout-started").touch()
        self.assertEqual(self.build().commit, self.first)
        self.assertIn("half written", git(self.tree, "stash", "show", "-p"))

    def test_another_origin_is_refused(self):
        self.build()
        git(self.tree, "remote", "set-url", "origin", "https://example.com/x")
        self.refused("comes from https://example.com/x")

    def test_names_are_checked_before_compiling(self):
        self.refused("cannot be an image name", name="../x")
        self.build(name="good")
        self.refused("already an image named good", name="good")

    def test_through_ssh(self):
        self.add_command("ssh", 'for script; do :; done; exec sh -c "$script"')
        there = Settings(Build(host="user@192.0.2.20", dir=str(self.root / "there"), min_free_gb=0), {}, {}, {}, root=self.root)
        with contextlib.redirect_stdout(self.output):
            image = build.build(there, self.profile)
        self.assertEqual(image.commit, self.first)
        self.assertTrue((self.root / "there/src/main/code").exists())


class ConfigAndFeeds(BuildCase):
    def test_later_config_wins(self):
        (self.root / "extras.config").write_text("# CONFIG_A is not set\nCONFIG_B=y")
        (self.root / "my.config").write_text("CONFIG_A=y\nCONFIG_C=y\n")
        image = self.build(replace(self.profile, config=("my.config", "extras.config")))
        self.assertEqual((image.dir / ".config").read_text(), "# CONFIG_A is not set\nCONFIG_C=y\nCONFIG_B=y\n")
        self.assertNotIn("did not keep", self.output.getvalue())

    def test_your_scripts_run_in_order_in_the_tree(self):
        folder = self.root / "hooks/before-build"
        folder.mkdir(parents=True)
        for name, text in (("20_b", "CONFIG_LAST=y"), ("10_a", "CONFIG_$DEV_PROFILE=y"), ("30_c.off", "CONFIG_OFF=y")):
            (folder / name).write_text(f'#!/bin/sh\necho "{text}" >> .config\n')
            (folder / name).chmod(0o755)
        profile = replace(self.profile, hooks="hooks")
        self.assertEqual((self.build(profile).dir / ".config").read_text(), "CONFIG_A=y\nCONFIG_main=y\nCONFIG_LAST=y\n")
        (folder / "10_a").write_text("#!/bin/sh\nexit 3\n")
        with self.assertRaisesRegex(UserError, "before-build/10_a failed"):
            self.build(profile)

    def test_lost_option_is_named(self):
        (self.root / "my.config").write_text("CONFIG_A=y\nCONFIG_GONE=m\n# CONFIG_B is not set\n")
        self.build()
        self.assertIn("did not keep these lines", self.output.getvalue())
        self.assertIn("CONFIG_GONE=m", self.output.getvalue())
        self.assertNotIn("CONFIG_A", self.output.getvalue())

    def test_no_config_anywhere(self):
        with self.assertRaisesRegex(UserError, "no .config"):
            self.build(Profile("main", repo=str(self.repo)))

    def test_missing_config_file(self):
        with self.assertRaisesRegex(UserError, "config: cannot read nope"):
            self.build(Profile("main", repo=str(self.repo), config=("nope",)))

    def test_a_config_changed_by_hand_is_kept(self):
        self.build()
        self.build()
        self.assertEqual(list(self.tree.glob(".config.2*")), [])
        (self.tree / ".config").write_text("CONFIG_MINE=y\n")
        self.build()
        self.assertEqual([copy.read_text() for copy in self.tree.glob(".config.2*")], ["CONFIG_MINE=y\n"])

    def test_feeds_file_comes_and_goes(self):
        (self.root / "my.feeds").write_text("src-link x /x\n")
        self.build(Profile("main", repo=str(self.repo), config=("my.config",), feeds=("my.feeds",)))
        self.assertEqual((self.tree / "feeds.conf").read_text(), "src-link x /x\n")
        self.build()
        self.assertFalse((self.tree / "feeds.conf").exists())
        self.assertEqual((self.tree / "feeds-calls").read_text(), "update\ninstall\n" * 2)


class SourceTree(BuildCase):
    def test_only_the_config_is_written(self):
        (self.repo / "package/feeds").mkdir(parents=True)
        (self.repo / "code").write_text("true # not committed\n")
        image = self.build(Profile("main", source=str(self.repo), config=("my.config",)))
        self.assertEqual(image.commit, f"{self.first}+changes")
        self.assertEqual((self.repo / ".config").read_text(), "CONFIG_A=y\n")
        self.assertFalse((self.repo / "dl").exists())
        self.assertFalse((self.repo / "feeds-calls").exists())

    def test_missing_tree(self):
        with self.assertRaisesRegex(UserError, "no source tree at"):
            self.build(Profile("main", source="nope", config=("my.config",)))


class Failures(BuildCase):
    def test_compile_error_is_shown(self):
        self.commit("echo 'main.c:3:1: error: expected a semicolon'; exit 1")
        failure = self.refused("compile failed.*workspace/logs/main.log.*make -j1 V=s", kind=build.BuildFailed)
        self.assertIsInstance(failure, UserError)
        self.assertIn("main.c:3:1: error: expected a semicolon", self.output.getvalue())

    def test_a_full_disk_is_refused_and_is_not_a_compile_error(self):
        self.add_command("df", "echo header; echo 'disk 1 1 1048576 99% /'")
        self.settings = Settings(Build(min_free_gb=5), {}, {}, {}, root=self.root)
        failure = self.refused("1 GB free")
        self.assertNotIsInstance(failure, build.BuildFailed)

    def test_the_disk_fills_up_while_compiling(self):
        self.commit("touch \"$FULL\"; sleep 60")
        full = self.root / "full"
        self.add_command("df", f"[ -e {full} ] && kb=1 || kb=99999999; echo header; echo \"disk 1 1 $kb 9% /\"")
        self.settings = Settings(Build(min_free_gb=5), {}, {}, {}, root=self.root)
        with mock.patch.dict(os.environ, FULL=str(full)), mock.patch.object(build, "DISK_CHECK_SECONDS", 1):
            self.refused("stopped: 0 GB free")

    def test_two_matching_images(self):
        (self.repo / "Makefile").write_text(MAKEFILE.replace("\tcp code $@\n", "\tcp code $@\n\tcp code $(IMAGES)/b-sysupgrade.bin\n"))
        self.commit("true # two")
        self.refused("several files match.*narrow it.*b-sysupgrade.bin openwrt-x86-64-sysupgrade.bin")

    def test_image_damaged_on_the_way(self):
        read = build.Machine.read
        def damaged(machine, path):
            data = read(machine, path)
            return data[:-1] if path.endswith("/image") else data
        with mock.patch.object(build.Machine, "read", damaged), self.assertRaisesRegex(UserError, "damaged"):
            self.build()
        self.assertEqual(list((self.root / "workspace").rglob("*sysupgrade.bin.partial")), [])
        self.assertEqual(build.images.listing(self.settings), [])

    def test_no_matching_image(self):
        with self.assertRaisesRegex(UserError, "nothing that matches.*It made: .*sysupgrade.bin"):
            self.build(Profile("main", repo=str(self.repo), config=("my.config",), image="*.itb"))

    def test_progress_and_verbose(self):
        self.commit("sleep 3")
        with mock.patch.multiple(build, DISK_CHECK_SECONDS=1, PROGRESS_SECONDS=1):
            self.build()
        self.assertIn("0 min  package/hello", self.output.getvalue())
        self.assertNotIn("make[2]", self.output.getvalue())
        self.commit("true # verbose")
        self.build(verbose=True)
        self.assertIn("make[2] -C package/hello compile", self.output.getvalue())


BUILD_IN_A_PROCESS = """
import sys
from pathlib import Path
from devkit.build import build
from devkit.core.config import Build, Profile, Settings
root = Path(sys.argv[1])
settings = Settings(Build(min_free_gb=0, jobs=2), {}, {}, {}, root=root)
build.build(settings, Profile("main", repo=str(root / "upstream"), config=("my.config",)))
"""


class Stopping(BuildCase):
    """The compile must end with us, whatever ends us, and the next build must work."""

    def start_a_long_build(self):
        self.pid_file = self.root / "compiler.pid"
        self.commit(f"echo $$ > {self.pid_file}; sleep 60 & wait")
        process = subprocess.Popen([sys.executable, "-c", BUILD_IN_A_PROCESS, self.root], cwd=ROOT,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.wait_until(lambda: self.pid_file.exists() and self.pid_file.read_text().strip())
        return process

    def wait_until(self, true):
        deadline = time.monotonic() + 20
        while not true():
            self.assertLess(time.monotonic(), deadline, "waited too long")
            time.sleep(0.1)

    def compiler_is_gone(self):
        return not Path("/proc", self.pid_file.read_text().strip()).exists()

    def tree_is_free(self):
        return subprocess.run(["flock", "-n", self.tree, "true"]).returncode == 0

    def test_ctrl_c_waits_until_the_compile_has_stopped(self):
        process = self.start_a_long_build()
        process.send_signal(signal.SIGINT)
        process.wait(timeout=20)
        self.assertTrue(self.compiler_is_gone())
        self.commit("true # again")
        self.build()

    def test_a_killed_program_leaves_no_compile(self):
        process = self.start_a_long_build()
        process.kill()
        process.wait()
        self.wait_until(lambda: self.compiler_is_gone() and self.tree_is_free())
        self.commit("true # again")
        self.build()

    def test_a_second_build_of_the_same_tree_is_refused(self):
        process = self.start_a_long_build()
        self.refused("another build is running in")
        process.send_signal(signal.SIGINT)
        process.wait(timeout=20)


class SingleCommits(BuildCase):
    def setUp(self):
        super().setUp()
        self.second = self.commit("true # second")
        self.third = self.commit("true # third")

    def test_resolve_lists_oldest_first(self):
        self.assertEqual(self.resolve("origin/main"), [(self.third, "code: true # third")])
        self.assertEqual(self.resolve(f"{self.first}..{self.third}"),
                         [(self.second, "code: true # second"), (self.third, "code: true # third")])
        self.assertEqual(self.resolve(f"{self.third}..{self.first}"), [])
        self.assertEqual(self.resolve("HEAD~1"), [(self.second, "code: true # second")])

    def test_resolve_fetches(self):
        self.resolve("HEAD")
        fourth = self.commit("true # fourth")
        self.assertEqual(self.resolve(fourth), [(fourth, "code: true # fourth")])

    def test_resolve_refuses_what_is_not_a_commit(self):
        for text in ("--all", "", "a b", "HEAD..--all", "a...b", "a..", "$(id)", "HEAD\n"):
            with self.subTest(text), self.assertRaisesRegex(UserError, "is not a commit or a range"):
                self.resolve(text)
        with self.assertRaisesRegex(UserError, "there is no commit nope"):
            self.resolve("nope")

    def test_builds_the_commit_and_leaves_the_normal_tree_alone(self):
        self.build()
        (self.tree / "code").write_text("true # mine\n")
        for commit in (self.first, self.second):
            self.assertEqual(self.build(ref=commit).commit, commit)
        self.assertEqual((self.tree / "code").read_text(), "true # mine\n")
        self.assertEqual(git(self.tree, "rev-parse", "--short=12", "HEAD"), self.third)
        self.assertEqual(git(self.series_tree, "rev-parse", "--short=12", "HEAD"), self.second)

    def test_series_of_a_source_tree(self):
        (self.repo / ".config").write_text("CONFIG_SOURCE=y\n")
        profile = Profile("main", source=str(self.repo))
        before = git(self.repo, "for-each-ref"), git(self.repo, "status", "--ignored", "--porcelain")
        self.assertEqual(self.resolve("HEAD~2", profile), [(self.first, "code: true # first")])
        for commit in (self.first, self.second):
            image = self.build(profile, ref=commit)
            self.assertEqual(image.commit, commit)
        self.assertEqual((image.dir / ".config").read_text(), "CONFIG_SOURCE=y\n")
        self.assertEqual(before, (git(self.repo, "for-each-ref"), git(self.repo, "status", "--ignored", "--porcelain")))

    def test_an_unknown_commit(self):
        self.resolve("HEAD")
        self.refused("there is no commit abcdef", ref="abcdef")


if __name__ == "__main__":
    unittest.main()
