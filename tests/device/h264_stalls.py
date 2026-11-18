#!/usr/bin/env python3
"""Watch an H.264 stream for stalls: how often the picture would freeze, and for how long.

  tests/device/h264_stalls.py http://<ip> PASSWORD [--seconds 300] [--json out.json] [--csv frames.csv]

A viewer that acknowledges every frame as soon as it arrives (an ideal decoder), so what it
sees is the KVM and the network, not a browser. Each frame's delay is its arrival time on this
PC minus its capture time on the KVM's clock, less the smallest such difference in the run
(so 0 ms is the fastest frame seen; the clocks are not synchronised). A ping every second on
the same WebSocket gives the round trip of a small message.

Prints frames, frames per second, Mbit/s, skipped frames (gaps in the sequence numbers), key
frames, gaps between arrivals over 0.3 s, 0.5 s and 1 s, the longest, "frozen" seconds (the
time beyond 0.3 s in every such gap), and percentiles of the frame delay and the ping round
trip. Run it while the KVM shows a moving picture (`cap test` makes one), and compare settings
with several interleaved runs: Wi-Fi varies from minute to minute. Needs aiohttp.
"""
import argparse
import asyncio
import json
import struct
import sys
import time

import aiohttp

HDR = struct.Struct("<BBHHHII")
GAP = 0.3
T0_EPOCH = [0.0]     # wall clock at t0, to line runs up with packet captures


def pct(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p / 100 * len(xs)))]


async def watch(base, password, seconds, probe_rate=0, probes=None):
    frames, pings = [], []
    jar = aiohttp.CookieJar(unsafe=True)
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=10)
    async with aiohttp.ClientSession(base, cookie_jar=jar, timeout=timeout) as http:
        async with http.post("/api/login", json={"password": password}) as r:
            if r.status != 200:
                sys.exit(f"login: HTTP {r.status}")
        ws = await http.ws_connect("/ws", headers={"Origin": base.rstrip("/")}, max_msg_size=0,
                                   heartbeat=None)
        await ws.send_str(json.dumps({"t": "video", "codec": "h264"}))
        sent = {}
        t0 = time.monotonic()
        T0_EPOCH[0] = time.time()

        async def pinger():
            i = 0
            while True:
                sent[i] = time.monotonic()
                await ws.send_str(json.dumps({"t": "ping", "id": i}))
                i += 1
                await asyncio.sleep(1)

        async def prober():
            # Downlink probe: UDP to a closed port on the KVM; the payload length carries the
            # sequence number (100 + seq % 1000 bytes), so a device trace (wtrace) can time
            # each one's arrival without the KVM listening.
            import socket
            host = base.split("//", 1)[-1].split("/")[0].split(":")[0]
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            i = 0
            while True:
                probes.append((i, time.monotonic() - t0))
                s.sendto(b"p" * (100 + i % 1000), (host, 50998))
                i += 1
                await asyncio.sleep(1 / probe_rate)

        ptask = asyncio.create_task(pinger())
        qtask = asyncio.create_task(prober()) if probe_rate else None
        try:
            while time.monotonic() - t0 < seconds:
                try:
                    msg = await asyncio.wait_for(ws.receive(), timeout=max(0.1, seconds - (time.monotonic() - t0)))
                except asyncio.TimeoutError:
                    break
                now = time.monotonic()
                if msg.type == aiohttp.WSMsgType.BINARY:
                    ver, fmt, w, h, _, seq, cap = HDR.unpack_from(msg.data)
                    frames.append((now - t0, seq, fmt, len(msg.data) - HDR.size, cap))
                    if fmt in (2, 3):
                        await ws.send_str(json.dumps({"t": "ack", "seq": seq}))
                elif msg.type == aiohttp.WSMsgType.TEXT:
                    m = json.loads(msg.data)
                    if m.get("t") == "pong" and m.get("id") in sent:
                        pings.append((now - t0, now - sent.pop(m["id"])))
                elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSE):
                    print(f"WebSocket closed after {now - t0:.1f} s", file=sys.stderr)
                    break
        finally:
            ptask.cancel()
            if qtask:
                qtask.cancel()
            await ws.close()
    return frames, pings, len(sent)


def summarise(frames, pings, lost_pings, seconds):
    h264 = [f for f in frames if f[2] in (2, 3)]
    out = {"seconds": seconds, "frames": len(h264), "lost_pings": lost_pings}
    if len(h264) < 2:
        return out
    span = h264[-1][0] - h264[0][0]
    gaps = [b[0] - a[0] for a, b in zip(h264, h264[1:])]
    skipped = sum(max(0, b[1] - a[1] - 1) for a, b in zip(h264, h264[1:]))
    offs = [f[0] * 1000 - f[4] for f in h264]
    base = min(offs)
    delay = [o - base for o in offs]
    rtt = [p[1] * 1000 for p in pings]
    out.update({
        "fps": round(len(h264) / span, 2) if span else None,
        "mbit_s": round(sum(f[3] for f in h264) * 8 / span / 1e6, 3) if span else None,
        "skipped": skipped,
        "keys": sum(1 for f in h264 if f[2] == 2),
        "gaps_0.3": sum(1 for g in gaps if g > 0.3),
        "gaps_0.5": sum(1 for g in gaps if g > 0.5),
        "gaps_1": sum(1 for g in gaps if g > 1.0),
        "longest_gap": round(max(gaps), 3),
        "frozen_s": round(sum(g - GAP for g in gaps if g > GAP), 2),
        "delay_ms": {p: round(pct(delay, p)) for p in (50, 95, 99, 100)},
        "late_0.5": sum(1 for d in delay if d > 500),
        "rtt_ms": {p: round(pct(rtt, p)) for p in (50, 95, 99, 100)} if rtt else None,
        "gap_times": [round(h264[i + 1][0], 2) for i, g in enumerate(gaps) if g > 0.5],
    })
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url")
    ap.add_argument("password")
    ap.add_argument("--seconds", type=float, default=300)
    ap.add_argument("--json", help="write the summary here")
    ap.add_argument("--csv", help="write one line per frame here: t, seq, format, bytes, capture ms")
    ap.add_argument("--probe", type=float, default=0, metavar="PER_S",
                    help="also send this many UDP probes a second to the KVM (port 50998, for wtrace)")
    a = ap.parse_args()
    probes = []
    frames, pings, lost = asyncio.run(watch(a.url.rstrip("/"), a.password, a.seconds, a.probe, probes))
    s = summarise(frames, pings, lost, a.seconds)
    s["t0_epoch"] = round(T0_EPOCH[0], 3)
    if probes and a.csv:
        with open(a.csv.rsplit(".", 1)[0] + "-probes.csv", "w") as f:
            f.write("seq,t\n")
            for q in probes:
                f.write("%d,%.4f\n" % q)
    if a.csv:
        with open(a.csv, "w") as f:
            f.write("t,seq,format,bytes,capture_ms\n")
            for fr in frames:
                f.write("%.4f,%d,%d,%d,%d\n" % fr)
    if a.json:
        with open(a.json, "w") as f:
            json.dump(s, f, indent=1)
    print(json.dumps({k: v for k, v in s.items() if k != "gap_times"}))
    if s.get("gap_times"):
        print("gaps over 0.5 s end at:", " ".join(str(t) for t in s["gap_times"][:40]))
    sys.exit(0 if s.get("frames", 0) > 1 else 1)


if __name__ == "__main__":
    main()
