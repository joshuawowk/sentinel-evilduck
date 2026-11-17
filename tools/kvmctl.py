#!/usr/bin/env python3
"""Operate a computer through a Sentinel KVM from the command line (for an AI agent or a person).

  kvmctl.py [--host HOST] [--password PW] COMMAND ...

  status [--json]                       what the KVM sees: video, USB keyboard state, network
  shot FILE                             save the newest frame as a JPEG
  type TEXT [--layout ID]               type text ("-" reads stdin); ID is the target's layout
  key COMBO... [--hold MS]              ctrl+alt+del, enter, f2, shift+tab ...
  click X Y [--button B] [--double]     pointer; X Y are pixels of the frame (or 0..1 with --norm)
  move X Y | drag X1 Y1 X2 Y2 | scroll N [--horizontal]
  wait-change [--timeout S] [--settle S]  wait until the picture changes and stops changing
  power wake|sleep|power | media mute|volup|voldown|play

HOST is a name, an address, HOST:PORT or http://HOST (env SKVM_HOST). The password comes from
--password or the environment variable SKVM_PASSWORD and is never printed; prefer the variable,
since a command line shows up in `ps`. Each command logs in, does one thing, releases every key
and button it may have pressed, logs out and exits. Logging out matters: the KVM keeps 8 sessions
and a ninth login ends the oldest one, which could be a person's browser.

Exit codes: 0 done; 1 wait-change saw no change or no settling before its timeout; 2 error
(wrong password, unreachable, bad arguments, an error message from the KVM); 3 the input was sent
but cannot reach a target (USB-C is not in HID mode, or the target has not attached the keyboard).
"""
import argparse
import asyncio
import io
import json
import os
import re
import signal
import sys
import time
from urllib.parse import urlsplit

import aiohttp

TOOLS = os.path.dirname(os.path.abspath(__file__))

ABS_MAX = 32767           # absolute pointer range, protocol.md
TYPE_CHARS_MAX = 4096     # characters per "type" message
KEYS_STEPS_MAX = 4096     # steps per "keys" message (KVM_KEYS_MAX in usb_dev.c)
PING_S = 1.0              # protocol.md: something at least every 2 s, or held keys are released at 5 s
# No completion signal exists for typing, so a command waits this long per key step. The web
# client's own estimate is 5 ms; double that, since a following screenshot taken too early is worse
# than a wait that is a little long.
TYPE_S_PER_STEP = 0.010
BUTTONS = {"left": 1, "right": 2, "middle": 4, "back": 8, "forward": 16}
CONSUMER = {"mute": 226, "volup": 233, "voldown": 234, "play": 205}
# What the firmware's hk_ascii (apps/kvm/main/hid_keys.c) can type: printable ASCII, Enter, Tab,
# Backspace, Esc. Anything else is silently dropped there, so it is filtered and reported here.
US_TYPEABLE = set(chr(c) for c in range(0x20, 0x7F)) | {"\n", "\t", "\b", "\x1b"}

# Key names: apps/kvm/main/hid_keys.c (hk_by_name, hk_parse_combo), the same table the console's
# `hid key` and `hid combo` use.
NAMES = {
    "enter": 0x28, "return": 0x28, "esc": 0x29, "escape": 0x29, "backspace": 0x2A, "bs": 0x2A,
    "tab": 0x2B, "space": 0x2C, "minus": 0x2D, "equal": 0x2E, "capslock": 0x39, "caps": 0x39,
    "printscreen": 0x46, "prtsc": 0x46, "sysrq": 0x46, "scrolllock": 0x47, "pause": 0x48,
    "insert": 0x49, "ins": 0x49, "home": 0x4A, "pageup": 0x4B, "pgup": 0x4B, "delete": 0x4C,
    "del": 0x4C, "end": 0x4D, "pagedown": 0x4E, "pgdn": 0x4E, "right": 0x4F, "left": 0x50,
    "down": 0x51, "up": 0x52, "numlock": 0x53, "menu": 0x65, "application": 0x65, "power": 0x66,
    "ctrl": 0xE0, "control": 0xE0, "lctrl": 0xE0, "shift": 0xE1, "lshift": 0xE1, "alt": 0xE2,
    "lalt": 0xE2, "option": 0xE2, "gui": 0xE3, "win": 0xE3, "super": 0xE3, "meta": 0xE3,
    "cmd": 0xE3, "lgui": 0xE3, "rctrl": 0xE4, "rightctrl": 0xE4, "rshift": 0xE5,
    "rightshift": 0xE5, "ralt": 0xE6, "rightalt": 0xE6, "altgr": 0xE6, "rgui": 0xE7, "rightgui": 0xE7,
}
# hk_ascii's single-character keys, without the shift a character may need ('a' and 'A' are one key).
ASCII_KEYS = {}
for _i, _c in enumerate("abcdefghijklmnopqrstuvwxyz"):
    ASCII_KEYS[_c] = 0x04 + _i
for _i, _c in enumerate("123456789"):
    ASCII_KEYS[_c] = 0x1E + _i
ASCII_KEYS.update({"0": 0x27, " ": 0x2C, "-": 0x2D, "=": 0x2E, "[": 0x2F, "]": 0x30, "\\": 0x31,
                   ";": 0x33, "'": 0x34, "`": 0x35, ",": 0x36, ".": 0x37, "/": 0x38})
# the shifted characters of the same keys, so that "+" and "?" name a key like the firmware lets them
for _s, _p in zip('!@#$%^&*()_+{}|:"~<>?', "1234567890-=[]\\;'`,./"):
    ASCII_KEYS[_s] = ASCII_KEYS[_p]


class KvmError(Exception):
    """An error to show the user in one line; the process exits with `code`."""

    def __init__(self, msg, code=2):
        super().__init__(msg)
        self.code = code


def err(msg):
    print(msg, file=sys.stderr, flush=True)


# -- pure helpers ------------------------------------------------------------
def base_url(host):
    h = host.strip()
    if "://" not in h:
        h = "http://" + h
    u = urlsplit(h)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise KvmError(f"bad host {host!r}: use a name, an address, HOST:PORT or http://HOST")
    return f"{u.scheme}://{u.netloc}"


def key_by_name(name):
    """HID usage for one key name, like hk_by_name; None if unknown."""
    if not name or len(name) >= 16:
        return None
    if name[0].isdigit() and len(name) > 1:
        try:
            v = int(name, 0)
        except ValueError:
            return None
        return v if 0 < v < 256 else None
    low = name.lower()
    if len(low) == 1:
        return ASCII_KEYS.get(low)
    if low[0] == "f" and low[1:].isdigit():
        f = int(low[1:])
        if 1 <= f <= 12:
            return 0x3A + f - 1
        if 13 <= f <= 24:
            return 0x68 + f - 13
        return None
    return NAMES.get(low)


def parse_combo(combo, max_keys=8):
    """'ctrl+alt+del' -> [0xE0, 0xE2, 0x4C], like hk_parse_combo ('shift++' is Shift and '+')."""
    out, i = [], 0
    while i < len(combo):
        j = combo.find("+", i)
        n = (len(combo) - i) if j < 0 else j - i
        if j >= 0 and n == 0 and j + 1 == len(combo):
            n = 1               # a trailing "+" is the key itself
        part = combo[i:i + n]
        u = key_by_name(part)
        if n == 0 or len(out) >= max_keys or u is None:
            raise KvmError(f"unknown key {part!r} in {combo!r}: use names like ctrl, alt, shift, win, "
                           "enter, esc, tab, del, f1-f24, up, home, a, 5, or a usage number such as 0x28")
        out.append(u)
        i += n
        if i < len(combo) and combo[i] == "+":
            i += 1
    if not out:
        raise KvmError("empty key combination")
    return out


def px_to_abs(v, size):
    """A pixel index of a frame `size` pixels wide/high -> 0..32767, aiming at the pixel's centre."""
    return max(0, min(ABS_MAX, round((v + 0.5) / size * ABS_MAX)))


def norm_to_abs(v):
    return round(v * ABS_MAX)


def usb_warnings(usb):
    """(texts, blocking): why input would not reach a target. blocking = it goes nowhere."""
    out, blocking = [], False
    mode = usb.get("mode")
    if mode != "hid":
        out.append(f"USB-C is not in HID mode (usb.mode={mode!r}): the Tab5 is not this target's keyboard and "
                   "mouse, so this input goes nowhere. Switch it on the Tab5 (Be the keyboard) "
                   'or POST /api/action {"a":"usb_hid"}.')
        blocking = True
    elif not usb.get("attached"):
        out.append("the target has not attached the USB keyboard (usb.attached=false): it is off, still "
                   "starting, or USB-C is not plugged into it. This input goes nowhere.")
        blocking = True
    elif usb.get("suspended"):
        out.append("the target's USB is suspended (it is asleep); input asks it to wake, which may take a moment.")
    return out, blocking


def jpeg_size(data):
    """(width, height) from the first SOFn marker, or None."""
    if data[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        m = data[i + 1]
        if m == 0xFF:
            i += 1
        elif m in (0x01, 0xD8) or 0xD0 <= m <= 0xD7:
            i += 2
        elif 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        else:
            i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return None


def layout_steps(layout, text):
    """(steps, bad chars, number skipped) from the web client's own text -> steps function,
    run under node by tools/check_layouts.py."""
    sys.path.insert(0, TOOLS)
    try:
        import check_layouts
    except Exception as e:  # noqa: BLE001 - missing libxkbcommon, missing file, ...
        raise KvmError(f"--layout {layout} needs tools/check_layouts.py next to kvmctl.py and what it imports "
                       f"({type(e).__name__}: {e})")
    try:
        ids = check_layouts.run_node([{"ids": True}])[0]
        if layout not in ids:
            raise KvmError(f"unknown layout {layout!r}; the client has: {' '.join(ids)}")
        r = check_layouts.run_node([{"layout": layout, "text": text}])[0]
    except FileNotFoundError:
        raise KvmError("--layout needs node (it runs the web client's text-to-keys function); node was not found")
    except (RuntimeError, ValueError, KeyError) as e:
        raise KvmError(f"the web client's layout function failed: {e}")
    return r["steps"], r["bad"], r["nbad"]


# -- the connection ----------------------------------------------------------
class Wire:
    """One /ws connection: a reader, a ping every second, and a release at the end."""

    def __init__(self, ws):
        self.ws = ws
        self.lock = asyncio.Lock()
        self.closed = False
        self.hello = None
        self.errors = []
        self.pongs = set()
        self.hello_ev = asyncio.Event()
        self.reader = asyncio.create_task(self._read())
        self.pinger = None
        self.ping_id = 0

    async def _read(self):
        try:
            async for msg in self.ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue            # video frames: asked to stop, a few may still arrive
                try:
                    d = json.loads(msg.data)
                except ValueError:
                    continue
                t = d.get("t") if isinstance(d, dict) else None
                if t == "hello":
                    self.hello = d
                    self.hello_ev.set()
                elif t == "pong":
                    self.pongs.add(d.get("id"))
                elif t == "error":
                    self.errors.append(str(d.get("msg", "")))
        except (aiohttp.ClientError, asyncio.CancelledError, ConnectionError):
            pass
        finally:
            self.closed = True
            self.hello_ev.set()

    async def _ping_loop(self):
        while not self.closed:
            await asyncio.sleep(PING_S)
            self.ping_id += 1
            try:
                await self._send({"t": "ping", "id": self.ping_id})
            except KvmError:
                return

    async def _send(self, obj):
        if self.closed or self.ws.closed:
            raise KvmError("the KVM closed the connection (it restarted, or this session ended)")
        try:
            async with self.lock:
                await self.ws.send_str(json.dumps(obj, separators=(",", ":")))
        except (aiohttp.ClientError, ConnectionError, RuntimeError):
            self.closed = True
            raise KvmError("lost the connection to the KVM while sending")

    send = _send

    async def sleep(self, seconds):
        """Sleep while the ping task keeps the connection alive; fail early if it drops."""
        end = time.monotonic() + seconds
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return
            if self.closed:
                raise KvmError("the KVM closed the connection (it restarted, or this session ended)")
            await asyncio.sleep(min(left, 0.1))

    async def start(self):
        try:
            await asyncio.wait_for(self.hello_ev.wait(), 5)
        except asyncio.TimeoutError:
            pass
        if not self.hello:
            raise KvmError("the KVM's WebSocket did not say hello")
        # Frames would only fill the Wi-Fi uplink and delay our replies behind 150 KB images.
        await self._send({"t": "video", "on": False})
        self.pinger = asyncio.create_task(self._ping_loop())

    async def finish(self):
        """Release everything, wait until the KVM has read that, close."""
        try:
            if not self.closed:
                await self._send({"t": "release"})
                self.ping_id += 1
                bid = self.ping_id
                await self._send({"t": "ping", "id": bid})
                end = time.monotonic() + 5
                while bid not in self.pongs and not self.closed and time.monotonic() < end:
                    await asyncio.sleep(0.02)
        except (KvmError, asyncio.CancelledError):
            pass
        finally:
            if self.pinger:
                self.pinger.cancel()
            try:
                await asyncio.wait_for(self.ws.close(), 3)
            except Exception:  # noqa: BLE001 - closing a dead socket
                pass
            self.reader.cancel()


class Kvm:
    """A logged-in HTTP session; leaving it logs out."""

    def __init__(self, args):
        host = args.host or os.environ.get("SKVM_HOST")
        if not host:
            raise KvmError("no KVM address: give --host HOST or set SKVM_HOST")
        self.password = args.password if args.password is not None else os.environ.get("SKVM_PASSWORD")
        if not self.password:
            raise KvmError("no password: set SKVM_PASSWORD (or give --password; a command line shows in ps)")
        self.base = base_url(host)
        self.host = urlsplit(self.base).netloc
        self.http = None

    async def __aenter__(self):
        # unsafe=True: the default jar refuses cookies from IP-address hosts.
        self.http = aiohttp.ClientSession(self.base, cookie_jar=aiohttp.CookieJar(unsafe=True),
                                          timeout=aiohttp.ClientTimeout(total=30))
        try:
            await self.login()
        except BaseException:
            await self.http.close()
            raise
        return self

    async def __aexit__(self, *exc):
        try:
            await asyncio.wait_for(self.http.post("/api/logout"), 3)
        except Exception:  # noqa: BLE001 - best effort; the session expires by itself
            pass
        await self.http.close()

    def unreachable(self, e):
        return KvmError(f"cannot reach the KVM at {self.host}: {e}")

    async def request(self, method, path, **kw):
        """(status, headers, body bytes); connection problems become KvmError."""
        try:
            async with self.http.request(method, path, **kw) as r:
                return r.status, r.headers, await r.read()
        except aiohttp.ClientError as e:
            raise self.unreachable(e)
        except asyncio.TimeoutError:
            raise KvmError(f"the KVM at {self.host} did not answer {path} in time")

    async def login(self):
        status, headers, body = await self.request("POST", "/api/login", json={"password": self.password})
        if status == 200:
            return
        if status == 401:
            raise KvmError("wrong password (HTTP 401). Not retrying: five wrong passwords within a minute "
                           "lock logins for a minute.")
        if status == 429:
            wait = headers.get("Retry-After", "60")
            raise KvmError(f"too many login attempts (HTTP 429): the KVM refuses logins for about {wait} s. "
                           "Wait; do not retry in a loop.")
        if status == 503:
            raise KvmError("the KVM is not ready (HTTP 503): it may be restarting; try again in a few seconds")
        raise KvmError(f"login failed: HTTP {status}")

    async def get_json(self, path):
        status, _, body = await self.request("GET", path)
        if status == 401:
            raise KvmError("the KVM ended this session (HTTP 401): it restarted, or the password changed")
        if status != 200:
            raise KvmError(f"GET {path}: HTTP {status}")
        try:
            return json.loads(body)
        except ValueError:
            raise KvmError(f"GET {path}: the answer is not JSON")

    async def wire(self):
        url = self.base.replace("http", "ws", 1) + "/ws"
        try:
            # The KVM wants an Origin that matches Host (so a web page cannot drive it).
            ws = await self.http.ws_connect(url, headers={"Origin": self.base}, max_msg_size=0,
                                            timeout=aiohttp.ClientWSTimeout(ws_close=3))
        except aiohttp.WSServerHandshakeError as e:
            raise KvmError(f"the KVM refused the WebSocket (HTTP {e.status})")
        except aiohttp.ClientError as e:
            raise self.unreachable(e)
        w = Wire(ws)
        try:
            await w.start()
        except BaseException:
            await w.finish()
            raise
        return w


async def run_input(args, action):
    """Log in, open the socket, warn about the target, run `action(wire, frame)`, release, log out."""
    async with Kvm(args) as kvm:
        wire = await kvm.wire()
        try:
            warns, blocking = usb_warnings(wire.hello.get("usb") or {})
            for w in warns:
                err("WARNING: " + w)
            v = wire.hello.get("video") or {}
            frame = (v.get("w"), v.get("h")) if v.get("w") and v.get("h") else None
            await action(wire, frame)
        finally:
            await wire.finish()
        for e in wire.errors:
            err(f"error from the KVM: {e}")
        if wire.errors:
            return 2
        return 3 if blocking else 0


# -- commands ----------------------------------------------------------------
def fmt_status(s):
    v, u = s.get("video") or {}, s.get("usb") or {}
    net, leds = s.get("net") or s.get("wifi") or {}, u.get("leds") or {}
    lines = [f"{s.get('app', '?')} {s.get('version', '')}, up {s.get('uptime_s', '?')} s",
             f"video: {v.get('source', '?')} {v.get('w', 0)}x{v.get('h', 0)} at {v.get('fps', 0)} fps, "
             f"{v.get('kbps', 0)} kbit/s ({v.get('device', '') or 'no device'})"
             + (f"; ISSUE: {v['issue']}" if v.get("issue") else ""),
             f"usb: mode {u.get('mode', '?')}, target attached {'yes' if u.get('attached') else 'NO'}, "
             f"suspended {'yes' if u.get('suspended') else 'no'}, lock lights: "
             + " ".join(f"{k} {'on' if leds.get(k) else 'off'}" for k in ("num", "caps", "scroll")),
             f"net: {net.get('if', '?')} {net.get('ip', '')}, viewers/clients {s.get('clients', '?')}, "
             f"local view {'on' if s.get('local') else 'off'}"]
    warns, _ = usb_warnings(u)
    lines += ["WARNING: " + w for w in warns]
    return "\n".join(lines)


async def cmd_status(args):
    async with Kvm(args) as kvm:
        s = await kvm.get_json("/api/status")
    print(json.dumps(s, indent=2) if args.json else fmt_status(s))
    return 0


async def cmd_shot(args):
    async with Kvm(args) as kvm:
        status, headers, body = await kvm.request("GET", "/snapshot.jpg")
        if status == 503:
            try:
                v = (await kvm.get_json("/api/status")).get("video") or {}
                why = f" (video source {v.get('source')!r}" + (f", issue: {v['issue']}" if v.get("issue") else "") + ")"
            except KvmError:
                why = ""
            raise KvmError("the KVM has no video frame (HTTP 503)" + why)
        if status != 200:
            raise KvmError(f"GET /snapshot.jpg: HTTP {status}")
    size = jpeg_size(body)
    if not size:
        raise KvmError("the KVM's answer is not a JPEG")
    tmp = f"{args.file}.part"
    with open(tmp, "wb") as f:
        f.write(body)
    os.replace(tmp, args.file)
    # The firmware answers with Content-Type and Cache-Control only; a later one may add this header.
    age = headers.get("X-Frame-Age-Ms")
    print(f"saved {args.file}: {size[0]}x{size[1]}, {len(body)} bytes, frame age: "
          + (f"{age} ms" if age else "not reported by this firmware"))
    return 0


async def cmd_type(args):
    text = sys.stdin.read() if args.text == "-" else args.text
    if args.text == "-" and text.endswith("\n"):
        text = text[:-1]            # the newline echo or a here-document adds is not part of the text
    text = text.replace("\r\n", "\n").replace("\r", "\n")      # as the web client does
    layout = args.layout.lower()
    if layout == "us":
        bad_all = [c for c in text if c not in US_TYPEABLE]
        bad = sorted(set(bad_all))
        send = "".join(c for c in text if c in US_TYPEABLE)
        msgs = [{"t": "type", "s": send[i:i + TYPE_CHARS_MAX]} for i in range(0, len(send), TYPE_CHARS_MAX)]
        steps = len(send)
        nbad = len(bad_all)
    else:
        st, bad, nbad = layout_steps(layout, text)
        steps = len(st)
        msgs = []
        for i in range(0, len(st), KEYS_STEPS_MAX):
            msgs.append({"t": "keys", "k": "".join(f"{u:02x}{m:02x}" for u, m in st[i:i + KEYS_STEPS_MAX])})
    if nbad:
        err(f"WARNING: skipped {nbad} character{'s' if nbad != 1 else ''} the {layout} layout cannot type: "
            + " ".join(repr(c) for c in bad[:20]) + (" ..." if len(bad) > 20 else ""))

    async def action(wire, frame):
        for m in msgs:
            await wire.send(m)
        if steps and not args.no_wait:
            await wire.sleep(0.3 + TYPE_S_PER_STEP * steps)

    rc = await run_input(args, action) if msgs else 0
    print(f"typed {len(text) - nbad} of {len(text)} characters ({steps} key steps, layout {layout})"
          + ("" if args.no_wait else "; the KVM has no completion signal, so this waited an estimated "
             f"{0.3 + TYPE_S_PER_STEP * steps:.1f} s"))
    return rc


async def cmd_key(args):
    combos = [(c, parse_combo(c)) for c in args.combos]      # all parsed before anything is pressed
    hold = args.hold / 1000.0

    async def action(wire, frame):
        for n, (name, us) in enumerate(combos):
            if n:
                await wire.sleep(0.1)
            for u in us:
                await wire.send({"t": "key", "u": u, "d": True})
            await wire.sleep(hold)
            for u in reversed(us):
                await wire.send({"t": "key", "u": u, "d": False})

    rc = await run_input(args, action)
    print("pressed " + ", ".join(c for c, _ in combos))
    return rc


def parse_frame(s):
    m = re.fullmatch(r"(\d+)x(\d+)", s)
    if not m or int(m.group(1)) < 1 or int(m.group(2)) < 1:
        raise KvmError(f"--frame wants WIDTHxHEIGHT, like 1920x1080, not {s!r}")
    return int(m.group(1)), int(m.group(2))


def point(args, frame, x, y):
    """Pixels (or 0..1 with --norm) -> absolute pointer coordinates. Out of range is an error."""
    if args.norm:
        for v in (x, y):
            if not 0 <= v <= 1:
                raise KvmError(f"--norm coordinates are 0..1, got {v}")
        return norm_to_abs(x), norm_to_abs(y)
    size = parse_frame(args.frame) if args.frame else frame
    if not size:
        raise KvmError("the frame size is unknown (no video): give --frame WIDTHxHEIGHT or use --norm")
    w, h = size
    if not (0 <= x < w and 0 <= y < h):
        raise KvmError(f"({x:g}, {y:g}) is outside the {w}x{h} frame; pixels run 0..{w - 1} and 0..{h - 1}. "
                       "If the image was shown to you scaled, use --norm with fractions of it.")
    return px_to_abs(x, w), px_to_abs(y, h)


def abs_msg(x, y, b=0, w=0, h=0):
    return {"t": "abs", "x": x, "y": y, "b": b, "w": w, "h": h}


async def cmd_move(args):
    async def action(wire, frame):
        x, y = point(args, frame, args.x, args.y)
        await wire.send(abs_msg(x, y))
        await wire.sleep(0.05)
    rc = await run_input(args, action)
    print(f"moved to {args.x:g} {args.y:g}")
    return rc


async def cmd_click(args):
    b = BUTTONS[args.button]

    async def action(wire, frame):
        x, y = point(args, frame, args.x, args.y)
        await wire.send(abs_msg(x, y))
        await wire.sleep(0.05)              # the target sees the pointer arrive before the button
        for n in range(2 if args.double else 1):
            if n:
                await wire.sleep(0.08)
            await wire.send(abs_msg(x, y, b))
            await wire.sleep(0.06)
            await wire.send(abs_msg(x, y, 0))
    rc = await run_input(args, action)
    print(f"{'double ' if args.double else ''}clicked {args.button} at {args.x:g} {args.y:g}")
    return rc


async def cmd_drag(args):
    b = BUTTONS[args.button]

    async def action(wire, frame):
        x1, y1 = point(args, frame, args.x1, args.y1)
        x2, y2 = point(args, frame, args.x2, args.y2)
        await wire.send(abs_msg(x1, y1))
        await wire.sleep(0.1)
        await wire.send(abs_msg(x1, y1, b))
        await wire.sleep(0.1)
        n = args.steps
        for i in range(1, n + 1):           # in steps: a target ignores a jump it never saw the path of
            await wire.send(abs_msg(x1 + (x2 - x1) * i // n, y1 + (y2 - y1) * i // n, b))
            await wire.sleep(0.03)
        await wire.sleep(0.1)
        await wire.send(abs_msg(x2, y2, 0))
    rc = await run_input(args, action)
    print(f"dragged {args.button} from {args.x1:g} {args.y1:g} to {args.x2:g} {args.y2:g}")
    return rc


async def cmd_scroll(args):
    async def action(wire, frame):
        left = args.n
        while left:
            step = max(-127, min(127, left))
            left -= step
            # A relative message with no movement: scrolls where the pointer is, needs no position.
            await wire.send({"t": "rel", "dx": 0, "dy": 0, "b": 0, "w": 0 if args.horizontal else step,
                             "h": step if args.horizontal else 0})
            await wire.sleep(0.03)
    rc = await run_input(args, action)
    print(f"scrolled {args.n} {'right' if args.horizontal else 'up'}" if args.n >= 0 else
          f"scrolled {-args.n} {'left' if args.horizontal else 'down'}")
    return rc


async def cmd_power(args):
    if args.what == "power" and not args.yes:
        raise KvmError("`power power` presses the target's power key (it may shut down or restart): "
                       "only with the user's say-so, then add --yes")

    async def action(wire, frame):
        await wire.send({"t": "system", "a": args.what})
        await wire.sleep(0.1)
    rc = await run_input(args, action)
    print(f"sent system {args.what}")
    return rc


async def cmd_media(args):
    async def action(wire, frame):
        await wire.send({"t": "consumer", "u": CONSUMER[args.what]})
        await wire.sleep(0.1)
    rc = await run_input(args, action)
    print(f"sent media {args.what}")
    return rc


class Frames:
    """Compares snapshots coarsely: 64x36 grey cells (needs PIL), else the JPEG bytes."""

    def __init__(self, use_pixels, cell_delta, min_cells):
        self.cell_delta, self.min_cells = cell_delta, min_cells
        self.pil = None
        if use_pixels:
            try:
                from PIL import Image
                self.pil = Image
            except ImportError:
                pass
        self.mode = "pixels (64x36 grey cells, PIL)" if self.pil else "JPEG bytes (exact; PIL is not used)"

    def sig(self, jpeg):
        if not self.pil:
            return jpeg
        try:
            im = self.pil.open(io.BytesIO(jpeg))
            im.draft("L", (160, 90))
            return im.convert("L").resize((64, 36), self.pil.BOX).tobytes()
        except Exception:  # noqa: BLE001 - a frame cut short on the wire: ignore it
            return None

    def differs(self, a, b):
        if not self.pil:
            return a != b
        return sum(1 for p, q in zip(a, b) if abs(p - q) >= self.cell_delta) >= self.min_cells


async def cmd_wait_change(args):
    fr = Frames(not args.bytes, args.cell_delta, args.cells)
    async with Kvm(args) as kvm:
        async def grab():
            status, _, body = await kvm.request("GET", "/snapshot.jpg")
            if status != 200:
                return None
            return fr.sig(body)

        t0 = time.monotonic()
        base = None
        while base is None:
            base = await grab()
            if base is None:
                if time.monotonic() - t0 > args.timeout:
                    raise KvmError("no usable video frame from the KVM before the timeout (HTTP 503 means no video)")
                await asyncio.sleep(args.interval)
        prev, changed_at, still_since = base, None, None
        while time.monotonic() - t0 < args.timeout:
            await asyncio.sleep(args.interval)
            cur = await grab()
            now = time.monotonic()
            if cur is None:
                continue
            if changed_at is None:
                if fr.differs(base, cur):
                    changed_at, still_since = now, now
            elif fr.differs(prev, cur):
                still_since = now
            elif now - still_since >= args.settle:
                print(f"changed after {changed_at - t0:.1f} s, settled after {now - t0:.1f} s "
                      f"({args.settle:g} s without change); compared {fr.mode}")
                return 0
            prev = cur
    if changed_at is None:
        err(f"timeout: no change seen in {args.timeout:g} s; compared {fr.mode}. The change may be smaller "
            "than this notices or may have happened before the first poll: take a shot anyway.")
    else:
        err(f"timeout: the picture changed after {changed_at - t0:.1f} s but never stayed still for "
            f"{args.settle:g} s within {args.timeout:g} s (an animation, a clock, a blinking cursor, or "
            f"a noisy source); compared {fr.mode}. Take a shot.")
    return 1


# -- command line ------------------------------------------------------------
def add_common(p, top):
    """--host and --password before or after the command (the sub-parsers must not overwrite them)."""
    d = None if top else argparse.SUPPRESS
    p.add_argument("--host", metavar="HOST", default=d, help="KVM address (env SKVM_HOST)")
    p.add_argument("--password", metavar="PW", default=d, help="app password (env SKVM_PASSWORD; never printed)")


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], epilog=__doc__.split("\n\n", 1)[1],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    add_common(ap, True)
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def cmd(name, fn, help_, desc=None):
        p = sub.add_parser(name, help=help_, description=desc or help_,
                           formatter_class=argparse.RawDescriptionHelpFormatter)
        add_common(p, False)
        p.set_defaults(fn=fn)
        return p

    def pointer_opts(p):
        p.add_argument("--norm", action="store_true", help="coordinates are fractions 0..1 of the frame, not pixels")
        p.add_argument("--frame", metavar="WxH", help="frame size the pixel coordinates refer to (default: the "
                       "KVM's current video size)")

    p = cmd("status", cmd_status, "show what the KVM sees")
    p.add_argument("--json", action="store_true", help="the raw /api/status JSON")

    p = cmd("shot", cmd_shot, "save the newest video frame as a JPEG",
            "Save /snapshot.jpg to FILE and print its size. The frame age is printed if the response has an\n"
            "X-Frame-Age-Ms header; today's firmware sends only Content-Type and Cache-Control, so it says\n"
            "'not reported': on a still screen the frame may be old; use wait-change to see whether anything moves.")
    p.add_argument("file", metavar="FILE")

    p = cmd("type", cmd_type, "type text on the target",
            "Type TEXT (\"-\" reads standard input, minus one trailing line break) as the target's keyboard layout would produce it.\n"
            "us sends the text as the KVM types a US keyboard; any other layout id of the web client\n"
            "(de gb fr es it pt ch be nl se no dk fi pl cz hu tr br us-intl) is turned into key steps by\n"
            "the client's own function (needs node, run from a checkout of the repository). Characters\n"
            "the layout cannot type are skipped and reported, never replaced. Line breaks are Enter.\n"
            "The KVM gives no completion signal, so the command waits an estimate (see --no-wait).")
    p.add_argument("text", metavar="TEXT")
    p.add_argument("--layout", default="us", metavar="ID", help="the target's keyboard layout (default us)")
    p.add_argument("--no-wait", action="store_true", help="return as soon as the text is queued on the KVM")

    p = cmd("key", cmd_key, "press key combinations",
            "Each COMBO is keys joined by +: all pressed in order, held, released in reverse order. Several\n"
            "COMBOs run one after another. Names are the firmware's (apps/kvm/main/hid_keys.c): ctrl alt\n"
            "shift win (gui super meta cmd), rctrl rshift ralt altgr rgui, enter esc tab space backspace\n"
            "del ins home end pgup pgdn up down left right, caps numlock scrolllock printscreen pause menu\n"
            "power, f1..f24, single characters (a 5 / ;), or a HID usage number (0x28). 'shift++' is Shift\n"
            "and the + key. Keys go by position: the target's layout decides what they type.")
    p.add_argument("combos", nargs="+", metavar="COMBO")
    p.add_argument("--hold", type=float, default=50, metavar="MS", help="how long to hold each combo (default 50)")

    p = cmd("move", cmd_move, "move the pointer", "Move the absolute pointer to X Y (pixels of the frame).")
    p.add_argument("x", type=float)
    p.add_argument("y", type=float)
    pointer_opts(p)

    p = cmd("click", cmd_click, "click at a point",
            "Move to X Y, then press and release a button. Pixels are those of the frame the KVM is sending\n"
            "(the size shot printed); the absolute pointer spans the target's whole screen 0..32767.")
    p.add_argument("x", type=float)
    p.add_argument("y", type=float)
    p.add_argument("--button", choices=list(BUTTONS), default="left")
    p.add_argument("--double", action="store_true", help="click twice")
    pointer_opts(p)

    p = cmd("drag", cmd_drag, "press at one point, move in steps, release at another")
    for n in ("x1", "y1", "x2", "y2"):
        p.add_argument(n, type=float)
    p.add_argument("--button", choices=list(BUTTONS), default="left")
    p.add_argument("--steps", type=int, default=10, metavar="N", help="intermediate pointer positions (default 10)")
    pointer_opts(p)

    p = cmd("scroll", cmd_scroll, "turn the wheel",
            "N steps up (positive) or down (negative); with --horizontal right or left. Scrolls where the\n"
            "pointer is: click or move there first.")
    p.add_argument("n", type=int)
    p.add_argument("--horizontal", action="store_true")

    p = cmd("wait-change", cmd_wait_change, "wait until the picture changes and settles",
            "Poll /snapshot.jpg. The first frame is the baseline; a frame that differs from it is the change;\n"
            "then the picture must stay the same for --settle seconds. Exit 0: changed and settled. Exit 1:\n"
            "timeout. Compares decoded pixels, coarsely (64x36 grey cells, needs PIL), and falls back to the\n"
            "JPEG bytes if PIL is missing or with --bytes. A blinking cursor is a change: raise --cells to\n"
            "ignore small ones (which also ignores a single typed character).")
    p.add_argument("--timeout", type=float, default=30, metavar="S", help="give up after S seconds (default 30)")
    p.add_argument("--settle", type=float, default=1.0, metavar="S", help="quiet time that counts as settled (default 1)")
    p.add_argument("--interval", type=float, default=0.4, metavar="S", help="pause between snapshots (default 0.4)")
    p.add_argument("--cells", type=int, default=1, metavar="N", help="changed cells that count as a change (default 1)")
    p.add_argument("--cell-delta", type=int, default=10, metavar="D", help="grey-level difference that makes a cell "
                   "changed (default 10)")
    p.add_argument("--bytes", action="store_true", help="compare JPEG bytes instead of pixels")

    p = cmd("power", cmd_power, "wake, sleep or power key (system control)",
            "wake and sleep are the USB system-control keys. `power` is the power key: it can shut the\n"
            "target down, so it needs --yes and the user's say-so.")
    p.add_argument("what", choices=["wake", "sleep", "power"])
    p.add_argument("--yes", action="store_true", help="really press the power key")

    p = cmd("media", cmd_media, "send a media key")
    p.add_argument("what", choices=list(CONSUMER))
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.cmd == "wait-change" and (args.timeout <= 0 or args.settle < 0 or args.interval <= 0):
        build_parser().error("wait-change: --timeout and --interval must be positive")
    if args.cmd == "key" and args.hold < 0:
        build_parser().error("key: --hold must not be negative")
    if args.cmd == "drag" and args.steps < 1:
        build_parser().error("drag: --steps must be at least 1")

    async def go():
        task = asyncio.current_task()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, task.cancel)       # still release and log out
        return await args.fn(args)

    try:
        return asyncio.run(go())
    except KvmError as e:
        err(f"kvmctl: {e}")
        return e.code
    except asyncio.CancelledError:
        err("kvmctl: interrupted")
        return 130


if __name__ == "__main__":
    sys.exit(main())
