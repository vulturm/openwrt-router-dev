"""./dev init and ./dev doctor: get the settings right before an hour of compiling."""

import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

from devkit.core import match, say
from devkit.doctor import checks
from devkit.doctor.checks import Report
from devkit.core.machine import Machine


def init(root):
    target = root / "config/local/settings.toml"
    if target.exists():
        say.step("config/local/settings.toml is already there; nothing changed")
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(root / "config/example.toml", target)
    say.step("wrote config/local/settings.toml. Next:")
    print("  1. fill in the repo and the router in config/local/settings.toml")
    print("  2. ./dev doctor   checks everything, changes nothing")
    print("  3. ./dev up       builds, deploys and tests")
    return 0


def doctor(settings):
    """Print every check; return 1 if one failed."""
    build = Machine(settings.build.host)
    routers = settings.routers.values()
    profiles = settings.profiles.values()

    answers, *router_reports = _at_the_same_time(
        [("build machine", checks.build_machine_answers, build)]
        + [(f"router {r.name}", checks.router, r) for r in routers]
        + [(f"power of {r.name}", checks.power_command, settings, r) for r in routers if r.power])

    if answers.failed:
        build_reports = []
        answers.warn("the profiles were not checked, because this machine cannot be used")
    else:
        build_reports = _at_the_same_time(
            [("build machine", checks.build_machine, build, settings)]
            + [(f"profile {p.name}", checks.profile, build, settings, p) for p in profiles])

    reports = [answers, *build_reports, *router_reports, _what_is_not_configured(settings)]
    for report in reports:
        report.print()
    return 1 if any(report.failed for report in reports) else 0


def _at_the_same_time(jobs):
    """Run (title, check, arguments...) jobs together; return their reports in the same order."""
    with ThreadPoolExecutor(max_workers=16) as pool:
        running = [pool.submit(_one, *job) for job in jobs]
        return [job.result() for job in running]


def _one(title, check, *args):
    report = Report(title)
    try:
        check(report, *args)
    except subprocess.TimeoutExpired:
        report.bad(f"no result after {checks.TIMEOUT} s; check the network, then run ./dev doctor again")
    return report


def _what_is_not_configured(settings):
    report = Report("settings")
    if not settings.profiles:
        report.bad("there is no profile; add one to config/local/settings.toml (./dev init writes an example)")
    if not settings.routers:
        report.warn("there is no router; ./dev build works, but deploy and test need one in config/local/settings.toml")
    for profile in settings.profiles.values():
        _say_which_routers_fit(report, settings, profile)
    return report


def _say_which_routers_fit(report, settings, profile):
    fitting = [r.name for r in settings.routers.values() if match.fits(settings, profile, r)]
    if fitting:
        report.ok(f"{profile.name} fits {', '.join(fitting)}")
    router = settings.routers.get(profile.router)
    if router and match.fits(settings, profile, router) is False:
        report.bad(f"{profile.name} goes to {router.name}, a {router.model}, but its config builds for "
                   f"{', '.join(sorted(match.models_of(settings, profile)))}")
