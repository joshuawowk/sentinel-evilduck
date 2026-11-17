#!/usr/bin/env python3
"""Test client for Sentinel KVM's VNC server (apps/kvm/main/vnc.c) or the mock (kvm_mock.py --vnc-port).

    python3 tools/vnc_test.py HOST [--port 5900] --password PW [--seconds 10]
            [--key a] [--click] [--wrong-password] [--no-tight] [--busy] [--all]

The default run: RFB 3.8, VNC Authentication, SetEncodings [Tight, JPEG quality 6,
DesktopSize], one full update request and then incremental ones for --seconds. Every Tight
rectangle must be a JPEG (compression control 0x90) that PIL decodes at the rectangle's size.
Prints frames, sizes, resizes, fps and kbit/s.

  --key K           also tap a key: a single character, or a keysym number (0xff0d = Return)
  --click           also move to the centre and click the left button
  --wrong-password  check that a wrong password is refused (counts toward the login lockout!)
  --no-tight        check that a client without Tight is disconnected without a frame
  --busy            check that a second client is refused while one is connected
  --all             all of the above checks (key 'a' and a click included)

Exit status 0 when every check passed.
"""
import argparse
import io
import socket
import struct
import sys
import time

from PIL import Image

T_TIGHT, T_DESKTOP_SIZE, T_QUALITY6, T_RAW = 7, -223, -26, 0


def des_response(password, challenge):
    """VNC Authentication: DES-ECB under the first 8 password bytes, each bit-reversed."""
    from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
    from cryptography.hazmat.primitives.ciphers import Cipher, modes
    key = bytes(int(f"{b:08b}"[::-1], 2) for b in password.encode()[:8].ljust(8, b"\0"))
    return Cipher(TripleDES(key * 3), modes.ECB()).encryptor().update(challenge)


class Closed(Exception):
    pass


class Rfb:
    def __init__(self, host, port, timeout=10):
        self.s = socket.create_connection((host, port), timeout=timeout)
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.rx = 0

    def read(self, n):
        b = bytearray()
        while len(b) < n:
            chunk = self.s.recv(min(n - len(b), 1 << 20))
            if not chunk:
                raise Closed(f"connection closed after {len(b)} of {n} bytes")
            b += chunk
        self.rx += n
        return bytes(b)

    def u8(self):
        return self.read(1)[0]

    def u32(self):
        return struct.unpack(">I", self.read(4))[0]

    def reason(self):
        return self.read(min(self.u32(), 4096)).decode(errors="replace")

    def send(self, b):
        self.s.sendall(b)

    def close(self):
        self.s.close()

    def version(self):
        v = self.read(12)
        if not v.startswith(b"RFB 003."):
            raise RuntimeError(f"not an RFB server: {v!r}")
        self.send(b"RFB 003.008\n")
        n = self.u8()
        if n == 0:
            return None, self.reason()
        return list(self.read(n)), None

    def login(self, password):
        """(True, ServerInit) or (False, reason)."""
        types, reason = self.version()
        if types is None:
            return False, f"refused: {reason}"
        if 2 not in types:
            return False, f"no VNC Authentication in {types}"
        self.send(b"\x02")
        self.send(des_response(password, self.read(16)))
        if self.u32() != 0:
            return False, self.reason()
        self.send(b"\x01")                  # ClientInit: shared
        w, h = struct.unpack(">HH", self.read(4))
        pf = self.read(16)
        name = self.read(min(self.u32(), 4096)).decode(errors="replace")
        return True, (w, h, pf, name)

    def set_encodings(self, encs):
        self.send(struct.pack(f">BxH{len(encs)}i", 2, len(encs), *encs))

    def request(self, w, h, incremental):
        self.send(struct.pack(">BBHHHH", 3, 1 if incremental else 0, 0, 0, w, h))

    def key(self, keysym, down):
        self.send(struct.pack(">BBxxI", 4, 1 if down else 0, keysym))

    def pointer(self, mask, x, y):
        self.send(struct.pack(">BBHH", 5, mask, x, y))

    def compact_len(self):
        b = self.u8()
        n = b & 0x7F
        if b & 0x80:
            b = self.u8()
            n |= (b & 0x7F) << 7
            if b & 0x80:
                n |= self.u8() << 14
        return n

    def update(self):
        """One FramebufferUpdate: a list of ("jpeg", w, h, bytes) / ("size", w, h, None)."""
        t = self.u8()
        if t != 0:
            raise RuntimeError(f"server message type {t}, expected FramebufferUpdate")
        self.read(1)
        n = struct.unpack(">H", self.read(2))[0]
        rects = []
        for _ in range(n):
            x, y, w, h, enc = struct.unpack(">HHHHi", self.read(12))
            if enc == T_DESKTOP_SIZE:
                rects.append(("size", w, h, None))
            elif enc == T_TIGHT:
                ctl = self.u8()
                if ctl != 0x90:
                    raise RuntimeError(f"Tight compression control 0x{ctl:02x}, expected 0x90 (JPEG)")
                rects.append(("jpeg", w, h, self.read(self.compact_len())))
            else:
                raise RuntimeError(f"rectangle encoding {enc}, expected Tight or DesktopSize")
        return rects


results = []


def check(ok, what):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'} {what}", flush=True)
    return ok


def keysym_of(k):
    if len(k) == 1:
        return ord(k)
    return int(k, 0)


def run_video(a):
    c = Rfb(a.host, a.port)
    ok, info = c.login(a.password)
    if not check(ok, f"login ({info if not ok else 'ok'})"):
        return None
    w, h, pf, name = info
    print(f"server '{name}', framebuffer {w}x{h}, {pf[0]} bpp", flush=True)
    c.set_encodings([T_TIGHT, T_QUALITY6, T_DESKTOP_SIZE])
    c.request(w, h, False)
    frames, sizes, resizes, nbytes, bad = 0, {}, 0, 0, 0
    t0 = time.monotonic()
    first = True
    input_done = False
    while time.monotonic() - t0 < a.seconds:
        for kind, rw, rh, data in c.update():
            if kind == "size":
                resizes += 1
                w, h = rw, rh
                continue
            if (rw, rh) != (w, h):
                bad += 1
                print(f"  rectangle {rw}x{rh} on a {w}x{h} framebuffer", flush=True)
            try:
                im = Image.open(io.BytesIO(data))
                im.load()
                if im.size != (rw, rh):
                    bad += 1
                    print(f"  JPEG is {im.size}, rectangle {rw}x{rh}", flush=True)
            except Exception as e:
                bad += 1
                print(f"  JPEG does not decode: {e}", flush=True)
            frames += 1
            nbytes += len(data)
            sizes[(rw, rh)] = sizes.get((rw, rh), 0) + 1
        if first:
            check(frames >= 1 or resizes >= 1, "the full update request is answered")
            first = False
        if not input_done and frames >= 2:
            input_done = True
            if a.key:
                ks = keysym_of(a.key)
                c.key(ks, True)
                c.key(ks, False)
                print(f"sent key tap: keysym 0x{ks:x}", flush=True)
            if a.click:
                c.pointer(0, w // 2, h // 2)
                c.pointer(1, w // 2, h // 2)
                c.pointer(0, w // 2, h // 2)
                print(f"sent left click at {w // 2},{h // 2}", flush=True)
        c.request(w, h, True)
    dt = time.monotonic() - t0
    c.close()
    sz = ", ".join(f"{k[0]}x{k[1]}: {v}" for k, v in sizes.items())
    print(f"frames {frames} in {dt:.1f} s ({frames / dt:.1f} fps), {nbytes * 8 / dt / 1000:.0f} kbit/s, "
          f"sizes [{sz}], resizes {resizes}", flush=True)
    check(frames > 0 and bad == 0, f"{frames} Tight JPEG frames decode at their rectangle's size ({bad} bad)")
    return c


def run_wrong_password(a):
    c = Rfb(a.host, a.port)
    ok, info = c.login(a.password + "x" if len(a.password) < 8 else "not-" + a.password)
    c.close()
    check(not ok and "password" in str(info), f"a wrong password is refused ({info if not ok else 'accepted!'})")


def run_no_tight(a):
    c = Rfb(a.host, a.port)
    ok, info = c.login(a.password)
    if not check(ok, f"login for the no-Tight check ({info if not ok else 'ok'})"):
        return
    w, h = info[0], info[1]
    c.set_encodings([T_RAW, T_QUALITY6])
    try:
        c.request(w, h, False)
        c.update()
        check(False, "a client without Tight is disconnected (it got an update)")
    except (Closed, ConnectionError, OSError) as e:
        check(True, f"a client without Tight is disconnected without a frame ({e})")
    c.close()


def run_busy(a):
    first = Rfb(a.host, a.port)
    ok, info = first.login(a.password)
    if not check(ok, f"login for the busy check ({info if not ok else 'ok'})"):
        return
    second = Rfb(a.host, a.port)
    try:
        types, reason = second.version()
        check(types is None and "another" in reason, f"a second client is refused ({reason or types})")
    except (Closed, ConnectionError) as e:
        check(False, f"a second client is refused with a reason ({e})")
    second.close()
    first.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("host")
    ap.add_argument("--port", type=int, default=5900)
    ap.add_argument("--password", required=True)
    ap.add_argument("--seconds", type=float, default=10)
    ap.add_argument("--key")
    ap.add_argument("--click", action="store_true")
    ap.add_argument("--wrong-password", action="store_true")
    ap.add_argument("--no-tight", action="store_true")
    ap.add_argument("--busy", action="store_true")
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    if a.all:
        a.key = a.key or "a"
        a.click = a.wrong_password = a.no_tight = a.busy = True
    try:
        run_video(a)
        time.sleep(2)                       # the server frees its one client slot (up to 1 s)
        if a.busy:
            run_busy(a)
            time.sleep(2)
        if a.no_tight:
            run_no_tight(a)
            time.sleep(2)
        if a.wrong_password:
            run_wrong_password(a)
    except (OSError, Closed, RuntimeError) as e:
        check(False, f"{type(e).__name__}: {e}")
    print(f"{sum(results)}/{len(results)} checks passed", flush=True)
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
