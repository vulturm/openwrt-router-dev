import contextlib
import hashlib
import io
import tempfile
import unittest
from pathlib import Path

from devkit.build import images
from devkit.core.config import Build, Profile, Settings, UserError

MAIN, OTHER = Profile("main", repo="x"), Profile("other", repo="x")


class Images(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.settings = Settings(Build(), {}, {}, {}, Path(temp.name))

    def save(self, name, built="2026-01-01 10:00", profile=MAIN, data=b"image"):
        return images.save(self.settings, profile, name, "bin/x-sysupgrade.bin", data, b"CONFIG", "abc", "subject", built)

    def show(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(images.show(self.settings, *args), 0)
        return out.getvalue()

    def test_save_and_find(self):
        saved = self.save("one")
        self.assertEqual(images.find(self.settings, MAIN, "one"), saved)
        self.assertEqual(saved.path.read_bytes(), b"image")
        self.assertEqual(saved.path.name, "x-sysupgrade.bin")
        self.assertEqual((saved.dir / ".config").read_bytes(), b"CONFIG")
        self.assertEqual(saved.sha256, hashlib.sha256(b"image").hexdigest())

    def test_the_package_list_is_kept_when_there_is_one(self):
        without = self.save("without")
        self.assertFalse((without.dir / "packages.manifest").exists())
        kept = images.save(self.settings, MAIN, "with", "x.bin", b"", b"", "abc", "subject", "2026-01-01 10:00",
                           manifest=b"luci - 1")
        self.assertEqual((kept.dir / "packages.manifest").read_bytes(), b"luci - 1")

    def test_newest_is_by_time_not_by_name(self):
        self.save("a", "2026-01-02 10:00")
        self.save("b", "2026-01-01 10:00")
        self.assertEqual(images.find(self.settings, MAIN).name, "a")

    def test_never_overwrites(self):
        kept = self.save("one")
        with self.assertRaisesRegex(UserError, "already an image named one"):
            self.save("one", data=b"new")
        self.assertEqual(kept.path.read_bytes(), b"image")

    def test_names_stay_in_their_directory(self):
        for name in ("../x", "a/b", ".hidden", "", "a b"):
            with self.subTest(name), self.assertRaisesRegex(UserError, "cannot be an image name"):
                self.save(name)

    def test_half_saved_images_are_not_listed(self):
        saved = self.save("one")
        saved.dir.rename(saved.dir.with_name(".one.partial"))
        self.assertEqual(images.listing(self.settings), [])

    def test_find_what_is_not_there(self):
        with self.assertRaisesRegex(UserError, "run ./dev build main"):
            images.find(self.settings, MAIN)
        self.save("one")
        with self.assertRaisesRegex(UserError, "has no image named two"):
            images.find(self.settings, MAIN, "two")

    def test_show(self):
        self.assertIn("no images yet", self.show())
        self.save("one")
        self.save("two", profile=OTHER)
        self.assertIn("one", self.show())
        self.assertIn("two", self.show())
        self.assertNotIn("two", self.show(MAIN))


if __name__ == "__main__":
    unittest.main()
