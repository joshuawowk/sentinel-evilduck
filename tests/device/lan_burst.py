#!/usr/bin/env python3
"""Put broadcast and multicast bursts on the wired LAN, to see what they do to the Tab5's Wi-Fi.

   sudo python3 tests/device/lan_burst.py TAB5_IP SECONDS LOG [--period 15] [--kinds b48,u48,storm,m48]

Every PERIOD seconds (after --start) one burst of the next kind goes out of this PC's eth0, to
UDP port 50999, which nothing listens on; LOG gets [epoch, kind] for each, written as it goes.
Every 2.4 GHz station of an access point that holds unicast behind group frames stalls during
the broadcast kinds (docs/kvm/research/wifi-stalls.md): keep runs short and the storms few.
Run beside tests/device/h264_stalls.py (--probe) to see the effect. Kinds:
   b48: 48 x 500 B UDP broadcast at once (SSDP-announcement shape, to a port nobody uses)
   m48: the same to multicast 239.255.0.99   u48: the same unicast to the Tab5
   storm: 60 B UDP broadcasts at 230/s for 5 s (ARP-scan shape, arp-scan --retry=6)
   storm1: the same for 1.1 s (254 frames: one pass, arp-scan --retry=1)"""
import argparse, json, socket, subprocess, time
ap = argparse.ArgumentParser()
ap.add_argument("tab5"); ap.add_argument("seconds", type=float); ap.add_argument("log")
ap.add_argument("--period", type=float, default=15.0); ap.add_argument("--kinds", default="b48,u48,storm,m48")
ap.add_argument("--start", type=float, default=8.0)
ap.add_argument("--iface", default="eth0", help="the wired interface (default eth0)")
a = ap.parse_args()
addr = json.loads(subprocess.run(["ip", "-4", "-j", "addr", "show", "dev", a.iface], capture_output=True, text=True,
                                 check=True).stdout)[0]["addr_info"][0]
me, bcast = addr["local"], addr["broadcast"]
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, a.iface.encode())
s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(me))
big = b"sentinel-kvm burst test " + b"x" * 476
small = b"sentinel-kvm storm " + b"x" * 41
kinds = a.kinds.split(",")
t0 = time.time(); i = 0; out = []
time.sleep(a.start)
while time.time() - t0 < a.seconds - 6:
    k = kinds[i % len(kinds)]
    ts = time.time()
    if k in ("b48", "m48", "u48"):
        d = {"b48": bcast, "m48": "239.255.0.99", "u48": a.tab5}[k]
        for _ in range(48):
            s.sendto(big, (d, 50999))
    elif k in ("storm", "storm1"):
        end = ts + (5 if k == "storm" else 254 / 230)
        n = 0
        while time.time() < end:
            s.sendto(small, (bcast, 50999)); n += 1
            time.sleep(max(0, ts + n / 230 - time.time()))
    out.append((ts, k))
    json.dump(out, open(a.log, 'w'))
    i += 1
    time.sleep(max(0, a.period - (time.time() - ts)))
json.dump(out, open(a.log, "w"))
print(f"{len(out)} events")
