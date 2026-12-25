"""Bring the old firmware back by itself when a new image has no network.

For rollback = "linksys-dual-boot": these routers have two partitions, and sysupgrade
writes the one not in use. scripts/guard.sh runs at the first start of the new image
and either keeps it or switches back to the old partition."""

import ipaddress
import re
import subprocess
from dataclasses import dataclass

from devkit.core import say
from devkit.core.config import UserError
from devkit.router.facts import script
from devkit.core.machine import CommandFailed, quote

GUARD = "/etc/openwrt-router-dev-guard.sh"
FAILED_LOG = "/root/openwrt-router-dev-failed.log"
RC_LOCAL = "/etc/rc.local"
HOOK = f"[ -x {GUARD} ] && {GUARD} </dev/null >/dev/null 2>&1 &"
HOSTNAME = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?")


@dataclass(frozen=True)
class Plan:
    old: str        # the partition that runs now and stays as it is
    new: str        # the one sysupgrade will write
    check: str      # what the new image must be able to ping


def plan(machine, router, facts, image):
    """What arm() will set up, or None without a way back. `facts` is what the router runs now.
    Changes nothing on the router."""
    _refuse_wrong_boot_part(router, facts)
    if router.rollback == "none":
        return None
    old = _partition(machine, router)
    _check_old_firmware_can_return(machine, router, facts)
    _check_image_can_switch(image)
    new = "2" if old == "1" else "1"
    return Plan(old, new, _address_that_answers(machine, router))


def arm(machine, planned):
    """Install the guard, before the write. Leaves nothing behind if that fails."""
    try:
        machine.write(GUARD, _guard(planned), mode="755")
        machine.run(f"HOOK={quote(HOOK)}\n" + script("arm.sh"))
    except CommandFailed as e:
        disarm(machine)
        raise UserError(f"could not prepare the automatic return, so nothing was written: {e}") from e


def files_for_new_image(planned):
    """The guard, for settings that do not come from the running system: {path: (content, mode)}.
    A content can be a function; it gets the file from those settings, empty if there is none."""
    def with_hook(rc_local):
        return f"{HOOK}\n".encode() + (rc_local or b"exit 0\n")

    return {GUARD: (_guard(planned), 0o755), RC_LOCAL: (with_hook, 0o644)}


def _guard(planned):
    return script("guard.sh").replace("@OLD@", planned.old).replace("@CHECK@", quote(planned.check)).encode()


def disarm(machine):
    """Remove the guard. True if that worked."""
    try:
        return machine.ok(script("disarm.sh"), timeout=60)
    except subprocess.TimeoutExpired:
        return False


def check_address(machine, router):
    """router.check, or else the default gateway, or else an empty text."""
    address = router.check or _default_gateway(machine)
    if address and not valid_address(address):
        raise UserError(f"{address!r} is not an address or a hostname; correct check in [routers.{router.name}]")
    return address


def valid_address(text):
    """True for an IP address or a hostname. The text ends up in a script on the router."""
    if "%" in text:     # ip_address() accepts any text after the % of an IPv6 address
        return False
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        pass
    last_part = text.split(".")[-1]
    return bool(HOSTNAME.fullmatch(text)) and ".." not in text and not last_part.isdigit()


def answers(machine, address):
    """True if the router can ping the address."""
    try:
        return machine.ok(f"ping -c 3 -W 2 {quote(address)}", timeout=60)
    except subprocess.TimeoutExpired:
        return False


def _refuse_wrong_boot_part(router, facts):
    """sysupgrade writes the partition that boot_part does not name. After the bootloader fell
    back by itself, that can be the firmware that runs now, the only one that works."""
    told, runs = facts["boot_part"], facts["partition"]
    if told and runs and told != runs:
        raise UserError(f"{router.name} runs from partition {runs} but its boot_part says {told}, so a write would "
                        f"replace the firmware that works. Find out why; ssh {router.host} fw_setenv boot_part {runs} "
                        "keeps the one that runs")


def _partition(machine, router):
    asked = machine.run("fw_printenv -n boot_part", check=False)
    number = asked.stdout.strip()
    if "bad crc" in asked.stderr.lower():
        raise UserError(f"{router.name} cannot read its bootloader settings (bad CRC), and a write would replace them "
                        "with defaults; check /etc/fw_env.config on the router")
    if number not in ("1", "2"):
        raise UserError(f"{router.name} does not say which of its two partitions it runs from (boot_part is {number!r}); "
                        f'if it has only one, set rollback = "none" in [routers.{router.name}]')
    return number


def _check_old_firmware_can_return(machine, router, facts):
    if not facts["partition"]:
        say.warn("cannot confirm which partition really runs; trusting boot_part")
    if facts["root"] != "overlayfs:/overlay":
        raise UserError(f"{router.name} does not run from its flash (a recovery image, or a first start that has not "
                        "ended), so there is no old firmware to return to; restart it and try again")
    if not machine.ok("grep -q rc.local /etc/init.d/done && ls /etc/rc.d/S*done"):
        raise UserError(f"{router.name} does not run /etc/rc.local when it starts, so the guard would not run; "
                        "try: /etc/init.d/done enable")


def _check_image_can_switch(image):
    """The guard needs fw_setenv in the new image."""
    packages = image.dir / "packages.manifest"
    if not packages.exists():
        say.warn("the image has no list of packages, so it may lack uboot-envtools, which the automatic return needs")
    elif not re.search(r"^uboot-envtools\b", packages.read_text(), re.MULTILINE):
        raise UserError("the image has no uboot-envtools, so it could not return to the old firmware; "
                        "add CONFIG_PACKAGE_uboot-envtools=y to its config and build again")


def _address_that_answers(machine, router):
    """The guard would undo every image if it tested an address that never answers."""
    address = check_address(machine, router)
    setting = f"set check in [routers.{router.name}] to an address that answers a ping"
    if not address:
        raise UserError(f"{router.name} has no default gateway to test the new image with; {setting}")
    if not answers(machine, address):
        raise UserError(f"{router.name} cannot ping {address} even now, so every new image would be undone; {setting}")
    return address


def _default_gateway(machine):
    """The routes look like: default via 192.0.2.1 dev br-lan"""
    for line in machine.out("ip -4 route show default").splitlines():
        words = line.split()
        if words[:2] == ["default", "via"] and len(words) > 2:
            return words[2]
    return ""
