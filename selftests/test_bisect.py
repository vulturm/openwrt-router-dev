import tempfile
import unittest
from pathlib import Path
from unittest import mock

from devkit.build import build
from devkit.router import deploy
from devkit.workflow import bisect, tools
from devkit.workflow.bisect import BAD, GOOD, SKIPPED
from devkit.core.config import Build, Router, Settings, UserError
from selftests.test_series import MAIN, Case, FakeSource

LAB = Router("lab", "root@192.0.2.10")


class FakeWorld(FakeSource):
    """The source and one router. Counts the builds, the writes and the suites."""

    def __init__(self, count, culprit=None, broken=()):
        super().__init__(count, broken)
        self.culprit = culprit          # from this position on, the suite fails
        self.no_network = ()            # positions whose image makes the router go back
        self.writes, self.suites = [], []
        self.runs = None                # the position the router runs
        self.boots = 0
        self.router_answers = True
        self.suite_hook = lambda: None
        self.failure_code = 2

    def deploy(self, settings, router, image, yes=False):
        assert yes, "deploy must not ask again"
        position = self.position(image.commit)
        self.writes.append(image.commit)
        self.boots += 1
        if position in self.no_network:
            raise deploy.ImageFailed("went back to its OLD firmware")
        self.runs = position

    def running(self, machine):
        if not self.router_answers:
            raise UserError("no answer")
        return {"boot_id": f"boot{self.boots}", "revision": f"r{self.runs}", "kernel": "6.12"}

    def check_suite(self, settings, suite):
        if suite not in ("test", "active"):
            raise UserError(f"there is no suite {suite}")

    def router_test(self, settings, router, suite="test", only=""):
        self.suites.append((suite, only))
        self.suite_hook()
        return self.failure_code if self.runs >= self.culprit else 0

    def machine_ok(self, machine, script, **kwargs):
        return self.router_answers


class BisectCase(Case):
    def world(self, *args, **kwargs):
        world = self.use_source(FakeWorld(*args, **kwargs))
        self.replace(deploy, "deploy", world.deploy)
        self.replace(deploy, "running", world.running)
        self.replace(tools, "check_suite", world.check_suite)
        self.replace(tools, "router_test", world.router_test)
        self.replace(bisect, "sleep", lambda seconds: None)
        self.replace(bisect.Machine, "ok", lambda *args, **kwargs: world.machine_ok(*args, **kwargs))
        return world

    def bisect(self, good="c0", bad="c7", router=LAB, yes=True, **kwargs):
        return self.quietly(bisect.bisect, self.settings, MAIN, router, good, bad, yes=yes, **kwargs)


class Halving(unittest.TestCase):
    def search(self, count, culprit, skipped=()):
        """Position 0 is good, positions 1 to count can be the culprit."""
        verdicts = [GOOD] + [None] * (count - 1) + [BAD]
        tries = 0
        while (index := bisect.next_to_try(verdicts)) is not None:
            self.assertIsNone(verdicts[index])
            verdicts[index] = SKIPPED if index in skipped else BAD if index >= culprit else GOOD
            tries += 1
        return verdicts, tries

    def test_finds_every_culprit_with_few_tries(self):
        for count in range(1, 21):
            estimate = bisect.tries_left([GOOD] + [None] * (count - 1) + [BAD])
            for culprit in range(1, count + 1):
                with self.subTest(count=count, culprit=culprit):
                    verdicts, tries = self.search(count, culprit)
                    self.assertEqual(bisect.last_good_and_first_bad(verdicts), (culprit - 1, culprit))
                    self.assertLessEqual(tries, estimate)
                    self.assertLess(2 ** (estimate - 1), max(count, 1))

    def test_skipped_commits_leave_exactly_the_candidates_that_cannot_be_told_apart(self):
        for count in range(1, 21):
            for culprit in range(1, count + 1):
                for skipped in ({count // 2}, set(range(1, count, 2)), set(range(count // 3, 2 * count // 3)), set(range(1, count))):
                    skipped = skipped - {0, count}
                    with self.subTest(count=count, culprit=culprit, skipped=skipped):
                        good, bad = bisect.last_good_and_first_bad(self.search(count, culprit, skipped)[0])
                        self.assertEqual(good, max(i for i in range(culprit) if i not in skipped))
                        self.assertEqual(bad, min(i for i in range(culprit, count + 1) if i not in skipped))

    def test_a_skipped_middle_leads_to_a_neighbour(self):
        self.assertIn(bisect.next_to_try([GOOD, None, None, None, SKIPPED, None, None, None, BAD]), (3, 5))

    def test_estimate_counts_the_ends_and_what_is_known(self):
        self.assertEqual(bisect.tries_left([None, None]), 2)
        self.assertEqual(bisect.tries_left([None] * 9), 2 + 3)
        self.assertEqual(bisect.tries_left([GOOD, None, None, None, BAD, None, None, None, BAD]), 2)
        self.assertEqual(bisect.tries_left([GOOD, SKIPPED, BAD]), 0)


class Bisect(BisectCase):
    def test_finds_the_culprit_and_says_what_to_do_next(self):
        world = self.world(8, culprit=5)
        self.assertEqual(self.bisect(suite="active", only="dhcp"), 0)
        self.assertIn("first bad commit is c5 subject 5", self.said)
        self.assertIn("./dev compare series-c4 series-c5", self.said)
        self.assertIn(f"lab now runs the image series-{world.writes[-1]},", self.said)
        self.assertEqual(set(world.suites), {("active", "dhcp")})
        self.assertLessEqual(len(world.writes), 2 + 3)

    def test_neighbours_need_only_the_two_ends(self):
        world = self.world(2, culprit=1)
        self.assertEqual(self.bisect(bad="c1"), 0)
        self.assertEqual(world.writes, ["c0", "c1"])

    def test_commits_that_do_not_compile_are_skipped(self):
        self.world(8, culprit=4, broken=[3, 4])
        self.assertEqual(self.bisect(), 1)
        for commit in ("c3", "c4", "c5"):
            self.assertIn(f"  {commit} subject", self.said)
        self.assertNotIn("  c2 subject", self.said)

    def test_build_only(self):
        world = self.world(8, broken=[6, 7])
        self.assertEqual(self.bisect(router=None), 0)
        self.assertIn("first bad commit is c6", self.said)
        self.assertIn("./dev each main --range c6", self.said)
        self.assertEqual((world.writes, world.suites), ([], []))

    def test_image_that_makes_the_router_go_back_is_bad(self):
        world = self.world(8, culprit=99)
        world.no_network = range(3, 8)
        self.assertEqual(self.bisect(), 0)
        self.assertIn("first bad commit is c3", self.said)

    def test_other_deploy_errors_stop_without_a_verdict(self):
        world = self.world(8, culprit=3)
        with mock.patch.object(deploy, "deploy", side_effect=UserError("did not come back")):
            with self.assertRaisesRegex(UserError, "did not come back"):
                self.bisect()
        self.bisect()
        self.assertEqual(world.writes[0], "c0")

    def test_wrong_ends(self):
        for name, culprit, broken, router, message in (
            ("good fails", 0, [], LAB, "good commit c0 does not pass"),
            ("bad passes", 99, [], LAB, "bad commit c7 does pass"),
            ("good is broken", 5, [0], LAB, "good commit c0 does not pass"),
            ("bad is broken", 5, [7], LAB, "bad commit c7 does not compile"),
            ("good does not compile", None, [0, 7], None, "good commit c0 does not compile"),
            ("bad compiles", None, [], None, "bad commit c7 does compile"),
        ):
            with self.subTest(name), tempfile.TemporaryDirectory() as root:
                self.settings = Settings(Build(), {}, {}, {}, Path(root))
                world = self.world(8, culprit=culprit, broken=broken)
                with self.assertRaisesRegex(UserError, message):
                    self.bisect(router=router)
                self.assertLessEqual(len(world.builds), 2)

    def test_ends_in_the_wrong_order_or_equal(self):
        world = self.world(8, culprit=3)
        with self.assertRaisesRegex(UserError, "not an ancestor"):
            self.bisect(good="c5", bad="c2")
        with self.assertRaisesRegex(UserError, "same commit"):
            self.bisect(good="c5", bad="c5")
        self.assertEqual(world.builds, [])

    def test_asks_once_with_the_cost(self):
        world = self.world(8, culprit=3)
        with mock.patch("builtins.input", return_value="y") as ask:
            self.bisect(yes=False)
        self.assertEqual(ask.call_count, 1)
        self.assertRegex(ask.call_args.args[0], "about 5 builds and as many writes to lab")
        self.assertIn("no automatic return", self.said)
        world.builds.clear()
        with mock.patch("builtins.input", return_value="n"), self.assertRaisesRegex(UserError, "nothing was built"):
            self.bisect(yes=False, only="other")
        self.assertEqual(world.builds, [])

    def test_merged_history_is_pointed_out(self):
        world = self.world(8, culprit=3)
        straight = world.resolve

        def with_a_side_branch(settings, profile, text):
            return straight(settings, profile, text) + ([("side", "from a branch")] if text == "c2..c3" else [])
        with mock.patch.object(build, "resolve", with_a_side_branch):
            self.bisect()
        self.assertIn("other commits of c2..c3", self.said)


class Interrupted(BisectCase):
    def test_continues_without_repeating_a_build_or_a_write(self):
        for stop_at in range(1, 5):
            with self.subTest(stop_at=stop_at), tempfile.TemporaryDirectory() as root:
                self.settings = Settings(Build(), {}, {}, {}, Path(root))
                world = self.world(8, culprit=5)

                def stop_once():
                    if len(world.suites) == stop_at:
                        raise KeyboardInterrupt
                world.suite_hook = stop_once
                with self.assertRaises(KeyboardInterrupt):
                    self.bisect()
                self.assertEqual(self.bisect(), 0)
                self.assertIn("first bad commit is c5", self.said)
                self.assertEqual(len(world.builds), len(set(world.builds)))
                self.assertEqual(len(world.writes), len(set(world.writes)))
                if stop_at > 1:
                    self.assertRegex(self.said, r"continuing an earlier search.*to start over, delete .*\.json")

    def test_a_finished_search_answers_at_once_and_does_not_ask(self):
        world = self.world(8, culprit=5)
        self.bisect()
        writes = len(world.writes)
        with mock.patch("builtins.input", side_effect=AssertionError("asked")):
            self.assertEqual(self.bisect(yes=False), 0)
        self.assertEqual(len(world.writes), writes)

    def test_other_checks_are_another_search(self):
        world = self.world(8, culprit=5)
        self.bisect()
        builds, suites = len(world.builds), len(world.suites)
        self.bisect(only="dns")
        self.assertEqual(len(world.builds), builds)
        self.assertGreater(len(world.suites), suites)

    def test_an_image_is_written_again_if_the_router_restarted(self):
        world = self.world(8, culprit=5)
        world.suite_hook = mock.Mock(side_effect=[KeyboardInterrupt, *[None] * 9])
        with self.assertRaises(KeyboardInterrupt):
            self.bisect()
        world.boots += 1
        self.bisect()
        self.assertEqual(world.writes[:2], ["c0", "c0"])


class RouterTrouble(BisectCase):
    def test_router_that_stops_answering_is_not_a_bad_commit(self):
        world = self.world(8, culprit=0)

        def lose_the_router():
            world.router_answers = False
        world.suite_hook = lose_the_router
        with self.assertRaisesRegex(UserError, "stopped answering"):
            self.bisect()
        self.assertIn("not known which image", self.said)
        world.router_answers, world.culprit, world.suite_hook = True, 5, lambda: None
        self.assertEqual(self.bisect(), 0)
        self.assertIn("first bad commit is c5", self.said)

    def test_a_router_that_is_away_for_a_moment_is_waited_for(self):
        world = self.world(8, culprit=5)
        answers = iter([False, False])
        world.machine_ok = lambda machine, script, **kwargs: next(answers, True)
        self.assertEqual(self.bisect(), 0)

    def test_a_suite_that_did_not_run_is_not_a_bad_commit(self):
        world = self.world(8, culprit=0)
        world.failure_code = 127
        with self.assertRaisesRegex(UserError, "did not run properly"):
            self.bisect()
        world.failure_code = 130
        with self.assertRaises(KeyboardInterrupt):
            self.bisect()

    def test_unreachable_router_is_found_before_the_first_build(self):
        world = self.world(8, culprit=5)
        world.router_answers = False
        with self.assertRaisesRegex(UserError, "cannot log in to lab"):
            self.bisect()
        with self.assertRaisesRegex(UserError, "set host"):
            self.bisect(router=Router("lab", ""))
        self.assertEqual(world.builds, [])

    def test_unknown_suite_is_found_before_anything_else(self):
        world = self.world(8, culprit=5)
        with self.assertRaisesRegex(UserError, "no suite nonsense"):
            self.bisect(suite="nonsense")
        self.assertEqual((world.builds, world.writes), ([], []))


if __name__ == "__main__":
    unittest.main()
