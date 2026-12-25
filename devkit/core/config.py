"""Settings: config/defaults.toml, then config/local/settings.toml on top. Everything else gets a Settings object."""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
ROLLBACKS = ("none", "linksys-dual-boot")


class UserError(Exception):
    """Something the user can fix. Shown as one line, without a traceback."""


@dataclass(frozen=True)
class Build:
    host: str = ""
    dir: str = "workspace"
    jobs: int = 0
    min_free_gb: int = 12


@dataclass(frozen=True)
class Router:
    name: str
    host: str
    rollback: str = "none"     # what brings the old firmware back when the new one has no network
    check: str = ""            # an address the router must reach after a deploy; empty = its default gateway
    power: str = ""            # your command for its smart plug; on, off or status is added, see power.py
    model: str = ""            # as OpenWrt's .config names it, like linksys_mx4200v1


@dataclass(frozen=True)
class Profile:
    name: str
    repo: str = ""             # cloned into the workspace of the build machine...
    branch: str = ""
    source: str = ""           # ...or a tree that is already there, used as it is, never reset
    config: tuple = ()         # .config files or diffconfigs in this project, each on top of the one before; none = the tree's own
    feeds: tuple = ()          # feeds.conf files in this project, joined; none = the tree's own
    hooks: str = ""            # a folder with your own scripts, see hooks.py
    image: str = "*sysupgrade.bin"   # which built file is the image
    router: str = ""


@dataclass(frozen=True)
class Tool:
    name: str
    repo: str
    branch: str = "main"


@dataclass(frozen=True)
class Settings:
    build: Build
    routers: dict
    profiles: dict
    tools: dict
    root: Path = ROOT

    @property
    def workspace(self):
        """On this machine: images, tools and logs, also when another machine compiles."""
        return self.root / "workspace"

    def profile(self, name=""):
        """The named profile, or the only one there is."""
        if not name and len(self.profiles) == 1:
            return next(iter(self.profiles.values()))
        return _pick(self.profiles, name, "profile")

    def router(self, name=""):
        if not name and len(self.routers) == 1:
            return next(iter(self.routers.values()))
        return _pick(self.routers, name, "router")


def _pick(items, name, kind):
    if not items:
        raise UserError(f"no {kind} is configured; add one to config/local/settings.toml (./dev init writes an example)")
    if name in items:
        return items[name]
    said = f"there is no {kind} named {name!r}" if name else f"say which {kind}"
    raise UserError(f"{said}: {', '.join(items)}")


def _merge(base, extra):
    out = dict(base)
    for key, value in extra.items():
        out[key] = _merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def _need_table(section, value):
    if not isinstance(value, dict):
        raise UserError(f"{section} must be a section of its own: [{section}]")


def _make(kind, section, values, **fixed):
    _need_table(section, values)
    known = {f for f in kind.__dataclass_fields__ if f not in fixed}
    unknown = sorted(set(values) - known)
    if unknown:
        raise UserError(f"[{section}] has an unknown setting: {', '.join(unknown)} (known: {', '.join(sorted(known))})")
    checked = {key: _check_type(f"[{section}] {key}", value, kind.__dataclass_fields__[key].type)
               for key, value in values.items()}
    try:
        return kind(**fixed, **checked)
    except TypeError as e:
        raise UserError(f"[{section}] is not complete: {e}") from e


def _check_type(setting, value, wanted):
    if wanted is tuple:             # one text, or a list of them
        texts = [value] if isinstance(value, str) else value
        if not isinstance(texts, list) or not all(isinstance(text, str) for text in texts):
            raise UserError(f"{setting} must be text in quotes, or a list of them")
        return tuple(texts)
    if type(value) is not wanted:
        raise UserError(f"{setting} must be {'a number' if wanted is int else 'text in quotes'}")
    return value


def _named(kind, section, table):
    _need_table(section, table)
    for name in table:
        if not NAME.match(name):
            raise UserError(f"[{section}.{name}]: use only letters, digits, dot, dash and underscore in a name")
    return {name: _make(kind, f"{section}.{name}", values, name=name) for name, values in table.items()}


def load(root=ROOT):
    data = {}
    for name in ("config/defaults.toml", "config/local/settings.toml"):
        path = root / name
        if path.exists():
            try:
                data = _merge(data, tomllib.loads(path.read_text()))
            except tomllib.TOMLDecodeError as e:
                raise UserError(f"{name}: {e}") from e
    unknown = sorted(set(data) - {"build", "routers", "profiles", "tools"})
    if unknown:
        raise UserError(f"unknown section: {', '.join(unknown)}")
    settings = Settings(
        build=_make(Build, "build", data.get("build", {})),
        routers=_named(Router, "routers", data.get("routers", {})),
        profiles=_named(Profile, "profiles", data.get("profiles", {})),
        tools=_named(Tool, "tools", data.get("tools", {})),
        root=root,
    )
    if settings.build.host.startswith("-"):
        raise UserError("[build] host must be an SSH address, like user@192.0.2.20")
    for p in settings.profiles.values():
        if bool(p.repo) == bool(p.source):
            raise UserError(f"[profiles.{p.name}] needs either repo or source")
        if p.router and p.router not in settings.routers:
            raise UserError(f"[profiles.{p.name}] names the router {p.router!r}, which is not configured")
    # An empty host would mean this machine, and one with a dash an ssh option.
    for r in settings.routers.values():
        if not r.host or r.host.startswith("-"):
            raise UserError(f"[routers.{r.name}] host must be an SSH address, like root@192.0.2.10")
        if r.rollback not in ROLLBACKS:
            raise UserError(f"[routers.{r.name}] rollback must be one of: {', '.join(ROLLBACKS)}")
    return settings
