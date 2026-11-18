#!/usr/bin/env python3
"""Simulated Wi-Fi outages: drop everything this PC sends to the Tab5 (iptables, eth0) for LEN
seconds at each start time (seconds after this starts), as an access point that holds unicast
does. LOG gets [epoch start, epoch end] for each. The rule is removed at the end, on SIGTERM or
SIGINT, and any copy of it left behind is deleted too.

   sudo python3 tests/device/lan_outage.py TAB5_IP LOG LEN T1 [T2 ...]
"""
import json, subprocess, sys, time, signal
ip, log, length, starts = sys.argv[1], sys.argv[2], float(sys.argv[3]), [float(x) for x in sys.argv[4:]]
rule = ["OUTPUT", "-o", "eth0", "-d", ip, "-j", "DROP"]
out = []
def drop(on):
    subprocess.run(["iptables", "-I" if on else "-D"] + rule, check=False)
def stop(*_):
    drop(False); json.dump(out, open(log, "w")); sys.exit(0)
signal.signal(signal.SIGTERM, stop); signal.signal(signal.SIGINT, stop)
t0 = time.time()
try:
    for s in starts:
        time.sleep(max(0, t0 + s - time.time()))
        a = time.time(); drop(True)
        time.sleep(length)
        drop(False); out.append((a, time.time()))
        json.dump(out, open(log, "w"))
finally:
    drop(False)
    while subprocess.run(["iptables", "-C"] + rule, capture_output=True).returncode == 0:
        drop(False)
    json.dump(out, open(log, "w"))
