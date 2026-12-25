import tempfile
import unittest
from pathlib import Path

from devkit.core import config
from devkit.core.config import ROOT, UserError

GOOD = """
[routers.lab]
host = "root@192.0.2.10"
[profiles.main]
repo = "https://example.org/a"
router = "lab"
"""


class Config(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "config/local").mkdir(parents=True)

    def load(self, local="", base=""):
        (self.root / "config/defaults.toml").write_text(base)
        (self.root / "config/local/settings.toml").write_text(local)
        return config.load(self.root)

    def test_local_wins_key_by_key(self):
        settings = self.load('[build]\nhost = "user@192.0.2.20"', '[build]\nhost = ""\njobs = 3')
        self.assertEqual((settings.build.host, settings.build.jobs), ("user@192.0.2.20", 3))

    def test_the_shipped_files_load(self):
        settings = self.load((ROOT / "config/example.toml").read_text(), (ROOT / "config/defaults.toml").read_text())
        self.assertEqual(settings.profile().router, "lab")
        self.assertIn("router-test", settings.tools)
        for file in (*settings.profile().config, *settings.profile().feeds):
            self.assertTrue((ROOT / file).is_file(), file)

    def test_one_config_or_a_list(self):
        for text, files in (('"a"', ("a",)), ('["a", "b"]', ("a", "b"))):
            self.assertEqual(self.load(f"{GOOD}config = {text}").profile().config, files)
        for text in ("2", '["a", 2]'):
            with self.assertRaisesRegex(UserError, "config must be text in quotes, or a list"):
                self.load(f"{GOOD}config = {text}")

    def test_no_files_at_all(self):
        self.assertEqual(config.load(self.root).profiles, {})

    def test_picking(self):
        settings = self.load(GOOD)
        self.assertEqual(settings.profile().name, "main")
        self.assertEqual(settings.router().host, "root@192.0.2.10")
        with self.assertRaisesRegex(UserError, "no profile named 'x': main"):
            settings.profile("x")
        settings = self.load(GOOD + '[profiles.other]\nsource = "/src"')
        with self.assertRaisesRegex(UserError, "say which profile: main, other"):
            settings.profile()
        with self.assertRaisesRegex(UserError, "no profile is configured"):
            self.load().profile()

    def test_mistakes_say_where_they_are(self):
        for text, said in {
            "[build": "config/local/settings.toml",
            "[other]": "unknown section: other",
            "[build]\ncores = 2": r"\[build\] has an unknown setting: cores",
            '[build]\njobs = "2"': "jobs must be a number",
            "[build]\njobs = true": "jobs must be a number",
            "[build]\nhost = 2": "host must be text",
            "[routers.lab]": r"\[routers.lab\] is not complete",
            '[routers."a b"]\nhost = "x"': "use only letters",
            '[routers.lab]\nhost = "x"\nrollback = "magic"': "rollback must be one of",
            "[profiles.main]": "needs either repo or source",
            '[profiles.main]\nrepo = "a"\nsource = "b"': "needs either repo or source",
            '[profiles.main]\nrepo = "a"\nrouter = "gone"': "not configured",
        }.items():
            with self.subTest(text), self.assertRaisesRegex(UserError, said):
                self.load(text)


if __name__ == "__main__":
    unittest.main()
