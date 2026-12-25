"""Copy a router's logs to workspace/logs/ROUTER/TIME/, also those of a crash.
scripts/collect.sh does the reading; the end of that file lists what it takes."""

import io
import re
import subprocess
import tarfile
import time
import zlib
from pathlib import Path, PurePosixPath

from devkit.core import say
from devkit.core.config import UserError
from devkit.core.machine import SSH_FAILED, connect

SCRIPT = Path(__file__).parent / "scripts" / "collect.sh"
NOTES = "notes.txt"         # written by the script: what it could not take, one line each
TIMEOUT_SECONDS = 300
CRASH_SIGNS = ("Oops", "BUG:", "Kernel panic", "Unable to handle", "cut here", "SError",
               "firmware crashed", "crash detected in")


def collect(settings, router, other_partition=False):
    say.step(f"reading the logs of {router.name}")
    archive = _read_logs(router, other_partition)
    folder = _make_folder(settings, router)
    _extract(archive, folder)
    _show_notes(folder)
    _show_summary(folder)
    return 0


def _read_logs(router, other_partition):
    """Run the script on the router; return the tar.gz it writes."""
    machine = connect(router)
    if other_partition and router.rollback != "linksys-dual-boot":
        raise UserError(f'{router.name} has no other partition; that needs rollback = "linksys-dual-boot"')
    script = f"OTHER_PARTITION={'yes' if other_partition else 'no'}\n" + SCRIPT.read_text()
    try:
        done = subprocess.run(machine.argv(script), stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise UserError(f"{router.name} did not send its logs in {TIMEOUT_SECONDS // 60} minutes; try again") from None
    said = done.stderr.decode(errors="replace").strip()
    if done.returncode == SSH_FAILED and not done.stdout:
        raise UserError(f"cannot log in to {router.name}; try: ssh {router.host} uptime ({said})")
    if not done.stdout:
        raise UserError(f"{router.name} could not pack its logs; check the free space in its /tmp ({said})")
    return done.stdout


def _make_folder(settings, router):
    logs = settings.workspace / "logs"
    folder = logs / router.name / time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    for private in (logs, folder.parent, folder):       # logs can hold addresses and names
        private.chmod(0o700)
    return folder


def _extract(archive, folder):
    """Unpack the plain files. When the end of the archive is missing, keep what did arrive."""
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            for member in tar:
                if member.isdir():
                    continue        # extracting a file makes the directories it needs
                if _is_safe(member):
                    tar.extract(member, folder, filter="data")
                else:
                    say.warn(f"left out {_printable(member.name)}: a link, a device or a path outside the copy")
    except (tarfile.TarError, OSError, EOFError, zlib.error) as e:
        say.warn(f"the copy is not complete: {e}")
    for path in folder.rglob("*"):
        path.chmod(0o700 if path.is_dir() else 0o600)


def _is_safe(member):
    path = PurePosixPath(member.name)
    return member.isfile() and not path.is_absolute() and ".." not in path.parts


def _show_notes(folder):
    notes = folder / NOTES
    if notes.exists():
        for line in _lines(notes):
            say.warn(_printable(line))


def _show_summary(folder):
    logs = [path for path in sorted(folder.rglob("*")) if path.is_file() and path.name != NOTES]
    if not logs:
        raise UserError(f"nothing readable arrived in {folder}; try again")
    crashed = False
    for sign in CRASH_SIGNS:
        path, line = _first_line_with(sign, logs)
        if path:
            crashed = True
            say.bad(f"{sign!r} in {path.relative_to(folder)}: {_printable(line)}")
    if not crashed:
        say.ok("no crash signs")
    say.step(f"{len(logs)} files, {sum(len(_lines(path)) for path in logs)} lines, in {folder}")


def _first_line_with(sign, logs):
    """The first file and line that hold it, or (None, "")."""
    pattern = re.compile(r"\b" + re.escape(sign))       # finds BUG: but not DEBUG:
    for path in logs:
        for line in _lines(path):
            if pattern.search(line):
                return path, line
    return None, ""


def _lines(path):
    return path.read_text(errors="replace").splitlines()


def _printable(text):
    """Logs can hold control codes that would act on the terminal."""
    return "".join(c if c.isprintable() else " " for c in text).strip()[:160]
