#!/usr/bin/env python3
"""Black-box protocol test for Sentinel KVM (docs/kvm/protocol.md).

    python3 tools/kvm_protocol_test.py http://127.0.0.1:8080 --password test1234

Runs against the mock (tools/kvm_mock.py) or a real device. Prints PASS/FAIL per check and
exits non-zero if any check failed.

Side effects on a REAL device: one wrong login attempt (counts toward the 5-per-minute
lockout, so do not run it more than a few times a minute), and, unless --skip-input is given,
these input messages to the target: key 'a' down and up (types an 'a'), two absolute pointer
moves (no button; the second with wheel -1 vertical, +1 horizontal), one relative move (+5,-3),
the text "Hello, KVM!" (no line break), "keys" with two steps (Shift+H, I: types "Hi"), consumer
volume-up, system "wake", release, and release with stop (nothing is typing by then). Malformed "keys" messages must be refused and type nothing. The 429
lockout itself is deliberately not exercised.

Settings: the checks change `bright` (the Tab5 backlight) by 5 and send rejected requests that must
change nothing; every setting is put back to its earlier value at the end. The Wake-on-LAN checks
clear `wol_mac`, set a locally administered test MAC (02:00:5e:10:20:30) and send the "wol" action,
which on a real device puts one magic packet for that test MAC on the LAN (nothing owns it, so it
wakes nothing); `jiggle` is set to 10, 0 and 3600 for a moment (a target that was idle that long could get one
pointer nudge).

--destructive additionally runs what changes or restarts a real device, in this order, after the
normal checks: change the password and change it back, action usb_hid, action restart, action
usb_console (then usb_hid again), and action launcher last (a real Tab5 does not come back from
that one). Without --destructive none of those actions is sent and the password is never changed;
only the harmless rejections (wrong current password, too-short new password, unknown action) run.
"""
import argparse
import asyncio
import base64
import json
import os
import re
import struct
import sys
import time
from urllib.parse import urlparse

import aiohttp
from yarl import URL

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

    async def wait_pongs(self, ids, timeout):
        """Wait until a pong for every id in `ids` has arrived (or `timeout` s). A pong can
        wait behind a video frame still going out over a slow uplink."""
        end = time.monotonic() + timeout
        while time.monotonic() < end and not self.closed:
            if set(ids) <= {m.get("id") for _, m in self.of("pong")}:
                return True
            await asyncio.sleep(0.05)
        return False


async def run(base, password, skip_input, destructive=False):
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
        sent = {100 + i for i in range(4)}
        await conn.wait_pongs(sent, 3.0)
        pongs = {m.get("id") for _, m in conn.of("pong")}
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
        # A second frame goes out only while less than 64 KiB is unacknowledged (big 1080p
        # JPEG frames would otherwise hold status and pongs back).
        first_len = len(conn.frames[conn.acked][2]) if outstanding >= 1 else 0
        report("server uses its 2 credits before stopping (1 when that frame is 64 KiB or more)",
               outstanding == 2 or (outstanding == 1 and first_len >= 64 * 1024),
               f"outstanding {outstanding}, first unacknowledged frame {first_len} bytes")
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
            errs = [m for _, m in conn.of("error")]
            if any("codec not available" in str(m.get("msg", "")) for m in errs):
                print(f"SKIP  H.264 checks -- the server has no H.264 ({errs[-1]})", flush=True)
            else:
                # The encoder is there but sent nothing: that is a failure, not a skip.
                report("H.264 frames arrive within 5 s of codec=h264", False, f"none; errors {errs[-1:]}")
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
        # t0 (when codec=h264 was asked for) leads the arrivals, so a stall while the first
        # frame was still on its way counts too.
        arrivals = [t0] + [ts for ts, _, _ in h]
        gaps = [(a, b) for a, b in zip(seqs, seqs[1:]) if b != a + 1]
        # The server may skip frames only when the link stalled: it keeps the last 8 frames
        # (at most 0.5 s old) for a client that fell behind, then resyncs with a key frame.
        # A stall shows as a pause in arrivals before the gap: the frames in flight arrive
        # in a burst once it ends. The interval across the gap itself does not count (after
        # any skip the key frame takes a while), so a skip without a stall still fails.
        unexplained, stalls = [], []
        for j in range(1, len(h)):
            if seqs[j] != seqs[j - 1] + 1:
                w = arrivals[max(0, j - 7):j + 1]      # arrivals[j] is frame j - 1
                pause = max((b - a for a, b in zip(w, w[1:])), default=0)
                (stalls if pause > 0.25 else unexplained).append((seqs[j - 1], seqs[j], round(pause, 2)))
        report("with prompt acks the H.264 sequence numbers are consecutive (except after a link stall)",
               not unexplained,
               f"{len(h)} frames, gaps without a stall {unexplained[:3]}, after stalls {stalls[:3]}")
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
        # Wait for the first JPEG frame (a Wi-Fi stall can hold the link for a few seconds),
        # then a little longer: no H.264 may follow it.
        t_j = time.monotonic()
        i = 450
        while time.monotonic() - t_j < 6 and not any(h[1] == 1 for _, h, _ in conn.frames[n1:]) \
                and not conn.closed:
            await conn.send({"t": "ping", "id": i})
            i += 1
            await asyncio.sleep(0.25)
        await conn.pinging(1.0, i)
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
            {"t": "keys", "k": "0b020c00"},
            {"t": "consumer", "u": 233},
            {"t": "system", "a": "wake"},
            {"t": "release"},
            {"t": "release", "stop": True},
        ]
        for m in sent:
            await conn.send(m)
            await asyncio.sleep(0.02)
        await conn.send({"t": "video", "on": True})
        await conn.send({"t": "nonesuch", "x": 1})          # unknown messages are ignored
        await conn.send({"t": "ping", "id": 999, "extra": "ignored"})
        await conn.wait_pongs({999}, 3.0)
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

    async def c_keys_malformed():
        """keys: every malformed message gets {"t":"error"} and types nothing; the limit is 4096 steps."""
        conn = state["conn"]
        if skip_input or conn.closed:
            return report("malformed keys messages", True, "skipped (--skip-input)" if skip_input else "no connection")
        cases = {"no k": {"t": "keys"}, "k is an array of steps": {"t": "keys", "k": [[4, 0]]}, "k is empty": {"t": "keys", "k": ""},
                 "k is a number": {"t": "keys", "k": 4}, "4097 steps": {"t": "keys", "k": "0400" * 4097},
                 "3 digits": {"t": "keys", "k": "040"}, "5 digits": {"t": "keys", "k": "04000"},
                 "not hex": {"t": "keys", "k": "04zz"}, "a space inside": {"t": "keys", "k": "0400 0500"},
                 "usage 03": {"t": "keys", "k": "04000300"}, "usage 00": {"t": "keys", "k": "0000"},
                 "usage e8": {"t": "keys", "k": "e800"}, "k is null": {"t": "keys", "k": None}}
        missed = []
        for i, (name, msg) in enumerate(cases.items()):
            n = len(conn.of("error"))
            await conn.send(msg)
            await conn.send({"t": "ping", "id": 5000 + i})
            await conn.wait_pongs({5000 + i}, 3.0)
            if len(conn.of("error")) != n + 1:
                missed.append(name)
        report(f"malformed keys messages ({len(cases)} cases) each answer an error", not missed, f"no error for: {missed}")
        if state.get("mock"):
            async with anon.post("/mock/clear") as r:
                r.raise_for_status()
            top = {"t": "keys", "k": "".join("%02x%02x" % (0x04 + i % 26, 0x02 * (i % 2)) for i in range(4096))}
            n = len(conn.of("error"))
            await conn.send(top)
            await conn.send({"t": "ping", "id": 5999})
            await conn.wait_pongs({5999}, 3.0)
            async with anon.get("/mock/events") as r:
                got = (await r.json())["events"]
            report("keys with 4096 steps (the limit, 16 KiB of hex) is accepted", len(conn.of("error")) == n and got == [top],
                   f"errors {len(conn.of('error')) - n}, events {len(got)}")

    async def c_close_ws():
        if state["conn"]:
            await state["conn"].ws.close()
            await state["conn"].task

    async def c_framing():
        """The server's WebSocket frames as a browser reads them. Browsers fail the connection
        (1002, "WebSocket Protocol Error") on things aiohttp lets through: a 16-bit length below
        126 did that to every browser once a still picture made tiny H.264 frames."""
        host, port = u.hostname, u.port or 80
        rd, wr = await asyncio.wait_for(asyncio.open_connection(host, port), 5)
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            wr.write((f"GET /ws HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nOrigin: {origin}\r\n"
                      f"Cookie: skvm={state['token']}\r\n\r\n").encode())
            head = await asyncio.wait_for(rd.readuntil(b"\r\n\r\n"), 5)
            if b" 101 " not in head.split(b"\r\n", 1)[0]:
                return report("raw WebSocket upgrade", False, head.split(b"\r\n", 1)[0].decode(errors="replace"))

            def frame(text):            # a client frame: masked text
                p = text.encode()
                m = os.urandom(4)
                return bytes([0x81, 0x80 | len(p)]) + m + bytes(b ^ m[i & 3] for i, b in enumerate(p))

            wr.write(frame(json.dumps({"t": "video", "codec": "h264"})))
            bad, n, small = [], 0, 0
            t0 = time.monotonic()
            while time.monotonic() - t0 < 4 and len(bad) < 3:
                try:
                    h = await asyncio.wait_for(rd.readexactly(2), 2)
                except asyncio.TimeoutError:
                    continue
                rsv, op, masked, ln = (h[0] >> 4) & 7, h[0] & 15, h[1] >> 7, h[1] & 127
                ext = 0
                if ln == 126:
                    ln = int.from_bytes(await rd.readexactly(2), "big")
                    ext = 2
                elif ln == 127:
                    ln = int.from_bytes(await rd.readexactly(8), "big")
                    ext = 8
                payload = await rd.readexactly(ln)
                n += 1
                small += ln < 126
                why = []
                if rsv:
                    why.append("RSV bits set")
                if masked:
                    why.append("masked")
                if op not in (0, 1, 2, 8, 9, 10):
                    why.append(f"opcode {op}")
                if (ext == 2 and ln < 126) or (ext == 8 and ln < 65536):
                    why.append(f"length {ln} not in its shortest form")
                if op == 1:
                    try:
                        payload.decode("utf-8")
                    except UnicodeDecodeError:
                        why.append("text is not UTF-8")
                if why:
                    bad.append(f"frame {n} (opcode {op}, {ln} bytes): {', '.join(why)}")
                if op == 2 and ln >= 16:
                    wr.write(frame(json.dumps({"t": "ack", "seq": struct.unpack_from("<I", payload, 8)[0]})))
                elif op == 8:
                    break
            report("server frames are well formed as browsers require (RSV 0, unmasked, shortest length, UTF-8)",
                   not bad and n > 0, f"{n} frames ({small} under 126 bytes); {bad[:3]}")
        finally:
            wr.close()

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

    async def c_stream_timely():
        # A part ends where the next delimiter starts. If the delimiter only comes with the
        # next frame, every player shows each frame one frame late (Sentinel KVM up to
        # v0.1.4). Time from a JPEG's last byte to its closing delimiter, against the time
        # between frames.
        log, buf, t0 = [], b"", time.monotonic()
        async with http.get("/stream.mjpeg", timeout=aiohttp.ClientTimeout(total=None, sock_read=6)) as r:
            if r.status != 200:
                report("/stream.mjpeg closes each part with its JPEG", False, f"status {r.status}")
                return
            while time.monotonic() - t0 < 3:
                try:
                    chunk = await asyncio.wait_for(r.content.readany(), 3)
                except asyncio.TimeoutError:
                    break
                if not chunk:
                    break
                buf += chunk
                log.append((time.monotonic(), len(buf)))

        def arrival(pos):
            return next((t for t, n in log if n >= pos), None)

        delays, ends, i = [], [], 0
        while True:
            j = buf.find(b"--frame", i)
            h = buf.find(b"\r\n\r\n", j) if j >= 0 else -1
            if h < 0:
                break
            cl = [x for x in buf[j:h].split(b"\r\n") if x.lower().startswith(b"content-length:")]
            if not cl:
                i = h
                continue
            end = h + 4 + int(cl[0].split(b":")[1])
            nxt = buf.find(b"--frame", end)
            if end > len(buf) or nxt < 0:
                break
            delays.append(arrival(nxt + 7) - arrival(end))
            ends.append(arrival(end))
            i = end
        gaps = [b - a for a, b in zip(ends, ends[1:])]
        if len(delays) < 3:
            report("/stream.mjpeg closes each part with its JPEG", False, f"only {len(delays)} parts in 3 s")
            return
        d, g = sorted(delays)[len(delays) // 2], sorted(gaps)[len(gaps) // 2]
        report("/stream.mjpeg closes each part with its JPEG (not a frame later)", d < max(0.015, g * 0.3),
               f"delimiter {d * 1000:.0f} ms after the JPEG, frames {g * 1000:.0f} ms apart (median of {len(delays)})")

    # ---- logout -----------------------------------------------------------
    async def c_destructive():
        mock = state.get("mock")
        pw = {"cur": password}
        if mock:
            async with anon.post("/mock/clear") as r:
                r.raise_for_status()

        async def session(pw_=None):
            sess = aiohttp.ClientSession(base, cookie_jar=aiohttp.CookieJar(unsafe=True), timeout=T)
            st, _ = await post(sess, "/api/login", {"password": pw_ or pw["cur"]})
            if st != 200:
                await sess.close()
                raise RuntimeError(f"login failed with {st}")
            return sess

        # password change ends every other session, and can be changed back
        a, b = await session(), await session()
        new = password + "-chg9"
        try:
            st, body = await post(a, "/api/password", {"old": password, "new": new})
            pw["cur"] = new if st == 200 else password
            report("POST /api/password with the right current password -> 200", st == 200, f"got {st} {body!r}")
            async with b.get("/api/status") as r:
                report("another session is logged out by the password change", r.status == 401, f"got {r.status}")
            async with a.get("/api/status") as r:
                report("the session that changed it stays logged in", r.status == 200, f"got {r.status}")
            st, _ = await post(anon, "/api/login", {"password": password})
            report("old password no longer logs in", st == 401, f"got {st}")
            st, _ = await post(anon, "/api/login", {"password": new})
            report("new password logs in", st == 200, f"got {st}")
        finally:
            if pw["cur"] == new:
                st, _ = await post(a, "/api/password", {"old": new, "new": password})
                pw["cur"] = password if st == 200 else new
                report("password changed back to the original", st == 200, f"got {st}")
            await a.close()
            await b.close()

        async def act(name, action, back=True):
            sess = await session()
            ws = await sess.ws_connect("/ws", headers={"Origin": origin}, timeout=WS_T, max_msg_size=0)
            conn = Conn(ws)
            await asyncio.sleep(0.3)
            ck = sess.cookie_jar.filter_cookies(URL(base)).get("skvm")
            old_cookie = f"skvm={ck.value}" if ck else ""
            st, body = await post(sess, "/api/action", {"a": action})
            report(f"action {action} -> 200 {{ok:true}}", st == 200 and isinstance(body, dict) and body.get("ok") is True,
                   f"got {st} {body!r}")
            t0 = time.monotonic()
            while not conn.closed and time.monotonic() - t0 < 6:
                await asyncio.sleep(0.1)
            report(f"action {action}: the WebSocket is closed", conn.closed, f"after {time.monotonic() - t0:.1f}s")
            await sess.close()
            if not back:
                return
            t0 = time.monotonic()
            up = False
            while time.monotonic() - t0 < 40 and not up:
                await asyncio.sleep(0.5)
                try:
                    async with anon.get("/api/status", timeout=aiohttp.ClientTimeout(total=3)) as r:
                        up = r.status in (200, 401)
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    pass
            report(f"after {action} the device answers again", up, f"after {time.monotonic() - t0:.1f}s")
            if up and old_cookie:
                async with anon.get("/api/status", headers={"Cookie": old_cookie}) as r:
                    report(f"after {action} the old session is gone", r.status == 401, f"got {r.status}")
            return up

        s_ = await session()
        st, body = await post(s_, "/api/action", {"a": "usb_hid"})
        report("action usb_hid -> 200", st == 200 and isinstance(body, dict) and body.get("ok") is True, f"got {st} {body!r}")
        await s_.close()
        await act("restart", "restart")
        up = await act("usb_console", "usb_console")
        if up:
            s_ = await session()
            st, _ = await post(s_, "/api/action", {"a": "usb_hid"})
            report("action usb_hid puts USB-C back as the keyboard", st == 200, f"got {st}")
            await s_.close()
        await act("launcher", "launcher", back=bool(mock))
        if mock:
            async with anon.get("/mock/events") as r:
                got = [e for e in (await r.json())["events"]]
            report("mock recorded the actions in order",
                   got == [{"t": "action", "a": a_} for a_ in ("usb_hid", "restart", "usb_console", "usb_hid", "launcher")],
                   repr(got))

    async def c_logout():
        tok = state["token"]
        async with http.post("/api/logout") as r:
            body = await j(r)
            report("POST /api/logout -> 200 {ok:true}", r.status == 200 and isinstance(body, dict)
                   and body.get("ok") is True, f"got {r.status} {body!r}")
        async with anon.get("/api/status", headers={"Cookie": f"skvm={tok}"}) as r:
            report("old cookie is rejected after logout", r.status == 401, f"got {r.status}")

    async def post(sess, path, body):
        async with sess.post(path, json=body) as r:
            return r.status, await j(r)

    async def get_settings():
        async with http.get("/api/settings") as r:
            return r.status, await j(r)

    async def restore_settings():
        base = state.get("settings0")
        if not base or state.get("restored"):
            return
        st, now = await get_settings()
        diff = {k: v for k, v in base.items() if not isinstance(now, dict) or now.get(k) != v}
        if diff:
            await post(http, "/api/settings", diff)
        st, now = await get_settings()
        state["restored"] = True
        report("settings are back at their earlier values", now == base, f"wanted {base}, have {now}")

    async def c_settings():
        async with anon.get("/api/settings") as r:
            report("GET /api/settings without cookie -> 401", r.status == 401, f"got {r.status}")
        st, _ = await post(anon, "/api/settings", {"bright": 50})
        report("POST /api/settings without cookie -> 401", st == 401, f"got {st}")
        st, cur = await get_settings()
        if not report("GET /api/settings -> 200 JSON", st == 200 and isinstance(cur, dict), f"got {st}"):
            return
        problems = settings_problems(cur)
        report("settings has the 13 keys, values in range, usb_boot hid/console, jiggle 0 or 10-3600, wol_mac empty or a MAC, "
               "vnc_port 0-65535, local_touch direct/trackpad",
               not problems,
               "; ".join(problems) or repr(cur))
        if problems:
            return
        state["settings0"] = dict(cur)
        b0 = cur["bright"]
        b1 = b0 + 5 if b0 <= 95 else b0 - 5
        st, body = await post(http, "/api/settings", {"bright": b1})
        report("POST valid setting -> 200 {ok:true}", st == 200 and isinstance(body, dict) and body.get("ok") is True,
               f"got {st} {body!r}")
        st, after = await get_settings()
        report("the new value reads back and nothing else changed",
               after == dict(cur, bright=b1), f"wanted bright={b1}, got {after}")
        # rejected requests: out of range / bad value, each next to a valid change that must not stick
        b2 = b1 + 5 if b1 <= 95 else b1 - 5
        bad = [("h264_kbps", 199), ("h264_kbps", 20001), ("h264_fps", 4), ("h264_fps", 61),
               ("h264_gop_s", 0), ("h264_gop_s", 11), ("h264_max_w", 319), ("h264_max_w", 1921),
               ("cap_w", 319), ("cap_w", 3841), ("cap_h", 239), ("cap_h", 2161), ("cap_fps", 4),
               ("cap_fps", 61), ("bright", 9), ("bright", 101), ("usb_boot", "bogus"),
               ("jiggle", 1), ("jiggle", 9), ("jiggle", 3601), ("jiggle", -1), ("jiggle", "10"), ("jiggle", True),
               ("wol_mac", "bogus"), ("wol_mac", "aa:bb:cc:dd:ee"), ("wol_mac", "aa:bb:cc:dd:ee:ff:00"),
               ("wol_mac", "aa:bb-cc:dd:ee:ff"), ("wol_mac", "aabbccddeeff"), ("wol_mac", "gg:bb:cc:dd:ee:ff"),
               ("wol_mac", 5)]
        wrong = []
        for k, v in bad:
            st, body = await post(http, "/api/settings", {"bright": b2, k: v} if k != "bright" else {k: v})
            if st != 400 or not isinstance(body, dict) or body.get("ok") is not False or not body.get("error"):
                wrong.append((k, v, st, body))
        report(f"out-of-range values ({len(bad)} cases) -> 400 {{ok:false,error:text}}", not wrong, repr(wrong[:2]))
        st, now = await get_settings()
        report("rejected requests changed nothing (all-or-nothing)", now == after, f"wanted {after}, got {now}")
        st, body = await post(http, "/api/settings", {"nonesuch": 1})
        report("unknown settings key -> 400 with an error text",
               st == 400 and isinstance(body, dict) and body.get("ok") is False and bool(body.get("error")),
               f"got {st} {body!r}")
        st, body = await post(http, "/api/settings", {"bright": b2, "nonesuch": 1})
        st2, now = await get_settings()
        report("unknown key next to a valid one: 400 and the valid one is not applied",
               st == 400 and now == after, f"status {st}, settings {now}")
        await c_wol_jiggle()
        await restore_settings()

    async def c_wol_jiggle():
        test_mac = "02:00:5e:10:20:30"
        mock = state.get("mock")

        def err_body(body):
            return isinstance(body, dict) and body.get("ok") is False and bool(body.get("error"))

        st, body = await post(http, "/api/settings", {"wol_mac": ""})
        report("wol_mac '' clears it -> 200", st == 200 and isinstance(body, dict) and body.get("ok") is True,
               f"got {st} {body!r}")
        st, body = await post(http, "/api/action", {"a": "wol"})
        report("action wol without a MAC -> 409 {ok:false,error:text}", st == 409 and err_body(body), f"got {st} {body!r}")
        st, body = await post(http, "/api/action", {"a": "wol", "mac": "not a mac"})
        report("action wol with a bad mac in the body -> 400", st == 400 and err_body(body), f"got {st} {body!r}")
        st, body = await post(http, "/api/action", {"a": "wol", "mac": 5})
        report("action wol with a mac that is not a string -> 400", st == 400 and err_body(body), f"got {st} {body!r}")
        for v in ("02-00-5E-10-20-30", "02:00:5E:10:20:30", test_mac):
            st, body = await post(http, "/api/settings", {"wol_mac": v})
            st2, now = await get_settings()
            report(f"wol_mac {v} -> 200 and reads back as {test_mac}",
                   st == 200 and st2 == 200 and isinstance(now, dict) and now.get("wol_mac") == test_mac,
                   f"got {st} {body!r}, then {now.get('wol_mac') if isinstance(now, dict) else now!r}")
        if mock:
            async with anon.post("/mock/clear") as r:
                r.raise_for_status()
        st, body = await post(http, "/api/action", {"a": "wol"})
        report("action wol with wol_mac set -> 200 {ok:true}", st == 200 and isinstance(body, dict) and body.get("ok") is True,
               f"got {st} {body!r}")
        if mock:
            async with anon.get("/mock/events") as r:
                ev = [e for e in (await r.json())["events"] if e.get("a") == "wol"]
            want = (b"\xff" * 6 + bytes.fromhex(test_mac.replace(":", "")) * 16).hex()
            report("mock recorded one 102-byte magic packet: 6 x ff, then the MAC 16 times",
                   len(ev) == 1 and ev[0].get("packet") == want and len(want) == 204,
                   f"got {[e.get('packet') for e in ev]!r}")
        st, body = await post(http, "/api/action", {"a": "wol", "mac": "02:00:5e:10:20:31"})
        report("action wol with a mac in the body (this once) -> 200", st == 200 and isinstance(body, dict) and body.get("ok") is True,
               f"got {st} {body!r}")
        st, now = await get_settings()
        report("a mac in the action does not change wol_mac", isinstance(now, dict) and now.get("wol_mac") == test_mac,
               f"got {now!r}")
        st, body = await post(anon, "/api/action", {"a": "wol"})
        report("action wol without a cookie -> 401", st == 401, f"got {st}")

        for v in (10, 0, 3600):
            st, body = await post(http, "/api/settings", {"jiggle": v})
            st2, now = await get_settings()
            report(f"jiggle {v} -> 200 and reads back", st == 200 and isinstance(now, dict) and now.get("jiggle") == v,
                   f"got {st} {body!r}, then {now.get('jiggle') if isinstance(now, dict) else now!r}")
        async with http.get("/api/status") as r:
            stat = await j(r)
        report("/api/status reports jiggle (the setting in effect)",
               isinstance(stat, dict) and stat.get("jiggle") == 3600, f"got {stat.get('jiggle') if isinstance(stat, dict) else stat!r}")
        st, body = await post(http, "/api/settings", {"jiggle": 0})
        async with http.get("/api/status") as r:
            stat = await j(r)
        report("jiggle 0 turns it off; /api/status says 0", st == 200 and isinstance(stat, dict) and stat.get("jiggle") == 0,
               f"got {st}, status jiggle {stat.get('jiggle') if isinstance(stat, dict) else stat!r}")

    async def c_password_rejections():
        st, _ = await post(anon, "/api/password", {"old": password, "new": "whatever1"})
        report("POST /api/password without cookie -> 401", st == 401, f"got {st}")
        st, body = await post(http, "/api/password", {"old": password + "-wrong", "new": "valid-new-pw-1"})
        report("wrong current password -> 403", st == 403 and isinstance(body, dict) and body.get("ok") is False,
               f"got {st} {body!r}")
        st, body = await post(http, "/api/password", {"old": password, "new": "abc"})
        report("new password shorter than 6 -> 400", st == 400 and isinstance(body, dict) and body.get("ok") is False,
               f"got {st} {body!r}")
        st, body = await post(http, "/api/password", {"old": password, "new": "x" * 65})
        report("new password longer than 64 -> 400", st == 400, f"got {st}")
        st, body = await post(anon, "/api/login", {"password": password})
        report("password unchanged after the rejected changes (login still works)", st == 200, f"got {st}")
        st, body = await post(anon, "/api/action", {"a": "restart"})
        report("POST /api/action without cookie -> 401 (nothing restarted)", st == 401, f"got {st}")
        st, body = await post(http, "/api/action", {"a": "nonesuch"})
        report("unknown action -> 400", st == 400 and isinstance(body, dict) and body.get("ok") is False,
               f"got {st} {body!r}")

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
            await step("malformed keys", c_keys_malformed())
            await step("close ws", c_close_ws())
            await step("framing", c_framing())
        await step("snapshot", c_snapshot())
        await step("stream", c_stream())
        await step("stream timing", c_stream_timely())
        await step("settings", c_settings())
        await step("restore", restore_settings())
        await step("password rejections", c_password_rejections())
        await step("logout", c_logout())
        if destructive:
            await step("destructive", c_destructive())
    finally:
        await step("restore", restore_settings())
        if state["conn"]:
            await state["conn"].ws.close()
        await http.close()
        await anon.close()


SETTING_RANGES = {"h264_kbps": (200, 20000), "h264_fps": (5, 60), "h264_gop_s": (1, 10),
                  "h264_max_w": (320, 1920), "cap_w": (320, 3840), "cap_h": (240, 2160),
                  "cap_fps": (5, 60), "bright": (10, 100)}


def settings_problems(s):
    out = []
    if not isinstance(s, dict):
        return ["not an object"]
    for k, (lo, hi) in SETTING_RANGES.items():
        v = s.get(k)
        if k not in s:
            out.append(f"missing {k}")
        elif isinstance(v, bool) or not isinstance(v, int):
            out.append(f"{k} is {type(v).__name__}")
        elif not lo <= v <= hi:
            out.append(f"{k}={v} outside {lo}-{hi}")
    if s.get("usb_boot") not in ("hid", "console"):
        out.append(f"usb_boot={s.get('usb_boot')!r}")
    jg = s.get("jiggle")
    if "jiggle" not in s:
        out.append("missing jiggle")
    elif isinstance(jg, bool) or not isinstance(jg, int) or (jg != 0 and not 10 <= jg <= 3600):
        out.append(f"jiggle={jg!r} not 0 or 10-3600")
    mac = s.get("wol_mac")
    if "wol_mac" not in s:
        out.append("missing wol_mac")
    elif not isinstance(mac, str) or (mac and not re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", mac)):
        out.append(f"wol_mac={mac!r} not empty or aa:bb:cc:dd:ee:ff")
    vp = s.get("vnc_port")
    if isinstance(vp, bool) or not isinstance(vp, int) or not 0 <= vp <= 65535:
        out.append(f"vnc_port={vp!r} not 0-65535")
    if s.get("local_touch") not in ("direct", "trackpad"):
        out.append(f"local_touch={s.get('local_touch')!r}")
    return out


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
                 (("net", "if"), str), (("net", "mode"), str), (("net", "ip"), str),
                 (("eth", "state"), str), (("eth", "ip"), str), (("eth", "mbps"), int),
                 (("eth", "adapter"), str),
                 (("clients",), int), (("jiggle",), int)]:
        need(s, p, t)
    v = s.get("video") if isinstance(s, dict) else None
    if isinstance(v, dict) and v.get("source") not in ("uvc", "csi", "test", "none"):
        out.append(f"video.source {v.get('source')!r} not uvc/csi/test/none")
    u = s.get("usb") if isinstance(s, dict) else None
    if isinstance(u, dict) and u.get("mode") not in ("hid", "console"):
        out.append(f"usb.mode {u.get('mode')!r} not hid/console")
    n = s.get("net") if isinstance(s, dict) else None
    if isinstance(n, dict) and n.get("if") not in ("eth", "wifi", "none"):
        out.append(f"net.if {n.get('if')!r} not eth/wifi/none")
    if isinstance(n, dict) and n.get("mode") not in ("auto", "wifi", "eth"):
        out.append(f"net.mode {n.get('mode')!r} not auto/wifi/eth")
    jg = s.get("jiggle") if isinstance(s, dict) else None
    if isinstance(jg, int) and not isinstance(jg, bool) and jg != 0 and not 10 <= jg <= 3600:
        out.append(f"jiggle {jg} not 0 or 10-3600")
    e = s.get("eth") if isinstance(s, dict) else None
    if isinstance(e, dict) and e.get("state") not in ("none", "no-link", "dhcp", "up"):
        out.append(f"eth.state {e.get('state')!r} not none/no-link/dhcp/up")
    return out


def main():
    ap = argparse.ArgumentParser(description="Sentinel KVM protocol test (see docs/kvm/protocol.md)")
    ap.add_argument("url", help="e.g. http://127.0.0.1:8080")
    ap.add_argument("--password", default="test1234")
    ap.add_argument("--destructive", action="store_true",
                    help="also change the password (and back) and send actions usb_hid, restart, usb_console "
                         "and launcher; a real Tab5 restarts and does not come back from launcher")
    ap.add_argument("--skip-input", action="store_true",
                    help="do not send input messages (keeps a real target untouched)")
    args = ap.parse_args()
    t0 = time.monotonic()
    try:
        asyncio.run(asyncio.wait_for(run(args.url.rstrip("/"), args.password, args.skip_input, args.destructive),
                         150 if args.destructive else 60))
    except asyncio.TimeoutError:
        report("whole run finished within 60 s", False, "timed out")
    except aiohttp.ClientError as e:
        report("server reachable", False, f"{type(e).__name__}: {e}")
    fails = results.count(False)
    print(f"\n{len(results) - fails} passed, {fails} failed in {time.monotonic() - t0:.1f}s")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
