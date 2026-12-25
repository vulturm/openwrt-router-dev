"""Your own scripts, run at fixed moments. A profile names their folder, which has a folder for
each moment. The scripts run in the order of their names, and one that fails stops everything."""

import os
import re
import subprocess

from devkit.core import say
from devkit.core.config import UserError

BEFORE_BUILD, BEFORE_DEPLOY, AFTER_DEPLOY = MOMENTS = ("before-build", "before-deploy", "after-deploy")
SCRIPT_NAME = re.compile(r"\d\d_[A-Za-z0-9._-]+")


def scripts(settings, profile, moment):
    """The scripts of one moment, in order. A file that would not run is an error, so nothing is
    skipped in silence; end its name in .off to switch it off."""
    if not profile.hooks:
        return []
    folder = settings.root / profile.hooks
    if not folder.is_dir():
        raise UserError(f"[profiles.{profile.name}] hooks: there is no folder {profile.hooks}")
    for entry in folder.iterdir():
        if entry.is_dir() and entry.name not in MOMENTS:
            raise UserError(f"{entry} is not a moment that exists; there are {', '.join(MOMENTS)}")
    found = sorted((folder / moment).glob("[!.]*"))
    active = [script for script in found if script.suffix != ".off"]
    for script in active:
        if not SCRIPT_NAME.fullmatch(script.name):
            raise UserError(f"{script}: start its name with two digits and _, like 10_{script.name}")
        if not os.access(script, os.X_OK):
            raise UserError(f"{script} is not executable; run chmod +x on it")
    return active


def run(settings, profile, moment, router, image):
    """Run the scripts of a moment here. Those of before-build run on the build machine, see build.sh."""
    about = {"DEV_PROFILE": profile.name, "DEV_ROUTER": router.name, "DEV_ROUTER_HOST": router.host,
             "DEV_IMAGE": str(image.path)}
    for script in scripts(settings, profile, moment):
        say.step(f"{moment}: {script.name}")
        done = subprocess.run([script], cwd=settings.root, env={**os.environ, **about}, stdin=subprocess.DEVNULL)
        if done.returncode:
            raise UserError(f"{script} failed with exit code {done.returncode}")
