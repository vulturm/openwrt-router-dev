import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from devkit.core import say
from devkit.doctor import checks, doctor
from devkit.doctor.checks import Report
from devkit.core.config import ROOT, Build, Profile, Router, Settings
from devkit.core.machine import Machine

ROUTER_SAYS = "openwrt=OpenWrt 24.10\nboard=linksys,mx4300\nboot_part=1\n"


def answer(stdout="", stderr="", code=0):
    return subprocess.CompletedProcess([], code, stdout, stderr)


def report_of(check, *args):
    report = Report("it")
    check(report, *args)
    return report


def texts(report, show=None):
    return "\n".join(text for how, text in report.lines if show in (None, how))


class Fake:
    """A machine that gives one answer to everything."""

    def __init__(self, done):
        self.host, self.done, self.scripts = "user@192.0.2.20", done, []

    def __str__(self):
        return self.host

    def run(self, script, **_):
        self.scripts.append(script)
        return self.done

    def ok(self, script, **_):
        return self.run(script).returncode == 0


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "my.config").write_text("CONFIG_TARGET_qualcommax=y\n")

    def settings(self, **changes):
        parts = {"build": Build(min_free_gb=0), "routers": {}, "profiles": {}, "tools": {}, "root": self.root}
        return Settings(**{**parts, **changes})


class Init(Case):
    def test_writes_once(self):
        (self.root / "config").mkdir()
        (self.root / "config/example.toml").write_text("example")
        for _ in range(2):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(doctor.init(self.root), 0)
            self.assertLessEqual(len(out.getvalue().splitlines()), 4)
            local = self.root / "config/local/settings.toml"
            self.assertIn(local.read_text(), ("example", "mine"))
            local.write_text("mine")
        self.assertEqual(local.read_text(), "mine")
        self.assertIn("nothing changed", out.getvalue())


class SshProblems(unittest.TestCase):
    def test_each_problem_has_its_own_advice(self):
        for stderr, advice in {
            "root@192.0.2.1: Permission denied (publickey).": "refuses your SSH key; ADD KEY",
            "ssh: connect to host 192.0.2.1 port 22: Connection timed out": "no answer",
            "ssh: connect to host 192.0.2.1 port 22: No route to host": "no answer",
            "ssh: Could not resolve hostname nas: Name or service not known": "name is not known",
            "Host key verification failed.": "log in once",
            "@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @\nHost key verification failed.": "ssh-keygen -R 192.0.2.1,",
        }.items():
            said = checks.ssh_advice("root@192.0.2.1", stderr, "ADD KEY")
            self.assertIn(advice, said)
            self.assertIn("ssh root@192.0.2.1", said)


class BuildMachine(Case):
    def check(self, facts, **build):
        return report_of(checks.build_machine, Fake(answer(facts)), self.settings(build=Build(**build)))

    def test_all_problems_are_reported(self):
        report = self.check("missing=gawk\nmissing=zlib.h\nuid=0\ndir=/my work\nfree_kb=2097152\nignores_case=1\n")
        bad = texts(report, say.bad)
        for word in ("gawk zlib.h", "2 GB free", "has a space", "upper and lower case", "root"):
            self.assertIn(word, bad)

    def test_good(self):
        report = self.check("uid=1000\ndir=/work\nfree_kb=99999999\n")
        self.assertFalse(report.failed)

    def test_checks_that_did_not_run_are_a_failure(self):
        self.assertTrue(self.check("").failed)

    def test_the_real_script_runs_here_and_creates_nothing(self):
        settings = self.settings(build=Build(dir="work/deep", min_free_gb=0))
        before = sorted(self.root.rglob("*"))
        said = texts(report_of(checks.build_machine, Machine(), settings))
        self.assertIn(f"free for {self.root}/work/deep", said)
        self.assertNotIn("lower case", said)
        self.assertEqual(sorted(self.root.rglob("*")), before)

    def test_a_disk_that_ignores_case_is_noticed(self):
        os.link(self.root / "my.config", self.root / "MY.CONFIG")   # what such a disk looks like
        settings = self.settings(build=Build(dir=str(self.root), min_free_gb=0))
        report = report_of(checks.build_machine, Machine(), settings)
        self.assertIn("upper and lower case", texts(report, say.bad))


class Profiles(Case):
    def check(self, done=None, **profile):
        self.fake = Fake(done or answer("abc\trefs/heads/main\n"))
        profile = {"repo": "https://example.org/a", "config": ("my.config",), **profile}
        return report_of(checks.profile, self.fake, self.settings(), Profile("main", **profile))

    def test_good(self):
        self.assertFalse(self.check(branch="main").failed)
        self.assertIn("refs/heads/main", self.fake.scripts[0])

    def test_config_without_what_the_way_back_needs(self):
        settings = self.settings(routers={"lab": Router("lab", "root@192.0.2.10", rollback="linksys-dual-boot")})
        profile = Profile("main", repo="https://example.org/a", config=("my.config",))
        report = report_of(checks.profile, Fake(answer("abc\trefs/heads/main\n")), settings, profile)
        self.assertIn("uboot-envtools", texts(report, say.warn))

    def test_missing_config_and_config_without_target(self):
        self.assertIn("there is no x.config", texts(self.check(config=("x.config",))))
        (self.root / "my.config").write_text("# CONFIG_TARGET_x86 is not set\nCONFIG_PACKAGE_luci=y\n")
        self.assertIn("names no CONFIG_TARGET", texts(self.check()))

    def test_missing_feeds(self):
        self.assertIn("there is no my.feeds", texts(self.check(feeds=("my.feeds",))))

    def test_clone_without_a_config_is_a_warning(self):
        self.assertTrue(texts(self.check(config=()), say.warn))

    def test_repo_and_branch(self):
        self.assertIn("cannot read", texts(self.check(answer(stderr="fatal: no access", code=128))))
        self.assertIn("has no branch gone", texts(self.check(answer(), branch="gone")))

    def test_source(self):
        self.assertIn("is not an OpenWrt source tree", texts(self.check(answer(code=1), repo="", source="~/a b")))
        self.assertIn("\"$HOME\"/'a b'/include", self.fake.scripts[0])
        self.assertFalse(self.check(repo="", source="~/a").failed)

    def test_example_config_names_a_target(self):
        settings = self.settings(root=ROOT)
        profile = Profile("main", repo="https://example.org/a", config=("config/mx4200v1/base.config",))
        self.assertFalse(report_of(checks.profile, Fake(answer("abc\trefs/heads/main\n")), settings, profile).failed)


class Routers(unittest.TestCase):
    def check(self, done, **router):
        with mock.patch.object(checks, "Machine", return_value=Fake(done)):
            return report_of(checks.router, Router("lab", **{"host": "root@192.0.2.10", **router}))

    def test_good(self):
        report = self.check(answer(ROUTER_SAYS), rollback="linksys-dual-boot")
        self.assertFalse(report.failed)
        self.assertIn("linksys,mx4300", texts(report))

    def test_bad(self):
        self.assertIn("is not OpenWrt", texts(self.check(answer("openwrt=\n"))))
        self.assertIn("dropbear", texts(self.check(answer(stderr="Permission denied", code=255))))
        self.assertIn("host is empty", texts(self.check(answer(), host="")))
        no_part = ROUTER_SAYS.replace("boot_part=1", "boot_part=")
        self.assertTrue(self.check(answer(no_part), rollback="linksys-dual-boot").failed)
        self.assertFalse(self.check(answer(no_part)).failed)


class Whole(Case):
    """Everything together, with an ssh that is not ssh."""

    def run_doctor(self, ssh, **changes):
        shims = self.root / "bin"
        shims.mkdir(exist_ok=True)
        (shims / "ssh").write_text(f"#!/bin/sh\n{ssh}\n")
        (shims / "ssh").chmod(0o755)
        with mock.patch.dict(os.environ, PATH=f"{shims}:{os.environ['PATH']}"), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            return doctor.doctor(self.settings(**changes)), out.getvalue()

    def test_unreachable_build_machine_skips_the_profiles(self):
        code, said = self.run_doctor("echo 'Connection refused' >&2; exit 255", build=Build(host="user@192.0.2.20"),
                                     profiles={"main": Profile("main", repo="x")})
        self.assertEqual(code, 1)
        self.assertIn("ssh user@192.0.2.20", said)
        self.assertIn("profiles were not checked", said)

    def test_routers_are_printed_in_the_order_of_the_config(self):
        routers = {n: Router(n, f"root@{n}") for n in ("slow", "fast")}
        _, said = self.run_doctor(f'case "$*" in *root@slow*) sleep 0.3;; esac\ncat <<X\n{ROUTER_SAYS}X', routers=routers)
        self.assertLess(said.index("router slow"), said.index("router fast"))

    def test_one_that_hangs_does_not_hang_the_rest(self):
        with mock.patch.object(checks, "TIMEOUT", 0.5):
            code, said = self.run_doctor("exec sleep 5", routers={"lab": Router("lab", "root@192.0.2.10")})
        self.assertEqual(code, 1)
        self.assertIn("lab: no result", said)


if __name__ == "__main__":
    unittest.main()
