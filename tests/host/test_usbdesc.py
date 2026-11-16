#!/usr/bin/env python3
"""Host test for tools/usbdesc.py: python3 tests/host/test_usbdesc.py"""
import importlib.util
import os
import struct
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("usbdesc", os.path.join(HERE, "..", "..", "tools", "usbdesc.py"))
usbdesc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usbdesc)

MJPEG_GUID = bytes.fromhex("32595559000010008000" "00AA00389B71")


def desc(typ, body):
    return bytes([len(body) + 2, typ]) + body


def iface(num, alt, neps, sub):
    return desc(4, bytes([num, alt, neps, 0x0E, sub, 0, 0]))


def iso_ep(w):
    return desc(5, bytes([0x81, 0x05]) + struct.pack("<H", w) + bytes([1]))


def frame(idx, w, h, ivs):
    body = bytes([0x07, idx, 0]) + struct.pack("<HHIII", w, h, 1, 2, w * h * 2)
    body += struct.pack("<I", ivs[0]) + bytes([len(ivs)]) + b"".join(struct.pack("<I", i) for i in ivs)
    return desc(0x24, body)


def build():
    vc = (iface(0, 0, 0, 1)
          + desc(0x24, bytes([1]) + struct.pack("<HHIB", 0x0110, 40, 30000000, 1) + bytes([1]))
          + desc(0x24, bytes([2, 1]) + struct.pack("<HB", 0x0201, 0) + bytes([0]))
          + desc(0x24, bytes([3, 2]) + struct.pack("<HB", 0x0101, 0) + bytes([1, 0])))
    vs = (iface(1, 0, 0, 2)
          + desc(0x24, bytes([1, 1]) + struct.pack("<HB", 100, 0x81) + bytes([0, 2, 0]))
          + desc(0x24, bytes([6, 1, 0, 1, 0, 0, 0, 0]))
          + frame(1, 1920, 1080, [333333, 166666])
          + frame(2, 1280, 720, [333333])
          + iface(1, 1, 1, 2) + iso_ep(0x0400)
          + iface(1, 2, 1, 2) + iso_ep(0x1400))
    iad = desc(0x0B, bytes([0, 2, 0x0E, 3, 0, 0]))
    rest = iad + vc + vs
    cfg = desc(2, struct.pack("<HBBBBB", 9 + len(rest), 2, 1, 0, 0x80, 250))
    return cfg + rest


def render(data, ln=None):
    lines = [f"desc 1 534d:2130 {len(data) if ln is None else ln}"]
    for o in range(0, len(data), 32):
        lines.append(f"{o:04x} {data[o:o + 32].hex()}")
    lines.append("ok: desc 1")
    return "\n".join(lines) + "\n"


class UsbDescTest(unittest.TestCase):
    def test_roundtrip(self):
        data = build()
        self.assertEqual(usbdesc.parse_dump(render(data)), data)
        self.assertEqual(usbdesc.parse_dump("\n".join("@ " + l for l in render(data).splitlines())), data)

    def test_decode(self):
        data = build()
        out = usbdesc.decode(data)
        self.assertNotIn("WARNING: wTotalLength", out)
        self.assertIn(f"wTotalLength {len(data)} bytes", out)
        self.assertIn("MaxPower 500 mA", out)
        self.assertIn("1920x1080", out)
        self.assertIn("1280x720", out)
        self.assertIn("discrete 30, 60 fps", out)
        self.assertIn("MJPEG 1920x1080: offered, max 60 fps", out)
        self.assertIn("MJPEG 1280x720: offered, max 30 fps", out)
        self.assertIn("3 x 1024 = 3072 bytes/microframe", out)
        self.assertIn("driver choice: alt 2", out)
        self.assertIn("high-bandwidth isochronous", out)
        self.assertIn("alternative with mult 0: alt 1", out)
        self.assertIn("bcdUVC 1.10", out)

    def test_bad_input(self):
        data = build()
        out = usbdesc.decode(data[:-3])
        self.assertIn("WARNING", out)
        usbdesc.decode(data[:9] + b"\x00\x04" + data[11:])   # bLength 0 mid-stream
        usbdesc.decode(data[:9] + b"\x05\xee\x01\x02\x03")   # unknown type
        _, warns, _ = usbdesc.parse_dump_ex(render(data, ln=5))
        self.assertTrue(warns)


if __name__ == "__main__":
    unittest.main()
