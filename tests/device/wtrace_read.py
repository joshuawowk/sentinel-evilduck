#!/usr/bin/env python3
"""Fetch and read the Wi-Fi data path trace of a development build (CONFIG_SAPP_NET_TRACE).

  tests/device/wtrace_read.py fetch OUT.bin [--from MS]      over USB (or -n IP, as sappctl)
  tests/device/wtrace_read.py gaps OUT.bin FRAMES.csv [--gap 0.5] [--bins 50]

`fetch` saves the device's event ring (`wtrace dump`). `gaps` takes the per-frame CSV of
tests/device/h264_stalls.py from the same run, finds each gap between frame arrivals longer
than --gap seconds, places it on the device's clock (frames carry their capture time), and
prints what the Wi-Fi data path did from 0.3 s before the gap to its end, in --bins ms steps:
  tx    frames lwIP handed to the Wi-Fi netif (a "!" count: refused, e.g. the C6 said stop)
  wr    SDIO block writes to the C6, and the slowest in ms
  tok   reads of the C6's free-buffer counter (the host waits for buffers with these), and
        whether the counter moved (the C6 freed buffers)
  thr   the C6's throttle flag (1: the host refuses Wi-Fi frames)
  rx    frames received from the C6 (ACKs and requests from the PC)
"""
import argparse
import bisect
import csv
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))

REC = struct.Struct("<IBBH")
TX, RX, SWR, SWR_ERR, SRD, SRD_ERR, TOK, REG, THR, MARK, RXP = range(1, 12)


def fetch(a):
    import sappctl
    ns = argparse.Namespace(port=a.port, net=a.net, password=a.password, verbose=False, timeout=60)
    con = sappctl.connect(ns)
    ok, msg, info, blob = con.cmd("wtrace dump %d" % a.frm, timeout=120)
    if not ok:
        sys.exit("wtrace dump: " + msg)
    open(a.out, "wb").write(blob)
    print(f"{len(blob) // REC.size} events -> {a.out} ({msg})")


def load(path):
    d = open(path, "rb").read()
    ev = []
    hi, last = 0, None
    for i in range(0, len(d) - REC.size + 1, REC.size):
        t, e, x, v = REC.unpack_from(d, i)
        if last is not None and t < last and last - t > 1 << 31:
            hi += 1 << 32           # the 32-bit microsecond clock wrapped (71 minutes)
        last = t
        ev.append(((t + hi) / 1000.0, e, x, v))
    ev.sort(key=lambda r: r[0])
    return ev


def gaps(a):
    ev = load(a.trace)
    rows = list(csv.DictReader(open(a.frames)))
    fr = [(float(r["t"]), int(r["capture_ms"])) for r in rows if r["format"] in ("2", "3")]
    if len(fr) < 2 or not ev:
        sys.exit("nothing to compare")
    d0 = min(t * 1000 - c for t, c in fr)      # arrival (PC, ms) minus capture (device, ms), fastest frame

    def dev_ms(t):
        return t * 1000 - d0

    print(f"{len(ev)} events from {ev[0][0] / 1000:.1f} to {ev[-1][0] / 1000:.1f} s device time; "
          f"{len(fr)} frames; device = PC arrival - {d0:.0f} ms (+ the fastest frame's latency)")
    tot = {k: 0 for k in ("tx", "refused", "wr", "tok", "rx", "thr_on")}
    for _, e, x, v in ev:
        if e == TX:
            tot["tx"] += 1
            tot["refused"] += 1 if x else 0
        elif e == SWR:
            tot["wr"] += 1
        elif e == TOK:
            tot["tok"] += 1
        elif e == RX:
            tot["rx"] += 1
        elif e == THR and x:
            tot["thr_on"] += 1
    print("whole trace:", tot)
    times = [x[0] for x in ev]
    n = 0
    for (t1, _), (t2, _) in zip(fr, fr[1:]):
        if t2 - t1 <= a.gap:
            continue
        n += 1
        g0, g1 = dev_ms(t1), dev_ms(t2)
        lo, hi = g0 - 300, g1
        print(f"\ngap {n}: {t2 - t1:.3f} s, frames at PC {t1:.2f}-{t2:.2f} s = device {g0 / 1000:.2f}-{g1 / 1000:.2f} s")
        print("   ms   tx(!)  wr(max ms)  tok(moved)  thr  rx")
        thr = None
        for s in ev[:bisect.bisect_left(times, lo)]:
            if s[1] == THR:
                thr = s[2]
        tokv = None
        for b in range(int(lo), int(hi), a.bins):
            sel = ev[bisect.bisect_left(times, b):bisect.bisect_left(times, b + a.bins)]
            tx = sum(1 for s in sel if s[1] == TX)
            ref = sum(1 for s in sel if s[1] == TX and s[2])
            wr = [s[3] for s in sel if s[1] in (SWR, SWR_ERR)]
            werr = sum(1 for s in sel if s[1] in (SWR_ERR, SRD_ERR))
            toks = [s[3] for s in sel if s[1] == TOK]
            moved = sum(1 for p, q in zip([tokv] + toks, toks) if p is not None and p != q)
            if toks:
                tokv = toks[-1]
            for s in sel:
                if s[1] == THR:
                    thr = s[2]
            rx = sum(1 for s in sel if s[1] == RX)
            mark = " <- gap" if b >= g0 and b - a.bins < g0 else ""
            print(f"{b - g0:6.0f} {tx:4d}({ref:2d}) {len(wr):4d}({max(wr) / 1000 if wr else 0:6.1f}) "
                  f"{len(toks):5d}({moved:3d})  {thr if thr is not None else '-'}  {rx:3d}"
                  f"{' ERR %d' % werr if werr else ''}{mark}")
        kinds = {}
        for s in ev[bisect.bisect_left(times, g0 + 100):bisect.bisect_left(times, g1)]:
            if s[1] == RX and not s[2] & 0x13:
                k = "tcp" if s[2] & 0x20 else "unicast"
                kinds[k] = kinds.get(k, 0) + 1
            elif s[1] == RXP:
                grp = "bcast" if s[2] & 2 else "mcast" if s[2] & 1 else "ucast"
                ip = {1: "v4", 2: "v6"}.get((s[2] >> 2) & 3, "")
                k = f"{grp}{ip} {'udp ' + str(s[3]) if s[2] & 0x10 else 'type %04x' % s[3]}"
                kinds[k] = kinds.get(k, 0) + 1
        print("   received during the gap:", ", ".join(f"{k} x{v}" for k, v in sorted(kinds.items(), key=lambda x: -x[1])))
    if not n:
        print(f"no gaps over {a.gap} s")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("out")
    f.add_argument("--from", dest="frm", type=int, default=0)
    f.add_argument("-p", "--port")
    f.add_argument("-n", "--net")
    f.add_argument("--password")
    g = sub.add_parser("gaps")
    g.add_argument("trace")
    g.add_argument("frames")
    g.add_argument("--gap", type=float, default=0.5)
    g.add_argument("--bins", type=int, default=50)
    a = ap.parse_args()
    fetch(a) if a.cmd == "fetch" else gaps(a)


if __name__ == "__main__":
    main()
