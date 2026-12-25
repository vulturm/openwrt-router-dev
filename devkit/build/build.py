"""Compile a profile on the build machine and keep the image here.

The work is done by the shell scripts next to this file: watch.sh starts build.sh and stops it
when we are gone or the disk is full. This side sends them, shows what they tell and
brings the image back. A line for us starts with "::dev", then comes its kind and a text."""

import hashlib
import re
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from devkit.build import images
from devkit.core import hooks, say
from devkit.core.config import NAME, UserError
from devkit.core.machine import Machine, build_dir, quote, source_dir

SCRIPTS = Path(__file__).parent / "scripts"
COMMIT = re.compile(r"[\w@][\w./~^@{}-]*", re.ASCII)     # no dash first: git would take it for an option
OPTION = re.compile(r"(?:# )?(CONFIG_[^=\s]+)(?:=| is not set)")

DISK_CHECK_SECONDS = 5
PROGRESS_SECONDS = 60
HEARTBEAT_SECONDS = 10


class BuildFailed(UserError):
    """The source does not compile, as opposed to everything else that can go wrong."""


def build(settings, profile, name="", update=True, verbose=False, ref=""):
    """Compile a profile and return its images.Image. With `ref`, compile that commit in a tree of its own."""
    if name:
        _check_name_is_free(settings, profile, name)
    inputs = _read_inputs(settings, profile)
    scripts = hooks.scripts(settings, profile, hooks.BEFORE_BUILD)
    tree = _series_tree(settings, profile) if ref else _tree(settings, profile)
    machine = Machine(settings.build.host)
    report = Report(settings, profile, name)
    say.step(f"building {profile.name} on {machine}")
    with _exchange_directory(settings, profile, machine) as exchange:
        for file, data in inputs.items():
            machine.write(f"{exchange}/{file}", data)
        machine.run(f"mkdir {quote(exchange)}/before-build")
        for script in scripts:
            machine.write(f"{exchange}/before-build/{script.name}", script.read_bytes(), mode="755")
        variables = _variables(settings, profile, tree) | {
            "RUN": exchange, "REF": ref, "UPDATE": update, "VERBOSE": verbose,
            "BUILD_SCRIPT": _text("source.sh", "build.sh"),
        }
        code = _run_until_done(machine, _script(variables, "watch.sh"), report.read_line)
        _raise_if_failed(report, code, machine, tree)
        return _keep_image(settings, profile, machine, exchange, report)


def resolve(settings, profile, commits):
    """The commits of "A..B", or the one commit named, as (short commit, subject), oldest first."""
    base, last = _split_range(commits)
    variables = _variables(settings, profile, _tree(settings, profile)) | {"FROM": base, "TO": last}
    machine = Machine(settings.build.host)
    _make_directories(settings, profile, machine)
    lines = machine.out(_script(variables, "source.sh", "resolve.sh")).splitlines()
    return [tuple(line.split(" ", 1)) for line in lines]


def _split_range(commits):
    """("A", "B") for "A..B", and ("", "A") for "A"."""
    parts = commits.split("..")
    if len(parts) > 2 or not all(COMMIT.fullmatch(part) for part in parts):
        raise UserError(f"{commits!r} is not a commit or a range; write it as COMMIT or as BASE..TIP")
    return ("", *parts) if len(parts) == 1 else tuple(parts)


# --- before the build ---

def _check_name_is_free(settings, profile, name):
    if not NAME.match(name):
        raise UserError(f"{name!r} cannot be an image name: use letters, digits, dot, dash and underscore")
    if _is_taken(settings, profile, name):
        raise UserError(f"there is already an image named {name}; choose another name")


def _is_taken(settings, profile, name):
    return (images.folder(settings, profile) / name).exists()


def _read_inputs(settings, profile):
    """The files of this project that the build needs, by the name they get in the tree."""
    inputs = {}
    if profile.config:
        inputs[".config"] = _last_of_each_option(_read_input(settings, profile, "config", profile.config))
    if profile.feeds and profile.source:
        say.warn(f"[profiles.{profile.name}] feeds is not used together with source; that tree has its own")
    elif profile.feeds:
        inputs["feeds.conf"] = _read_input(settings, profile, "feeds", profile.feeds)
    return inputs


def _read_input(settings, profile, setting, files):
    """The files one after the other, each ending in a new line."""
    text = ""
    for file in files:
        try:
            text += (settings.root / file).read_text().rstrip("\n") + "\n"
        except OSError as e:
            raise UserError(f"[profiles.{profile.name}] {setting}: cannot read {file}: {e.strerror}") from e
    return text.encode()


def _last_of_each_option(config):
    """A later file wins. Both "CONFIG_X=y" and "# CONFIG_X is not set" are about CONFIG_X."""
    options = {}
    for line in config.decode().splitlines():
        option = OPTION.match(line)
        if option:
            options[option[1]] = line
    return "".join(f"{line}\n" for line in options.values()).encode()


# --- places on the build machine ---

@dataclass(frozen=True)
class Tree:
    """A source tree. scripts/build.sh explains the kinds."""
    kind: str
    path: str
    state: str      # where we remember what we did in it
    log: str


def _tree(settings, profile):
    where = build_dir(settings)
    log = f"{where}/logs/{profile.name}.log"
    path = source_dir(settings, profile)
    if not profile.source:
        return Tree("clone", path, f"{where}/state/{profile.name}", log)
    # Named after the path, because several profiles can share one source tree.
    digest = hashlib.sha256(path.encode()).hexdigest()[:12]
    return Tree("source", path, f"{where}/state/source-{digest}", log)


def _series_tree(settings, profile):
    where, name = build_dir(settings), f"{profile.name}.series"
    return Tree("series", f"{where}/src/{name}", f"{where}/state/{name}", f"{where}/logs/{name}.log")


def _make_directories(settings, profile, machine):
    where = quote(build_dir(settings))
    states = [_tree(settings, profile).state, _series_tree(settings, profile).state]
    machine.run(f"mkdir -p {where}/src {where}/dl {where}/logs {where}/run {' '.join(map(quote, states))}")


@contextmanager
def _exchange_directory(settings, profile, machine):
    """A directory for the files that go there and come back, for one build only."""
    _make_directories(settings, profile, machine)
    path = f"{build_dir(settings)}/run/{profile.name}-{uuid.uuid4().hex[:12]}"
    machine.run(f"mkdir {quote(path)}")
    try:
        yield path
    finally:
        try:
            machine.run(f"rm -rf {quote(path)}", check=False, timeout=30)
        except subprocess.TimeoutExpired:
            say.warn(f"{machine} does not answer; {path} stays there and can be deleted")


# --- the scripts ---

def _variables(settings, profile, tree):
    """What every script needs to know. Empty means no."""
    return {
        "KIND": tree.kind, "TREE": tree.path, "STATE": tree.state, "LOG": tree.log,
        "HOME": _tree(settings, profile).path, "PROFILE": profile.name,
        "REPO": profile.repo, "BRANCH": profile.branch, "IMAGE": profile.image,
        "JOBS": settings.build.jobs, "MIN_FREE_GB": settings.build.min_free_gb,
        "REMOTE": bool(settings.build.host),
        "DISK_CHECK_SECONDS": DISK_CHECK_SECONDS, "PROGRESS_SECONDS": PROGRESS_SECONDS,
    }


def _script(variables, *files):
    lines = [f"export DEV_{name}={quote(_as_text(value))}" for name, value in variables.items()]
    # Through sh, because the login shell of the build machine can be another one.
    lines.append(f"exec sh -c {quote(_text(*files))}")
    return "\n".join(lines)


def _as_text(value):
    if isinstance(value, bool):
        return "yes" if value else ""
    return str(value)


def _text(*files):
    return "\n".join((SCRIPTS / file).read_text() for file in files)


def _run_until_done(machine, script, on_line):
    """Run watch.sh and return its exit code. It stops the build when its input ends. That
    happens here on Ctrl-C, and by itself when this program or the connection dies."""
    # In a session of its own, so that Ctrl-C does not kill ssh before the build has stopped.
    process = subprocess.Popen(machine.argv(script), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               text=True, errors="replace", start_new_session=True)
    done = threading.Event()
    heartbeat = threading.Thread(target=_send_heartbeats, args=(process.stdin, done), daemon=True)
    heartbeat.start()
    try:
        for line in process.stdout:
            on_line(line.rstrip("\n"))
    except KeyboardInterrupt:
        say.step("stopping the build")
        raise
    finally:
        done.set()
        heartbeat.join()        # it closes the input
        process.stdout.read()
        process.wait()
        process.stdout.close()
    return process.returncode


def _send_heartbeats(pipe, done):
    try:
        with pipe:
            while not done.is_set():
                pipe.write("\n")
                pipe.flush()
                done.wait(HEARTBEAT_SECONDS)
    except OSError:
        pass        # the script has ended


# --- what the scripts tell ---

@dataclass
class Report:
    settings: object
    profile: object
    name: str                   # of the image; made from the commit if the user gave none
    commit: str = ""
    subject: str = ""
    image_file: str = ""
    image_sha256: str = ""      # as computed on the build machine
    failure: UserError | None = None
    started: float = field(default_factory=time.time)

    def read_line(self, line):
        if not line.startswith("::dev "):
            print(line, flush=True)
            return
        _, kind, text = line.split(" ", 2)
        if kind == "step":
            say.step(text)
        elif kind == "warn":
            say.warn(text)
        elif kind == "detail":
            print(f"            {text}", flush=True)
        elif kind == "progress":
            say.step(f"{(time.time() - self.started) / 60:.0f} min  {text}")
        elif kind == "commit":
            self._read_commit(text)
        elif kind == "image":
            self.image_sha256, self.image_file = text.split(" ", 1)
        elif kind == "fail":
            self.failure = UserError(text)
        elif kind == "compile-failed":
            self.failure = BuildFailed(text)

    def _read_commit(self, text):
        self.commit, self.subject = text.split(" ", 1)
        self.name = self.name or self._automatic_name()
        say.step(f"source: {self.commit} {self.subject}")

    def _automatic_name(self):
        minute = time.strftime("%Y%m%d-%H%M", time.localtime(self.started))
        first = name = f"{minute}-{self.commit.removesuffix('+changes')}"
        number = 1
        while _is_taken(self.settings, self.profile, name):
            number += 1
            name = f"{first}-{number}"
        return name


def _raise_if_failed(report, code, machine, tree):
    if report.failure:
        raise report.failure
    if code == 255 and machine.host:
        raise UserError(f"lost the connection to {machine}; the build there stops by itself, then start it again")
    if code or not report.image_file:
        raise UserError(f"the build ended early, with exit code {code}; see {tree.log} on {machine}")


def _keep_image(settings, profile, machine, exchange, report):
    data = machine.read(f"{exchange}/image")
    if hashlib.sha256(data).hexdigest() != report.image_sha256:
        raise UserError(f"the image was damaged on its way from {machine}; nothing was kept, build again")
    built = time.strftime("%Y-%m-%d %H:%M:%S")
    image = images.save(settings, profile, report.name, report.image_file,
                        data=data,
                        dotconfig=machine.read(f"{exchange}/dotconfig"),
                        manifest=machine.read(f"{exchange}/manifest"),
                        firmware=machine.read(f"{exchange}/firmware"),
                        commit=report.commit, subject=report.subject, built=built)
    say.ok(f"image {image.name}: {image.path}")
    return image
