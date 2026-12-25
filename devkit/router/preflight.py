"""Checks before the write. Each one stops the deploy with a UserError; none changes the router."""

import json

from devkit.router import facts as router_facts
from devkit.core.config import UserError

MB = 1024 * 1024
SPARE_MB = 8                    # sysupgrade needs some memory next to the image
START_SECONDS = 300             # by then a router has started everything, the guard included


def nothing_else_at_work(machine, router, facts):
    """Another sysupgrade, or the guard of an earlier deploy, which may still restart the router."""
    busy = machine.out(router_facts.script("busy.sh")).split()
    if "sysupgrade" in busy:
        raise UserError(f"a sysupgrade is already running on {router.name}; wait until it ends")
    guard_not_started_yet = facts["guard"] and facts["uptime_s"] < START_SECONDS
    if "guard" in busy or guard_not_started_yet:
        raise UserError(f"{router.name} is still trying the image of an earlier deploy; try again in 15 minutes")


def enough_memory(machine, router, size):
    free = machine.out(router_facts.script("free-memory.sh"))
    if not free.isdigit():
        raise UserError(f"cannot tell how much memory {router.name} has free; try: ssh {router.host} df -k /tmp")
    free_mb = int(free) // 1024
    needed_mb = size // MB + 1 + SPARE_MB
    if free_mb < needed_mb:
        raise UserError(f"{router.name} has {free_mb} MB of memory free and the image needs {needed_mb} MB; "
                        "restart the router or stop some services, then try again")


def image_is_for_this_board(machine, router, facts):
    """sysupgrade -T is not enough: for some models it accepts any file that names no board."""
    text = machine.out(router_facts.script("supported-boards.sh"))
    try:
        about = json.loads(text)
        boards = about.get("supported_devices", []) + about.get("new_supported_devices", [])
    except (ValueError, AttributeError, TypeError):
        boards = []
    if not boards:
        raise UserError("the image does not say which routers it is for, so it could be for another model; "
                        "check that image in the profile names the sysupgrade file")
    if facts["board"] not in boards:
        raise UserError(f"the image is for {', '.join(boards)}, and {router.name} is {facts['board'] or 'unknown'}; "
                        "build it for this model")


def same_router_as_before(machine, router, before):
    """The question may have waited for hours."""
    now = router_facts.running(machine)
    for fact in ("boot_id", "boot_part", "partition"):
        if now[fact] != before[fact]:
            raise UserError(f"{router.name} restarted or changed since the checks; nothing was written, start again")
    nothing_else_at_work(machine, router, now)
