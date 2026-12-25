"""Save the system a router runs, and put it back later.

A snapshot is an ordinary sysupgrade image, made from the kernel and the root filesystem on the
flash, plus everything that was changed on top of them: settings, files and added packages.
take() writes nothing on the flash. restore() is a normal deploy, with all its checks and its
automatic return; only the settings come from the snapshot instead of from the running system."""

import hashlib
import io
import json
import re
import tarfile
import time
from dataclasses import asdict, replace

from devkit.build import images
from devkit.core import say
from devkit.core.config import NAME, UserError
from devkit.core.lock import only_one
from devkit.core.machine import connect
from devkit.router import deploy, facts as router_facts, firmware, layout, preflight

CHANGES, DELETED = "changes.tar", "deleted.txt"
# overlayfs marks a deleted file with a character device of the same name.
LIST_DELETED = r"cd /overlay/upper && find . -type c | sed 's/^\.//'"
DELETE_SCRIPT = "etc/uci-defaults/00_openwrt-router-dev-deleted"     # OpenWrt runs it once, at the first start
FIRST_START = "/etc/uci-defaults/"      # its scripts delete themselves, and must run again on a fresh system
PLAIN_PATH = re.compile(r"(/[A-Za-z0-9._@+:-]+)+")


# --- take ---

def take(settings, router, name=""):
    name = name or time.strftime("%Y%m%d-%H%M%S")
    if not NAME.match(name):
        raise UserError(f"{name!r} cannot be a snapshot name: use letters, digits, dot, dash and underscore")
    where = _folder(settings, router) / name
    if where.exists():
        raise UserError(f"there is already a snapshot named {name}; choose another name")
    machine = connect(router)
    with only_one(settings, router):
        before = router_facts.running(machine)
        _refuse_unsettled(router, before)
        kernel, rootfs = _read_firmware(machine, before)
        changes, deleted = _read_changes(machine)
        packages = _list_packages(machine)
        firmware_files = machine.out(preflight.LIST_FIRMWARE) + "\n"
        if router_facts.running(machine)["boot_id"] != before["boot_id"]:
            raise UserError(f"{router.name} restarted meanwhile; nothing was kept, try again")
    revision = before["revision"]
    data = firmware.pack(before["board"], kernel, rootfs, revision)
    image = images.Image(name=name, profile="snapshot", file="sysupgrade.bin", sha256=hashlib.sha256(data).hexdigest(),
                         commit=revision, subject=_subject(settings, router, kernel, rootfs),
                         built=time.strftime("%Y-%m-%d %H:%M:%S"), dir=where)
    _keep(image, {image.file: data, CHANGES: changes, DELETED: deleted.encode(), "packages.manifest": packages.encode(),
                  images.FIRMWARE_LIST: firmware_files.encode()})
    say.ok(f"snapshot {name} of {router.name}: {where}")
    say.step(image.subject)
    say.step("it holds passwords and keys, so keep it private. The bootloader and the calibration are not in it: ./dev backup")
    return 0


def _refuse_unsettled(router, now):
    if now["guard"]:
        raise UserError(f"{router.name} is still trying the image of a deploy; wait until that ends")
    if now["root"] != "overlayfs:/overlay":
        raise UserError(f"{router.name} does not run from its flash, so there is no system to save; restart it and try again")


def _read_firmware(machine, facts):
    place = layout.of(facts).find(machine, facts)
    say.step(f"reading the kernel and the root filesystem of partition {facts['partition']}")
    kernel = _read_exactly(machine, place.kernel, firmware.kernel_length)
    firmware.check_kernel(kernel)
    return kernel, _read_exactly(machine, place.rootfs, firmware.rootfs_length)


def _read_exactly(machine, device, length_of):
    """Its own header says how long it is. The router reads it again for the checksum."""
    size = length_of(machine.read(device, firmware.HEADER_BYTES))
    data = machine.read(device, size)
    if len(data) != size:
        raise UserError(f"{device} holds {len(data)} bytes and should have {size}; nothing was kept")
    there = machine.out(f"head -c {size} {device} | sha256sum").split(" ")[0]
    if there != hashlib.sha256(data).hexdigest():
        raise UserError(f"two reads of {device} differ; nothing was kept, try again")
    return data


def _read_changes(machine):
    say.step("reading the settings and everything else that was changed")
    deleted = machine.out(LIST_DELETED)
    changes = machine.bytes(router_facts.script("overlay.sh"))
    try:
        with tarfile.open(fileobj=io.BytesIO(changes), mode="r:") as tar:
            names = {_plain_name(member) for member in tar}
    except tarfile.TarError as e:
        raise UserError(f"the copy of the changed files is damaged, nothing was kept: {e}") from e
    if "etc/config" not in names:
        raise UserError("the copy of the changed files has no settings in it; nothing was kept")
    return changes, deleted


def _list_packages(machine):
    """In the format of a build, for ./dev deploy and ./dev compare."""
    return machine.out("apk list --installed --manifest 2>/dev/null || opkg list-installed") + "\n"


def _subject(settings, router, kernel, rootfs):
    for image in images.listing(settings):
        if firmware.unpack(image.path.read_bytes()) == (kernel, rootfs):
            return f"from {router.name}, the same firmware as {image.profile}/{image.name}"
    return f"from {router.name}, a firmware that is not among the kept images"


def _keep(image, files):
    partial = image.dir.with_name(f".{image.dir.name}.partial")
    partial.mkdir(parents=True, exist_ok=True)
    for private in (partial.parents[1], partial.parent, partial):
        private.chmod(0o700)
    about = {key: value for key, value in asdict(image).items() if key != "dir"}
    about["checksums"] = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    for name, data in {**files, "image.json": json.dumps(about, indent=2).encode()}.items():
        (partial / name).touch(mode=0o600)
        (partial / name).write_bytes(data)
    partial.rename(image.dir)


# --- find ---

def _folder(settings, router):
    return settings.workspace / "snapshots" / router.name


def listing(settings, router):
    """Every snapshot of a router, oldest first."""
    found = []
    for file in _folder(settings, router).glob("[!.]*/image.json"):
        about = json.loads(file.read_text())
        about.pop("checksums")
        found.append(images.Image(**about, dir=file.parent))
    return sorted(found, key=lambda image: (image.built, image.name))


def show(settings, router):
    kept = listing(settings, router)
    if not kept:
        print(f"no snapshots of {router.name} yet; run ./dev snapshot {router.name}")
    for image in kept:
        print(f"{image.name:28} {image.built}  {image.commit[:28]:28} {image.subject}")
    return 0


def _find(settings, router, name):
    for image in listing(settings, router):
        if image.name == name:
            return image
    raise UserError(f"{router.name} has no snapshot named {name}; see ./dev restore --list")


# --- restore ---

def restore(settings, router, name, yes=False, check_only=False, allow_missing_firmware=False):
    image = _find(settings, router, name)
    changes, deleted = _read_kept(image)
    machine = connect(router)
    now = router_facts.running(machine)
    if not check_only and now["board"] not in layout.of(now).restored_on:
        raise UserError(f"restoring a snapshot was not tried on {now['board']} yet, so it is refused. With --check you "
                        "can test it without a write; a kept image from ./dev images can be deployed as usual")
    deploy.deploy(settings, router, replace(image, subject=f"{image.subject}, with its settings of {image.built}"),
                  yes=yes, check_only=check_only, allow_missing_firmware=allow_missing_firmware,
                  settings_to_use=lambda extra_files: _settings_archive(changes, deleted, extra_files))
    return 0


def _read_kept(image):
    expected = json.loads((image.dir / "image.json").read_text())["checksums"]
    for name, checksum in expected.items():
        if hashlib.sha256((image.dir / name).read_bytes()).hexdigest() != checksum:
            raise UserError(f"{image.dir / name} is damaged; this snapshot cannot be used")
    return (image.dir / CHANGES).read_bytes(), (image.dir / DELETED).read_text()


def _settings_archive(changes, deleted, extra_files):
    """What `sysupgrade -f` unpacks over the new system. `extra_files` is {path: (content, mode)};
    content can be a function that gets the content from the snapshot."""
    out = io.BytesIO()
    waiting = {path.lstrip("/"): file for path, file in extra_files.items()}
    waiting[DELETE_SCRIPT] = (_delete_script(deleted), 0o644)
    with tarfile.open(fileobj=io.BytesIO(changes), mode="r:") as old, \
            tarfile.open(fileobj=out, mode="w:gz", format=tarfile.GNU_FORMAT) as new:
        for member in old:
            member.name = _plain_name(member)
            if not member.name:
                continue
            content = old.extractfile(member).read() if member.isreg() else None
            if member.name in waiting:
                _add(new, member.name, waiting.pop(member.name), content or b"")
                continue
            member.linkname = member.linkname.removeprefix("./") if member.islnk() else member.linkname
            new.addfile(member, None if content is None else io.BytesIO(content))
        for name, file in waiting.items():
            _add(new, name, file, b"")
    return out.getvalue()


def _add(tar, name, file, before):
    content, mode = file
    content = content(before) if callable(content) else content
    member = tarfile.TarInfo(name)
    member.size, member.mode, member.mtime = len(content), mode, int(time.time())
    tar.addfile(member, io.BytesIO(content))


def _plain_name(member):
    """etc/config for ./etc/config/, and nothing for the top directory."""
    name = member.name.rstrip("/")
    return "" if name == "." else name.removeprefix("./")


def _delete_script(deleted):
    lines = []
    for path in deleted.splitlines():
        if path.startswith(FIRST_START):
            continue
        if not PLAIN_PATH.fullmatch(path) or ".." in path:
            say.warn(f"{path!r} was deleted on the router and will be there again; its name is unusual")
            continue
        lines.append(f"rm -rf {path}\n")
    return "".join([*lines, "exit 0\n"]).encode()
