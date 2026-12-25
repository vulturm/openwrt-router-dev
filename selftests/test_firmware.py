"""The formats: a FIT kernel and a squashfs made here, packed into a sysupgrade file and taken apart again."""

import hashlib
import json
import struct
import unittest
import zlib

from devkit.core.config import UserError
from devkit.router import firmware


def fit_kernel(data=b"kernel" * 1000, checksum=None):
    """A small device tree with /images/kernel-1/{data,hash-1,hash-2}, as mkimage makes it."""
    strings, words = b"", b""

    def word(number):
        return struct.pack(">I", number)

    def padded(text):
        return text + bytes(-len(text) % 4)

    def start(name):
        return word(1) + padded(name.encode() + b"\0")

    def value(name, content):
        nonlocal strings
        at = len(strings)
        strings += name.encode() + b"\0"
        return word(3) + word(len(content)) + word(at) + padded(content)

    words += start("") + start("images") + start("kernel-1") + value("data", data)
    for number, (algorithm, digest) in enumerate((("crc32", struct.pack(">I", zlib.crc32(data))),
                                                  ("sha1", checksum or hashlib.sha1(data).digest())), 1):
        words += start(f"hash-{number}") + value("value", digest) + value("algo", algorithm.encode() + b"\0") + word(2)
    words += word(2) * 3 + word(9)
    header = 40
    total = header + len(words) + len(strings)
    return struct.pack(">4s9I", firmware.FIT_MAGIC, total, header, header + len(words), 0, 17, 16, 0, len(strings),
                       len(words)) + words + strings


def squashfs(content=b"files" * 700):
    used = 96 + len(content)
    whole = b"hsqs" + bytes(36) + struct.pack("<Q", used) + bytes(48) + content
    return whole + bytes(-len(whole) % 1024)


class Lengths(unittest.TestCase):
    def test_from_the_header(self):
        kernel, rootfs = fit_kernel(), squashfs()
        self.assertEqual(firmware.kernel_length(kernel[:firmware.HEADER_BYTES]), len(kernel))
        self.assertEqual(firmware.rootfs_length(rootfs[:firmware.HEADER_BYTES]), len(rootfs))

    def test_something_else_is_there(self):
        for length_of in (firmware.kernel_length, firmware.rootfs_length):
            with self.assertRaisesRegex(UserError, "there is no"):
                length_of(b"\xff" * firmware.HEADER_BYTES)


class KernelChecksums(unittest.TestCase):
    def test_good(self):
        firmware.check_kernel(fit_kernel())

    def test_one_wrong_bit(self):
        kernel = bytearray(fit_kernel())
        kernel[2000] ^= 1
        with self.assertRaisesRegex(UserError, "does not match"):
            firmware.check_kernel(bytes(kernel))

    def test_wrong_second_checksum(self):
        with self.assertRaisesRegex(UserError, "does not match"):
            firmware.check_kernel(fit_kernel(checksum=bytes(20)))

    def test_cut_short_and_nonsense(self):
        for kernel in (fit_kernel()[:3000], firmware.FIT_MAGIC + b"\xff" * 200, b""):
            with self.assertRaisesRegex(UserError, "cannot be read"):
                firmware.check_kernel(kernel)

    def test_no_checksum_at_all(self):
        kernel = fit_kernel().replace(b"hash-", b"nope-")
        with self.assertRaisesRegex(UserError, "without a checksum"):
            firmware.check_kernel(kernel)


class SysupgradeFile(unittest.TestCase):
    def test_comes_back_the_same(self):
        kernel, rootfs = fit_kernel(), squashfs()
        image = firmware.pack("example,board", kernel, rootfs, "r1")
        self.assertEqual(firmware.unpack(image), (kernel, rootfs))

    def test_metadata_as_fwtool_reads_it(self):
        image = firmware.pack("example,board", b"k", b"r", "r1")
        magic, checksum, kind, size = struct.unpack(">4sIB3xI", image[-16:])
        self.assertEqual((magic, kind), (b"FWx0", 1))
        self.assertEqual(checksum, zlib.crc32(image[:-16]) ^ 0xFFFFFFFF)
        about = json.loads(image[len(image) - size + 8:-16])
        self.assertEqual(about["supported_devices"], ["example,board"])
        self.assertEqual((len(image) - size) % 512, 0)

    def test_another_kind_of_image(self):
        self.assertIsNone(firmware.unpack(b"\x27\x05\x19\x56" + bytes(2000)))


if __name__ == "__main__":
    unittest.main()
