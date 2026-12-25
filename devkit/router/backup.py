"""Save the whole flash of a router here. Nothing is ever written on the router.

Read _save() first: it is the whole procedure, in order. It must also work on a
vendor's firmware, so on the router it needs only sh, cat and sha256sum or md5sum.
What such a backup is good for, and what not: docs/full-backup.md"""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass

from devkit.core import say
from devkit.router import flash
from devkit.core.config import UserError
from devkit.core.lock import only_one
from devkit.core.machine import SSH_FAILED, connect, quote

COMPLETE, INCOMPLETE = "-flash", "-flash.incomplete"     # how the name of a backup ends
MANIFEST, SUMS = "manifest.json", "SHA256SUMS"
SPARE_BYTES = 100 << 20     # to leave free on this machine
CHUNK = 1 << 20
PROGRESS_SECONDS = 30

# Text that helps to understand the copies later. Each one may be missing.
TEXTS = {
    "proc-mtd.txt": "cat /proc/mtd",
    "proc-cmdline.txt": "cat /proc/cmdline",
    "proc-partitions.txt": "cat /proc/partitions",
    "u-boot-environment.txt": "fw_printenv",
    "ubinfo.txt": "ubinfo -a",
    "model.txt": "cat /proc/device-tree/model",
    "board-name.txt": "cat /tmp/sysinfo/board_name",
    "dmesg.txt": "dmesg",
    "release.txt": "cat /etc/*release",
}


@dataclass
class Copy:
    size: int
    sha256: str
    state: str              # ok, changed or failed
    note: str = ""


def backup(settings, router):
    machine = connect(router)
    with only_one(settings, router):
        return _save(settings, machine, router)


def _save(settings, machine, router):
    devices, sum_tool = flash.read_list(machine, router)
    folder = _make_folder(settings, router, devices)
    try:
        entries = _save_texts(machine, folder)
        entries += _save_devices(machine, sum_tool, devices, folder)
        _write_manifest(folder, router, entries)
        _verify(folder)
    except OSError as e:
        raise UserError(f"cannot write the backup: {e}. What is in {folder} is not complete") from e
    return _finish(folder, entries)


def newest(settings, router):
    """The newest complete backup of this router's flash, or None."""
    complete = sorted(_backups(settings, router).glob(f"*{COMPLETE}"))
    return complete[-1] if complete else None


# --- The copies ---

def _backups(settings, router):
    return settings.workspace / "backups" / router.name


def _make_folder(settings, router, devices):
    parent = _backups(settings, router)
    parent.mkdir(parents=True, exist_ok=True)
    needed = sum(device.size for device in devices) + SPARE_BYTES
    free = shutil.disk_usage(parent).free
    if free < needed:
        raise UserError(f"the backup needs {_megabytes(needed)} and {parent} has {_megabytes(free)} free; make room first")
    folder = parent / (time.strftime("%Y%m%d-%H%M%S") + INCOMPLETE)
    folder.mkdir()
    for private in (parent.parent, parent, folder):     # it holds keys and certificates
        private.chmod(0o700)
    return folder


def _save_texts(machine, folder):
    entries = []
    for name, command in TEXTS.items():
        try:
            done = machine.run(command, check=False, timeout=60)
        except subprocess.TimeoutExpired:
            say.warn(f"no {name}: `{command}` did not end")
            continue
        _stop_if_disconnected(done.returncode, machine)
        if not done.stdout:
            say.warn(f"no {name}: this firmware has nothing for `{command}`")
            continue
        data = done.stdout.encode()
        with _create(folder / name) as out:
            out.write(data)
        entries.append({"file": name, "source": command, "size": len(data),
                        "sha256": hashlib.sha256(data).hexdigest(), "state": "ok"})
    return entries


def _save_devices(machine, sum_tool, devices, folder):
    total = sum(device.size for device in devices)
    say.step(f"saving {len(devices)} parts of the flash, {_megabytes(total)}, to {folder}")
    entries, done, started = [], 0, time.monotonic()
    for number, device in enumerate(devices, 1):
        say.step(f"{number}/{len(devices)}  {device.id} {device.name}  {_megabytes(device.size)}"
                 + _time_left(done, total, time.monotonic() - started))
        copy, file = _save_device(machine, sum_tool, device, folder)
        if copy.state != "ok" or copy.note:
            tell = say.bad if copy.state == "failed" else say.warn
            tell(f"{device.id} {device.name}: {copy.state}, {copy.note}")
        entries.append({"file": file, "source": device.node, "name": device.name, "size": copy.size,
                        "expected_size": device.size, "sha256": copy.sha256, "state": copy.state, "note": copy.note,
                        "in_use": device.in_use, "facts": device.facts})
        done += device.size
    return entries


def _save_device(machine, sum_tool, device, folder):
    """Copy it, once more if the first copy is not right. Returns the Copy and its file name."""
    partial = folder / f"{device.file}.partial"
    errors_before = _ecc_failures(machine, device)
    copy = _copy_and_compare(machine, sum_tool, device, partial)
    if copy.state != "ok":
        copy = _copy_and_compare(machine, sum_tool, device, partial)
    if copy.state == "changed" and not device.in_use:
        copy.state, copy.note = "failed", "two reads differ although nothing seems to use it"
    if copy.state != "failed":
        _judge_ecc_failures(copy, device, _ecc_failures(machine, device) - errors_before)
    if copy.state == "failed":
        return copy, partial.name       # the name says that it cannot be trusted
    partial.rename(folder / device.file)
    return copy, device.file


def _copy_and_compare(machine, sum_tool, device, path):
    """Read it to a file here, then let the router read it again for the checksum."""
    algorithm = sum_tool.removesuffix("sum")
    size, sums, error = _stream(machine, device, path, algorithm)
    copy = Copy(size, sums["sha256"], "failed")
    if error:
        copy.note = f"the router could not read it: {error}"
        return copy
    if size != device.size:
        copy.note = f"{size} bytes arrived instead of {device.size}"
        return copy
    there = machine.run(f"{sum_tool} < {quote(device.node)}", check=False)
    _stop_if_disconnected(there.returncode, machine)
    if there.returncode or not there.stdout.strip():
        copy.note = f"the router could not compute its checksum: {there.stderr.strip()}"
    elif there.stdout.split()[0] == sums[algorithm]:
        copy.state = "ok"
    else:
        copy.state, copy.note = "changed", "it changed while it was read, because the router uses it"
    return copy


def _stream(machine, device, path, algorithm):
    """Straight to the disk: neither the router nor this machine could hold it in memory.
    Returns the size, the checksums and what cat complained about."""
    hashes = {name: hashlib.new(name, usedforsecurity=False) for name in ("sha256", algorithm)}
    size, told = 0, time.monotonic()
    with _create(path) as out, tempfile.TemporaryFile() as errors:
        with subprocess.Popen(machine.argv(f"cat {quote(device.node)}"), stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=errors) as reader:
            while chunk := reader.stdout.read(CHUNK):
                out.write(chunk)
                for each in hashes.values():
                    each.update(chunk)
                size += len(chunk)
                if time.monotonic() - told >= PROGRESS_SECONDS:
                    told = time.monotonic()
                    say.step(f"  {_megabytes(size)} of {_megabytes(device.size)}")
        errors.seek(0)
        said = errors.read().decode(errors="replace").strip()
    _stop_if_disconnected(reader.returncode, machine)
    error = (said or f"exit {reader.returncode}") if reader.returncode else ""
    return size, {name: each.hexdigest() for name, each in hashes.items()}, error


def _ecc_failures(machine, device):
    """How many NAND reads the kernel could not correct so far. cat gets the bad data without
    an error, so this counter is the only sign."""
    if "ecc_failures" not in device.facts:
        return 0
    done = machine.run(f"cat /sys/class/mtd/{device.id}/ecc_failures", check=False)
    _stop_if_disconnected(done.returncode, machine)
    count = done.stdout.strip()
    return int(count) if count.isdigit() else 0


def _judge_ecc_failures(copy, device, count):
    if count <= 0:
        return
    bad_blocks = device.facts.get("bad_blocks", "0")
    if bad_blocks == "0":
        copy.state, copy.note = "failed", f"the flash returned {count} errors that could not be corrected"
    else:
        said = f"{count} read errors that could not be corrected; its {bad_blocks} bad blocks may be the reason"
        copy.note = f"{copy.note}; {said}" if copy.note else said


def _stop_if_disconnected(returncode, machine):
    if returncode == SSH_FAILED:
        raise UserError(f"the connection to {machine} was lost, so this backup is not complete; run it again")


# --- The end ---

def _write_manifest(folder, router, entries):
    manifest = {"router": router.name, "made": time.strftime("%Y-%m-%d %H:%M:%S"), "files": entries}
    data = (json.dumps(manifest, indent=2) + "\n").encode()
    with _create(folder / MANIFEST) as out:
        out.write(data)
    sums = [(entry["sha256"], entry["file"]) for entry in entries]
    sums.append((hashlib.sha256(data).hexdigest(), MANIFEST))
    with _create(folder / SUMS) as out:
        out.write("".join(f"{sha256}  {name}\n" for sha256, name in sums).encode())


def _verify(folder):
    say.step("reading the files again from this disk, to check them")
    for entry in json.loads((folder / MANIFEST).read_text())["files"]:
        if _sha256_on_disk(folder / entry["file"]) != entry["sha256"]:
            raise UserError(f"{folder / entry['file']} is damaged on this disk; check the disk, then run the backup again")


def _sha256_on_disk(path):
    with open(path, "rb") as file:
        os.fsync(file.fileno())
        if hasattr(os, "posix_fadvise"):        # forget the copy in memory, so that the disk is read
            os.posix_fadvise(file.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        return hashlib.file_digest(file, "sha256").hexdigest()


def _finish(folder, entries):
    failed = [entry["file"] for entry in entries if entry["state"] == "failed"]
    changed = [entry["file"] for entry in entries if entry["state"] == "changed"]
    if changed:
        say.warn(f"changed while they were read, so parts of them may not fit together: {', '.join(changed)}")
    if failed:
        say.bad(f"NOT complete, these failed: {', '.join(failed)}. The rest is in {folder}")
        return 1
    complete = folder.with_name(folder.name.removesuffix(INCOMPLETE) + COMPLETE)
    folder.rename(complete)
    say.ok(f"the flash is saved and checked, in {complete}")
    say.step("it holds keys and certificates: keep a second copy somewhere else, and keep it private")
    return 0


def _create(path):
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb")


def _time_left(done, total, elapsed):
    if not done:
        return ""
    minutes = elapsed / done * (total - done) / 60
    return f"  (about {max(1, round(minutes))} min left)"


def _megabytes(size):
    return f"{size / (1 << 20):.1f} MB"
