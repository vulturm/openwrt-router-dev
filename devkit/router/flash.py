"""What flash a router has, for backup.py: scripts/flash-list.sh asks, this makes sense of the answer.

"facts" is what that script prints, as {key: [value, ...]}; the key of a file is its path."""

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from devkit.core import say
from devkit.core.config import UserError
from devkit.core.machine import SSH_FAILED

FLASH_LIST = Path(__file__).parent / "scripts" / "flash-list.sh"
MTD_FACTS = ("type", "offset", "erasesize", "writesize", "oobsize", "bad_blocks", "corrected_bits", "ecc_failures")
MTD_LINE = re.compile(r'(mtd\d+): ([0-9a-fA-F]+) ([0-9a-fA-F]+) "(.*)"')
EMMC = re.compile(r"mmcblk\d+(boot\d|gp\d)?")            # not rpmb: it cannot be read without its key
NOT_STORAGE = re.compile(r"(loop|ram|zram|mtdblock|ubiblock|dm-|nbd|fit)\d*.*")     # made from something else


@dataclass
class Device:
    """One thing to copy: an mtd partition, or an eMMC disk or boot area."""
    id: str                 # mtd17, mmcblk0
    node: str               # /dev/mtd17ro
    size: int
    name: str = ""          # 0:art
    in_use: bool = False    # the running system may write to it
    facts: dict = field(default_factory=dict)

    @property
    def file(self):
        name = re.sub(r"[^A-Za-z0-9._-]", "_", self.name)
        return f"{self.id}-{name}.bin" if name else f"{self.id}.bin"


def read_list(machine, router):
    """Returns the Devices to copy and the checksum tool that the router has."""
    facts = _read_facts(machine, router)
    _require_root(facts, router)
    sum_tool = _sum_tool(facts, router)
    devices = _mtd_devices(facts) + _emmc_devices(facts)
    if not devices:
        raise UserError(f"{router.name} shows no flash that can be read; nothing was saved")
    return devices, sum_tool


def _read_facts(machine, router):
    """What flash-list.sh prints, as {key: [value, ...]}."""
    try:
        done = machine.run(FLASH_LIST.read_text(), check=False, timeout=120)
    except subprocess.TimeoutExpired:
        raise UserError(f"{router.name} does not answer; nothing was saved, try again") from None
    if done.returncode == SSH_FAILED:
        raise UserError(f"cannot log in to {router.name}; try: ssh {router.host} ({done.stderr.strip()})")
    facts = {}
    for line in done.stdout.splitlines():
        key, _, value = line.partition("|")
        facts.setdefault(key, []).append(value)
    if "end" not in facts:
        raise UserError(f"{router.name} did not list its flash, nothing was saved; "
                        f"does `ssh {router.host}` give a normal shell?")
    return facts


def _require_root(facts, router):
    """Without root some partitions would be missing or unreadable."""
    for line in facts.get("/proc/self/status", []):
        words = line.split()
        if words[:1] == ["Uid:"]:
            if words[2] == "0":         # the effective user
                return
            raise UserError(f"the login on {router.name} is not root; set host to root@... in [routers.{router.name}]")
    raise UserError(f"cannot tell whether the login on {router.name} is root; nothing was saved")


def _sum_tool(facts, router):
    if "sum" not in facts:
        raise UserError(f"{router.name} has neither sha256sum nor md5sum, so a copy could not be checked; nothing was saved")
    return facts["sum"][0]


def _mtd_devices(facts):
    """Every line of /proc/mtd: NAND and NOR partitions."""
    if "/proc/mtd" not in facts and any(key.startswith("/sys/class/mtd/") for key in facts):
        raise UserError("the router has NAND or NOR flash but /proc/mtd cannot be read, so nothing was saved")
    devices = []
    for line in facts.get("/proc/mtd", []):
        if line.startswith("dev:"):
            continue
        match = MTD_LINE.fullmatch(line)
        if not match:
            raise UserError(f"cannot understand this line of /proc/mtd, so nothing was saved: {line!r}")
        id_, size, _, name = match.groups()
        read_only = f"/dev/{id_}ro"
        node = read_only if read_only in facts.get("node", []) else f"/dev/{id_}"
        known = {key: _value(facts, f"/sys/class/mtd/{id_}/{key}") for key in MTD_FACTS}
        devices.append(Device(id_, node, int(size, 16), name, facts={k: v for k, v in known.items() if v}))
    _mark_overlaps(facts, devices)
    _mark_mtd_in_use(facts, devices)
    return devices


def _mark_overlaps(facts, devices):
    """Partitions may share flash: on some routers rootfs lies inside kernel."""
    starts = {device.id: _start_on_chip(facts, device.id) for device in devices}
    for device in devices:
        overlaps = [other.id for other in devices
                    if other is not device and _same_chip(device, other)
                    and _ranges_meet(starts[device.id], device.size, starts[other.id], other.size)]
        if overlaps:
            device.facts["overlaps"] = overlaps


def _start_on_chip(facts, mtd):
    """None if the kernel does not say. A nested partition counts from the start of its parent.
    Some kernels also list a partition inside itself; that one is not nested."""
    offset = _value(facts, f"/sys/class/mtd/{mtd}/offset")
    if not offset.isdigit():
        return None
    for path in facts.get("nested", []):
        parent, child = path.split("/")[-2:]
        if child == mtd and parent != mtd:
            parent_start = _start_on_chip(facts, parent)
            return None if parent_start is None else parent_start + int(offset)
    return int(offset)


def _same_chip(one, other):
    """As far as can be told: a router with both NOR and NAND has different block sizes on them."""
    return all(one.facts.get(key) == other.facts.get(key) for key in ("type", "erasesize", "writesize"))


def _ranges_meet(start, size, other_start, other_size):
    if start is None or other_start is None:
        return False
    return start < other_start + other_size and other_start < start + size


def _mark_mtd_in_use(facts, devices):
    used = {f"mtd{number}" for path, numbers in facts.items() if path.endswith("/mtd_num") for number in numbers}
    sources = _mounted(facts)
    for device in devices:
        names = {f"/dev/mtdblock{device.id[3:]}", device.id, f"mtd:{device.name}"}
        if names & sources:
            used.add(device.id)
    for device in devices:
        device.in_use = device.id in used or bool(used.intersection(device.facts.get("overlaps", [])))


def _emmc_devices(facts):
    """Whole disks and boot areas. Their partitions are inside, so those are only listed."""
    devices = []
    for path in facts.get("disk", []):
        disk = path.rsplit("/", 1)[-1]
        if NOT_STORAGE.fullmatch(disk):
            continue
        size = _value(facts, f"{path}/size")
        if not EMMC.fullmatch(disk):
            say.warn(f"{disk} is not saved: it is not NAND, NOR or a readable part of eMMC")
        elif _value(facts, f"{path}/device/type") == "SD":
            say.warn(f"{disk} is not saved: it is a memory card")
        elif not size.isdigit():
            raise UserError(f"cannot tell how large {disk} is, so nothing was saved")
        else:
            devices.append(Device(disk, f"/dev/{disk}", int(size) * 512, in_use=_emmc_in_use(facts, disk),
                                  facts={"partitions": _emmc_partitions(facts, path)}))
    return devices


def _emmc_in_use(facts, disk):
    """A mounted loop, dm or root device does not say what is under it, so it counts for every disk."""
    if "boot" in disk:
        return False
    mine = re.compile(rf"/dev/(.*/)?({disk}(p\d+)?|root|loop\d+|dm-\d+|fit.*|mapper/.*)")
    return any(mine.fullmatch(source) for source in _mounted(facts))


def _emmc_partitions(facts, disk_path):
    partitions = []
    for path in facts:
        if path.startswith(f"{disk_path}/") and path.endswith("/start"):
            part = path.removesuffix("/start")
            labels = [line.removeprefix("PARTNAME=") for line in facts.get(f"{part}/uevent", [])
                      if line.startswith("PARTNAME=")]
            partitions.append({"id": part.rsplit("/", 1)[-1], "name": "".join(labels),
                               "start_sector": _value(facts, path), "sectors": _value(facts, f"{part}/size")})
    return partitions


def _mounted(facts):
    return {line.split(" ")[0] for line in facts.get("/proc/mounts", [])}


def _value(facts, key):
    return facts.get(key, [""])[0]
