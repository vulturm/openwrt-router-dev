"""Delete old images, after asking. An image with a name you chose always stays."""

import re
import shutil
import time

from devkit.build import images
from devkit.core import say
from devkit.core.config import UserError

AUTOMATIC_NAME = re.compile(r"(\d{8}-\d{4}|series)-[0-9a-f]{6,40}(-\d+)?")
DAY = 24 * 3600


def prune(settings, profile=None, keep=5, yes=False):
    if keep < 1:
        raise UserError("--keep must be at least 1, so that the newest image stays")
    old = [image.dir for image in _older_images(settings, profile, keep)]
    automatic = [folder for folder in old if AUTOMATIC_NAME.fullmatch(folder.name)]
    candidates = automatic + _interrupted_saves(settings, profile)
    folders = [folder for folder in candidates if _is_inside_images(settings, folder)]

    _show_named(settings, len(old) - len(automatic))
    if not folders:
        say.ok("nothing to delete")
        return 0
    _show(folders)
    if not say.confirm(f"Delete these {len(folders)}?", yes):
        say.step("nothing was deleted; answer y, or use --yes when there is no terminal")
        return 1
    return _delete(folders)


def _older_images(settings, profile, keep):
    """Every image that is not among the newest `keep` of its profile."""
    by_profile = {}
    for image in images.listing(settings, profile):     # oldest first
        by_profile.setdefault(image.profile, []).append(image)
    older = []
    for kept in by_profile.values():
        older += kept[:-keep]
    return older


def _interrupted_saves(settings, profile):
    """What images.save() left behind when it was stopped; a young one may still be in progress."""
    pattern = f"{profile.name if profile else '*'}/.*.partial"
    found = sorted((settings.workspace / "images").glob(pattern))
    return [folder for folder in found if folder.is_dir() and time.time() - folder.stat().st_mtime > DAY]


def _is_inside_images(settings, folder):
    """False when a link is in the way: what it leads to may belong to something else."""
    root = (settings.workspace / "images").resolve()
    expected = root / folder.parent.name / folder.name
    if folder.resolve() == expected:
        return True
    say.warn(f"left alone, because it is a link: {folder}")
    return False


def _show_named(settings, count):
    if count:
        say.step(f"older images with a name you chose, which stay: {count}. "
                 f"To remove one: rm -r {settings.workspace / 'images'}/PROFILE/NAME")


def _show(folders):
    for folder in folders:
        why = "  (an interrupted save)" if folder.name.endswith(".partial") else ""
        say.step(f"{folder.parent.name}/{folder.name}  {_megabytes(_size(folder))}{why}")
    say.step(f"{len(folders)} in total, {_megabytes(sum(map(_size, folders)))}")
    say.warn("not checked: whether a router still runs one of these")


def _delete(folders):
    freed, failed = 0, False
    for folder in folders:
        size = _size(folder)
        try:
            shutil.rmtree(folder)
            freed += size
        except OSError as e:
            failed = True
            say.bad(f"could not delete {folder}: {e.strerror}")
    say.ok(f"freed {_megabytes(freed)}")
    return 1 if failed else 0


def _size(folder):
    return sum(path.lstat().st_size for path in folder.rglob("*") if not path.is_dir())


def _megabytes(size):
    return f"{size / (1 << 20):.1f} MB"
