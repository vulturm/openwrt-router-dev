"""What facts.running() makes of the router's answers."""

import unittest

from devkit.router import facts
from selftests.test_rollback import MTD, FakeRouterCase


class Running(FakeRouterCase):
    def test_facts(self):
        self.assertEqual(facts.running(self.router), {
            "revision": "r1-old", "kernel": "6.18.1", "kernel_build": "#0 SMP Mon Jan 5", "board": "example,board",
            "uptime_s": 1234, "boot_id": "boot-0", "root": "overlayfs:/overlay",
            "boot_part": "1", "partition": "1", "guard": "", "verdict": ""})


class RunningPartition(unittest.TestCase):
    def test_known(self):
        for cmdline, partition in (("ubi.mtd=22,2048 ubi.block=0,0", "1"), ("ro ubi.mtd=24,2048", "2"),
                                   ("ubi.mtd=rootfs", "1"), ("ubi.mtd=alt_rootfs", "2")):
            self.assertEqual(facts.running_partition(cmdline, MTD), partition, cmdline)

    def test_unknown(self):
        for cmdline in ("", "root=/dev/mtdblock5", "ubi.mtd=99", "ubi.mtd=ubi", "ubi.mtd=22 ubi.mtd=24"):
            self.assertEqual(facts.running_partition(cmdline, MTD), "", cmdline)


if __name__ == "__main__":
    unittest.main()
