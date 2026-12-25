import tempfile
import unittest
from pathlib import Path

from devkit.core import hooks
from devkit.core.config import ROOT, Build, Profile, Settings, UserError

PROFILE = Profile("main", repo="https://example.org/a", hooks="mine")


class Scripts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "mine"
        self.folder.mkdir()

    def add(self, path, mode=0o755):
        file = self.folder / path
        file.parent.mkdir(exist_ok=True)
        file.touch()
        file.chmod(mode)

    def scripts(self, profile=PROFILE):
        return [script.name for script in hooks.scripts(Settings(Build(), {}, {}, {}, self.root), profile, "after-deploy")]

    def test_by_name_and_only_of_that_moment(self):
        for name in ("after-deploy/20_b", "after-deploy/00_a", "after-deploy/10_c.off", "after-deploy/.swp", "before-build/10_x"):
            self.add(name)
        self.assertEqual(self.scripts(), ["00_a", "20_b"])

    def test_none(self):
        self.assertEqual(self.scripts(), [])
        self.assertEqual(self.scripts(Profile("main", repo="x")), [])

    def test_mistakes_are_not_skipped(self):
        for name, mode, said in (("after-deploy/first", 0o755, "two digits"), ("after-deploy/10_a", 0o644, "chmod"),
                                 ("after-flash/10_a", 0o755, "not a moment")):
            with self.subTest(name):
                self.add(name, mode)
                with self.assertRaisesRegex(UserError, said):
                    self.scripts()
                (self.folder / name).unlink()
                (self.folder / name).parent.rmdir()
        with self.assertRaisesRegex(UserError, "there is no folder gone"):
            self.scripts(Profile("main", repo="x", hooks="gone"))

    def test_the_examples_are_valid(self):
        profile = Profile("main", repo="x", hooks="config/mx4200v1/hooks-example")
        for moment in ("before-build", "after-deploy"):
            self.assertTrue(hooks.scripts(Settings(Build(), {}, {}, {}, ROOT), profile, moment))


if __name__ == "__main__":
    unittest.main()
