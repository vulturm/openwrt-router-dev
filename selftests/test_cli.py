import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from devkit.core.config import ROOT

TWO = '[profiles.one]\nrepo = "https://example.org/a"\n[profiles.two]\nsource = "/src"\n'


class Cli(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        shutil.copytree(ROOT, self.root, ignore=shutil.ignore_patterns("workspace", "local", "__pycache__", ".git"))
        (self.root / "config/local").mkdir()
        self.local = self.root / "config/local/settings.toml"

    def dev(self, *args):
        return subprocess.run([sys.executable, str(self.root / "dev"), *args], cwd="/", stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=30)

    def assertError(self, said, *args):
        done = self.dev(*args)
        self.assertEqual(done.returncode, 1, done)
        self.assertEqual(len(done.stderr.splitlines()), 1, done.stderr)
        self.assertRegex(done.stderr, f"^ERROR: .*{said}")

    def test_help(self):
        done = self.dev("--help")
        self.assertEqual(done.returncode, 0)
        commands = ("init", "doctor", "build", "images", "deploy", "test", "up",
                    "each", "bisect", "patches", "compare", "collect", "prune")
        for command in commands:
            self.assertIn(command, done.stdout)
            self.assertEqual(self.dev(command, "--help").returncode, 0)

    def test_no_command_and_a_wrong_one(self):
        for args in ((), ("fly",)):
            done = self.dev(*args)
            self.assertEqual(done.returncode, 2)
            self.assertNotIn("Traceback", done.stderr)

    def test_no_config(self):
        for command in ("build", "deploy", "test", "up", "patches"):
            self.assertError("no profile is configured", command)
        self.assertError("no profile is configured", "each", "--range", "a..b")
        self.assertError("no router is configured", "collect")

    def test_which_profile(self):
        self.local.write_text(TWO)
        for command in ("build", "deploy", "test", "up"):
            self.assertError("no profile named 'three': one, two", command, "three")
            self.assertError("say which profile: one, two", command)

    def test_broken_config(self):
        self.local.write_text("[build")
        self.assertError("config/local/settings.toml", "images")

    def test_test_without_a_router(self):
        self.local.write_text(TWO)
        self.assertError("no router is configured", "test", "one")

    def test_init_twice(self):
        self.assertEqual(self.dev("init").returncode, 0)
        self.assertEqual(self.local.read_text(), (self.root / "config/example.toml").read_text())
        self.local.write_text(TWO)
        done = self.dev("init")
        self.assertEqual(done.returncode, 0)
        self.assertIn("nothing changed", done.stdout)
        self.assertEqual(self.local.read_text(), TWO)

    def test_images(self):
        done = self.dev("images")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertIn("no images yet", done.stdout)


if __name__ == "__main__":
    unittest.main()
