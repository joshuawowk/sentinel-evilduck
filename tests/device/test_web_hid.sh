#!/usr/bin/env bash
# End to end: browser -> Tab5 web client -> USB HID -> this PC's input devices.
# Run inside tools/devrun.py (it holds the device lock and starts the app). Needs the udev rule
# (tools/70-sentinel-kvm.rules) and sudo for tools/hidwatch.py, which grabs the KVM's input
# devices so nothing reaches the desktop.
set -u
cd "$(dirname "$0")/../.."
OUT=${OUT:-/tmp/kvm-web-hid}
mkdir -p "$OUT"
C="python3 tools/sappctl.py"
PY=/usr/bin/python3
$C wait 30 >/dev/null || { echo "FAIL app did not answer"; exit 1; }
$C usb boot console >/dev/null
for i in $(seq 1 25); do $C wifi | grep -q " ip [0-9]" && break; sleep 1; done
IP=$($C wifi | sed -n "s/.* ip \([0-9.]*\) .*/\1/p")
PW=$($C password | sed -n "s/^ok: password //p")
export SAPP_PASSWORD="$PW"
$C -n "$IP" cmd usb hid 150 >/dev/null
sudo -n $PY tools/hidwatch.py --wait 25 --seconds 40 --quiet-syn > "$OUT/events.jsonl" 2>&1 &
W=$!
for i in $(seq 1 50); do grep -q grabbed "$OUT/events.jsonl" && break; sleep 0.5; done
head -1 "$OUT/events.jsonl"
$PY tests/device/kvm_browser.py "http://$IP/" "$PW" --seconds 5 --e2e --shot "$OUT/browser.png"
sleep 2
$C -n "$IP" usb | tail -1
wait $W 2>/dev/null     # hidwatch stops by itself after --seconds
$PY - "$OUT/events.jsonl" <<'PY'
import json, sys
ev = [json.loads(l) for l in open(sys.argv[1]) if l.strip().startswith('{"dev"')]
keys = [(e["code"], e["value"]) for e in ev if e["type"] == "KEY"]
down = [c for c, v in keys if v == 1]
want = {"left click (BTN_LEFT 272)": 272 in down, "Shift (42)": 42 in down, "H (35)": 35 in down,
        "I (23)": 23 in down, "right click (BTN_RIGHT 273)": 273 in down,
        "Ctrl (29)": 29 in down, "Alt (56)": 56 in down, "Delete (111)": 111 in down,
        "wheel down": any(e["type"] == "REL" and e["code"] == 8 and e["value"] < 0 for e in ev),
        "absolute move": any(e["type"] == "ABS" for e in ev),
        "every key released": all(dict(keys).get(c) == 0 for c in set(down))}
ok = True
for k, v in want.items():
    print(("PASS " if v else "FAIL ") + k)
    ok &= v
order = [c for c in down if c in (42, 35, 23)]
print(("PASS" if order[:3] == [42, 35, 23] else "FAIL") + f" Shift, H, I in order ({order})")
sys.exit(0 if ok else 1)
PY
R=$?
$C -n "$IP" cmd usb console >/dev/null 2>&1; sleep 8
$C wait 30 >/dev/null && $C launcher >/dev/null
exit $R
