"""The images you kept, on this machine: workspace/images/PROFILE/NAME/ holds the
image, the .config it was built from, packages.manifest and image.json."""

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from devkit.core.config import NAME, UserError

FIRMWARE_LIST = "firmware-files.txt"


@dataclass(frozen=True)
class Image:
    name: str
    profile: str
    file: str          # the image's file name in its directory
    sha256: str
    commit: str        # the source commit, and "+changes" if the tree had uncommitted ones
    subject: str
    built: str         # local time, 2026-01-31 12:00:59
    dir: Path = None

    @property
    def path(self):
        return self.dir / self.file


def folder(settings, profile):
    return settings.workspace / "images" / profile.name


def save(settings, profile, name, file, data, dotconfig, commit, subject, built, manifest=b"", firmware=b""):
    """Keep a built image. Never writes over another one. `manifest` is OpenWrt's list of packages,
    `firmware` the files in /lib/firmware."""
    if not NAME.match(name):
        raise UserError(f"{name!r} cannot be an image name: use letters, digits, dot, dash and underscore")
    where = folder(settings, profile) / name
    if where.exists():
        raise UserError(f"there is already an image named {name}; choose another name")
    partial = where.with_name(f".{name}.partial")
    partial.mkdir(parents=True, exist_ok=True)
    image = Image(name, profile.name, Path(file).name, hashlib.sha256(data).hexdigest(), commit, subject, built, where)
    (partial / image.file).write_bytes(data)
    (partial / ".config").write_bytes(dotconfig)
    if manifest:
        (partial / "packages.manifest").write_bytes(manifest)
    if firmware:
        (partial / FIRMWARE_LIST).write_bytes(firmware)
    facts = {k: v for k, v in asdict(image).items() if k != "dir"}
    (partial / "image.json").write_text(json.dumps(facts, indent=2) + "\n")
    partial.rename(where)
    return image


def listing(settings, profile=None):
    """Every kept image, oldest first."""
    found = []
    for facts in (settings.workspace / "images").glob(f"{profile.name if profile else '*'}/[!.]*/image.json"):
        found.append(Image(**json.loads(facts.read_text()), dir=facts.parent))
    return sorted(found, key=lambda i: (i.built, i.name))


def find(settings, profile, name=""):
    """The named image of a profile, or its newest."""
    kept = listing(settings, profile)
    if not kept:
        raise UserError(f"no image of {profile.name} yet; run ./dev build {profile.name}")
    if not name:
        return kept[-1]
    for image in kept:
        if image.name == name:
            return image
    raise UserError(f"{profile.name} has no image named {name}; see ./dev images {profile.name}")


def show(settings, profile=None):
    kept = listing(settings, profile)
    if not kept:
        print("no images yet; run ./dev build")
    for i in kept:
        print(f"{i.profile:12} {i.name:28} {i.built}  {i.commit[:20]:20} {i.subject[:60]}")
    return 0
