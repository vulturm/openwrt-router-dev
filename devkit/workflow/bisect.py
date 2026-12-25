"""Find the commit that broke something: build, deploy and test, halving the range each
time. With no router, a bad commit is one that does not compile."""

import hashlib
import json
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from devkit.build import build
from devkit.core import say
from devkit.router import deploy
from devkit.workflow import series, tools
from devkit.core.config import Profile, Router, Settings, UserError
from devkit.core.machine import Machine

GOOD, BAD, SKIPPED = "good", "bad", "skipped"

CHECKS_FAILED = 2           # what make returns when a check fails
STOPPED_BY_USER = 130       # and after Ctrl-C
ANSWER_ATTEMPTS = 6
ANSWER_PAUSE_SECONDS = 10

sleep = time.sleep          # the tests replace this


@dataclass
class Search:
    """What to look for, and what is known so far. The second part is kept in a file."""
    settings: Settings
    profile: Profile
    router: Router | None       # None: a bad commit is one that does not compile
    suite: str
    only: str
    commits: list               # (commit, subject), from the good one to the bad one
    file: Path = None
    verdicts: dict = field(default_factory=dict)        # commit: GOOD, BAD or SKIPPED
    on_router: dict = field(default_factory=dict)       # the image we wrote, and the boot_id it started with

    def verdict_list(self):
        """One verdict per commit, in order; None where it is not known yet."""
        return [self.verdicts.get(commit) for commit, _ in self.commits]


def bisect(settings, profile, router, good, bad, suite="test", only="", yes=False):
    """Return 0 if one commit is found, 1 if skipped commits leave several."""
    if router:
        tools.check_suite(settings, suite)
    commits = _commits_from_good_to_bad(settings, profile, good, bad)
    search = Search(settings, profile, router, suite, only, commits)
    _load_progress(search)
    if router:
        _check_router_answers(router)
    _ask_to_start(search, yes)
    try:
        _check_both_ends(search)
        _halve(search)
    finally:
        if router:
            _say_what_the_router_runs(search)
    return _report(search)


def _commits_from_good_to_bad(settings, profile, good, bad):
    if build.resolve(settings, profile, f"{bad}..{good}"):
        raise UserError(f"{good} is not an ancestor of {bad}; --good must be the older commit, on the same branch")
    later = build.resolve(settings, profile, f"{good}..{bad}")
    if not later:
        raise UserError(f"{good} and {bad} are the same commit; there is nothing to search")
    return build.resolve(settings, profile, good) + later


def _check_router_answers(router):
    if not router.host:     # Machine("") would be this machine
        raise UserError(f'set host in [routers.{router.name}], for example "root@192.0.2.10"')
    if not _boot_id(router):
        raise UserError(f"cannot log in to {router.name}; try: ssh {router.host}")


def _ask_to_start(search, yes):
    if search.verdicts:
        say.step(f"continuing an earlier search, {len(search.verdicts)} commits are already judged; "
                 f"to start over, delete {search.file}")
    tries = tries_left(search.verdict_list())
    if not tries:
        return
    question = f"{len(search.commits) - 1} commits to search. This takes about {tries} builds"
    if search.router:
        if search.router.rollback == "none":
            say.warn("no automatic return on this router: a bad image needs physical access to repair")
        question += f" and as many writes to {search.router.name}, also of bad images"
    if not say.confirm(f"{question}. Start?", yes):
        raise UserError("stopped, nothing was built; answer y, or use --yes when there is no terminal")


def _check_both_ends(search):
    """With a wrong end the search would still name a commit, but a meaningless one."""
    good, bad = search.commits[0][0], search.commits[-1][0]
    again = f"To judge it again, delete {search.file}"
    passes = "pass the suite" if search.router else "compile"
    if _judge(search, good) != GOOD:
        raise UserError(f"the good commit {good} does not {passes}, so the search cannot start. "
                        f"See the output above: the commit, --suite or --only may be the wrong choice. {again}")
    verdict = _judge(search, bad)
    if verdict == SKIPPED:
        raise UserError(f"the bad commit {bad} does not compile, so it cannot be tested. "
                        f"Choose another --bad, or use --build-only to find what broke the build. {again}")
    if verdict != BAD:
        raise UserError(f"the bad commit {bad} does {passes}, so there is nothing to find. "
                        f"Choose another --bad, or a --suite that shows the problem. {again}")


def _halve(search):
    while (index := next_to_try(search.verdict_list())) is not None:
        _judge(search, search.commits[index][0])


def last_good_and_first_bad(verdicts):
    """Their positions. The culprit is after the first and not after the second."""
    bad = verdicts.index(BAD)
    good = max(i for i in range(bad) if verdicts[i] == GOOD)
    return good, bad


def next_to_try(verdicts):
    """The position of the untried commit nearest to the middle, or None at the end."""
    good, bad = last_good_and_first_bad(verdicts)
    middle = (good + bad) / 2
    untried = [i for i in range(good + 1, bad) if verdicts[i] is None]
    return min(untried, key=lambda i: abs(i - middle), default=None)


def tries_left(verdicts):
    """How many commits are still to be judged, if all of them compile."""
    ends = [verdicts[0], verdicts[-1]].count(None)
    good, bad = last_good_and_first_bad([GOOD, *verdicts[1:-1], BAD])
    untried = verdicts[good + 1:bad].count(None)
    halvings = (bad - good - 1).bit_length()        # log2 of the candidates, rounded up
    return ends + min(halvings, untried)


# --- the verdict on one commit ---

def _judge(search, commit):
    if commit not in search.verdicts:
        subject = dict(search.commits)[commit]
        say.step(f"trying {commit} {subject}")
        search.verdicts[commit] = _try(search, commit)
        _save_progress(search)
        say.step(f"{commit} is {search.verdicts[commit]}")
    return search.verdicts[commit]


def _try(search, commit):
    image = series.image_of(search.settings, search.profile, commit)
    if not search.router:
        return GOOD if image else BAD
    if not image:
        return SKIPPED
    try:
        _put_on_router(search, image)
    except deploy.ImageFailed as e:
        say.bad(str(e))
        return BAD
    return _run_suite(search)


def _put_on_router(search, image):
    if _is_on_router(search, image.name):
        say.step(f"{search.router.name} already runs {image.name}")
        return
    deploy.deploy(search.settings, search.router, image, yes=True)
    search.on_router = {"image": image.name, "boot_id": _boot_id(search.router)}
    _save_progress(search)


def _run_suite(search):
    """Bad only if a check failed. Everything else that can go wrong stops the search."""
    router = search.router
    code = tools.router_test(search.settings, router, search.suite, only=search.only)
    if code == 0:
        return GOOD
    if code == STOPPED_BY_USER:
        raise KeyboardInterrupt
    if code != CHECKS_FAILED:
        raise UserError(f"the suite {search.suite} did not run properly (exit code {code}); "
                        "see the output above, then run the same command again to continue")
    if not _answers(router):
        raise UserError(f"{router.name} stopped answering during the suite, which says nothing certain about the commit; "
                        "look at the router, then run the same command again to continue")
    return BAD


# --- the router ---

def _answers(router):
    """Several attempts, because some suites restart the network."""
    for attempt in range(ANSWER_ATTEMPTS):
        if attempt:
            sleep(ANSWER_PAUSE_SECONDS)
        try:
            if Machine(router.host).ok("true", timeout=40):
                return True
        except subprocess.TimeoutExpired:
            pass
    return False


def _running(router):
    """What deploy.running() says, or an empty dict if the router does not answer."""
    try:
        return deploy.running(Machine(router.host))
    except (UserError, subprocess.TimeoutExpired):
        return {}


def _boot_id(router):
    return _running(router).get("boot_id", "")


def _is_on_router(search, image_name):
    """Sure only while the router has not restarted since we wrote the image."""
    written = search.on_router
    return written.get("image") == image_name and written["boot_id"] != "" and written["boot_id"] == _boot_id(search.router)


def _say_what_the_router_runs(search):
    name = search.router.name
    now = _running(search.router)
    if not now:
        say.warn(f"{name} does not answer, so it is not known which image it runs")
        return
    written = search.on_router
    ours = f"the image {written['image']}, " if written.get("boot_id") == now["boot_id"] else ""
    say.step(f"{name} now runs {ours}{now['revision']}, kernel {now['kernel']}")


# --- the progress file, so that an interrupted search can continue ---

def _load_progress(search):
    identity = _identity(search)
    digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:8]
    folder = search.settings.workspace / "bisect" / search.profile.name
    search.file = folder / f"{identity['good']}-{identity['bad']}-{digest}.json"
    if search.file.exists():
        saved = json.loads(search.file.read_text())
        search.verdicts = saved["verdicts"]
        search.on_router = saved["on_router"]


def _save_progress(search):
    progress = {"search": _identity(search), "verdicts": search.verdicts, "on_router": search.on_router}
    search.file.parent.mkdir(parents=True, exist_ok=True)
    partial = search.file.with_suffix(".partial")
    partial.write_text(json.dumps(progress, indent=2) + "\n")
    partial.replace(search.file)


def _identity(search):
    """A verdict counts only for the same ends, router and checks."""
    return {"good": search.commits[0][0], "bad": search.commits[-1][0],
            "router": search.router.name if search.router else "", "suite": search.suite, "only": search.only}


# --- the result ---

def _report(search):
    good, bad = last_good_and_first_bad(search.verdict_list())
    before, culprit = search.commits[good][0], search.commits[bad][0]
    candidates = search.commits[good + 1:bad + 1]
    if len(candidates) == 1:
        say.ok(f"the first bad commit is {culprit} {candidates[0][1]}")
    else:
        say.warn("the commits between do not compile, so the first bad commit is one of these:")
        for commit, subject in candidates:
            print(f"  {commit} {subject}")
    _warn_about_merges(search, before, culprit, candidates)
    if search.router:
        say.step(f"see what changed: ./dev compare {series.image_name(before)} {series.image_name(culprit)}")
    else:
        say.step(f"see the error again: ./dev each {search.profile.name} --range {culprit}")
    return 0 if len(candidates) == 1 else 1


def _warn_about_merges(search, before, culprit, candidates):
    """Halving takes the history for a straight line. Without that, more commits can lie between the two."""
    between = build.resolve(search.settings, search.profile, f"{before}..{culprit}")
    if len(between) != len(candidates):
        say.warn(f"the history has merges here, so also look at the other commits of {before}..{culprit}")
