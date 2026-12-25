"""Switch the power of a router, and refuse when that could cut a write to its flash.

A router that loses power during a write may never start again. So before the power goes off:
- no other command of this project may be working on the router (core/lock.py);
- the power must not be blocked. Every deploy blocks it from the write until the router is back,
  and the block is a file, so it stays when the deploy is interrupted;
- the router must have been silent for a while, because someone else may be writing to it."""

import re
import shlex
import subprocess
import time

from devkit.core import say
from devkit.core.config import UserError
from devkit.core.lock import only_one
from devkit.core.machine import CommandFailed, connect
from devkit.router import preflight
from devkit.router.facts import running

SILENT_MINUTES = 10     # longer than a write and the restart after it
POLL_SECONDS = 10
OFF_SECONDS = 10
ON_TRIES = 5
SWITCH_TIMEOUT = 30

BY_DEPLOY, BY_HAND = "deploy", "hand"
REASONS = {BY_DEPLOY: "a deploy started to write and did not see the end", BY_HAND: "blocked by hand"}

clock, sleep = time.monotonic, time.sleep     # the tests replace these


def run(settings, router, action, yes=False, even_if_up=False):
    """./dev power ACTION"""
    if action == "status":
        status(settings, router)
    elif action == "on":
        on(settings, router)
    elif action == "off":
        off(settings, router, yes, even_if_up)
    elif action == "cycle":
        cycle(settings, router, yes, even_if_up)
    elif action == "block":
        block(settings, router, BY_HAND)
        say.ok(f"the power of {router.name} stays on until ./dev power unblock {router.name}")
    elif action == "unblock":
        for reason in REASONS:
            unblock(settings, router, reason)
        say.ok(f"the power of {router.name} is not blocked")
    return 0


# --- the block ---

def block(settings, router, reason):
    file = _block_file(settings, router, reason)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(time.strftime("%Y-%m-%d %H:%M\n"))


def unblock(settings, router, reason):
    """Each reason has a file of its own, so the end of a deploy does not undo a block by hand."""
    _block_file(settings, router, reason).unlink(missing_ok=True)


def why_blocked(settings, router):
    """An empty text if the power is not blocked."""
    files = {reason: _block_file(settings, router, reason) for reason in REASONS}
    return ", ".join(f"{REASONS[reason]} (since {file.read_text().strip()})" for reason, file in files.items() if file.exists())


def _block_file(settings, router, reason):
    """By address, because two names may mean the same router."""
    address = re.sub(r"[^A-Za-z0-9.-]", "_", router.host.split("@")[-1])
    return settings.workspace / "power-blocked" / f"{address}.{reason}"


# --- the switch ---

def status(settings, router):
    say.step(f"the power of {router.name} is {switch(settings, router, 'status')}")
    reason = why_blocked(settings, router)
    say.step(f"blocked: {reason}" if reason else "not blocked")


def on(settings, router):
    """Never refused: it cannot cut anything."""
    switch(settings, router, "on")
    say.ok(f"the power of {router.name} is on")


def off(settings, router, yes=False, even_if_up=False):
    with only_one(settings, router):
        _make_sure_it_is_safe(settings, router, "switch off", yes, even_if_up)
        switch(settings, router, "off")
    say.ok(f"the power of {router.name} is off")


def cycle(settings, router, yes=False, even_if_up=False):
    with only_one(settings, router):
        _make_sure_it_is_safe(settings, router, "switch off and on", yes, even_if_up)
        try:
            switch(settings, router, "off")
            sleep(OFF_SECONDS)
        finally:
            _on_again(settings, router)     # also after Ctrl-C, or an "off" with no answer
    say.ok(f"{router.name} has power again; it needs a few minutes to start")


def switch(settings, router, action):
    """Run the user's own command for the plug, with on, off or status after it. Return what it printed."""
    if not router.power:
        raise UserError(f"no power command is set; add power to [routers.{router.name}], see docs/power.md")
    command = [*shlex.split(router.power), action]
    try:
        done = subprocess.run(command, cwd=settings.root, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, errors="replace", timeout=SWITCH_TIMEOUT)
    except OSError as e:
        raise UserError(f"cannot run the power command {command[0]}: {e.strerror}") from e
    except subprocess.TimeoutExpired:
        raise UserError(f"the power command of {router.name} did not end in {SWITCH_TIMEOUT} s") from None
    if done.returncode:
        said = (done.stderr.strip() or done.stdout.strip() or f"exit code {done.returncode}").splitlines()[-1]
        raise UserError(f"the power command of {router.name} failed: {said}")
    return done.stdout.strip()


def _on_again(settings, router):
    for attempt in range(1, ON_TRIES + 1):
        try:
            return switch(settings, router, "on")
        except UserError as e:
            say.warn(f"try {attempt} of {ON_TRIES}: {e}")
            sleep(POLL_SECONDS)
    raise UserError(f"{router.name} may be WITHOUT POWER: the plug did not switch on again. "
                    f"Try ./dev power on {router.name}, or its button")


# --- is it safe? ---

def _make_sure_it_is_safe(settings, router, what, yes, even_if_up):
    _refuse_if_blocked(settings, router)
    switch(settings, router, "status")      # a plug that does not answer is better found now
    machine = connect(router)
    if even_if_up:
        _refuse_if_busy(machine, router)
    else:
        _wait_for_silence(machine, router)
    if not say.confirm(f"{what[0].upper()}{what[1:]} the power of {router.name} ({router.host})?", yes):
        raise UserError("stopped, the power was not touched; answer y, or use --yes when there is no terminal")
    # The question may have waited for hours.
    _refuse_if_blocked(settings, router)
    if even_if_up:
        _refuse_if_busy(machine, router)
        machine.ok("sync", timeout=60)
    elif _shows_life(machine):
        raise UserError(f"{router.name} answers again; the power was not touched")


def _refuse_if_blocked(settings, router):
    reason = why_blocked(settings, router)
    if reason:
        raise UserError(f"the power of {router.name} is blocked: {reason}. If you are sure that nothing writes to its "
                        f"flash any more: ./dev power unblock {router.name}")


def _refuse_if_busy(machine, router):
    try:
        preflight.nothing_else_at_work(machine, router, running(machine))
    except (CommandFailed, subprocess.TimeoutExpired):
        raise UserError(f"cannot log in to {router.name} to see whether it writes to its flash; "
                        "try again without --even-if-up") from None


def _wait_for_silence(machine, router):
    say.step(f"making sure that {router.name} is silent for {SILENT_MINUTES} minutes; it may be writing to its flash")
    start = clock()
    while True:
        if _shows_life(machine):
            raise UserError(f"{router.name} still answers, so the power was not touched. To restart it: "
                            f"ssh {router.host} reboot. To cut its power anyway: --even-if-up")
        if clock() - start >= SILENT_MINUTES * 60:
            return
        sleep(POLL_SECONDS)


def _shows_life(machine):
    return _answers_ping(machine.host.split("@")[-1]) or _answers_ssh(machine)


def _answers_ping(address):
    try:
        return subprocess.run(["ping", "-c", "2", "-W", "2", address], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=20).returncode == 0
    except FileNotFoundError:
        raise UserError("ping is not installed on this machine, so it cannot be known whether the router is on") from None
    except subprocess.TimeoutExpired:
        return False


def _answers_ssh(machine):
    try:
        return machine.ok("true", timeout=40)
    except subprocess.TimeoutExpired:
        return False
