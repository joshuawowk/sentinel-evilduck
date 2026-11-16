#!/usr/bin/env python3
"""Decode a USB configuration descriptor dumped by the Tab5 console command `cap desc ADDR`.

  tools/sappctl.py cmd "cap desc 1" > desc.txt
  tools/usbdesc.py desc.txt
  tools/sappctl.py cmd "cap desc 1" | tools/usbdesc.py          # stdin
  tools/usbdesc.py --bin config.bin                             # raw descriptor bytes
  tools/usbdesc.py --hex "09 02 d2 04 ..."                      # one hex string

The dump looks like:
  desc 1 534d:2130 1234          (optional header: ADDR VID:PID LEN, LEN decimal)
  0000 0902d2040401008032...     (offset, up to 32 bytes of hex; an "@ " prefix is accepted)
  ok: desc 1
Other lines are ignored. Offsets must be contiguous and the total must match LEN and the
configuration's wTotalLength; mismatches are reported as warnings.

Prints the configuration, interface associations, interfaces/endpoints (with high-speed
bandwidth), UVC/UAC class descriptors, and a verdict for the ESP32-P4 / ESP-IDF 5.4.1 /
usb_host_uvc 2.6.0 combination (which alt the driver picks, and why that may not stream).
Stdlib only.
"""
import argparse
import re
import sys
import uuid

DEFAULT_CTRL_MAX = 256       # ESP-IDF default CONFIG_USB_HOST_CONTROL_TRANSFER_MAX_SIZE
FIRMWARE_CTRL_MAX = 4096     # what the firmware sets
HCD_IN_MAX = 2552            # (640 - 2) * 4: P4 balanced FIFO bias, RX FIFO 640 lines
DRIVER_MPS_MAX = 4096        # usb_host_uvc 2.6.0 upper bound on MPS * (mult + 1)

DATA_RE = re.compile(r"^(?:@ )?([0-9a-fA-F]{4}) ([0-9a-fA-F]+)$")
HEAD_RE = re.compile(r"^(?:@ )?desc\s+(\S+)\s+([0-9a-fA-F]{4}):([0-9a-fA-F]{4})\s+(\d+)\s*$")

GUID_NAMES = {
    "32595559-0000-0010-8000-00AA00389B71": "YUY2",
    "3231564E-0000-0010-8000-00AA00389B71": "NV12",
    "34363248-0000-0010-8000-00AA00389B71": "H264",
    "4B504A4D-0000-0010-8000-00AA00389B71": "MJPG-frame-based",
}


# ---------------------------------------------------------------- input parsing

def parse_dump_ex(text):
    """Parse `cap desc` output. Returns (bytes, warnings, header dict or None)."""
    warns, header, buf, expect = [], None, bytearray(), 0
    for raw in text.splitlines():
        line = raw.strip()
        m = HEAD_RE.match(line)
        if m:
            header = {"addr": m.group(1), "vid": int(m.group(2), 16),
                      "pid": int(m.group(3), 16), "len": int(m.group(4))}
            continue
        m = DATA_RE.match(line)
        if not m:
            continue
        off, hexs = int(m.group(1), 16), m.group(2)
        if len(hexs) % 2:
            warns.append(f"line at offset {off:04x}: odd number of hex digits, last digit dropped")
            hexs = hexs[:-1]
        if off != expect:
            warns.append(f"offset {off:04x} is not contiguous (expected {expect:04x}); "
                         "data may be missing")
            if off > expect:
                buf.extend(b"\0" * (off - expect))  # keep later offsets aligned
            else:
                del buf[off:]
        buf.extend(bytes.fromhex(hexs))
        expect = len(buf)
    if header and header["len"] != len(buf):
        warns.append(f"header says {header['len']} bytes but the dump has {len(buf)}")
    return bytes(buf), warns, header


def parse_dump(text):
    """Parse `cap desc` output into the raw descriptor bytes."""
    return parse_dump_ex(text)[0]


# ---------------------------------------------------------------- helpers

def u(d, o, n=1):
    if o + n > len(d):
        raise IndexError
    return int.from_bytes(d[o:o + n], "little")


def guid(b):
    return str(uuid.UUID(bytes_le=bytes(b))).upper()


def guid_name(g):
    return GUID_NAMES.get(g, g)


def fps_str(interval):
    if not interval:
        return "?"
    return f"{1e7 / interval:.2f}".rstrip("0").rstrip(".")


def hexs(b):
    return bytes(b).hex()


def class_name(c, s, p):
    if c == 0x0E:
        sub = {1: "VideoControl", 2: "VideoStreaming", 3: "VideoInterfaceCollection"}.get(s, f"sub {s:#04x}")
        return f"Video / {sub}"
    if c == 0x01:
        sub = {1: "AudioControl", 2: "AudioStreaming", 3: "MIDIStreaming"}.get(s, f"sub {s:#04x}")
        return f"Audio / {sub}"
    if c == 0x03:
        return f"HID / sub {s:#04x} proto {p:#04x}"
    if c == 0x02:
        return f"CDC communications / sub {s:#04x} proto {p:#04x}"
    if c == 0x0A:
        return f"CDC data / sub {s:#04x} proto {p:#04x}"
    if c == 0xFF:
        return f"Vendor / sub {s:#04x} proto {p:#04x}"
    if c == 0x08:
        return f"Mass storage / sub {s:#04x} proto {p:#04x}"
    if c == 0x09:
        return "Hub"
    return f"class {c:#04x} / sub {s:#04x} proto {p:#04x}"


def parse_ep(d):
    addr, attrs, w, ival = u(d, 2), u(d, 3), u(d, 4, 2), u(d, 6)
    ttype = attrs & 3
    ep = {
        "addr": addr, "in": bool(addr & 0x80), "type": ttype, "attrs": attrs,
        "base": w & 0x7FF, "mult": (w >> 11) & 3, "interval": ival, "w": w,
    }
    ep["bytes"] = ep["base"] * (ep["mult"] + 1)
    return ep


EP_TYPES = ["control", "isochronous", "bulk", "interrupt"]
SYNC = ["no sync", "asynchronous", "adaptive", "synchronous"]
USAGE = ["data", "feedback", "implicit feedback data"]


def ep_lines(ep):
    t = ep["type"]
    kind = EP_TYPES[t]
    if t == 1:
        s = (ep["attrs"] >> 2) & 3
        us = (ep["attrs"] >> 4) & 3
        kind += f" ({SYNC[s]}, usage {USAGE[us] if us < 3 else 'reserved'})"
    n = ep["mult"] + 1
    lines = [f"endpoint {ep['addr']:#04x} {'IN' if ep['in'] else 'OUT'}, {kind}"]
    lines.append(f"  wMaxPacketSize {ep['w']:#06x}: {n} x {ep['base']} = {ep['bytes']} bytes/microframe"
                 if t in (1, 3) else
                 f"  wMaxPacketSize {ep['w']:#06x}: {ep['base']} bytes")
    iv = ep["interval"]
    if t in (1, 3):
        if 1 <= iv <= 16:
            micro = 1 << (iv - 1)
            s = f"  bInterval {iv} = {micro} microframe(s) at high speed"
            if t == 1:
                s += f", {ep['bytes'] * 8000 / micro / 1e6:.3f} MB/s max"
            lines.append(s)
        else:
            lines.append(f"  bInterval {iv} (out of range for high speed)")
    else:
        lines.append(f"  bInterval {iv}")
    return lines


# ---------------------------------------------------------------- decoder

class Decoder:
    def __init__(self, data):
        self.d = data
        self.out = []
        self.ifaces = {}       # number -> dict
        self.cur = None        # current interface dict
        self.cur_alt = None    # current alt dict
        self.cur_fmt = None
        self.total = None

    def p(self, indent, text):
        self.out.append("  " * indent + text)

    # --- top level
    def run(self):
        d, pos = self.d, 0
        while pos < len(d):
            if pos + 2 > len(d):
                self.p(0, f"WARNING: stray byte at offset {pos}, stopping")
                break
            ln, typ = d[pos], d[pos + 1]
            if ln < 2:
                self.p(0, f"WARNING: bLength {ln} at offset {pos} (type {typ:#04x}), stopping")
                break
            if pos + ln > len(d):
                self.p(0, f"WARNING: descriptor type {typ:#04x} at offset {pos} needs {ln} bytes "
                          f"but only {len(d) - pos} remain, stopping")
                break
            desc = d[pos:pos + ln]
            try:
                self.dispatch(typ, desc)
            except IndexError:
                self.p(2, f"descriptor type {typ:#04x} length {ln} too short to decode: {hexs(desc)}")
            pos += ln

    def dispatch(self, typ, d):
        if typ == 0x02:
            self.config(d)
        elif typ == 0x0B:
            self.iad(d)
        elif typ == 0x04:
            self.interface(d)
        elif typ == 0x05:
            self.endpoint(d)
        elif typ == 0x24 and self.cur is not None:
            c = self.cur["class"]
            if c == 0x0E:
                (self.vc if self.cur["sub"] == 1 else self.vs)(d)
            elif c == 0x01:
                self.audio(d)
            else:
                self.unknown(typ, d)
        else:
            self.unknown(typ, d)

    def unknown(self, typ, d):
        extra = f" subtype {d[2]:#04x}" if typ in (0x24, 0x25) and len(d) > 2 else ""
        self.p(2, f"unknown descriptor type {typ:#04x}{extra}, length {len(d)}: {hexs(d)}")

    # --- standard descriptors
    def config(self, d):
        total, nif, val, attrs, mp = u(d, 2, 2), u(d, 4), u(d, 5), u(d, 7), u(d, 8)
        self.total = total
        self.p(0, "Configuration")
        self.p(1, f"wTotalLength {total} bytes ({'EXCEEDS' if total > DEFAULT_CTRL_MAX else 'within'} "
                  f"ESP-IDF default CONFIG_USB_HOST_CONTROL_TRANSFER_MAX_SIZE of {DEFAULT_CTRL_MAX}; "
                  f"firmware now uses {FIRMWARE_CTRL_MAX})")
        self.p(1, f"bNumInterfaces {nif}, bConfigurationValue {val}")
        flags = []
        if attrs & 0x40:
            flags.append("self-powered")
        if attrs & 0x20:
            flags.append("remote wakeup")
        self.p(1, f"bmAttributes {attrs:#04x}" + (f" ({', '.join(flags)})" if flags else "")
               + f", MaxPower {mp * 2} mA")

    def iad(self, d):
        self.p(0, f"Interface Association: first interface {u(d, 2)}, count {u(d, 3)}, "
                  f"function {class_name(u(d, 4), u(d, 5), u(d, 6))}")

    def interface(self, d):
        num, alt, ne = u(d, 2), u(d, 3), u(d, 4)
        c, s, p = u(d, 5), u(d, 6), u(d, 7)
        it = self.ifaces.setdefault(num, {"num": num, "class": c, "sub": s, "alts": [],
                                          "formats": [], "hdr_ep": None})
        it["class"], it["sub"] = c, s
        self.cur = it
        self.cur_alt = {"alt": alt, "eps": []}
        it["alts"].append(self.cur_alt)
        self.cur_fmt = None
        self.p(0, f"Interface {num} alt {alt}: {class_name(c, s, p)}, {ne} endpoint(s)")

    def endpoint(self, d):
        ep = parse_ep(d)
        if self.cur_alt is not None:
            self.cur_alt["eps"].append(ep)
        for i, l in enumerate(ep_lines(ep)):
            self.p(2, l)

    # --- UVC
    def vc(self, d):
        st = u(d, 2)
        if st == 0x01:
            self.p(2, f"VC_HEADER: bcdUVC {u(d, 4):x}.{u(d, 3):02x}, "
                      f"dwClockFrequency {u(d, 7, 4) / 1e6:g} MHz, "
                      f"{u(d, 11)} streaming interface(s): {list(d[12:12 + u(d, 11)])}")
        elif st == 0x02:
            self.p(2, f"INPUT_TERMINAL: id {u(d, 3)}, type {u(d, 4, 2):#06x}, assoc {u(d, 6)}")
        elif st == 0x03:
            self.p(2, f"OUTPUT_TERMINAL: id {u(d, 3)}, type {u(d, 4, 2):#06x}, assoc {u(d, 6)}, "
                      f"source {u(d, 7)}")
        elif st == 0x04:
            n = u(d, 4)
            self.p(2, f"SELECTOR_UNIT: id {u(d, 3)}, {n} input pin(s) from {list(d[5:5 + n])}")
        elif st == 0x05:
            self.p(2, f"PROCESSING_UNIT: id {u(d, 3)}, source {u(d, 4)}")
        elif st == 0x06:
            n = u(d, 21)
            self.p(2, f"EXTENSION_UNIT: id {u(d, 3)}, GUID {guid(d[4:20])}, "
                      f"{u(d, 20)} control(s), {n} input pin(s) from {list(d[22:22 + n])}")
        elif st == 0x07:
            self.p(2, f"ENCODING_UNIT: id {u(d, 3)}, source {u(d, 4)}")
        else:
            self.p(2, f"VC class-specific type 0x24 subtype {st:#04x}, length {len(d)}: {hexs(d)}")

    def vs(self, d):
        st = u(d, 2)
        it = self.cur
        if st == 0x01:
            it["hdr_ep"] = u(d, 6)
            self.p(2, f"VS_INPUT_HEADER: {u(d, 3)} format(s), endpoint {u(d, 6):#04x}, "
                      f"bmInfo {u(d, 7):#04x}, terminal link {u(d, 8)}")
        elif st in (0x04, 0x10):
            g = guid(d[5:21])
            name = guid_name(g)
            kind = "VS_FORMAT_UNCOMPRESSED" if st == 0x04 else "VS_FORMAT_FRAME_BASED"
            self.cur_fmt = {"kind": "uncompressed" if st == 0x04 else "frame-based",
                            "name": name, "frames": []}
            it["formats"].append(self.cur_fmt)
            self.p(2, f"{kind}: index {u(d, 3)}, {u(d, 4)} frame(s), {name} "
                      f"(GUID {g}), {u(d, 21)} bits/pixel, default frame {u(d, 22)}")
        elif st == 0x06:
            self.cur_fmt = {"kind": "mjpeg", "name": "MJPEG", "frames": []}
            it["formats"].append(self.cur_fmt)
            self.p(2, f"VS_FORMAT_MJPEG: index {u(d, 3)}, {u(d, 4)} frame(s), "
                      f"bmFlags {u(d, 5):#04x}, default frame {u(d, 6)}")
        elif st in (0x05, 0x07, 0x11):
            self.vs_frame(st, d)
        elif st == 0x03:
            n = u(d, 4)
            sizes = [f"{u(d, 5 + 4 * i, 2)}x{u(d, 7 + 4 * i, 2)}" for i in range(n)]
            self.p(2, f"VS_STILL_IMAGE_FRAME: endpoint {u(d, 3):#04x}, {n} size(s): {', '.join(sizes)}")
        elif st == 0x0D:
            self.p(2, f"VS_COLORFORMAT: primaries {u(d, 3)}, transfer {u(d, 4)}, matrix {u(d, 5)}")
        else:
            self.p(2, f"VS class-specific type 0x24 subtype {st:#04x}, length {len(d)}: {hexs(d)}")

    def vs_frame(self, st, d):
        fb = st == 0x11
        name = {0x05: "VS_FRAME_UNCOMPRESSED", 0x07: "VS_FRAME_MJPEG", 0x11: "VS_FRAME_FRAME_BASED"}[st]
        idx, w, h = u(d, 3), u(d, 5, 2), u(d, 7, 2)
        if fb:   # ... dwMinBitRate, dwMaxBitRate, dwDefaultFrameInterval, bFrameIntervalType, dwBytesPerLine
            default, itype, extra = u(d, 17, 4), u(d, 21), f"dwBytesPerLine {u(d, 22, 4)}"
            base = 26
        else:    # ... dwMinBitRate, dwMaxBitRate, dwMaxVideoFrameBufferSize, dwDefaultFrameInterval, bFrameIntervalType
            default, itype, extra = u(d, 21, 4), u(d, 25), f"dwMaxVideoFrameBufferSize {u(d, 17, 4)}"
            base = 26
        if itype == 0:
            mn, mx, step = u(d, base, 4), u(d, base + 4, 4), u(d, base + 8, 4)
            ivs = f"continuous {fps_str(mx)}..{fps_str(mn)} fps (step {step} x100ns)"
            best = 1e7 / mn if mn else 0
        else:
            lst = [u(d, base + 4 * i, 4) for i in range(itype)]
            ivs = "discrete " + ", ".join(fps_str(i) for i in lst) + " fps"
            best = max((1e7 / i for i in lst if i), default=0)
        self.p(2, f"{name}: index {idx}, {w}x{h}, {extra}, default {fps_str(default)} fps, {ivs}")
        if self.cur_fmt is not None:
            self.cur_fmt["frames"].append({"idx": idx, "w": w, "h": h, "maxfps": best})

    # --- UAC
    def audio(self, d):
        st = u(d, 2)
        sub = self.cur["sub"]
        if sub == 1 and st == 0x01:
            self.p(2, f"AC_HEADER: bcdADC {u(d, 4):x}.{u(d, 3):02x}")
        elif sub == 2 and st == 0x01:
            self.p(2, f"AS_GENERAL: terminal link {u(d, 3)}, delay {u(d, 4)}, format tag {u(d, 5, 2):#06x}")
        elif sub == 2 and st == 0x02 and u(d, 3) == 1:
            nrate = u(d, 7)
            if nrate == 0:
                rates = f"continuous {u(d, 8, 3)}..{u(d, 11, 3)} Hz"
            else:
                rates = ", ".join(str(u(d, 8 + 3 * i, 3)) for i in range(nrate)) + " Hz"
            self.p(2, f"FORMAT_TYPE_I: {u(d, 4)} channel(s), {u(d, 6)} bit ({u(d, 5)} byte subframe), "
                      f"rates {rates}")
        else:
            self.p(2, f"audio class-specific type 0x24 subtype {st:#04x}, length {len(d)}: {hexs(d)}")


# ---------------------------------------------------------------- P4 verdict

def pick_alt(alts):
    """usb_host_uvc 2.6.0 rule: iterate alts in order, skip alt 0 without endpoints, keep the alt
    with MPS*(mult+1) >= best so far and <= 4096 (ties: later wins)."""
    best, choice = 0, None
    for a in alts:
        if not a["eps"]:
            continue
        ep = a["eps"][0]
        if best <= ep["bytes"] <= DRIVER_MPS_MAX:
            best, choice = ep["bytes"], (a, ep)
    return choice


def verdict(dec):
    out = ["", "P4 / ESP-IDF 5.4.1 notes (usb_host_uvc 2.6.0)"]
    vs = [i for i in dec.ifaces.values() if i["class"] == 0x0E and i["sub"] == 2]
    if not vs:
        out.append("  no VideoStreaming interface found")
        return out
    for it in sorted(vs, key=lambda i: i["num"]):
        out.append(f"  VideoStreaming interface {it['num']}")
        out.append("    alternate settings:")
        for a in it["alts"]:
            if not a["eps"]:
                out.append(f"      alt {a['alt']}: no endpoints")
            for ep in a["eps"]:
                out.append(f"      alt {a['alt']}: {EP_TYPES[ep['type']]} {'IN' if ep['in'] else 'OUT'} "
                           f"{ep['addr']:#04x}, MPS {ep['base']}, mult {ep['mult']}, "
                           f"{ep['bytes']} bytes/microframe")
        ch = pick_alt(it["alts"])
        if ch is None:
            out.append("    driver choice: none (no alt with an endpoint and MPS*(mult+1) <= 4096)")
        else:
            a, ep = ch
            out.append(f"    driver choice: alt {a['alt']} (endpoint {ep['addr']:#04x}, "
                       f"{ep['bytes']} bytes/microframe)")
            if ep["type"] == 2:
                out.append("    streaming endpoint is bulk: no alt switching; bulk is fine at high speed")
                out.append("    (payload size is negotiated, not in the descriptor: when it is a multiple of the MPS,"
                           " payloads end without a short packet; the vendored usb_host_uvc counts them,"
                           " see components/usb_host_uvc/VENDORED.md)")
            if ep["mult"] > 0:
                out.append("    WARNING: high-bandwidth isochronous: ESP-IDF 5.4.1's host driver never "
                           "programs the channel's multi-count (HCCHAR.EC), so only one transaction "
                           "per microframe is guaranteed")
                alt0 = [(x, e) for x in it["alts"] for e in x["eps"][:1]
                        if e["type"] == 1 and e["mult"] == 0]
                if alt0:
                    x, e = max(alt0, key=lambda t: (t[1]["base"], t[0]["alt"]))
                    out.append(f"    alternative with mult 0: alt {x['alt']} (MPS {e['base']}, "
                               f"{e['bytes']} bytes/microframe)")
                else:
                    out.append("    no alternative alt with mult 0 exists")
            if ep["base"] > HCD_IN_MAX:
                out.append(f"    WARNING: base MPS {ep['base']} exceeds {HCD_IN_MAX} bytes, the HCD's IN "
                           "limit with the default balanced FIFO bias on the P4 "
                           "(RX FIFO 640 lines -> (640-2)*4)")
        for w, h in ((1920, 1080), (1280, 720)):
            fr = [f for fm in it["formats"] if fm["kind"] == "mjpeg" for f in fm["frames"]
                  if (f["w"], f["h"]) == (w, h)]
            if fr:
                out.append(f"    MJPEG {w}x{h}: offered, max {max(f['maxfps'] for f in fr):.2f} fps"
                           .replace(".00 fps", " fps"))
            else:
                out.append(f"    MJPEG {w}x{h}: not offered")
    return out


# ---------------------------------------------------------------- public API

def decode(data, notes=()):
    """Decode raw configuration-descriptor bytes into a text report."""
    dec = Decoder(bytes(data))
    warns = list(notes)
    dec.run()
    if dec.total is not None and dec.total != len(data):
        warns.append(f"wTotalLength is {dec.total} but the data is {len(data)} bytes")
    if dec.total is None and data:
        warns.append("data does not start with a configuration descriptor")
    out = []
    if warns:
        out += [f"WARNING: {w}" for w in warns] + [""]
    out += dec.out
    out += verdict(dec)
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("file", nargs="?", help="`cap desc` output (default: stdin)")
    ap.add_argument("--bin", metavar="FILE", help="raw descriptor bytes")
    ap.add_argument("--hex", metavar="STRING", help="one hex string, spaces allowed")
    a = ap.parse_args()
    notes = []
    if a.bin:
        with open(a.bin, "rb") as f:
            data = f.read()
    elif a.hex is not None:
        try:
            data = bytes.fromhex("".join(a.hex.split()))
        except ValueError as e:
            sys.exit(f"bad --hex: {e}")
    else:
        text = open(a.file).read() if a.file and a.file != "-" else sys.stdin.read()
        data, notes, hdr = parse_dump_ex(text)
        if hdr:
            print(f"device {hdr['addr']}: {hdr['vid']:04x}:{hdr['pid']:04x}, {hdr['len']} bytes")
    if not data:
        sys.exit("no descriptor data found")
    print(decode(data, notes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
