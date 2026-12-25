import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from devkit.build import compare, images
from devkit.core.config import Build, Profile, Settings, UserError

MAIN, OTHER = Profile("main", repo="x"), Profile("other", repo="x")
OLD_COMMIT, NEW_COMMIT = "aaaaaaaaaaaa", "bbbbbbbbbbbb"


class Compare(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.settings = Settings(Build(), {}, {"main": MAIN, "other": OTHER}, {}, Path(temp.name))

    def save(self, name, profile=MAIN, commit=OLD_COMMIT, config=b"", manifest=b"iw - 6.9-r1\n", data=b"image"):
        return images.save(self.settings, profile, name, "x.bin", data, config, commit, f"subject of {name}",
                           "2026-01-01 10:00", manifest)

    def record(self, commit, at=1767260000, **more):
        history = self.settings.workspace / "tools/router-test/results/root@192.0.2.10/history.jsonl"
        history.parent.mkdir(parents=True, exist_ok=True)
        run = {"at": at, "image": f"r0+39989-{commit} #0 SMP PREEMPT", "uptime_s": 600, "memory_kb": {"Slab": 20480}}
        with history.open("a") as f:
            f.write(json.dumps(run | more) + "\n")
        return history

    def compare(self, old="old", new="new"):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(compare.compare(self.settings, old, new), 0)
        return out.getvalue()

    def test_equal_sections_take_one_line(self):
        self.save("old")
        self.save("new")
        said = self.compare()
        for title in ("Commit", "Packages", ".config", "Size"):
            self.assertIn(f"\n{title}: the same\n", said)

    def test_packages(self):
        self.save("old", manifest=b"iw - 6.9-r1\ngone - 1\nsame - 2\n")
        self.save("new", manifest=b"iw 6.17-r1\nadded 3\nsame 2\n")          # apk writes no dash
        said = self.compare()
        self.assertIn("Packages:\n  added: none -> 3\n  gone: 1 -> none\n  iw: 6.9-r1 -> 6.17-r1\n\n", said)

    def test_older_image_without_a_list(self):
        self.save("old", manifest=b"")
        self.save("new")
        self.assertIn("main/old was kept without its list of packages", self.compare())

    def test_config(self):
        self.save("old", config=b'CONFIG_A=y\nCONFIG_B=y\n# CONFIG_C is not set\n# CONFIG_D is not set\nCONFIG_E="1"\n')
        self.save("new", config=b'# CONFIG_A is not set\nCONFIG_C=m\nCONFIG_E="2"\n')
        self.assertIn('.config:\n  CONFIG_A: y -> n\n  CONFIG_B: y -> n\n  CONFIG_C: n -> m\n  CONFIG_E: "1" -> "2"\n\n',
                      self.compare())

    def test_size(self):
        self.save("old", data=b"x" * 1_000_000)
        self.save("new", data=b"x" * 1_500_000)
        self.assertIn("1.00 MB -> 1.50 MB (+500 kB)", self.compare())

    def test_commits_and_how_many_lie_between(self):
        self.save("old")
        self.save("new", commit=NEW_COMMIT)
        said = self.compare()
        self.assertIn(f"old  {OLD_COMMIT}  subject of old\n  new  {NEW_COMMIT}  subject of new\n", said)
        self.assertNotIn("only in new", said)

        first, last = self.make_source_with_three_commits()
        self.save("first", commit=first)
        self.save("last", commit=last + "+changes")
        self.assertIn("2 commits only in new, 0 only in old", self.compare("first", "last"))

    def make_source_with_three_commits(self):
        source = self.settings.workspace / "src/main"
        source.mkdir(parents=True)

        def git(*args):
            who = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
            return subprocess.run(["git", *who, *args], cwd=source, check=True, capture_output=True, text=True).stdout

        git("init", "-q")
        for number in range(3):
            git("commit", "-q", "--allow-empty", "-m", str(number))
        commits = git("log", "--format=%h").split()
        return commits[-1], commits[0]

    def test_the_last_run_of_each_image(self):
        self.save("old")
        self.save("new", commit=NEW_COMMIT[:8])
        self.record(OLD_COMMIT, at=2, uptime_s=60, uplink={"signal": -70.0, "rx_bitrate": 576.4})
        self.record(OLD_COMMIT, at=1, uptime_s=6000)
        history = self.record(NEW_COMMIT)
        history.write_text(history.read_text() + '{"cut off')
        said = self.compare()
        self.assertRegex(said, r"old  .* on root@192.0.2.10, up 1 min, Slab 20 MB, uplink -70 dBm, 576 Mbit/s\n")
        self.assertRegex(said, r"new  .* on root@192.0.2.10, up 10 min, Slab 20 MB\n")

    def test_runs_that_cannot_be_matched(self):
        self.save("old")
        self.save("rebuilt", commit=OLD_COMMIT + "+changes")
        self.save("new", commit=NEW_COMMIT)
        self.record(OLD_COMMIT)
        said = self.compare()
        self.assertIn(f"old  cannot tell: 2 kept images come from commit {OLD_COMMIT}", said)
        self.assertIn(f"new  no run recorded for commit {NEW_COMMIT}", said)

    def test_names(self):
        self.save("old")
        self.save("new")
        self.save("new", profile=OTHER)
        with self.assertRaisesRegex(UserError, "say which: main/new, other/new"):
            self.compare()
        self.assertIn("new: other/new", self.compare(new="other/new"))
        with self.assertRaisesRegex(UserError, "no image named gone"):
            self.compare(new="gone")


if __name__ == "__main__":
    unittest.main()
