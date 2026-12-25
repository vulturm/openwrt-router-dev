"""What differs between two kept images: commits, packages, .config, size and measurements."""

import json
import re
import subprocess
import time

from devkit.build import images
from devkit.core.config import UserError
from devkit.core.machine import CommandFailed, Machine, quote, source_dir

# openwrt-router-test records what the router says it runs: "r0+39989-f1a8c51ade73 #0 SMP ..."
RECORDED_COMMIT = re.compile(r"^\S*-([0-9a-f]{7,40})(?:\s|$)")
UNSET = "n"


def compare(settings, old, new):
    old, new = _find(settings, old), _find(settings, new)
    print(f"old: {_describe(old)}\nnew: {_describe(new)}")
    _compare_commits(settings, old, new)
    _compare_packages(old, new)
    _compare_config(old, new)
    _compare_size(old, new)
    _show_measurements(settings, old, new)
    return 0


def _find(settings, wanted):
    """By NAME, or by PROFILE/NAME when several profiles have an image of that name."""
    profile, _, name = wanted.rpartition("/")
    found = [i for i in images.listing(settings) if i.name == name and profile in ("", i.profile)]
    if not found:
        raise UserError(f"there is no image named {wanted}; see ./dev images")
    if len(found) > 1:
        raise UserError(f"{name} is in several profiles; say which: {', '.join(sorted(map(_full_name, found)))}")
    return found[0]


def _full_name(image):
    return f"{image.profile}/{image.name}"


def _describe(image):
    return f"{_full_name(image)}, built {image.built}"


def _section(title, lines):
    """One line when there is nothing to list."""
    if not lines:
        print(f"\n{title}: the same")
        return
    print(f"\n{title}:")
    for line in lines:
        print(f"  {line}")


# Commits

def _compare_commits(settings, old, new):
    if old.commit == new.commit:
        _section("Commit", [])
        return
    lines = [f"old  {old.commit}  {old.subject}", f"new  {new.commit}  {new.subject}"]
    distance = _distance(settings, old, new)
    if distance:
        lines.append(distance)
    _section("Commit", lines)


def _distance(settings, old, new):
    """How many commits lie between them, or nothing if the source does not tell quickly."""
    profile = settings.profiles.get(new.profile)
    if not profile:
        return ""
    tree = source_dir(settings, profile)
    commits = quote(f"{_plain_commit(old)}...{_plain_commit(new)}")
    try:
        counted = Machine(settings.build.host).out(
            f"git -C {quote(tree)} rev-list --left-right --count {commits} --", timeout=8)
    except (CommandFailed, subprocess.TimeoutExpired):
        return ""
    only_old, only_new = counted.split()
    return f"{only_new} commits only in new, {only_old} only in old"


def _plain_commit(image):
    return image.commit.removesuffix("+changes")


# Packages and .config

def _compare_packages(old, new):
    for image in (old, new):
        if not (image.dir / "packages.manifest").exists():
            print(f"\nPackages: cannot compare, {_full_name(image)} was kept without its list of packages")
            return
    _section("Packages", _differences(_packages(old), _packages(new), missing="none"))


def _packages(image):
    """{name: version}, from "name - version" lines (opkg) or "name version" lines (apk)."""
    lines = (image.dir / "packages.manifest").read_text().splitlines()
    words = [line.split() for line in lines if line.strip()]
    return {word[0]: word[-1] for word in words}


def _compare_config(old, new):
    _section(".config", _differences(_config(old), _config(new), missing=UNSET))


def _config(image):
    """{"CONFIG_X": value}. "# CONFIG_X is not set" and a missing line mean the same, so neither is here."""
    text = (image.dir / ".config").read_text()
    return dict(re.findall(r"^(CONFIG_[^=\s]+)=(.*)$", text, re.M))


def _differences(old, new, missing):
    lines = []
    for name in sorted(old.keys() | new.keys()):
        before, after = old.get(name, missing), new.get(name, missing)
        if before != after:
            lines.append(f"{name}: {before} -> {after}")
    return lines


def _compare_size(old, new):
    before, after = old.path.stat().st_size, new.path.stat().st_size
    if before == after:
        _section("Size", [])
        return
    _section("Size", [f"{before / 1e6:.2f} MB -> {after / 1e6:.2f} MB ({(after - before) / 1e3:+.0f} kB)"])


# What openwrt-router-test measured

def _show_measurements(settings, old, new):
    print("\nLast run of openwrt-router-test, matched by commit:")
    print("  (it records measurements, not which suite ran or which checks passed)")
    runs = _recorded_runs(settings)
    for label, image in (("old", old), ("new", new)):
        print(f"  {label}  {_last_run(settings, image, runs)}")


def _recorded_runs(settings):
    """Every run of every router, oldest first."""
    runs = []
    results = settings.workspace / "tools" / "router-test" / "results"
    for history in results.glob("*/history.jsonl"):
        for line in history.read_text().splitlines():
            try:
                runs.append({**json.loads(line), "router": history.parent.name})
            except (json.JSONDecodeError, TypeError):
                continue        # a run that was cut off while writing
    return sorted(runs, key=lambda run: run.get("at", 0))


def _last_run(settings, image, runs):
    same_commit = [i for i in images.listing(settings) if _is_same_commit(_plain_commit(i), _plain_commit(image))]
    if len(same_commit) > 1:
        return f"cannot tell: {len(same_commit)} kept images come from commit {_plain_commit(image)}"
    matching = [run for run in runs if _is_same_commit(_recorded_commit(run), _plain_commit(image))]
    if not matching:
        return f"no run recorded for commit {_plain_commit(image)}"
    return _describe_run(matching[-1])


def _recorded_commit(run):
    found = RECORDED_COMMIT.match(run.get("image", ""))
    return found[1] if found else ""


def _is_same_commit(one, other):
    """Either may be shortened."""
    return bool(one and other) and (one.startswith(other) or other.startswith(one))


def _describe_run(run):
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(run.get("at", 0)))
    facts = [f"{when} on {run['router']}", f"up {run.get('uptime_s', 0) // 60} min"]
    facts += [f"{name} {kilobytes // 1024} MB" for name, kilobytes in run.get("memory_kb", {}).items()]
    uplink = run.get("uplink") or {}
    if "signal" in uplink:
        facts.append(f"uplink {uplink['signal']:.0f} dBm")
    if "rx_bitrate" in uplink:
        facts.append(f"{uplink['rx_bitrate']:.0f} Mbit/s")
    return ", ".join(facts)
