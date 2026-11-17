#!/usr/bin/env python3
"""Mock Sentinel KVM device: implements docs/kvm/protocol.md without hardware.

    python3 tools/kvm_mock.py [--host 127.0.0.1] [--port 8080] [--password test1234] [--fps 10]

Serves apps/kvm/web/index.html at / (gzip-encoded, read on every request so edits show
without a restart) and cycles apps/kvm/assets/test{1,2,3}.jpg as the video source.

stdout carries one JSON line per received input message (key/abs/rel/type/keys/release/consumer/
system), exactly as received. Everything else is logged to stderr.

Settings and actions (protocol.md "Settings and actions"): GET/POST /api/settings keep the values in
memory (all-or-nothing validation), POST /api/password changes the mock's password and ends every
other session (and closes their WebSockets), POST /api/action records {"t":"action","a":...} in
the events list. "wol" also records the magic packet it would send, as hex, under "packet", and prints
it (a line {"t":"action","a":"wol","mac":...,"packet":"ffff..."}) on stdout like the input messages; with
no MAC (no wol_mac setting, none in the body) it answers 409 and records nothing. The jiggle setting is
kept and reported in /api/status; the mock has no pointer to nudge. launcher/restart/usb_console close every WebSocket, forget all sessions and make
every non-/mock request answer 503 for 5 s, like a device that went away.

Mock-only endpoints (no auth):
    GET  /mock/events   {"events": [...input messages in arrival order...],
                         "internal": [...things the mock did on its own, e.g. liveness releases...]}
    POST /mock/clear    forget both lists

Flow control note: an `ack` with sequence N is read as cumulative (it clears N and every
older outstanding frame), as protocol.md says.

H.264: at startup ffmpeg encodes the three test cards (2 s each, one GOP each) into a looping
1280x720 Constrained Baseline stream, split into Annex B access units. A client that sends
{"t":"video","codec":"h264"} gets them as format 2 (key) / 3, in order, window 4. When its window
is full the mock skips and, as soon as there is room again, restarts the loop from its key frame
(the stand-in for "ask the encoder for a key frame at once"). Sequence numbers stay the source's.
Without ffmpeg the mock runs JPEG-only and answers codec "h264" with an error message.

VNC (--vnc-port N, off by default): the firmware's RFB server (apps/kvm/main/vnc.c) as far as a
client can tell: RFB 3.8 (3.7 and 3.3 too), VNC Authentication with the password's first 8
characters, failures counted in the same lockout as the web login, one client at a time (a second
is refused with a reason), Tight and a JPEG quality level required, every frame one Tight JPEG
rectangle, DesktopSize before a frame of another size (or a close without it). Input is printed
and recorded as {"t":"vnc_key","keysym":K,"d":B} and {"t":"vnc_ptr","mask":M,"x":X,"y":Y}.
--resize alternates the video between 1280x720 and 640x360 every 2 s, to exercise DesktopSize.
Tools: tools/vnc_test.py, or any VNC viewer.
"""
import argparse
import asyncio
import gzip
import io
import json
import os
import re
import secrets
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

from aiohttp import WSMsgType, web

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "apps/kvm/web/index.html"
ASSETS = [ROOT / f"apps/kvm/assets/test{i}.jpg" for i in (1, 2, 3)]

SESSION_IDLE_S = 24 * 3600
MAX_SESSIONS = 8
LOGIN_FAILS = 5
LOGIN_WINDOW_S = 60
MAX_UNACKED = 2
JPEG_INFLIGHT_MAX = 64 * 1024   # a second JPEG frame only while less than this is unacknowledged
MAX_UNACKED_H264 = 4
SILENT_RELEASE_S = 5
SILENT_CLOSE_S = 15
OUTAGE_S = 5
SETTING_RANGES = {"h264_kbps": (200, 20000), "h264_fps": (5, 60), "h264_gop_s": (1, 10),
                  "h264_max_w": (320, 1920), "cap_w": (320, 3840), "cap_h": (240, 2160),
                  "cap_fps": (5, 60), "bright": (10, 100)}
DEFAULT_SETTINGS = {"h264_kbps": 2000, "h264_fps": 30, "h264_gop_s": 4, "h264_max_w": 1920,
                    "cap_w": 1920, "cap_h": 1080, "cap_fps": 30, "usb_boot": "hid", "bright": 70,
                    "jiggle": 0, "wol_mac": "", "vnc_port": 0, "local_touch": "direct"}
JIGGLE_RANGE = (10, 3600)   # seconds of quiet before a nudge; 0 = off
ACTIONS = ("launcher", "restart", "usb_hid", "usb_console", "local_on", "local_off", "wol")
KEYS_MAX = 4096    # steps per "keys" message (KVM_KEYS_MAX in usb_dev.h)
INPUT_TYPES = {"key", "abs", "rel", "type", "keys", "release", "consumer", "system"}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def jpeg_size(data):
    """Width/height from the first SOFn marker."""
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        m = data[i + 1]
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7 or m == 0xFF:
            i += 2 if m != 0xFF else 1
            continue
        if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    raise ValueError("no SOF marker")


def split_annexb(data):
    """Annex B byte stream -> list of access units (bytes). With aud=1 each AU starts with an AUD NAL."""
    starts = []
    i = data.find(b"\x00\x00\x01")
    while i >= 0:
        starts.append(i - 1 if i > 0 and data[i - 1] == 0 else i)
        i = data.find(b"\x00\x00\x01", i + 3)
    aus, cur = [], None
    for k, st in enumerate(starts):
        end = starts[k + 1] if k + 1 < len(starts) else len(data)
        nal_hdr = data[data.find(b"\x01", st, st + 4) + 1]
        if (nal_hdr & 0x1F) == 9:        # AUD: a new access unit begins
            if cur is not None:
                aus.append(bytes(cur))
            cur = bytearray()
        if cur is not None:
            cur += data[st:end]
    if cur:
        aus.append(bytes(cur))
    return aus


def nal_types(au):
    out, i = [], au.find(b"\x00\x00\x01")
    while i >= 0 and i + 3 < len(au):
        out.append(au[i + 3] & 0x1F)
        i = au.find(b"\x00\x00\x01", i + 3)
    return out


def encode_h264(ffmpeg, fps):
    """Encode the test cards with ffmpeg. Returns [(is_key, au_bytes)] or raises."""
    gop = max(1, round(2 * fps))
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"]
    for a in ASSETS:
        cmd += ["-loop", "1", "-framerate", str(fps), "-t", "2", "-i", str(a)]
    cmd += ["-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0,scale=1280:720,format=yuv420p",
            "-r", str(fps), "-c:v", "libx264", "-profile:v", "baseline", "-level", "3.1", "-bf", "0",
            "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0", "-preset", "veryfast",
            "-x264-params", "aud=1:repeat-headers=1", "-f", "h264", "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=120)
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError(r.stderr.decode(errors="replace").strip() or f"ffmpeg exit {r.returncode}")
    aus = split_annexb(r.stdout)
    out = [(5 in nal_types(a), a) for a in aus]
    if not out or not out[0][0]:
        raise RuntimeError("encoded stream does not start with a key frame")
    return out


def normalise_mac(s):
    """aa:bb:cc:dd:ee:ff or aa-bb-cc-dd-ee-ff (either case, one separator kind) -> lower case with
    colons, else None. The same rule as wol_parse_mac() in the firmware."""
    m = isinstance(s, str) and re.fullmatch(r"[0-9a-fA-F]{2}([:-])(?:[0-9a-fA-F]{2}\1){4}[0-9a-fA-F]{2}", s)
    return s.replace("-", ":").lower() if m else None


def magic_packet(mac):
    return b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16


def settings_error(d):
    """Error text for a bad settings body, else None. Nothing is applied by the caller on an error."""
    if not isinstance(d, dict):
        return "body must be a JSON object"
    for k, v in d.items():
        if k == "usb_boot":
            if v not in ("hid", "console"):
                return "usb_boot must be hid or console"
        elif k == "jiggle":
            if not (is_int(v, 0, 0) or is_int(v, *JIGGLE_RANGE)):
                return f"jiggle must be 0 or {JIGGLE_RANGE[0]}-{JIGGLE_RANGE[1]}"
        elif k == "wol_mac":
            if v != "" and normalise_mac(v) is None:
                return "wol_mac must be a MAC address like aa:bb:cc:dd:ee:ff, or empty"
        elif k == "vnc_port":
            if not (is_int(v, 0, 0) or is_int(v, 1, 65535)):
                return "vnc_port must be 0 or 1-65535"
        elif k == "local_touch":
            if v not in ("direct", "trackpad"):
                return "local_touch must be direct or trackpad"
        elif k in SETTING_RANGES:
            lo, hi = SETTING_RANGES[k]
            if not is_int(v, lo, hi):
                return f"{k} must be an integer from {lo} to {hi}"
        else:
            return f"unknown setting: {k}"
    return None


def is_int(v, lo, hi):
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def validate(m):
    """Return an error string for a malformed input message, else None."""
    t = m["t"]
    if t == "key":
        if not (is_int(m.get("u"), 0, 255) and isinstance(m.get("d"), bool)):
            return "key needs u (0-255) and d (bool)"
    elif t == "abs":
        if not (is_int(m.get("x"), 0, 32767) and is_int(m.get("y"), 0, 32767)):
            return "abs x/y out of range 0..32767"
    elif t == "rel":
        if not (is_int(m.get("dx"), -32767, 32767) and is_int(m.get("dy"), -32767, 32767)):
            return "rel dx/dy out of range"
    if t in ("abs", "rel"):
        for k, lo, hi in (("b", 0, 31), ("w", -127, 127), ("h", -127, 127)):
            if k in m and not is_int(m[k], lo, hi):
                return f"{t} {k} out of range"
    elif t == "type":
        if not isinstance(m.get("s"), str) or len(m["s"]) > 4096:
            return "type needs s (string, max 4096)"
    elif t == "keys":
        k = m.get("k")
        if not isinstance(k, str) or len(k) % 4 or not 1 <= len(k) // 4 <= KEYS_MAX:
            return f"keys: k must be 4 hex digits per step, 1 to {KEYS_MAX} steps"
        for i in range(0, len(k), 4):
            step = k[i:i + 4]
            if not re.fullmatch(r"[0-9a-fA-F]{4}", step) or not 0x04 <= int(step[:2], 16) <= 0xE7:
                return f"keys: step {i // 4} is not usage 04-e7 and mods 00-ff in hex"
    elif t == "consumer":
        if not is_int(m.get("u"), 0, 0xFFFF):
            return "consumer needs u"
    elif t == "system":
        if m.get("a") not in ("power", "sleep", "wake"):
            return "system a must be power, sleep or wake"
    return None


class Mock:
    def vnc_peer(self):
        """The logged-in VNC client as "ip:port", or "" (status "vnc.client")."""
        w = self.vnc_writer
        p = w.get_extra_info("peername") if w else None
        return f"{p[0]}:{p[1]}" if p else ""

    def __init__(self, args):
        self.password = args.password
        self.fps = args.fps
        self.sessions = {}          # token -> last used (monotonic)
        self.fails = []             # monotonic times of wrong passwords
        self.locked_until = 0.0
        self.clients = set()
        self.events = []
        self.internal = []
        self.h264 = []
        try:
            self.h264 = encode_h264(args.ffmpeg, self.fps)
            keys = sum(1 for k, _ in self.h264 if k)
            log(f"H.264: {len(self.h264)} access units, {keys} key frames, "
                f"{sum(len(a) for _, a in self.h264) // 1024} KiB per loop")
        except (OSError, RuntimeError, subprocess.SubprocessError) as e:
            log(f"H.264 disabled, running JPEG-only: {e}")
        self.frames = [p.read_bytes() for p in ASSETS]
        self.sizes = [jpeg_size(f) for f in self.frames]
        self.small = []
        if args.resize:
            from PIL import Image
            for f in self.frames:
                im = Image.open(io.BytesIO(f))
                out = io.BytesIO()
                im.resize((im.width // 2, im.height // 2)).save(out, "JPEG", quality=85)
                self.small.append(out.getvalue())
        self.new_frame = asyncio.Event()
        self.vnc_busy = False
        self.vnc_writer = None          # the logged-in VNC client's stream, to drop it
        self.vnc_port_live = getattr(args, "vnc_port", 0) or 0     # what status reports, as the device does
        self.seq = 0
        self.latest = None          # (seq, jpeg, w, h, capture_ms)
        self.sent = []              # (monotonic, bytes) over the last 3 s, for kbps
        self.t0 = time.monotonic()
        self.leds = {"num": False, "caps": False, "scroll": False}
        self.settings = dict(DEFAULT_SETTINGS)
        self.usb_mode = "hid"
        self.local = False
        self.down_until = 0.0

    # -- sessions ------------------------------------------------------------
    def session_ok(self, request):
        tok = request.cookies.get("skvm")
        now = time.monotonic()
        last = self.sessions.get(tok)
        if last is None:
            return False
        if now - last > SESSION_IDLE_S:
            del self.sessions[tok]
            return False
        self.sessions[tok] = now
        return True

    # -- status --------------------------------------------------------------
    def video_status(self):
        now = time.monotonic()
        self.sent = [(t, n) for t, n in self.sent if now - t < 3]
        kbps = sum(n for _, n in self.sent) * 8 / 1000 / 3 if self.sent else 0
        w, h = self.sizes[self.seq % len(self.sizes)]
        return {"source": "test", "w": w, "h": h, "fps": round(self.fps, 1),
                "kbps": int(kbps), "device": "mock test cards", "issue": ""}

    def usb_status(self):
        return {"mode": self.usb_mode, "attached": True, "suspended": False, "leds": dict(self.leds)}

    def status(self):
        return {"app": "Sentinel KVM (mock)", "version": "mock", "host": "sentinel-kvm-mock",
                "uptime_s": int(time.monotonic() - self.t0),
                "video": self.video_status(), "usb": self.usb_status(),
                "wifi": {"ssid": "mock-net", "rssi": -48, "ip": "127.0.0.1"},
                "net": {"if": "wifi", "mode": "auto", "ip": "127.0.0.1"},
                "eth": {"state": "none", "ip": "", "mbps": 0, "adapter": ""},
                "clients": len(self.clients), "local": self.local, "jiggle": self.settings["jiggle"],
                "vnc": {"port": self.vnc_port_live, "client": self.vnc_peer()}}

    def login_failed(self):
        now = time.monotonic()
        self.fails = [t for t in self.fails if now - t < LOGIN_WINDOW_S] + [now]
        if len(self.fails) >= LOGIN_FAILS:
            self.locked_until = now + 60
            self.fails = []
            log("five wrong passwords in a minute: logins blocked for a minute")

    # -- recording -----------------------------------------------------------
    def record(self, m):
        self.events.append(m)
        print(json.dumps(m, separators=(",", ":")), flush=True)
        if m["t"] == "key" and m.get("d") is True and m.get("u") in (0x39, 0x53, 0x47):
            name = {0x39: "caps", 0x53: "num", 0x47: "scroll"}[m["u"]]
            self.leds[name] = not self.leds[name]


class Client:
    def __init__(self, ws):
        self.ws = ws
        self.token = None
        self.lock = asyncio.Lock()
        self.video = True
        self.codec = "jpeg"
        self.pos = 0                # H.264: next access unit of the loop
        self.skipping = True        # H.264: waiting to restart at a key frame
        self.unacked = []
        self.unacked_len = []       # (seq, payload bytes) of the unacknowledged frames
        self.last_rx = time.monotonic()
        self.released = False

    async def send_json(self, obj):
        async with self.lock:
            await self.ws.send_str(json.dumps(obj, separators=(",", ":")))

    async def send_bytes(self, data):
        async with self.lock:
            await self.ws.send_bytes(data)


def json_resp(obj, status=200, **kw):
    return web.json_response(obj, status=status, **kw)


def need_login():
    return json_resp({"ok": False, "error": "login required"}, 401)


# -- handlers ----------------------------------------------------------------
async def h_index(request):
    try:
        body = INDEX.read_bytes()
    except OSError:
        return web.Response(status=404, text=f"{INDEX} not found\n")
    return web.Response(body=gzip.compress(body, 6), content_type="text/html", charset="utf-8",
                        headers={"Content-Encoding": "gzip", "Cache-Control": "no-store"})


async def h_login(request):
    m = request.app["mock"]
    now = time.monotonic()
    if now < m.locked_until:
        return json_resp({"ok": False, "error": "too many attempts"}, 429,
                         headers={"Retry-After": str(int(m.locked_until - now) + 1)})
    try:
        pw = (await request.json()).get("password")
    except Exception:
        pw = None
    if not isinstance(pw, str) or not secrets.compare_digest(pw.encode(), m.password.encode()):
        m.login_failed()
        return json_resp({"ok": False, "error": "wrong password"}, 401)
    m.fails = []
    while len(m.sessions) >= MAX_SESSIONS:
        del m.sessions[min(m.sessions, key=m.sessions.get)]
    tok = secrets.token_hex(16)
    m.sessions[tok] = now
    resp = json_resp({"ok": True})
    resp.set_cookie("skvm", tok, path="/", httponly=True, samesite="Strict")
    return resp


async def h_logout(request):
    # Mock reading: logout works with or without a session and always answers 200.
    tok = request.cookies.get("skvm")
    request.app["mock"].sessions.pop(tok, None)
    resp = json_resp({"ok": True})
    resp.del_cookie("skvm", path="/")
    return resp


async def h_status(request):
    m = request.app["mock"]
    if not m.session_ok(request):
        return need_login()
    return json_resp(m.status())


async def h_snapshot(request):
    m = request.app["mock"]
    if not m.session_ok(request):
        return need_login()
    if m.latest is None:
        return web.Response(status=503, text="no frame yet\n")
    return web.Response(body=m.latest[1], content_type="image/jpeg")


async def h_stream(request):
    m = request.app["mock"]
    if not m.session_ok(request):
        return need_login()
    resp = web.StreamResponse(headers={
        "Content-Type": "multipart/x-mixed-replace; boundary=frame",
        "Cache-Control": "no-store"})
    await resp.prepare(request)
    last = -1
    try:
        # Each part's closing delimiter goes out with its JPEG, as the firmware does: a part
        # ends only where the next delimiter starts.
        await resp.write(b"--frame\r\n")
        while True:
            lat = m.latest
            if lat is not None and lat[0] != last:
                last = lat[0]
                await resp.write(b"Content-Type: image/jpeg\r\nContent-Length: "
                                 + str(len(lat[1])).encode() + b"\r\n\r\n" + lat[1] + b"\r\n--frame\r\n")
            await asyncio.sleep(0.5 / m.fps)
    except (ConnectionResetError, asyncio.CancelledError, RuntimeError):
        pass
    return resp


async def h_ws(request):
    m = request.app["mock"]
    if not m.session_ok(request):
        return need_login()
    origin = request.headers.get("Origin")
    host = request.headers.get("Host")
    if not origin or "://" not in origin or origin.split("://", 1)[1].rstrip("/") != host:
        return json_resp({"ok": False, "error": "bad origin"}, 403)

    ws = web.WebSocketResponse(max_msg_size=64 * 1024)
    await ws.prepare(request)
    c = Client(ws)
    c.token = request.cookies.get("skvm")
    m.clients.add(c)
    log(f"ws connect ({len(m.clients)} clients)")
    watchdog = asyncio.create_task(watch(m, c))
    try:
        await c.send_json({"t": "hello", "version": "mock", "video": m.video_status(),
                           "usb": m.usb_status()})
        async for msg in ws:
            c.last_rx = time.monotonic()
            c.released = False
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                d = json.loads(msg.data)
            except ValueError:
                continue
            if not isinstance(d, dict) or not isinstance(d.get("t"), str):
                continue
            await on_message(m, c, d)
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    finally:
        watchdog.cancel()
        m.clients.discard(c)
        log(f"ws gone ({len(m.clients)} clients)")
    return ws


async def on_message(m, c, d):
    t = d["t"]
    if t == "ping":
        await c.send_json({"t": "pong", "id": d.get("id")})
    elif t == "ack":
        seq = d.get("seq")
        if is_int(seq, 0, 0xFFFFFFFF):
            c.unacked = [s for s in c.unacked if s > seq]
            c.unacked_len = [(s, n) for s, n in c.unacked_len if s > seq]
    elif t == "video":
        if "on" in d:
            c.video = bool(d["on"])
        codec = d.get("codec")
        if codec is not None:
            if codec == "jpeg" or (codec == "h264" and m.h264):
                c.codec = codec
            else:
                await c.send_json({"t": "error", "msg": "codec not available: " + str(codec)})
        c.unacked = []
        c.unacked_len = []
        c.pos = 0
        c.skipping = True       # H.264 restarts at a key frame
    elif t in INPUT_TYPES:
        m.record(d)          # log everything received, valid or not
        err = validate(d)
        if err:
            await c.send_json({"t": "error", "msg": err})
        elif t == "keys":
            m.internal.append({"t": "typed", "steps": len(d["k"]) // 4})   # what the device would now type


async def watch(m, c):
    """Liveness: release everything after 5 s of silence, close after 15 s."""
    while True:
        await asyncio.sleep(0.5)
        idle = time.monotonic() - c.last_rx
        if idle > SILENT_CLOSE_S:
            log("closing silent client")
            await c.ws.close()
            return
        if idle > SILENT_RELEASE_S and not c.released:
            c.released = True
            m.internal.append({"t": "auto_release", "idle_s": round(idle, 1)})
            log("silent client: releasing all keys and buttons")


async def video_task(app):
    m = app["mock"]
    period = 1.0 / m.fps
    nxt = time.monotonic()
    try:
        while True:
            m.seq += 1
            i = m.seq % len(m.frames)
            w, h = m.sizes[i]
            jpeg = m.frames[i]
            if m.small and int(m.seq / (2 * m.fps)) % 2:
                jpeg = m.small[i]
                w, h = jpeg_size(jpeg)
            cap_ms = int((time.monotonic() - m.t0) * 1000) & 0xFFFFFFFF
            m.latest = (m.seq, jpeg, w, h, cap_ms)
            m.new_frame.set()
            m.new_frame = asyncio.Event()
            pkt = struct.pack("<BBHHHII", 1, 1, w, h, 0, m.seq, cap_ms) + jpeg
            for c in list(m.clients):
                if not c.video:
                    continue
                out = None
                if c.codec == "h264":
                    if c.skipping and len(c.unacked) < MAX_UNACKED_H264:
                        c.pos, c.skipping = 0, False     # restart at the loop's key frame
                    if not c.skipping and len(c.unacked) >= MAX_UNACKED_H264:
                        c.skipping = True                 # too slow: skip until a key frame
                    if not c.skipping:
                        key, au = m.h264[c.pos]
                        c.pos = (c.pos + 1) % len(m.h264)
                        out = struct.pack("<BBHHHII", 1, 2 if key else 3, 1280, 720, 0, m.seq, cap_ms) + au
                elif len(c.unacked) < MAX_UNACKED and sum(n for _, n in c.unacked_len) < JPEG_INFLIGHT_MAX:
                    out = pkt
                if out is not None:
                    c.unacked.append(m.seq)
                    c.unacked_len.append((m.seq, len(out) - 16))
                    m.sent.append((time.monotonic(), len(out)))
                    try:
                        await asyncio.wait_for(c.send_bytes(out), 2)
                    except Exception:
                        c.skipping = True
            nxt += period
            await asyncio.sleep(max(0, nxt - time.monotonic()))
    except asyncio.CancelledError:
        pass


async def status_task(app):
    m = app["mock"]
    try:
        while True:
            await asyncio.sleep(1)
            msg = dict(m.status(), t="status")
            for c in list(m.clients):
                try:
                    await asyncio.wait_for(c.send_json(msg), 2)
                except Exception:
                    pass
    except asyncio.CancelledError:
        pass


async def start_tasks(app):
    app["tasks"] = [asyncio.create_task(video_task(app)), asyncio.create_task(status_task(app))]


async def stop_tasks(app):
    for t in app["tasks"]:
        t.cancel()
    await asyncio.gather(*app["tasks"], return_exceptions=True)


async def read_json(request):
    try:
        return await request.json()
    except Exception:
        return None


async def h_settings_get(request):
    m = request.app["mock"]
    if not m.session_ok(request):
        return need_login()
    return json_resp(m.settings)


async def h_settings_post(request):
    m = request.app["mock"]
    if not m.session_ok(request):
        return need_login()
    d = await read_json(request)
    err = settings_error(d)
    if err:
        return json_resp({"ok": False, "error": err}, 400)
    m.settings.update(d)
    if d.get("wol_mac"):
        m.settings["wol_mac"] = normalise_mac(d["wol_mac"])      # stored normalised, as the device does
    return json_resp({"ok": True})


async def h_password(request):
    m = request.app["mock"]
    if not m.session_ok(request):
        return need_login()
    d = await read_json(request)
    if not isinstance(d, dict) or not isinstance(d.get("old"), str) or not isinstance(d.get("new"), str):
        return json_resp({"ok": False, "error": "need old and new"}, 400)
    # Mock reading: a malformed or too-short new password is 400 before the current one is checked.
    if not 6 <= len(d["new"]) <= 64:
        return json_resp({"ok": False, "error": "new password must be 6-64 characters"}, 400)
    # One lockout for the web login, this check and VNC, as the firmware's auth_guard.c.
    if time.monotonic() < m.locked_until:
        return json_resp({"ok": False, "error": "too many attempts"}, 429)
    if not secrets.compare_digest(d["old"].encode(), m.password.encode()):
        m.login_failed()
        await asyncio.sleep(0.5)
        return json_resp({"ok": False, "error": "wrong password"}, 403)
    m.password = d["new"]
    if m.vnc_writer is not None:
        log("app password changed: VNC client dropped")
        m.vnc_writer.transport.abort()
    mine = request.cookies.get("skvm")
    for tok in [t for t in m.sessions if t != mine]:
        del m.sessions[tok]
    for c in list(m.clients):
        if c.token != mine:
            asyncio.create_task(c.ws.close())
    return json_resp({"ok": True})


async def h_action(request):
    m = request.app["mock"]
    if not m.session_ok(request):
        return need_login()
    d = await read_json(request)
    a = d.get("a") if isinstance(d, dict) else None
    if a not in ACTIONS:
        return json_resp({"ok": False, "error": "unknown action"}, 400)
    if a == "wol":
        given = d.get("mac") or None        # absent or "": the setting
        if given is not None and normalise_mac(given) is None:
            return json_resp({"ok": False, "error": "that is not a MAC address (aa:bb:cc:dd:ee:ff)"}, 400)
        mac = normalise_mac(given) if given is not None else m.settings["wol_mac"]
        if not mac:
            return json_resp({"ok": False, "error": "no MAC address: set wol_mac (Settings) or give one"}, 409)
        m.record({"t": "action", "a": "wol", "mac": mac, "packet": magic_packet(mac).hex()})
        return json_resp({"ok": True})
    m.record({"t": "action", "a": a})
    if a == "usb_hid":
        m.usb_mode = "hid"
    elif a in ("local_on", "local_off"):
        m.local = a == "local_on"
    else:
        if a == "usb_console":
            m.usb_mode = "console"
        m.down_until = time.monotonic() + OUTAGE_S
        asyncio.create_task(outage(m))
    return json_resp({"ok": True})


async def outage(m):
    """The device went away: drop every WebSocket and forget the sessions (they live in RAM)."""
    await asyncio.sleep(0.2)             # let the 200 reach the client first
    m.sessions.clear()
    for c in list(m.clients):
        await c.ws.close()


@web.middleware
async def outage_mw(request, handler):
    m = request.app["mock"]
    if time.monotonic() < m.down_until and not request.path.startswith("/mock/"):
        return web.Response(status=503, text="device restarting\n")
    return await handler(request)


async def h_events(request):
    m = request.app["mock"]
    return json_resp({"events": m.events, "internal": m.internal})


async def h_clear(request):
    m = request.app["mock"]
    m.events.clear()
    m.internal.clear()
    return json_resp({"ok": True})


# ---------------------------------------------------------------- VNC (vnc.c's behaviour)

VNC_ENC_MAX = 64
VNC_MSG_LEN = {0: 19, 2: 3, 3: 9, 4: 7, 5: 5, 6: 7}
VNC_CUT_MAX = 1024 * 1024


def vnc_des(password, challenge):
    """VNC Authentication: DES-ECB under the first 8 password bytes, each bit-reversed."""
    from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
    from cryptography.hazmat.primitives.ciphers import Cipher, modes
    key = bytes(int(f"{b:08b}"[::-1], 2) for b in password.encode()[:8].ljust(8, b"\0"))
    return Cipher(TripleDES(key * 3), modes.ECB()).encryptor().update(challenge)


def vnc_minor(v):
    if len(v) != 12 or not v.startswith(b"RFB 003.") or v[11:] != b"\n" or not v[8:11].isdigit():
        return -1
    n = int(v[8:11])
    return 8 if n >= 8 else 7 if n == 7 else 3


def vnc_reason(head, text):
    t = text.encode()
    return head + struct.pack(">I", len(t)) + t


def tight_len(n):
    if n < 0x80:
        return bytes([n])
    if n < 0x4000:
        return bytes([0x80 | (n & 0x7F), n >> 7])
    return bytes([0x80 | (n & 0x7F), 0x80 | ((n >> 7) & 0x7F), n >> 14])


async def vnc_client(m, reader, writer):
    peer = writer.get_extra_info("peername")
    rd = lambda n: asyncio.wait_for(reader.readexactly(n), 10)
    authed = took = False
    try:
        writer.write(b"RFB 003.008\n")
        minor = vnc_minor(await rd(12))
        if minor < 0:
            log(f"vnc {peer}: not an RFB client")
            return
        if m.vnc_busy:
            log(f"vnc {peer}: refused, another client is connected")
            writer.write(vnc_reason(b"\0" if minor >= 7 else b"\0\0\0\0", "another VNC client is connected"))
            return
        m.vnc_busy = took = True
        authed = await vnc_auth(m, reader, writer, minor, rd, peer)
        if authed:
            m.vnc_writer = writer
            await vnc_session(m, reader, writer, rd, peer)
    except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError) as e:
        log(f"vnc {peer}: {type(e).__name__}")
    finally:
        if authed:
            m.internal.append({"t": "vnc_release"})     # the firmware releases every key and button
        if took:
            m.vnc_busy = False
            m.vnc_writer = None
        writer.close()


async def vnc_auth(m, reader, writer, minor, rd, peer):
    """True once the client is in."""
    if minor >= 7:
        writer.write(b"\x01\x02")
        if (await rd(1))[0] != 2:
            writer.write(vnc_reason(b"\0\0\0\1", "only VNC Authentication (type 2) is offered")
                         if minor >= 8 else b"\0\0\0\1")
            return False
    else:
        writer.write(b"\0\0\0\x02")
    challenge = os.urandom(16)
    writer.write(challenge)
    resp = await rd(16)
    if time.monotonic() < m.locked_until:
        reason = "too many wrong passwords: try again in a minute"
    elif not secrets.compare_digest(resp, vnc_des(m.password, challenge)):
        m.login_failed()
        await asyncio.sleep(0.5)
        reason = "wrong password"
    else:
        m.fails = []
        writer.write(b"\0\0\0\0")
        await rd(1)                     # ClientInit
        return True
    log(f"vnc {peer}: {reason}")
    writer.write(vnc_reason(b"\0\0\0\1", reason) if minor >= 8 else b"\0\0\0\1")
    await writer.drain()
    return False


async def vnc_session(m, reader, writer, rd, peer):
    st = {"w": 0, "h": 0, "enc_ok": False, "ds": False, "pending": False, "inc": True, "closing": False,
          "frames": 0, "resizes": 0}
    if m.latest is None:
        await asyncio.sleep(1)
    st["w"], st["h"] = (m.latest[2], m.latest[3]) if m.latest else (1920, 1080)
    name = b"Sentinel KVM (mock)"
    pf = struct.pack(">BBBBHHHBBB3x", 32, 24, 0, 1, 255, 255, 255, 16, 8, 0)
    writer.write(struct.pack(">HH", st["w"], st["h"]) + pf + struct.pack(">I", len(name)) + name)
    log(f"vnc {peer}: connected, {st['w']}x{st['h']}")
    wake = asyncio.Event()
    wtask = asyncio.create_task(vnc_writer(m, writer, st, wake, peer))
    try:
        await vnc_reader(m, reader, rd, st, wake, peer)
    finally:
        st["closing"] = True
        wake.set()
        wtask.cancel()
        await asyncio.gather(wtask, return_exceptions=True)
        log(f"vnc {peer}: disconnected after {st['frames']} frames, {st['resizes']} resizes")


async def vnc_writer(m, writer, st, wake, peer):
    last = 0
    force = False
    try:
        while not st["closing"]:
            if not st["pending"]:
                wake.clear()
                await wake.wait()
                continue
            after = last if st["inc"] and not force else 0
            while m.latest is None or m.latest[0] <= after:
                ev = m.new_frame
                try:
                    await asyncio.wait_for(ev.wait(), 1)
                except asyncio.TimeoutError:
                    pass
                if st["closing"]:
                    return
                after = last if st["inc"] and not force else 0
            seq, jpeg, w, h, _ = m.latest
            if (w, h) != (st["w"], st["h"]):
                if not st["ds"]:
                    log(f"vnc {peer}: the source is now {w}x{h} and the client cannot resize: closing")
                    writer.transport.abort()
                    return
                st["pending"], st["inc"] = False, True
                writer.write(struct.pack(">BxHHHHHi", 0, 1, 0, 0, w, h, -223))
                await writer.drain()
                st["w"], st["h"], force = w, h, True
                st["resizes"] += 1
                continue
            st["pending"], st["inc"] = False, True
            writer.write(struct.pack(">BxHHHHHi", 0, 1, 0, 0, w, h, 7) + b"\x90" + tight_len(len(jpeg)) + jpeg)
            await writer.drain()
            m.sent.append((time.monotonic(), len(jpeg)))
            last, force = seq, False
            st["frames"] += 1
    except (ConnectionError, asyncio.CancelledError):
        pass


async def vnc_reader(m, reader, rd, st, wake, peer):
    while True:
        t = (await asyncio.wait_for(reader.readexactly(1), 600))[0]
        n = VNC_MSG_LEN.get(t)
        if n is None:
            log(f"vnc {peer}: unknown message type {t}: closing")
            return
        b = await rd(n)
        if t == 0:
            if b[3] not in (16, 32) or not b[6]:
                log(f"vnc {peer}: pixel format {b[3]} bpp: JPEG needs 16 or 32 bpp true colour")
                return
        elif t == 2:
            count = struct.unpack(">H", b[1:3])[0]
            raw = await rd(count * 4) if count else b""
            enc = list(struct.unpack(f">{count}i", raw))[:VNC_ENC_MAX]
            quality = [e for e in enc if -32 <= e <= -23]
            if 7 not in enc or not quality:
                log(f"vnc {peer}: the client must offer Tight encoding with a JPEG quality level")
                return
            st["ds"] = -223 in enc
            st["enc_ok"] = True
            log(f"vnc {peer}: encodings {enc}")
        elif t == 3:
            if not st["enc_ok"]:
                log(f"vnc {peer}: update asked for before Tight and a JPEG quality were offered: closing")
                return
            st["inc"] = (st["inc"] if st["pending"] else True) and bool(b[0])
            st["pending"] = True
            wake.set()
        elif t == 4:
            m.record({"t": "vnc_key", "keysym": struct.unpack(">I", b[3:7])[0], "d": bool(b[0])})
        elif t == 5:
            mask, x, y = struct.unpack(">BHH", b)
            m.record({"t": "vnc_ptr", "mask": mask, "x": x, "y": y})
        elif t == 6:
            left = struct.unpack(">I", b[3:7])[0]
            if left > VNC_CUT_MAX:
                log(f"vnc {peer}: clipboard text of {left} bytes: closing")
                return
            while left:
                left -= len(await rd(min(left, 4096)))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--password", default="test1234")
    ap.add_argument("--fps", type=float, default=10.0)
    ap.add_argument("--ffmpeg", default="ffmpeg", help="ffmpeg binary for the H.264 test stream")
    ap.add_argument("--vnc-port", type=int, default=0, help="serve VNC (RFB) on this port; 0 = off")
    ap.add_argument("--resize", action="store_true", help="alternate 1280x720 and 640x360 every 2 s")
    args = ap.parse_args()
    if args.fps <= 0:
        ap.error("--fps must be positive")
    app = web.Application(middlewares=[outage_mw])
    app["mock"] = Mock(args)
    app.add_routes([
        web.get("/", h_index),
        web.post("/api/login", h_login),
        web.post("/api/logout", h_logout),
        web.get("/api/status", h_status),
        web.get("/snapshot.jpg", h_snapshot),
        web.get("/stream.mjpeg", h_stream),
        web.get("/ws", h_ws),
        web.get("/api/settings", h_settings_get),
        web.post("/api/settings", h_settings_post),
        web.post("/api/password", h_password),
        web.post("/api/action", h_action),
        web.get("/mock/events", h_events),
        web.post("/mock/clear", h_clear),
    ])
    app.on_startup.append(start_tasks)
    if args.vnc_port:
        async def start_vnc(app):
            app["vnc"] = await asyncio.start_server(lambda r, w: vnc_client(app["mock"], r, w), args.host,
                                                    args.vnc_port)
            log(f"VNC on {args.host}:{args.vnc_port}")

        async def stop_vnc(app):
            app["vnc"].close()
        app.on_startup.append(start_vnc)
        app.on_cleanup.append(stop_vnc)
    app.on_cleanup.append(stop_tasks)
    log(f"Sentinel KVM mock on http://{args.host}:{args.port}/  password={args.password!r}")
    web.run_app(app, host=args.host, port=args.port, print=None, shutdown_timeout=1)


if __name__ == "__main__":
    main()
