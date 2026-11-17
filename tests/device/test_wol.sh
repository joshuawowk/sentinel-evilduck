#!/usr/bin/env bash
# End to end: the web action "wol" and the console command "wol" -> a UDP magic packet on the LAN,
# captured on this PC's wired interface (the Tab5 and the PC share the LAN) and decoded by hand.
# Run inside tools/devrun.py (it holds the device lock and starts the app). Needs
# `sudo -n tcpdump` and aiohttp. Sends only broadcasts for a locally administered test MAC that
# no machine owns, so nothing wakes up. wol_mac is cleared at the end.
#   IFACE=eth0 tests/device/test_wol.sh
set -u
cd "$(dirname "$0")/../.."
OUT=${OUT:-/tmp/kvm-wol}
IFACE=${IFACE:-eth0}
mkdir -p "$OUT"
C="python3 tools/sappctl.py"
PY=/usr/bin/python3
$C wait 30 >/dev/null || { echo "FAIL app did not answer"; exit 1; }
$C usb boot console >/dev/null
for i in $(seq 1 25); do $C wifi | grep -q " ip [0-9]" && break; sleep 1; done
IP=$($C wifi | sed -n "s/.* ip \([0-9.]*\) .*/\1/p")
PW=$($C password | sed -n "s/^ok: password //p")
export SAPP_PASSWORD="$PW"
BCAST=$(ip -4 -o addr show "$IFACE" | sed -n 's/.* brd \([0-9.]*\) .*/\1/p' | head -1)
echo "Tab5 $IP, capturing on $IFACE (subnet broadcast $BCAST)"

# web PATH JSON: log in and POST one request; prints "status body"
web() {
  $PY - "$IP" "$PW" "$@" <<'PY'
import asyncio, json, sys, aiohttp
ip, pw, path, body = sys.argv[1], sys.argv[2], sys.argv[3], json.loads(sys.argv[4])
async def main():
    async with aiohttp.ClientSession(f"http://{ip}", cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:
        (await s.post("/api/login", json={"password": pw})).raise_for_status()
        r = await s.post(path, json=body)
        print(r.status, (await r.text()).strip())
asyncio.run(main())
PY
}

# capture NAME MAC TRIGGER...: capture two datagrams while TRIGGER runs, then decode them
RC=0
capture() {
  local name=$1 mac=$2; shift 2
  local f="$OUT/$name.pcap"
  rm -f "$f"
  # -Z root: tcpdump would otherwise drop to its own user before opening the file
  sudo -n timeout 20 tcpdump -Z root -i "$IFACE" -c 2 -U -w "$f" udp port 9 >"$OUT/$name.log" 2>&1 &
  local t=$!
  for i in $(seq 1 20); do grep -q listening "$OUT/$name.log" && break; sleep 0.25; done
  sleep 0.5
  "$@"
  wait $t 2>/dev/null
  $PY - "$f" "$mac" "$IP" "$BCAST" "$name" <<'PY' || RC=1
import socket, struct, sys
f, mac, tab5, bcast, name = sys.argv[1:6]
want_payload = b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16
ok = True
def check(label, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + f"{name}: {label}" + (f" ({detail})" if detail and not cond else ""))
    ok &= bool(cond)
try:
    d = open(f, "rb").read()
except OSError:
    d = b""
pk = []
if len(d) >= 24:
    magic = struct.unpack("<I", d[:4])[0]
    if magic in (0xa1b2c3d4, 0xa1b23c4d):
        link = struct.unpack("<I", d[20:24])[0]
        pos = 24
        while pos + 16 <= len(d):
            incl = struct.unpack("<I", d[pos + 8:pos + 12])[0]
            pk.append((link, d[pos + 16:pos + 16 + incl]))
            pos += 16 + incl
check("two datagrams captured", len(pk) == 2, f"got {len(pk)}")
dsts = []
for link, p in pk:
    if link != 1 or len(p) < 42 or p[12:14] != b"\x08\x00":
        check("an Ethernet/IPv4 frame", False, p[:20].hex())
        continue
    ihl = (p[14] & 15) * 4
    ip = p[14:14 + ihl]
    udp = p[14 + ihl:14 + ihl + 8]
    payload = p[14 + ihl + 8:]
    src, dst = socket.inet_ntoa(ip[12:16]), socket.inet_ntoa(ip[16:20])
    dport = struct.unpack(">H", udp[2:4])[0]
    dsts.append(dst)
    check(f"to {dst}: from the Tab5 {tab5}", src == tab5, src)
    check(f"to {dst}: UDP port 9", dport == 9, str(dport))
    check(f"to {dst}: Ethernet broadcast", p[:6] == b"\xff" * 6, p[:6].hex())
    check(f"to {dst}: 102-byte payload, 6 x ff then the MAC 16 times", payload == want_payload,
          f"{len(payload)} bytes {payload[:12].hex()}")
check("one to 255.255.255.255 and one to the subnet broadcast",
      sorted(dsts) == sorted(["255.255.255.255", bcast]), f"{dsts}, subnet broadcast {bcast}")
sys.exit(0 if ok else 1)
PY
}

MAC1=02:00:5e:10:20:30
MAC2=02:00:5e:10:20:31
echo "wol_mac set in Settings (given with dashes and capitals), then the web action:"
echo "settings: $(web /api/settings '{"wol_mac":"02-00-5E-10-20-30"}')"
$C -n "$IP" cmd cfg wol_mac | tail -1
capture web-action $MAC1 web /api/action '{"a":"wol"}'
echo "web action with a MAC in the body, this once:"
capture web-override $MAC2 web /api/action "{\"a\":\"wol\",\"mac\":\"$MAC2\"}"
echo "console command with a MAC:"
capture console $MAC2 $C -n "$IP" cmd wol 02-00-5E-10-20-31
echo "no MAC: 409"
echo "settings: $(web /api/settings '{"wol_mac":""}')"
R=$(web /api/action '{"a":"wol"}'); echo "$R"
case "$R" in 409\ *) echo "PASS wol without a MAC -> 409";; *) echo "FAIL wol without a MAC -> 409 ($R)"; RC=1;; esac
$C -n "$IP" cmd cfg wol_mac | tail -1
$C -n "$IP" cmd usb console >/dev/null 2>&1; sleep 8
$C wait 30 >/dev/null && $C launcher >/dev/null
exit $RC
