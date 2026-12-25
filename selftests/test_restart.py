"""What deploy() makes of a router after the write, against the same fake router."""

import unittest
from unittest import mock

from devkit.router import deploy, restart, rollback
from selftests.test_deploy import ONE_PARTITION, DeployCase
from selftests.test_rollback import GUARD


class AfterTheWrite(DeployCase):
    def test_guard_brings_the_old_firmware_back(self):
        def new_image_has_no_network():
            self.router.put("ping-fails")
            self.router.run_guard()     # now the partition is switched, but the new image still runs

        self.events = [self.new_image_starts, new_image_has_no_network, self.goes_away, self.old_firmware_starts]
        self.fails("OLD firmware.*openwrt-router-dev-failed.log on partition 2", error=deploy.ImageFailed)
        self.assertEqual(self.events, [], "deploy() decided too early")

    def test_bootloader_brings_the_old_firmware_back(self):
        self.events = [self.goes_away, self.old_firmware_starts, self.router.run_guard]
        self.fails("OLD firmware", error=deploy.ImageFailed)
        self.assert_no_guard()

    def test_bootloader_fell_back_without_saying_so(self):
        def old_firmware_starts():
            self.starts("boot-2", "1", "r1-old")
            self.router.put("boot_part", "2\n")

        self.events = [self.goes_away, old_firmware_starts, self.router.run_guard]
        self.fails("OLD firmware", error=deploy.ImageFailed)
        self.assertEqual(self.router.get("boot_part"), "1\n")

    def test_never_returns(self):
        self.events = [self.goes_away]
        self.fails("did not come back in 25 minutes.*settings from before")
        self.assertGreaterEqual(self.now, 25 * 60)
        self.assertIn("still waiting, 2 minutes", self.output.getvalue())

    def test_guard_never_decides(self):
        self.events = [self.new_image_starts]
        self.fails("has not decided")

    def test_returns_and_goes_silent(self):
        self.events = [self.new_image_starts, self.goes_away]
        self.fails("came back and then stopped answering")

    def test_says_when_the_guard_did_not_run(self):
        self.events = [self.new_image_starts, lambda: self.router.remove(GUARD)]
        self.deploy()
        self.assertIn("guard did not run", self.output.getvalue())

    def test_one_partition(self):
        self.events = [self.goes_away, self.new_image_starts]
        self.deploy(router=ONE_PARTITION)
        self.assertIn("OK    lab is back", self.output.getvalue())
        self.assertEqual(self.router.calls(f"write {rollback.GUARD}"), [])

    def test_one_partition_and_the_same_build(self):
        self.events = [self.old_firmware_starts]
        self.deploy(router=ONE_PARTITION)
        self.assertIn("cannot show whether", self.output.getvalue())

    def test_new_image_without_network(self):
        self.events = [self.new_image_starts]
        self.replace(rollback, "answers", mock.Mock(side_effect=[True] + [False] * restart.NETWORK_TRIES))
        self.fails("cannot reach 192.0.2.1", router=ONE_PARTITION, error=deploy.ImageFailed)


if __name__ == "__main__":
    unittest.main()
