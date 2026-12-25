import tempfile
import unittest
from pathlib import Path

from devkit.core import match
from devkit.core.config import ROOT, Build, Profile, Router, Settings, UserError
from devkit.doctor import doctor

ATTIC = Router("attic", "root@192.0.2.10", model="linksys_mx4200v1")
GARAGE = Router("garage", "root@192.0.2.11", model="linksys_mx5300")
ONE_MODEL = "CONFIG_TARGET_qualcommax=y\nCONFIG_TARGET_qualcommax_ipq807x_DEVICE_linksys_mx4200v1=y\n"
TWO_MODELS = """CONFIG_TARGET_MULTI_PROFILE=y
CONFIG_TARGET_PER_DEVICE_ROOTFS=y
CONFIG_TARGET_DEVICE_qualcommax_ipq807x_DEVICE_linksys_mx4200v1=y
CONFIG_TARGET_DEVICE_qualcommax_ipq807x_DEVICE_linksys_mx4200v2=y
# CONFIG_TARGET_DEVICE_qualcommax_ipq807x_DEVICE_linksys_mx5300 is not set
"""


class Match(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def setup(self, text, **profile):
        (self.root / "my.config").write_text(text)
        profile = Profile("main", repo="https://example.org/a", **{"config": ("my.config",), **profile})
        return Settings(Build(), {"attic": ATTIC, "garage": GARAGE}, {"main": profile}, {}, self.root), profile

    def test_models_in_a_config(self):
        self.assertEqual(match.models_of(*self.setup(ONE_MODEL)), {"linksys_mx4200v1"})
        self.assertEqual(match.models_of(*self.setup(TWO_MODELS)), {"linksys_mx4200v1", "linksys_mx4200v2"})

    def test_the_example_config(self):
        settings = Settings(Build(), {}, {}, {}, ROOT)
        self.assertEqual(match.models_of(settings, Profile("x", config=("config/mx4200v1/base.config",))), {"linksys_mx4200v1"})

    def test_wrong_model_is_refused(self):
        settings, profile = self.setup(ONE_MODEL)
        match.refuse_wrong_model(settings, profile, ATTIC)
        with self.assertRaisesRegex(UserError, "main is built for linksys_mx4200v1, and garage is a linksys_mx5300"):
            match.refuse_wrong_model(settings, profile, GARAGE)

    def test_not_known_is_not_refused(self):
        for text, profile, router in ((ONE_MODEL, {}, Router("x", "root@192.0.2.12")), ("", {}, ATTIC),
                                        (ONE_MODEL, {"config": ()}, ATTIC), (ONE_MODEL, {"config": ("gone",)}, ATTIC)):
            settings, profile = self.setup(text, **profile)
            self.assertIsNone(match.fits(settings, profile, router))
            match.refuse_wrong_model(settings, profile, router)

    def test_doctor_lists_them(self):
        settings, _ = self.setup(ONE_MODEL)
        [(_, said)] = doctor._what_is_not_configured(settings).lines
        self.assertEqual(said, "main fits attic")
        settings, _ = self.setup(ONE_MODEL, router="garage")
        self.assertTrue(doctor._what_is_not_configured(settings).failed)


if __name__ == "__main__":
    unittest.main()
