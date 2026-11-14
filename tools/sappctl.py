#!/usr/bin/env python3
"""Talk to a Sentinel app's console: over USB-C (USB-Serial-JTAG or the app's own CDC port)
or over the network.

  sappctl.py [-p PORT | -n HOST[:PORT]] info
  sappctl.py cmd "usb status"          any console command; prints the reply
  sappctl.py shot out.png [ui]         screenshot of the Tab5's panel
  sappctl.py watch [SECONDS]           raw console output as it arrives (Ctrl-C to stop)
  sappctl.py launcher                  return to Sentinel's launcher
  sappctl.py wait [SECONDS]            wait until the console answers (after a start or reset)

Transport selection:
  -p PORT        a serial port (default: the app's CDC port if present, else USB-Serial-JTAG)
  -n HOST[:PORT] the app's network console (default port 2323); the password comes from
                 --password or the SAPP_PASSWORD environment variable

The protocol is Sentinel Bootloader's: "@ " data lines, "@ok"/"@err" to finish, "@data"
base64 blobs. Opening a USB-Serial-JTAG port leaves DTR/RTS as the OS sets them (both
asserted): DTR low with RTS high resets the P4, which under Sentinel means the launcher.
"""
import argparse
import base64
import glob
import os
import socket
import struct
import sys
import time
import zlib

DEFAULT_TCP_PORT = 2323


def find_serial(port):
    if port:
        return port
    env = os.environ.get("SAPP_PORT")
    if env:
        return env
    # The app's own CDC port while USB-C is a HID device, then USB-Serial-JTAG.
    for pat in ("/dev/serial/by-id/usb-Sentinel_*-if0[0-9]", "/dev/serial/by-id/*Espressif_USB_JTAG*"):
        c = sorted(glob.glob(pat))
        if c:
            return c[0]
    return None


class SerialLink:
    def __init__(self, port):
        import serial  # noqa: only needed for USB
        self.serial = serial
        self.port = port
        self.s = None
        self.open()

    def open(self, deadline=8.0):
        end = time.time() + deadline
        while True:
            try:
                self.s = self.serial.Serial(self.port, 115200, timeout=0.05)
                return
            except (OSError, self.serial.SerialException):
                if time.time() > end:
                    raise
                time.sleep(0.1)

    def write(self, b):
        self.s.write(b)

    def read(self):
        try:
            return self.s.read(self.s.in_waiting or 1)
        except (OSError, self.serial.SerialException):
            time.sleep(0.2)
            try:
                self.open(deadline=2.0)
            except Exception:
                pass
            return b""

    def drain(self):
        try:
            self.s.reset_input_buffer()
        except Exception:
            pass


class TcpLink:
    def __init__(self, host, port, password):
        for attempt in range(3):
            try:
                self.s = socket.create_connection((host, port), timeout=5)
                break
            except (TimeoutError, ConnectionRefusedError, OSError):
                if attempt == 2:
                    raise
                time.sleep(1)
        self.s.settimeout(0.05)
        self.pending = b""
        if password is not None:
            # quote it the way the device tokenizer reads a quoted argument
            q = password.replace("\\", "\\\\").replace('"', '\\"')
            self.write(f'auth "{q}"\n'.encode())
            ok, msg, _, _ = Console(self).wait_reply(5.0)
            if not ok:
                sys.exit(f"auth failed: {msg}")

    def write(self, b):
        self.s.sendall(b)

    def read(self):
        try:
            d = self.s.recv(4096)
            if not d:
                raise ConnectionError("connection closed by the device")
            return d
        except socket.timeout:
            return b""

    def drain(self):
        pass


class Console:
    def __init__(self, link, verbose=False):
        self.link = link
        self.verbose = verbose
        self.buf = b""

    def lines(self, timeout):
        end = time.time() + timeout
        while time.time() < end:
            d = self.link.read()
            if not d:
                continue
            self.buf += d
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                end = time.time() + timeout
                yield line.decode("utf-8", "replace").rstrip("\r")

    def wait_reply(self, timeout):
        info, blob = [], bytearray()
        for line in self.lines(timeout):
            if line.startswith("@data "):
                blob += base64.b64decode(line[6:])
            elif line.startswith("@ok"):
                return True, line[4:], info, bytes(blob)
            elif line.startswith("@err"):
                return False, line[5:], info, bytes(blob)
            elif line.startswith("@ "):
                info.append(line[2:])
            elif self.verbose and line:
                print("   |", line, file=sys.stderr)
        return False, "timeout waiting for the device", info, bytes(blob)

    def cmd(self, text, timeout=10.0):
        self.link.drain()
        self.buf = b""
        self.link.write(text.encode() + b"\n")
        return self.wait_reply(timeout)


def rle16_decode(blob, npix):
    out = bytearray()
    for i in range(0, len(blob), 4):
        run, px = struct.unpack_from("<HH", blob, i)
        out += struct.pack("<H", px) * (run + 1)
    if len(out) != npix * 2:
        raise ValueError(f"decoded {len(out) // 2} pixels, expected {npix}")
    return bytes(out)


def upright(w, h, rgb565, rot):
    if rot == 0:
        return w, h, rgb565
    src = struct.unpack(f"<{w * h}H", rgb565)
    if rot == 2:
        return w, h, struct.pack(f"<{w * h}H", *reversed(src))
    lw, lh = h, w
    out = [0] * (lw * lh)
    for ly in range(lh):
        if rot == 1:
            col = src[ly::w]
            out[ly * lw:(ly + 1) * lw] = col[::-1]
        else:
            out[ly * lw:(ly + 1) * lw] = src[w - 1 - ly::w]
    return lw, lh, struct.pack(f"<{lw * lh}H", *out)


def write_png(path, w, h, rgb565):
    raw = bytearray()
    px = struct.unpack(f"<{w * h}H", rgb565)
    for y in range(h):
        raw.append(0)
        for p in px[y * w:(y + 1) * w]:
            r, g, b = (p >> 11) & 31, (p >> 5) & 63, p & 31
            raw += bytes(((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)))

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) +
                chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))


def screenshot(con, path, which=""):
    for _ in range(3):
        ok, msg, info, blob = con.cmd(f"shot {which}".strip(), timeout=30)
        if not ok:
            sys.exit(f"shot failed: {msg}")
        meta = next((x for x in info if x.startswith("image ")), None)
        if meta and int(meta.split()[5]) == len(blob):
            break
    else:
        sys.exit("shot failed: the reply was garbled by concurrent log output")
    _, _, w, h, enc, n, rot = meta.split()
    w, h, rot = int(w), int(h), int(rot)
    w, h, px = upright(w, h, rle16_decode(blob, w * h), rot)
    write_png(path, w, h, px)
    return w, h


def connect(args):
    if args.net:
        host, _, port = args.net.partition(":")
        pw = args.password if args.password is not None else os.environ.get("SAPP_PASSWORD")
        return Console(TcpLink(host, int(port or DEFAULT_TCP_PORT), pw), args.verbose)
    port = find_serial(args.port)
    if not port:
        sys.exit("no serial port found (is the app running and USB-C connected?)")
    return Console(SerialLink(port), args.verbose)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-p", "--port")
    ap.add_argument("-n", "--net", metavar="HOST[:PORT]")
    ap.add_argument("--password")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--timeout", type=float, default=10.0)
    ap.add_argument("action")
    ap.add_argument("rest", nargs="*")
    args = ap.parse_args()

    if args.action == "wait":
        # Only an app answers: Sentinel's launcher also has "info", but no "app ... project" line.
        secs = float(args.rest[0]) if args.rest else 20.0
        end = time.time() + secs
        while time.time() < end:
            try:
                con = connect(args)
                ok, msg, info, _ = con.cmd("info", timeout=2.0)
                app = next((x for x in info if x.startswith("app ") and " project " in x), None)
                if ok and app:
                    print(app)
                    return 0
            except (OSError, SystemExit, ConnectionError):
                pass
            time.sleep(0.5)
        print("no app answered (is the launcher running instead?)", file=sys.stderr)
        return 1

    con = connect(args)
    if args.action == "watch":
        secs = float(args.rest[0]) if args.rest else 1e9
        try:
            for line in con.lines(secs):
                print(line, flush=True)
        except KeyboardInterrupt:
            pass
        return 0
    if args.action == "shot":
        path = args.rest[0] if args.rest else "shot.png"
        w, h = screenshot(con, path, args.rest[1] if len(args.rest) > 1 else "")
        print(f"{path} {w}x{h}")
        return 0
    text = " ".join(args.rest) if args.action == "cmd" else " ".join([args.action] + args.rest)
    ok, msg, info, _ = con.cmd(text, timeout=args.timeout)
    for line in info:
        print(line)
    print(("ok: " if ok else "err: ") + msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
