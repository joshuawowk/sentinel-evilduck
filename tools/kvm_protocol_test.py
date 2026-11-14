#!/usr/bin/env python3
"""Black-box protocol test for Sentinel KVM (docs/kvm/protocol.md).

    python3 tools/kvm_protocol_test.py http://127.0.0.1:8080 --password test1234

Runs against the mock (tools/kvm_mock.py) or a real device. Prints PASS/FAIL per check and
exits non-zero if any check failed.

Side effects on a REAL device: one wrong login attempt (counts toward the 5-per-minute
lockout, so do not run it more than a few times a minute), and, unless --skip-input is given,
these input messages to the target: key 'a' down and up (types an 'a'), two absolute pointer
moves (no button; the second with wheel -1 vertical, +1 horizontal), one relative move (+5,-3),
the text "Hello, KVM!" (no line break), consumer volume-up, system "wake", and release. The 429
lockout itself is deliberately not exercised.
"""
import argparse
import asyncio
import json
import struct
import sys
import time
from urllib.parse import urlparse

import aiohttp

results = []
WS_T = aiohttp.ClientWSTimeout(ws_close=5)
HDR = struct.Struct("<BBHHHII")


def report(name, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  -- {detail}" if detail else ""), flush=True)
    return bool(ok)


async def step(name, coro):
    """Run one check function; any exception or timeout becomes a FAIL."""
    try:
        await coro
    except asyncio.TimeoutError:
        report(name, False, "timed out")
    except Exception as e:  # noqa: BLE001 - a black-box test reports everything
        report(name, False, f"{type(e).__name__}: {e}")


class Conn:
    """A /ws connection with a background reader."""

    def __init__(self, ws):
        self.ws = ws
        self.texts = []        # (monotonic, dict)
        self.frames = []       # (monotonic, header tuple, payload)
        self.order = []        # 'text' / 'bin' in arrival order
        self.auto_ack = True
        self.acked = 0
        self.max_unacked = 0
        self.closed = False
        self.task = asyncio.create_task(self._read())

    async def _read(self):
        try:
            async for msg in self.ws:
                now = time.monotonic()
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        self.texts.append((now, json.loads(msg.data)))
                        self.order.append("text")
                    except ValueError:
                        self.texts.append((now, {"t": "<bad json>", "raw": msg.data}))
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    d = msg.data
                    hdr = HDR.unpack(d[:16]) if len(d) >= 16 else None
                    self.frames.append((now, hdr, d[16:]))
                    self.order.append("bin")
                    self.max_unacked = max(self.max_unacked, len(self.frames) - self.acked)
                    if self.auto_ack and hdr:
                        await self.ack(hdr[5])
        finally:
            self.closed = True

    async def send(self, obj):
        await self.ws.send_str(json.dumps(obj))

    async def ack(self, seq):
        self.acked += 1
        await self.send({"t": "ack", "seq": seq})

    async def pinging(self, seconds, first_id=100):
        """Sleep `seconds`, pinging once a second so liveness never trips."""
        end = time.monotonic() + seconds
        i = first_id
        while time.monotonic() < end and not self.closed:
            await self.send({"t": "ping", "id": i})
            i += 1
            await asyncio.sleep(min(1.0, max(0, end - time.monotonic())))

    def of(self, t):
        return [(ts, m) for ts, m in self.texts if m.get("t") == t]


async def run(base, password, skip_input):
    u = urlparse(base)
    origin = f"{u.scheme}://{u.netloc}"
    wsurl = f"{'wss' if u.scheme == 'https' else 'ws'}://{u.netloc}/ws"
    T = aiohttp.ClientTimeout(total=10)

    # unsafe=True: the default jar refuses cookies from IP-address hosts.
    jar = aiohttp.CookieJar(unsafe=True)
    http = aiohttp.ClientSession(base, cookie_jar=jar, timeout=T)
    anon = aiohttp.ClientSession(base, cookie_jar=aiohttp.DummyCookieJar(), timeout=T)
    state = {"token": None, "conn": None}

    async def j(resp):
        try:
            return await resp.json(content_type=None)
        except Exception:  # noqa: BLE001
            return None

    # ---- auth -------------------------------------------------------------
    async def c_anon_status():
        async with anon.get("/api/status") as r:
            body = await j(r)
            report("GET /api/status without cookie -> 401", r.status == 401, f"got {r.status}")
            report("401 body is {ok:false,error:'login required'}",
                   isinstance(body, dict) and body.get("ok") is False and body.get("error") == "login required",
                   repr(body))

    async def c_anon_ws():
        try:
            async with anon.ws_connect("/ws", headers={"Origin": origin}, timeout=WS_T):
                report("GET /ws without cookie -> rejected", False, "upgrade succeeded")
        except aiohttp.WSServerHandshakeError as e:
            report("GET /ws without cookie -> 401", e.status == 401, f"got {e.status}")

    async def c_wrong_pw():
        async with anon.post("/api/login", json={"password": password + "-wrong"}) as r:
            body = await j(r)
            report("login with wrong password -> 401", r.status == 401, f"got {r.status}")
            report("wrong-password body", isinstance(body, dict) and body.get("ok") is False
                   and body.get("error") == "wrong password", repr(body))

    async def c_login():
        async with http.post("/api/login", json={"password": password}) as r:
            body = await j(r)
            if not report("login with right password -> 200 {ok:true}",
                          r.status == 200 and isinstance(body, dict) and body.get("ok") is True,
                          f"got {r.status} {body!r}"):
                if r.status == 429:
                    print("      (locked out by earlier attempts; wait a minute)")
                return
            cookies = r.headers.getall("Set-Cookie", [])
            sk = [c for c in cookies if c.startswith("skvm=")]
            report("Set-Cookie skvm present", bool(sk), repr(cookies))
            if sk:
                low = sk[0].lower()
                report("cookie is HttpOnly, Path=/, SameSite=Strict",
                       "httponly" in low and "path=/" in low and "samesite=strict" in low, sk[0])
                state["token"] = sk[0].split(";", 1)[0].split("=", 1)[1]

    async def c_status():
        async with http.get("/api/status") as r:
            s = await j(r)
            if not report("GET /api/status with cookie -> 200 JSON", r.status == 200 and isinstance(s, dict),
                          f"got {r.status}"):
                return
        problems = status_problems(s)
        report("/api/status has every field with the right type", not problems, "; ".join(problems))
        state["status"] = s

    async def c_foreign_origin():
        if not state["token"]:
            return report("/ws with foreign Origin -> rejected", False, "no session")
        try:
            async with http.ws_connect("/ws", headers={"Origin": "http://evil.example"}, timeout=WS_T):
                report("/ws with foreign Origin -> rejected", False, "upgrade succeeded")
        except aiohttp.WSServerHandshakeError as e:
            report("/ws with foreign Origin -> rejected (401/403)", e.status in (401, 403), f"got {e.status}")

    # ---- websocket --------------------------------------------------------
    async def c_hello():
        ws = await http.ws_connect("/ws", headers={"Origin": origin}, timeout=WS_T, max_msg_size=0)
        conn = state["conn"] = Conn(ws)
        await asyncio.sleep(1.0)
        first = conn.order[0] if conn.order else None
        hello = conn.texts[0][1] if conn.texts else None
        report("hello is the first message", first == "text" and hello and hello.get("t") == "hello",
               f"first={first!r} {hello!r}")
        if hello and hello.get("t") == "hello":
            report("hello carries version, video{}, usb{}",
                   isinstance(hello.get("version"), str) and isinstance(hello.get("video"), dict)
                   and isinstance(hello.get("usb"), dict), repr(hello)[:200])

    async def c_status_pong_video():
        conn = state["conn"]
        conn.auto_ack = True
        t_start = time.monotonic()
        await conn.pinging(4.6)
        # status cadence
        st = conn.of("status")
        times = [ts for ts, _ in st]
        gaps = [b - a for a, b in zip(times, times[1:])]
        # About once a second. A status message can wait behind a video frame that is
        # still going out over a slow link (text cannot be interleaved inside a binary
        # message), so single gaps of a few seconds are allowed; a steady rate is not.
        span = times[-1] - times[0] if len(times) > 1 else 0
        report("status messages arrive about every second",
               len(st) >= 3 and all(g <= 4.0 for g in gaps) and span / max(1, len(gaps)) <= 1.6,
               f"{len(st)} in {time.monotonic() - t_start:.1f}s, gaps {[round(g, 2) for g in gaps]}")
        if st:
            problems = status_problems({k: v for k, v in st[-1][1].items() if k != "t"})
            report("status message has the /api/status shape", not problems, "; ".join(problems))
        # ping / pong
        pongs = {m.get("id") for _, m in conn.of("pong")}
        sent = {100 + i for i in range(4)}
        report("ping -> pong with the same id", sent <= pongs, f"pong ids {sorted(i for i in pongs if i is not None)}")
        # video
        src = (state.get("status") or {}).get("video", {}).get("source")
        if src == "none":
            report("video frames arrive", False, "video.source is 'none': attach a source, then rerun")
            state["video"] = False
            return
        frames = conn.frames
        if not report("video frames arrive (>=3 in 4.6 s)", len(frames) >= 3, f"{len(frames)} frames"):
            state["video"] = False
            return
        state["video"] = True
        bad = []
        for _, hdr, payload in frames:
            ver, fmt, w, h, rsv, seq, cap = hdr
            if ver != 1 or fmt != 1 or w <= 0 or h <= 0 or rsv != 0 or payload[:2] != b"\xff\xd8":
                bad.append(hdr)
        report("frame header: version 1, format 1, w/h > 0, reserved 0, payload starts FF D8",
               not bad, f"first bad {bad[:1]}")
        seqs = [hdr[5] for _, hdr, _ in frames]
        report("frame sequence numbers strictly increasing",
               all(b > a for a, b in zip(seqs, seqs[1:])), f"{seqs[:12]}")

    async def c_flow_control():
        conn = state["conn"]
        if not state.get("video"):
            return report("flow control", False, "skipped: no video")
        conn.auto_ack = False
        # frames the server may still be sending against acks that are in flight settle here
        await asyncio.sleep(0.3)
        base_n = len(conn.frames)
        base_unacked = len(conn.frames) - conn.acked
        t0 = time.monotonic()
        await conn.pinging(3.0, 200)
        window = [ts for ts, _, _ in conn.frames[base_n:]]
        late = [ts for ts in window if ts - t0 > 1.5]
        outstanding = len(conn.frames) - conn.acked
        report("without acks the server never has more than 2 frames outstanding",
               conn.max_unacked <= 2 and outstanding <= 2,
               f"max unacked {conn.max_unacked}, outstanding now {outstanding}")
        report("without acks the server stops sending (nothing in the last 1.5 s)", not late,
               f"{len(late)} late frames, {len(window)} in window (started with {base_unacked} outstanding)")
        report("server uses its 2 credits before stopping", outstanding == 2,
               f"outstanding {outstanding}")
        # resume: ack each outstanding frame individually
        before = len(conn.frames)
        last_seq = conn.frames[-1][1][5]
        for _, hdr, _ in conn.frames[conn.acked:]:
            await conn.ack(hdr[5])
        conn.auto_ack = True
        await conn.pinging(2.0, 300)
        new = conn.frames[before:]
        seqs = [hdr[5] for _, hdr, _ in new]
        report("after acking, frames resume (>=2 newer frames)",
               len(new) >= 2 and all(s > last_seq for s in seqs), f"{len(new)} new frames, seqs {seqs[:6]}")

    async def c_h264():
        conn = state["conn"]
        if not state.get("video"):
            return print("SKIP  H.264 checks -- no video", flush=True)
        conn.auto_ack = True
        start = len(conn.frames)
        await conn.send({"t": "video", "codec": "h264"})
        t0 = time.monotonic()
        while time.monotonic() - t0 < 5 and not any(h[1] in (2, 3) for _, h, _ in conn.frames[start:]):
            await conn.send({"t": "ping", "id": 400})
            await asyncio.sleep(0.25)
        h = [(ts, hdr, p) for ts, hdr, p in conn.frames[start:] if hdr[1] in (2, 3)]
        if not h:
            print("SKIP  H.264 checks -- no format 2/3 frames within 5 s of codec=h264 "
                  f"(errors: {[m for _, m in conn.of('error')][-1:]})", flush=True)
            await conn.send({"t": "video", "codec": "jpeg"})
            return
        await conn.pinging(4.5, 410)       # collect a few seconds of frames, acking each at once
        h = [(ts, hdr, p) for ts, hdr, p in conn.frames[start:] if hdr[1] in (2, 3)]
        first = h[0]
        types = nal_types(first[2])
        report("first H.264 frame is format 2 (key frame)", first[1][1] == 2, f"format {first[1][1]}")
        report("key frame is Annex B with SPS(7), PPS(8) and IDR(5)",
               types is not None and {7, 8, 5} <= set(types), f"NAL types {types}")
        if types and 7 in types:
            p = first[2]
            i = p.find(b"\x00\x00\x01")
            while i >= 0 and (p[i + 3] & 0x1F) != 7:
                i = p.find(b"\x00\x00\x01", i + 3)
            prof = p[i + 4:i + 7]
            report("SPS profile_idc is Baseline-compatible (66, or 77/88 with constraint flags)",
                   prof[0] == 66 or (prof[0] in (77, 88) and prof[1] & 0x40), f"profile bytes {prof.hex()}")
        wrong = []
        for _, hdr, p in h:
            t = nal_types(p)
            if t is None:
                wrong.append((hdr[5], "no start code"))
            elif hdr[1] == 2 and not {7, 8, 5} <= set(t):
                wrong.append((hdr[5], f"format 2 without 7/8/5: {t}"))
            elif hdr[1] == 3 and (5 in t):
                wrong.append((hdr[5], f"format 3 with an IDR slice: {t}"))
            if hdr[2] <= 0 or hdr[3] <= 0 or hdr[2] % 16 or hdr[3] % 16 or hdr[0] != 1:
                wrong.append((hdr[5], f"header {hdr}"))
        report("every H.264 frame: start code, key frames carry 7/8/5, others no IDR, size multiple of 16",
               not wrong, repr(wrong[:2]))
        seqs = [hdr[5] for _, hdr, _ in h]
        gaps = [(a, b) for a, b in zip(seqs, seqs[1:]) if b != a + 1]
        report("with prompt acks the H.264 sequence numbers are consecutive", not gaps,
               f"{len(h)} frames, gaps {gaps[:3]}")
        after_gap = [hdr[1] for (_, hdr, _), (a, b) in zip(h[1:], zip(seqs, seqs[1:])) if b != a + 1]
        report("a gap in the sequence is always followed by a key frame", all(f == 2 for f in after_gap),
               f"formats after gaps {after_gap}")
        fmts = [hdr[1] for _, hdr, _ in h]
        report("format 3 frames follow the key frame (until the next key)", 3 in fmts[1:3] or len(fmts) < 3,
               f"formats {fmts[:8]}")

        # flow control: no acks -> at most 4 outstanding, then silence; resuming starts a decodable run
        conn.auto_ack = False
        await asyncio.sleep(0.3)
        n0, base = len(conn.frames), len(conn.frames) - conn.acked
        conn.max_unacked = 0
        t1 = time.monotonic()
        await conn.pinging(3.0, 430)
        outstanding = len(conn.frames) - conn.acked
        late = [ts for ts, _, _ in conn.frames[n0:] if ts - t1 > 1.5]
        report("H.264 without acks: never more than 4 outstanding, then the server stops",
               conn.max_unacked <= 4 and outstanding <= 4 and not late,
               f"max unacked {conn.max_unacked}, outstanding {outstanding}, late frames {len(late)} (started with {base})")
        before = len(conn.frames)
        last = conn.frames[-1][1][5]
        for _, hdr, _ in conn.frames[conn.acked:]:
            await conn.ack(hdr[5])
        conn.auto_ack = True
        await conn.pinging(2.0, 440)
        new = [(hdr, p) for _, hdr, p in conn.frames[before:] if hdr[1] in (2, 3)]
        ok = bool(new) and (new[0][0][1] == 2 or new[0][0][5] == last + 1)
        report("after acking, H.264 resumes with a key frame (or in-order frames if none was skipped)", ok,
               f"{len(new)} frames, first format {new[0][0][1] if new else None}, first seq {new[0][0][5] if new else None}, last seq before {last}")

        # and back to JPEG
        n1 = len(conn.frames)
        await conn.send({"t": "video", "codec": "jpeg"})
        await conn.pinging(2.0, 450)
        tail = [hdr[1] for _, hdr, _ in conn.frames[n1:]]
        first_j = tail.index(1) if 1 in tail else None
        report("codec=jpeg brings format 1 frames back, with no H.264 after the first of them",
               first_j is not None and all(f == 1 for f in tail[first_j:]),
               f"formats {tail[:6]}... first JPEG at {first_j}")

    async def c_input():
        conn = state["conn"]
        if skip_input:
            return report("input messages", True, "skipped (--skip-input)")
        mock = state.get("mock")
        if mock:
            async with anon.post("/mock/clear") as r:
                r.raise_for_status()
        sent = [
            {"t": "key", "u": 4, "d": True},
            {"t": "key", "u": 4, "d": False},
            {"t": "abs", "x": 16384, "y": 8000, "b": 0, "w": 0, "h": 0},
            {"t": "abs", "x": 100, "y": 32767, "b": 0, "w": -1, "h": 1},
            {"t": "rel", "dx": 5, "dy": -3, "b": 0, "w": 0, "h": 0},
            {"t": "type", "s": "Hello, KVM!"},
            {"t": "consumer", "u": 233},
            {"t": "system", "a": "wake"},
            {"t": "release"},
        ]
        for m in sent:
            await conn.send(m)
            await asyncio.sleep(0.02)
        await conn.send({"t": "video", "on": True})
        await conn.send({"t": "nonesuch", "x": 1})          # unknown messages are ignored
        await conn.send({"t": "ping", "id": 999, "extra": "ignored"})
        await asyncio.sleep(0.8)
        pong = [m for _, m in conn.of("pong") if m.get("id") == 999]
        errs = [m for _, m in conn.of("error")]
        report("input messages accepted, connection stays open, unknown t ignored",
               not conn.closed and bool(pong), f"closed={conn.closed} pong={bool(pong)}")
        report("valid input produced no error message", not errs, repr(errs[:2]))
        if mock:
            async with anon.get("/mock/events") as r:
                got = (await r.json())["events"]
            report("mock received every input message intact and in order", got == sent,
                   f"sent {len(sent)}, got {len(got)}; first diff: "
                   f"{next(((a, b) for a, b in zip(sent, got) if a != b), None)}")

    async def c_close_ws():
        if state["conn"]:
            await state["conn"].ws.close()
            await state["conn"].task

    # ---- http video -------------------------------------------------------
    async def c_snapshot():
        async with http.get("/snapshot.jpg") as r:
            body = await r.read()
            ct = r.headers.get("Content-Type", "")
            report("GET /snapshot.jpg -> image/jpeg starting FF D8",
                   r.status == 200 and ct.startswith("image/jpeg") and body[:2] == b"\xff\xd8",
                   f"status {r.status}, type {ct!r}, {len(body)} bytes")

    async def c_stream():
        n = 0
        async with http.get("/stream.mjpeg", timeout=aiohttp.ClientTimeout(total=None, sock_read=6)) as r:
            ct = r.headers.get("Content-Type", "")
            ok_ct = r.status == 200 and ct.startswith("multipart/x-mixed-replace") and "boundary=" in ct
            report("GET /stream.mjpeg -> multipart/x-mixed-replace with a boundary", ok_ct, f"{r.status} {ct!r}")
            if not ok_ct:
                return
            boundary = b"--" + ct.split("boundary=", 1)[1].strip().strip('"').encode()
            buf = b""
            deadline = time.monotonic() + 5
            parts = []

            async def collect():
                nonlocal buf
                while len(parts) < 2:
                    chunk = await r.content.readany()
                    if not chunk:
                        return
                    buf += chunk
                    while True:
                        a = buf.find(boundary)
                        if a < 0:
                            break
                        b = buf.find(boundary, a + len(boundary))
                        if b < 0:
                            break
                        parts.append(buf[a + len(boundary):b])
                        buf = buf[b:]

            try:
                await asyncio.wait_for(collect(), max(0.1, deadline - time.monotonic()))
            except asyncio.TimeoutError:
                pass
            good = 0
            for p in parts:
                head, _, body = p.partition(b"\r\n\r\n")
                if b"image/jpeg" in head.lower() and body.lstrip(b"\r\n")[:2] == b"\xff\xd8":
                    good += 1
            n = good
        report("/stream.mjpeg delivers >=2 JPEG parts within 5 s", n >= 2, f"{n} complete parts")

    # ---- logout -----------------------------------------------------------
    async def c_logout():
        tok = state["token"]
        async with http.post("/api/logout") as r:
            body = await j(r)
            report("POST /api/logout -> 200 {ok:true}", r.status == 200 and isinstance(body, dict)
                   and body.get("ok") is True, f"got {r.status} {body!r}")
        async with anon.get("/api/status", headers={"Cookie": f"skvm={tok}"}) as r:
            report("old cookie is rejected after logout", r.status == 401, f"got {r.status}")

    async def c_detect_mock():
        try:
            async with anon.get("/mock/events") as r:
                state["mock"] = r.status == 200
        except Exception:  # noqa: BLE001
            state["mock"] = False
        print(f"      target looks like the {'mock' if state['mock'] else 'real device'}", flush=True)

    try:
        await step("detect", c_detect_mock())
        await step("anon status", c_anon_status())
        await step("anon ws", c_anon_ws())
        await step("wrong pw", c_wrong_pw())
        await step("login", c_login())
        if not state["token"]:
            print("      no session; stopping")
            return
        await step("status", c_status())
        await step("foreign origin", c_foreign_origin())
        await step("hello", c_hello())
        if state["conn"]:
            await step("status/pong/video", c_status_pong_video())
            await step("flow control", c_flow_control())
            await step("h264", c_h264())
            await step("input", c_input())
            await step("close ws", c_close_ws())
        await step("snapshot", c_snapshot())
        await step("stream", c_stream())
        await step("logout", c_logout())
    finally:
        if state["conn"]:
            await state["conn"].ws.close()
        await http.close()
        await anon.close()


def nal_types(payload):
    """NAL unit types of an Annex B payload (None if it does not start with a start code)."""
    if not (payload.startswith(b"\x00\x00\x01") or payload.startswith(b"\x00\x00\x00\x01")):
        return None
    out, i = [], payload.find(b"\x00\x00\x01")
    while 0 <= i < len(payload) - 3:
        out.append(payload[i + 3] & 0x1F)
        i = payload.find(b"\x00\x00\x01", i + 3)
    return out


def status_problems(s):
    """Describe every deviation from the status object in protocol.md."""
    out = []

    def need(d, path, types):
        types = types if isinstance(types, tuple) else (types,)
        cur = d
        for k in path:
            if not isinstance(cur, dict) or k not in cur:
                out.append("missing " + ".".join(path))
                return
            cur = cur[k]
        if isinstance(cur, bool) and bool not in types:
            out.append(f"{'.'.join(path)} is bool")
        elif not isinstance(cur, types):
            out.append(f"{'.'.join(path)} is {type(cur).__name__}")

    num = (int, float)
    for p, t in [(("app",), str), (("version",), str), (("host",), str), (("uptime_s",), num),
                 (("video", "source"), str), (("video", "w"), int), (("video", "h"), int),
                 (("video", "fps"), num), (("video", "kbps"), num),
                 (("usb", "mode"), str), (("usb", "attached"), bool), (("usb", "suspended"), bool),
                 (("usb", "leds", "num"), bool), (("usb", "leds", "caps"), bool),
                 (("usb", "leds", "scroll"), bool),
                 (("wifi", "ssid"), str), (("wifi", "rssi"), int), (("wifi", "ip"), str),
                 (("clients",), int)]:
        need(s, p, t)
    v = s.get("video") if isinstance(s, dict) else None
    if isinstance(v, dict) and v.get("source") not in ("uvc", "csi", "test", "none"):
        out.append(f"video.source {v.get('source')!r} not uvc/csi/test/none")
    u = s.get("usb") if isinstance(s, dict) else None
    if isinstance(u, dict) and u.get("mode") not in ("hid", "console"):
        out.append(f"usb.mode {u.get('mode')!r} not hid/console")
    return out


def main():
    ap = argparse.ArgumentParser(description="Sentinel KVM protocol test (see docs/kvm/protocol.md)")
    ap.add_argument("url", help="e.g. http://127.0.0.1:8080")
    ap.add_argument("--password", default="test1234")
    ap.add_argument("--skip-input", action="store_true",
                    help="do not send input messages (keeps a real target untouched)")
    args = ap.parse_args()
    t0 = time.monotonic()
    try:
        asyncio.run(asyncio.wait_for(run(args.url.rstrip("/"), args.password, args.skip_input), 60))
    except asyncio.TimeoutError:
        report("whole run finished within 60 s", False, "timed out")
    except aiohttp.ClientError as e:
        report("server reachable", False, f"{type(e).__name__}: {e}")
    fails = results.count(False)
    print(f"\n{len(results) - fails} passed, {fails} failed in {time.monotonic() - t0:.1f}s")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
