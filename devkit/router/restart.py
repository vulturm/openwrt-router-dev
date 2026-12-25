"""After the write: wait until the router is back and find out which firmware it runs."""

import subprocess
import time

from devkit.core import say
from devkit.router import rollback
from devkit.core.config import UserError
from devkit.router.facts import describe, running
from devkit.core.machine import CommandFailed

RESTART_MINUTES = 25
DECISION_MINUTES = 25           # the guard takes up to 12, then maybe a restart into the old firmware
NETWORK_TRIES = 12
POLL_SECONDS = 8
PROGRESS_SECONDS = 120

clock, sleep = time.monotonic, time.sleep     # the tests replace these


class ImageFailed(UserError):
    """The image itself is bad: the router went back to the old firmware, or the new one
    has no network. The router can still be reached, so another image can be tried.
    Every other UserError is about the connection, the settings or the router."""


class NeverRestarted(UserError):
    """sysupgrade stopped before the write; the old firmware never went down."""


def follow(machine, router, before, plan, check, backup):
    """From the start of sysupgrade to a router that works. `before` is what running() said
    before the write, `plan` is the rollback.Plan or None, `check` an address to ping or empty."""
    now = _wait_for_restart(machine, router, before, backup)
    if plan:
        now = _wait_for_decision(machine, router, backup)
        _check_partition(router, now, plan, backup)
    _show_what_runs(router, before, now)
    _check_network(machine, router, check, backup)


def _wait_for_restart(machine, router, before, backup):
    def restarted(facts):
        return facts["boot_id"] != before["boot_id"]

    done, now = _wait_until(machine, restarted, RESTART_MINUTES)
    if done:
        say.step(f"{router.name} is back")
        return now
    if now:     # sysupgrade ends SSH before it writes, so a router that still answers is not writing
        raise NeverRestarted(f"{router.name} never restarted: sysupgrade stopped before the write and the old firmware "
                             f"still runs. See why with: ssh {router.host} logread")
    raise UserError(f"{router.name} did not come back in {RESTART_MINUTES} minutes. Look for it at another address, "
                    f"or use the recovery steps for its model. Its settings from before are in {backup}")


def _wait_for_decision(machine, router, backup):
    """The guard removes itself once it has decided."""
    def decided(facts):
        # "failed": still the new image, about to restart into the old one.
        return not facts["guard"] and facts["verdict"] != "failed"

    say.step("waiting for the guard to try the network and decide")
    done, now = _wait_until(machine, decided, DECISION_MINUTES)
    if done:
        return now
    if now:
        raise UserError(f"the guard on {router.name} has not decided in {DECISION_MINUTES} minutes. "
                        f"See why with: ssh {router.host} logread -e openwrt-router-dev")
    raise UserError(f"{router.name} came back and then stopped answering; look at the router itself. "
                    f"Its settings from before are in {backup}")


def _wait_until(machine, condition, minutes):
    """Ask until the condition holds. Returns (True, facts), or when the time is up
    (False, the last facts), which are None if the router does not answer."""
    start = last_progress = clock()
    while True:
        facts = _running_or_none(machine)
        if facts and condition(facts):
            return True, facts
        if clock() - start >= minutes * 60:
            return False, facts
        if clock() - last_progress >= PROGRESS_SECONDS:
            last_progress = clock()
            say.step(f"still waiting, {int(clock() - start) // 60} minutes so far")
        sleep(POLL_SECONDS)


def _running_or_none(machine):
    try:
        return running(machine)
    except (CommandFailed, subprocess.TimeoutExpired):
        return None


def _check_partition(router, now, plan, backup):
    runs_from = now["partition"] or now["boot_part"]
    if runs_from == plan.old or now["verdict"] == "old":
        raise ImageFailed(
            f"{router.name} went back to its OLD firmware ({now['revision']}): the new image did not start, or could "
            f"not reach {plan.check}. If it did start, its log is {rollback.FAILED_LOG} on partition {plan.new}, "
            f"not on the one running now. The settings from before are in {backup}")
    if runs_from != plan.new:
        say.warn("the router does not say which partition it runs from, so this may be the old firmware")
    if now["verdict"] != "kept":
        say.warn("the guard did not run in the new image, so nothing would have brought the old firmware back")


def _show_what_runs(router, before, now):
    say.step(f"{router.name} runs: {describe(now)}")
    if describe(now) == describe(before):
        say.warn("version and build time are the same as before, so they cannot show whether the new image runs")


def _check_network(machine, router, check, backup):
    if not check:
        say.ok(f"{router.name} is back")
        return
    for _ in range(NETWORK_TRIES):      # SSH can be up a little before the uplink
        if rollback.answers(machine, check):
            say.ok(f"{router.name} is back and reaches {check}")
            return
        sleep(POLL_SECONDS)
    raise ImageFailed(f"{router.name} is back but cannot reach {check}. Its settings from before are in {backup}")
