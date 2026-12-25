"""What a router runs now, and the scripts in router/ that ask it."""

import re
from pathlib import Path

from devkit.core.machine import CommandFailed

# On Linksys routers with two partitions: the flash partition each boot_part starts from.
ROOTFS_NAMES = {"rootfs": "1", "alt_rootfs": "2"}


def running(machine):
    """revision, kernel, kernel_build, board, uptime_s, boot_id, root (what is mounted on /);
    and for a router with two partitions:
    boot_part   the one the bootloader is told to start
    partition   the one that really runs, or empty if that cannot be known
    guard, verdict   see scripts/guard.sh"""
    lines = machine.out(script("facts.sh"), timeout=40).splitlines()
    facts = dict(line.split("=", 1) for line in lines if "=" in line)
    if not facts.get("boot_id") or "root" not in facts:
        raise CommandFailed(f"on {machine}: the answer is not complete")
    facts["uptime_s"] = int(facts["uptime_s"])
    facts["partition"] = running_partition(facts.pop("cmdline"), facts.pop("mtd"))
    return facts


def describe(facts):
    """One line for the user."""
    return f"{facts['revision']}, kernel {facts['kernel']} ({facts['kernel_build']}), board {facts['board'] or 'unknown'}"


def running_partition(cmdline, mtd):
    """The kernel is told where its root is, as in "ubi.mtd=22,2048" or "ubi.mtd=rootfs",
    and /proc/mtd names the numbers, as in: mtd22: 09000000 00020000 "rootfs"."""
    names = dict(re.findall(r'mtd(\d+): \w+ \w+ "([^"]*)"', mtd))
    found = set()
    for number_or_name in re.findall(r"\bubi\.mtd=([^\s,]+)", cmdline):
        name = names.get(number_or_name, number_or_name)
        if name in ROOTFS_NAMES:
            found.add(ROOTFS_NAMES[name])
    return found.pop() if len(found) == 1 else ""


def script(name):
    """The text of one of the scripts that run on the router."""
    return (Path(__file__).parent / "scripts" / name).read_text()
