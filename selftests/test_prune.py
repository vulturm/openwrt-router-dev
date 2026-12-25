import contextlib
import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from devkit.build import images, prune
from devkit.core.config import Build, Profile, Settings, UserError

MAIN, OTHER = Profile("main", repo="x"), Profile("other", repo="x")


class Prune(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.settings = Settings(Build(), {}, {}, {}, Path(temp.name))
        self.images = self.settings.workspace / "images"

    def save(self, day, name="", profile=MAIN):
        name = name or f"202601{day:02}-1000-abcdef{day:02}"
        images.save(self.settings, profile, name, "x.bin", b"x" * (1 << 20), b"", "abc", "s", f"2026-01-{day:02} 10:00")
        return name

    def interrupted(self, name, age_days):
        folder = self.images / "main" / name
        folder.mkdir(parents=True)
        then = time.time() - age_days * 24 * 3600
        os.utime(folder, (then, then))
        return folder

    def prune(self, *args, expect=0, answer=EOFError, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()) as out, mock.patch("builtins.input", side_effect=[answer]):
            self.assertEqual(prune.prune(self.settings, *args, **kwargs), expect)
        return out.getvalue()

    def names(self, profile=MAIN):
        return [image.name for image in images.listing(self.settings, profile)]

    def test_keeps_the_newest_of_each_profile(self):
        mine = [self.save(day) for day in range(1, 5)]
        other = [self.save(day, profile=OTHER) for day in range(5, 8)]
        said = self.prune(keep=2, yes=True)
        self.assertEqual(self.names(), mine[2:])
        self.assertEqual(self.names(OTHER), other[1:])
        self.assertIn("3 in total, 3.0 MB", said)
        self.assertIn("freed 3.0 MB", said)
        self.assertIn("not checked: whether a router", said)

    def test_only_the_given_profile(self):
        for day in (1, 2):
            self.save(day)
            self.save(day, profile=OTHER)
        self.prune(MAIN, keep=1, yes=True)
        self.assertEqual((len(self.names()), len(self.names(OTHER))), (1, 2))

    def test_named_images_stay(self):
        self.save(1, "works-well")
        self.save(2, "series-0123abcd")
        newest = self.save(3)
        said = self.prune(keep=1, yes=True)
        self.assertEqual(self.names(), ["works-well", newest])
        self.assertIn("which stay: 1. To remove one: rm -r", said)

    def test_asks_first(self):
        self.save(1), self.save(2)
        for answer in (EOFError, "n", ""):      # EOFError: there is no terminal
            with self.subTest(answer):
                self.assertIn("nothing was deleted", self.prune(keep=1, expect=1, answer=answer))
                self.assertEqual(len(self.names()), 2)
        self.prune(keep=1, answer="y")
        self.assertEqual(len(self.names()), 1)

    def test_interrupted_saves(self):
        old, young = self.interrupted(".a.partial", 2), self.interrupted(".b.partial", 0.5)
        self.assertIn("an interrupted save", self.prune(yes=True))
        self.assertEqual((old.exists(), young.exists()), (False, True))

    def test_links_are_left_alone(self):
        self.save(1), self.save(2)
        outside = self.settings.root / "outside"
        (self.images / "main").rename(outside)
        (self.images / "main").symlink_to(outside)
        self.assertIn("because it is a link", self.prune(keep=1, yes=True))
        self.assertEqual(len(self.names()), 2)

    def test_the_whole_workspace_may_be_a_link(self):
        self.save(1), self.save(2)
        elsewhere = self.settings.root / "disk"
        self.settings.workspace.rename(elsewhere)
        self.settings.workspace.symlink_to(elsewhere)
        self.prune(keep=1, yes=True)
        self.assertEqual(len(self.names()), 1)

    def test_a_failed_delete_does_not_stop_the_others(self):
        self.save(1), self.save(2), self.save(3)
        with mock.patch.object(prune.shutil, "rmtree", side_effect=[OSError(13, "Permission denied"), None]):
            said = self.prune(keep=1, yes=True, expect=1)
        self.assertIn("Permission denied", said)
        self.assertIn("freed 1.0 MB", said)

    def test_nothing_to_delete(self):
        self.assertIn("nothing to delete", self.prune())
        self.save(1)
        self.assertIn("nothing to delete", self.prune())

    def test_keep_at_least_one(self):
        for keep in (0, -1):
            with self.subTest(keep), self.assertRaisesRegex(UserError, "at least 1"):
                self.prune(keep=keep, yes=True)


if __name__ == "__main__":
    unittest.main()
