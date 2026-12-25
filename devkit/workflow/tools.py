"""Helper projects in workspace/tools, such as openwrt-router-test."""

import os
import re
import subprocess

from devkit.core import say
from devkit.core.config import UserError
from devkit.core.machine import quote

QUIET_SUITES = ("test", "list", "selftest", "soak", "help")     # clients do not notice these


def router_test(settings, router, suite="test", only=""):
    """Run one make target of openwrt-router-test against the router; return its exit code."""
    path = check_suite(settings, suite)
    if suite not in QUIET_SUITES:
        say.warn(f"{suite} disturbs the router: its clients may lose their connection for a while")

    command = ["make", "--no-print-directory", suite, f"HOST={router.host}"]
    if only:
        command.append(f"ONLY={only}")
    say.step(f"make {suite} against {router.name} ({router.host})")
    return _run_attached(command, cwd=path)


def check_suite(settings, suite):
    """Refuse a suite that openwrt-router-test does not have. Return the directory of that tool."""
    if not re.fullmatch(r"[a-z][a-z-]*", suite):
        raise UserError(f"{suite!r} is not a suite; use a name such as test or active")
    path = ensure(settings, "router-test")
    makefile = path / "Makefile"
    # A suite is a line such as "test: $(VENV) ## what it does".
    suites = re.findall(r"^([a-z][a-z-]*):.* ## ", makefile.read_text(), re.M) if makefile.is_file() else []
    if not suites:
        raise UserError(f"{path} has no Makefile with suites; move it away and it is cloned again")
    if suite not in suites:
        raise UserError(f"there is no suite {suite}; choose one of: {', '.join(suites)}")
    return path


def ensure(settings, name):
    """The directory of a tool, cloned if it is missing. One that is there is yours: it is never updated here."""
    if name not in settings.tools:
        raise UserError(f"no tool named {name} is configured; add [tools.{name}] to config/local/settings.toml")
    tool = settings.tools[name]
    path = settings.workspace / "tools" / name
    if not path.exists():
        _clone(tool, path)
    elif _has_newer_commits(tool, path):
        say.step(f"{name} has newer commits; to get them: git -C {quote(path)} pull")
    return path


def _clone(tool, path):
    say.step(f"cloning {tool.name} from {tool.repo}")
    path.parent.mkdir(parents=True, exist_ok=True)
    if _run_attached(["git", "clone", "--quiet", "--branch", tool.branch, "--", tool.repo, str(path)]) != 0:
        raise UserError(f"could not clone {tool.repo}; check repo and branch in [tools.{tool.name}]")


def _has_newer_commits(tool, path):
    """A quick look at the remote branch; False whenever it cannot tell."""
    if not (path / ".git").exists():
        return False
    try:
        if _git(path, "symbolic-ref", "--short", "HEAD") != tool.branch:
            return False
        remote = _git(path, "ls-remote", "--", tool.repo, f"refs/heads/{tool.branch}")
        if not remote:
            return False
        newest = remote.split()[0]
        return newest not in _git(path, "rev-list", "HEAD").split()
    except (OSError, subprocess.SubprocessError):
        return False


def _git(path, *args):
    never_ask = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes"}
    done = subprocess.run(["git", "-C", str(path), *args], env=never_ask, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, check=True, timeout=4)
    return done.stdout.strip()


def _run_attached(command, cwd=None):
    """Run it on the terminal; return its exit code. Ctrl-C reaches it too, so wait while it cleans up."""
    try:
        process = subprocess.Popen(command, cwd=cwd)
    except FileNotFoundError as e:
        raise UserError(f"{command[0]} is not installed on this machine; install it") from e
    while True:
        try:
            return process.wait()
        except KeyboardInterrupt:
            say.step(f"waiting for {command[0]} to stop")
