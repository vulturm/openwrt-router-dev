"""Run commands on this machine or on another one over SSH, with the same calls."""

import shlex
import subprocess
from pathlib import Path

from devkit.core.config import UserError

SSH = ("ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3")
SSH_FAILED = 255        # ssh's own exit code; any other one comes from the command


class CommandFailed(UserError):
    pass


class Machine:
    """`host` is user@address, or empty for this machine."""

    def __init__(self, host=""):
        self.host = host

    def __str__(self):
        return self.host or "this machine"

    def argv(self, script):
        return [*SSH, self.host, script] if self.host else ["sh", "-c", script]

    def run(self, script, check=True, input=None, timeout=None):
        """Run a POSIX shell script, return the CompletedProcess with text output.
        A failure raises CommandFailed with the last line the command printed."""
        done = subprocess.run(self.argv(script), input=input, stdin=None if input is not None else subprocess.DEVNULL,
                              capture_output=True, text=True, errors="replace", timeout=timeout)
        if check and done.returncode:
            said = (done.stderr.strip() or done.stdout.strip() or f"exit {done.returncode}").splitlines()[-1]
            raise CommandFailed(f"on {self}: {said}")
        return done

    def out(self, script, **kwargs):
        return self.run(script, **kwargs).stdout.strip()

    def ok(self, script, **kwargs):
        return self.run(script, check=False, **kwargs).returncode == 0

    def stream(self, script):
        """Run it with its output on the terminal; return the exit code."""
        return subprocess.run(self.argv(script), stdin=subprocess.DEVNULL).returncode

    def write(self, path, data, mode="644"):
        """Write bytes to a file there. Works on routers too, which have no scp server."""
        q = quote(path)
        done = subprocess.run(self.argv(f"umask 077; cat > {q} && chmod {mode} {q}"), input=data, capture_output=True)
        if done.returncode:
            raise CommandFailed(f"on {self}: could not write {path}: {done.stderr.decode(errors='replace').strip()}")

    def read(self, path, size=None):
        """The bytes of a file there, or only the first `size`."""
        return self.bytes(f"cat {quote(path)}" if size is None else f"head -c {size} {quote(path)}")

    def bytes(self, script):
        """Run it and return its output as it is."""
        done = subprocess.run(self.argv(script), stdin=subprocess.DEVNULL, capture_output=True)
        if done.returncode:
            raise CommandFailed(f"on {self}: {done.stderr.decode(errors='replace').strip() or f'exit {done.returncode}'}")
        return done.stdout


def connect(router):
    """The Machine of a [routers.NAME] section."""
    # An empty host would mean this machine, and ssh takes a leading dash for an option.
    if not router.host or router.host.startswith("-"):
        raise UserError(f'set host in [routers.{router.name}], for example "root@192.0.2.10"')
    return Machine(router.host)


def quote(value):
    """For a shell; a leading ~/ still means the home directory."""
    value = str(value)
    if value.startswith("~/"):
        return '"$HOME"/' + shlex.quote(value[2:])
    return shlex.quote(value)


def build_dir(settings):
    """The workspace on the machine that compiles, as an absolute or ~/ path."""
    path = settings.build.dir
    if path.startswith(("/", "~/")):
        return path
    return f"~/{path}" if settings.build.host else str(Path(settings.root) / path)


def source_dir(settings, profile):
    """The OpenWrt tree of a profile on the machine that compiles: the clone, or the user's own tree."""
    path = profile.source
    if not path:
        return f"{build_dir(settings)}/src/{profile.name}"
    if path.startswith(("/", "~/")):
        return path
    return f"~/{path}" if settings.build.host else str(Path(settings.root) / path)
