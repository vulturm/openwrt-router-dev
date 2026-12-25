"""Where a router keeps the firmware it runs. Nothing is configured: the router is asked, and
a layout that is not known exactly is refused.

To support another kind of router, add a class like LinksysTwoSystems to LAYOUTS."""

import re
from dataclasses import dataclass

from devkit.core.config import UserError
from devkit.router import facts as router_facts


@dataclass(frozen=True)
class Firmware:
    """The devices to read the running firmware from."""
    kernel: str
    rootfs: str


class LinksysTwoSystems:
    """NAND with "kernel" and "rootfs", and a second pair named alt_kernel and alt_rootfs.
    The kernel is written as it is; the root filesystem is a UBI volume."""

    # Boards on which a snapshot was really restored. The layout alone does not prove that it works.
    restored_on = ("linksys,mx4200v1",)

    @staticmethod
    def matches(facts):
        return bool(facts["boot_part"] and facts["partition"])

    @staticmethod
    def find(machine, facts):
        text = machine.out(f"PARTITION={facts['partition']}\n" + router_facts.script("firmware.sh"))
        # Exactly one of each. Two partitions of the same name, for example, give a line that does not fit.
        answer = re.fullmatch(r"rootfs=(/dev/ubi\d+_\d+)\nkernel=(/dev/mtd\d+ro)\ncompat_version=(.*)", text)
        if not answer:
            raise UserError("cannot tell for certain where the running kernel and root filesystem are")
        rootfs, kernel, compat_version = answer.groups()
        if compat_version not in ("", "1.0"):
            raise UserError(f"this image has compatibility version {compat_version}, which a snapshot cannot keep yet")
        return Firmware(kernel, rootfs)


LAYOUTS = (LinksysTwoSystems,)


def of(facts):
    """The layout of the router that `facts` describes."""
    for layout in LAYOUTS:
        if layout.matches(facts):
            return layout
    raise UserError(f"snapshots do not know the flash layout of {facts['board'] or 'this router'} yet; "
                    "./dev backup saves its whole flash")
