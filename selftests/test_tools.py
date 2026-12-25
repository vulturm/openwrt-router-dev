import contextlib
import io
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from devkit.workflow import tools
from devkit.core.config import ROOT, Build, Router, Settings, Tool, UserError

LAB = Router("lab", "root@192.0.2.10")
MAKEFILE = """HOST := none
X := 1
help: ## list the commands
test: $(X) ## read everything
\t@echo "$(HOST)" > said
active: ## break things
\t@exit 3
hidden:
\t@true
1:
"""


def git(where, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *who, *args], cwd=where, check=True, capture_output=True)


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "my project"
        self.upstream = Path(temp.name) / "upstream"
        self.upstream.mkdir()
        (self.upstream / "Makefile").write_text(MAKEFILE)
        git(self.upstream, "init", "-q", "-b", "main")
        self.commit()
        self.settings = Settings(Build(), {}, {}, {"router-test": Tool("router-test", str(self.upstream))}, self.root)
        self.path = self.root / "workspace/tools/router-test"

    def commit(self):
        git(self.upstream, "add", "-A")
        git(self.upstream, "commit", "-q", "--allow-empty", "-m", "x")

    def quietly(self, call, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            result = call(*args)
        return result, out.getvalue()

    def ensure(self):
        return self.quietly(tools.ensure, self.settings, "router-test")

    def test_clones_once_and_then_leaves_it_alone(self):
        self.assertEqual(self.ensure()[0], self.path)
        (self.path / "Makefile").write_text("mine")
        self.assertEqual(self.ensure(), (self.path, ""))
        self.commit()
        self.assertIn("newer commits", self.ensure()[1])
        self.assertEqual((self.path / "Makefile").read_text(), "mine")

    def test_own_branch_or_unreachable_remote_says_nothing(self):
        self.ensure()
        self.commit()
        git(self.path, "checkout", "-q", "-b", "mine")
        self.assertEqual(self.ensure()[1], "")
        git(self.path, "checkout", "-q", "main")
        self.upstream.rename(self.upstream.with_name("gone"))
        self.assertEqual(self.ensure()[1], "")

    def test_clone_that_fails(self):
        with mock.patch.object(tools, "_run_attached", return_value=128), self.assertRaisesRegex(UserError, "could not clone"):
            self.ensure()

    def test_unknown_tool(self):
        with self.assertRaisesRegex(UserError, "no tool named other"):
            tools.ensure(self.settings, "other")

    def test_runs_the_suite_and_returns_its_exit_code(self):
        code, said = self.quietly(tools.router_test, self.settings, LAB)
        self.assertEqual((code, (self.path / "said").read_text()), (0, "root@192.0.2.10\n"))
        self.assertNotIn("WARN", said)
        with mock.patch.object(tools, "_run_attached", return_value=2) as run:
            code, said = self.quietly(tools.router_test, self.settings, LAB, "active")
        self.assertEqual(code, 2)
        self.assertEqual(said.count("WARN"), 1)
        self.assertEqual(run.call_args.args[0][-2:], ["active", "HOST=root@192.0.2.10"])

    def test_only_some_checks(self):
        self.ensure()
        with mock.patch.object(tools, "_run_attached", return_value=0) as run:
            self.quietly(tools.router_test, self.settings, LAB, "test", "wifi or dns")
        self.assertEqual(run.call_args.args[0][-1], "ONLY=wifi or dns")

    def test_suites_that_are_not_there(self):
        for suite in ("-n", "test clean", "A=1", "../x", "test\n", ""):
            with self.assertRaisesRegex(UserError, "is not a suite"):
                tools.router_test(self.settings, LAB, suite)
        self.assertFalse(self.path.exists())
        for suite in ("hidden", "none"):
            with self.assertRaisesRegex(UserError, "choose one of: help, test, active$"):
                self.quietly(tools.router_test, self.settings, LAB, suite)

    def test_check_suite_runs_nothing(self):
        path, _ = self.quietly(tools.check_suite, self.settings, "test")
        self.assertEqual(path, self.path)
        self.assertFalse((path / "said").exists())

    def test_directory_without_a_makefile(self):
        self.path.mkdir(parents=True)
        with self.assertRaisesRegex(UserError, "no Makefile"):
            self.quietly(tools.router_test, self.settings, LAB)


class CtrlC(unittest.TestCase):
    def test_waits_for_the_command_to_clean_up(self):
        script = "import sys; from devkit.workflow import tools; sys.exit(tools._run_attached(['sh', '-c', sys.argv[1]]))"
        child = "trap 'sleep 0.4; echo cleaned; exit 7' INT; echo ready; while :; do sleep 0.1; done"
        process = subprocess.Popen([sys.executable, "-c", script, child], cwd=ROOT, text=True,
                                   stdout=subprocess.PIPE, start_new_session=True)
        self.assertEqual(process.stdout.readline(), "ready\n")
        time.sleep(0.2)
        os.killpg(process.pid, signal.SIGINT)
        said, _ = process.communicate(timeout=10)
        self.assertIn("cleaned", said)
        self.assertEqual(process.returncode, 7)


if __name__ == "__main__":
    unittest.main()
