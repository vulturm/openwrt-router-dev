import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from devkit.build import build, images
from devkit.workflow import series
from devkit.core.config import Build, Profile, Settings, UserError

MAIN = Profile("main", repo="https://example.org/openwrt")


class FakeSource:
    """A straight history c0, c1, ... Stands in for build.py and counts the builds."""

    def __init__(self, count, broken=()):
        self.history = [(f"c{i}", f"subject {i}") for i in range(count)]
        self.broken = broken            # positions that do not compile
        self.builds = []

    def position(self, commit):
        return [c for c, _ in self.history].index(commit)

    def resolve(self, settings, profile, text):
        if ".." not in text:
            return [self.history[self.position(text)]]
        after, last = map(self.position, text.split(".."))
        return self.history[after + 1:last + 1]

    def build(self, settings, profile, name="", ref=""):
        self.builds.append(ref)
        if self.position(ref) in self.broken:
            raise build.BuildFailed("error: broken")
        return images.save(settings, profile, name, "x.bin", b"image", b"", ref, "subject", "2026-01-31 12:00")


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.settings = Settings(Build(), {}, {"main": MAIN}, {}, Path(temp.name))

    def replace(self, target, name, fake):
        patch = mock.patch.object(target, name, fake)
        patch.start()
        self.addCleanup(patch.stop)

    def use_source(self, source):
        self.replace(build, "resolve", source.resolve)
        self.replace(build, "build", source.build)
        return source

    def quietly(self, call, *args, **kwargs):
        """The result, and what was printed. After an error, self.said has the output."""
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                result = call(*args, **kwargs)
        finally:
            self.said = out.getvalue()
        return result


class Each(Case):
    def each(self, commits):
        return self.quietly(series.each, self.settings, MAIN, commits)

    def test_goes_on_after_a_failure_and_reuses_images(self):
        source = self.use_source(FakeSource(5, broken=[2]))
        self.assertEqual(self.each("c0..c4"), 1)
        self.assertEqual(source.builds, ["c1", "c2", "c3", "c4"])
        table = self.said[self.said.index("COMMIT"):].splitlines()[1:]
        self.assertEqual([row.split()[:2] for row in table], [["c1", "OK"], ["c2", "FAILED"], ["c3", "OK"], ["c4", "OK"]])
        source.builds.clear()
        source.broken = []
        self.assertEqual(self.each("c0..c4"), 0)
        self.assertEqual(source.builds, ["c2"])
        self.assertIn("using the image series-c1", self.said)

    def test_a_single_commit_and_an_empty_range(self):
        source = self.use_source(FakeSource(3))
        self.assertEqual(self.each("c1"), 0)
        self.assertEqual(source.builds, ["c1"])
        with self.assertRaisesRegex(UserError, "no commits in c2..c1"):
            self.each("c2..c1")

    def test_another_error_stops_but_the_table_is_shown(self):
        source = self.use_source(FakeSource(4))

        def disk_full_at_c2(settings, profile, name, ref):
            if ref == "c2":
                raise UserError("disk full")
            return source.build(settings, profile, name, ref)
        with mock.patch.object(build, "build", disk_full_at_c2), self.assertRaisesRegex(UserError, "disk full"):
            self.each("c0..c3")
        self.assertRegex(self.said, r"c1 +OK")


if __name__ == "__main__":
    unittest.main()
