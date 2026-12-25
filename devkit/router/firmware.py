"""The formats inside an OpenWrt image: read what is on a flash, and put a sysupgrade file together.

Everything read from a flash says how long it is, and a kernel also carries checksums of its parts.
Whatever does not add up is refused, never repaired."""

import hashlib
import io
import json
import struct
import tarfile
import zlib

from devkit.core.config import UserError

HEADER_BYTES = 4096                 # enough for the functions below that tell a length
FIT_MAGIC = b"\xd0\x0d\xfe\xed"
SQUASHFS_MAGIC = b"hsqs"
FWTOOL_MAGIC, FWTOOL_INFO = b"FWx0", 1
NODE_START, NODE_END, PROPERTY, NOTHING, TREE_END = 1, 2, 3, 4, 9     # the words of a device tree


def kernel_length(header):
    """A FIT image: a device tree that holds the kernel."""
    if header[:4] != FIT_MAGIC:
        raise UserError("there is no FIT kernel where one should be")
    return struct.unpack(">I", header[4:8])[0]


def rootfs_length(header):
    """Squashfs, filled up to 1024 bytes as OpenWrt does it."""
    if header[:4] != SQUASHFS_MAGIC:
        raise UserError("there is no squashfs where the root filesystem should be")
    used = struct.unpack("<Q", header[40:48])[0]
    return (used + 1023) // 1024 * 1024


def check_kernel(kernel):
    """Compare the kernel and its device tree with the checksums they carry, as the bootloader does."""
    try:
        properties = dict(_properties(kernel))
    except (struct.error, ValueError, IndexError):
        raise UserError("the kernel cannot be read as a FIT image") from None
    checked = set()
    for path, algorithm in properties.items():
        image, _, hash_node = path[0].rpartition("/")
        if path[1] != "algo" or not hash_node.startswith("hash"):
            continue
        expected, data = properties.get((path[0], "value")), properties.get((image, "data"))
        actual = _checksum(algorithm.rstrip(b"\0").decode(errors="replace"), data)
        if not actual or actual != expected:
            raise UserError(f"{image} in the kernel does not match its own checksum")
        checked.add(image)
    images = {path for path, name in properties if name == "data" and path.startswith("/images/")}
    if not images or images - checked:
        raise UserError("the kernel has parts without a checksum, so it cannot be verified")


def _checksum(algorithm, data):
    if data is None:
        return None
    if algorithm == "crc32":
        return struct.pack(">I", zlib.crc32(data))
    if algorithm in ("sha1", "sha256"):
        return hashlib.new(algorithm, data).digest()
    return None


def _properties(tree):
    """((path of the node, name), value) for everything in a device tree."""
    total, structure, strings = struct.unpack(">3I", tree[4:16])
    if total > len(tree):
        raise ValueError("cut short")
    at, path = structure, []
    while True:
        word, = struct.unpack(">I", tree[at:at + 4])
        at += 4
        if word == NODE_START:
            end = tree.index(b"\0", at)
            path.append(tree[at:end].decode())
            at = _next_word(end + 1)
        elif word == NODE_END:
            path.pop()
        elif word == PROPERTY:
            length, name_at = struct.unpack(">2I", tree[at:at + 8])
            at += 8
            name = tree[strings + name_at:tree.index(b"\0", strings + name_at)].decode()
            yield ("/".join(path), name), tree[at:at + length]
            at = _next_word(at + length)
        elif word == TREE_END:
            return
        elif word != NOTHING:
            raise ValueError("not a device tree")


def _next_word(at):
    return (at + 3) // 4 * 4


def pack(board, kernel, rootfs, revision):
    """The sysupgrade file that a build for this board makes from the same kernel and root filesystem."""
    folder = "sysupgrade-" + board.replace(",", "_")
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        directory = tarfile.TarInfo(folder)
        directory.type, directory.mode = tarfile.DIRTYPE, 0o755
        tar.addfile(directory)
        for name, data in (("CONTROL", f"BOARD={board.replace(',', '_')}\n".encode()), ("kernel", kernel), ("root", rootfs)):
            member = tarfile.TarInfo(f"{folder}/{name}")
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
    about = {"metadata_version": "1.1", "compat_version": "1.0", "supported_devices": [board],
             "version": {"dist": "OpenWrt", "revision": revision, "board": board.replace(",", "_")}}
    return _add_metadata(out.getvalue(), json.dumps(about).encode())


def _add_metadata(image, about):
    """What `fwtool -I` does: an empty header, the text, and a trailer with a checksum of all before it."""
    image += bytes(8) + about
    checksum = zlib.crc32(image) ^ 0xFFFFFFFF
    size = 8 + len(about) + 16
    return image + struct.pack(">4sIB3xI", FWTOOL_MAGIC, checksum, FWTOOL_INFO, size)


def unpack(image):
    """(kernel, root filesystem) of a sysupgrade file, or None if it is another kind of image."""
    try:
        with tarfile.open(fileobj=io.BytesIO(image), mode="r:") as tar:
            parts = {member.name.rpartition("/")[2]: member for member in tar if member.isfile()}
            return tuple(tar.extractfile(parts[name]).read() for name in ("kernel", "root"))
    except (tarfile.TarError, KeyError):
        return None
