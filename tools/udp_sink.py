#!/usr/bin/env python3
"""Receive the datagrams of the Tab5's `udpblast` and report what arrived.

  tools/udp_sink.py [--port 5002] [--seconds 20] [--idle 2] [--json]

Each datagram starts with a 32-bit sequence number and the sender's 64-bit microsecond
clock (big-endian). The sink stops `--idle` seconds after the last datagram (or after
`--seconds`) and prints one line: received, lost, loss bursts (runs of consecutive missing
sequence numbers), reordered and duplicated datagrams, the receive rate, and the longest
gap between arrivals (a stall on the link shows here). Run it before `udpblast` starts:

  tools/udp_sink.py --port 5002 &
  tools/sappctl.py cmd udpblast <this PC's IP> 5002 10 20000
"""
import argparse
import json
import socket
import struct
import sys
import time


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=5002)
    ap.add_argument("--seconds", type=float, default=30.0, help="give up this long after starting")
    ap.add_argument("--idle", type=float, default=2.0, help="stop this long after the last datagram")
    ap.add_argument("--json", action="store_true", help="print the summary as JSON")
    ap.add_argument("--bursts", type=int, default=0, metavar="N",
                    help="also list every loss burst of at least N datagrams: when it started, how "
                         "long it was, and the one-way delay (relative to the run's lowest) just "
                         "before and after it. Delay that climbs before a burst says datagrams "
                         "were waiting in a queue when the loss happened (the queue overflowing, "
                         "or retries running out while the link was slow); flat delay points to "
                         "loss on air with the link otherwise keeping up")
    a = ap.parse_args()
    arrivals = {}                # seq -> (receive time, send time in s)

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20)
    s.bind(("0.0.0.0", a.port))
    s.settimeout(0.2)
    start = time.monotonic()
    seen = set()
    first_t = last_t = None
    max_seq = -1
    dup = reorder = nbytes = 0
    max_gap = 0.0
    gaps_200 = 0                 # arrivals that came more than 200 ms after the previous one
    size = 0
    while True:
        now = time.monotonic()
        if now - start > a.seconds or (last_t is not None and now - last_t > a.idle):
            break
        try:
            data = s.recv(2048)
        except socket.timeout:
            continue
        t = time.monotonic()
        if len(data) < 12:
            continue
        seq, = struct.unpack(">I", data[:4])
        size = len(data)
        if last_t is not None:
            g = t - last_t
            max_gap = max(max_gap, g)
            gaps_200 += g > 0.2
        if first_t is None:
            first_t = t
        last_t = t
        if seq in seen:
            dup += 1
            continue
        if seq < max_seq:
            reorder += 1
        seen.add(seq)
        if a.bursts:
            arrivals[seq] = (t, struct.unpack(">Q", data[4:12])[0] / 1e6)
        max_seq = max(max_seq, seq)
        nbytes += len(data)

    got = len(seen)
    expected = max_seq + 1 if max_seq >= 0 else 0
    lost = expected - got
    bursts = {}
    if got:
        run = 0
        for q in range(expected):
            if q in seen:
                if run:
                    bursts[run] = bursts.get(run, 0) + 1
                run = 0
            else:
                run += 1
        if run:
            bursts[run] = bursts.get(run, 0) + 1
    dur = (last_t - first_t) if got > 1 else 0.0
    out = {
        "received": got, "expected": expected, "lost": lost,
        "loss_pct": round(100.0 * lost / expected, 2) if expected else 0.0,
        "bursts": dict(sorted(bursts.items())), "reordered": reorder, "duplicates": dup,
        "size": size, "seconds": round(dur, 2),
        "mbit_s": round(nbytes * 8 / dur / 1e6, 2) if dur else 0.0,
        "max_gap_ms": round(max_gap * 1000, 1), "gaps_over_200ms": gaps_200,
    }
    if a.bursts and arrivals:
        # One-way delay up to a constant (the two clocks are not synchronised): receive time
        # minus send time, relative to the smallest seen in the run.
        owd = {q: r - s for q, (r, s) in arrivals.items()}
        base = min(owd.values())
        t_send0 = min(s for _, s in arrivals.values())
        lines = []
        q = 0
        while q < expected:
            if q in seen:
                q += 1
                continue
            start = q
            while q < expected and q not in seen:
                q += 1
            n = q - start
            if n < a.bursts:
                continue
            before = [owd[k] for k in range(max(0, start - 30), start) if k in owd]
            after = owd.get(q)
            prev = arrivals.get(start - 1)
            at = (prev[1] - t_send0) if prev else 0.0
            lines.append(f"burst at {at:7.3f} s len {n:4d}  delay before: last {1000 * (before[-1] - base) if before else -1:6.1f} ms "
                         f"max30 {1000 * (max(before) - base) if before else -1:6.1f} ms  after {1000 * (after - base) if after is not None else -1:6.1f} ms")
        out["burst_list"] = lines
        p = sorted(owd.values())
        out["delay_ms_p50_p99_max"] = [round(1000 * (p[len(p) // 2] - base), 1), round(1000 * (p[int(len(p) * 0.99)] - base), 1),
                                       round(1000 * (p[-1] - base), 1)]
    if a.json:
        print(json.dumps(out))
    else:
        b = " ".join(f"{k}x{v}" for k, v in out["bursts"].items()) or "-"
        print(f"udp_sink received {got} of {expected} lost {lost} ({out['loss_pct']}%) bursts(len x count) {b} "
              f"reordered {reorder} dup {dup} {out['mbit_s']} Mbit/s over {out['seconds']} s "
              f"max_gap {out['max_gap_ms']} ms gaps>200ms {gaps_200}")
        if a.bursts:
            print(f"delay above minimum p50/p99/max: {out.get('delay_ms_p50_p99_max')} ms")
            for line in out.get("burst_list", []):
                print(line)
    return 0 if got else 1


if __name__ == "__main__":
    sys.exit(main())
