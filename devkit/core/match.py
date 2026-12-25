"""Which firmware fits which router: its .config must build an image for the model of the router.

This only saves you a long build. What counts is preflight.py, which asks the router and the
image itself before every write."""

import re

from devkit.core.config import UserError

DEVICE = re.compile(r"^CONFIG_TARGET_(?:DEVICE_)?[a-z0-9-]+_[a-z0-9-]+_DEVICE_(.+)=y$", re.M)


def models_of(settings, profile):
    """The models a profile builds for. Empty if it cannot be known from here."""
    files = [settings.root / name for name in profile.config]
    return {model for file in files if file.is_file() for model in DEVICE.findall(file.read_text(errors="replace"))}


def fits(settings, profile, router):
    """True or False, or None if one of the models is not known."""
    models = models_of(settings, profile)
    if not models or not router.model:
        return None
    return router.model in models


def refuse_wrong_model(settings, profile, router):
    if fits(settings, profile, router) is False:
        models = ", ".join(sorted(models_of(settings, profile)))
        raise UserError(f"{profile.name} is built for {models}, and {router.name} is a {router.model}")
