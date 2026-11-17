#!/usr/bin/env bash
# End to end: the mouse jiggler -> USB HID -> this PC's input devices (tools/hidwatch.py).
# Sets jiggle 10, then checks, from the kernel's own event times:
#   - after about 10 s without input a REL_X +1, -1 pair arrives, and again about 10 s later
#   - typing (long enough to span the interval) is not interrupted, and the first nudge after it
#     comes about 10 s after the LAST key event, not 10 s after the typing was sent
# Run inside tools/devrun.py (it holds the device lock and starts the app). Needs the udev rule
# (tools/70-sentinel-kvm.rules), sudo for tools/hidwatch.py and aiohttp. USB-C goes to HID with the
# dead-man form (back to the console after 120 s whatever happens); jiggle is set to 0 at the end.
set -u
cd "$(dirname "$0")/../.."
OUT=${OUT:-/tmp/kvm-jiggle}
mkdir -p "$OUT"
C="python3 tools/sappctl.py"
PY=/usr/bin/python3
$C wait 30 >/dev/null || { echo "FAIL app did not answer"; exit 1; }
$C usb boot console >/dev/null
for i in $(seq 1 25); do $C wifi | grep -q " ip [0-9]" && break; sleep 1; done
IP=$($C wifi | sed -n "s/.* ip \([0-9.]*\) .*/\1/p")
PW=$($C password | sed -n "s/^ok: password //p")
export SAPP_PASSWORD="$PW"
$C -n "$IP" cmd cfg jiggle 0 >/dev/null
$C -n "$IP" cmd usb hid 120 >/dev/null
sudo -n $PY tools/hidwatch.py --wait 25 --seconds 100 --quiet-syn > "$OUT/events.jsonl" 2>&1 &
W=$!
for i in $(seq 1 50); do grep -q grabbed "$OUT/events.jsonl" && break; sleep 0.5; done
head -1 "$OUT/events.jsonl"
$C -n "$IP" cmd cfg jiggle 10 >/dev/null
$C -n "$IP" cmd jiggle | tail -1
# marker: two real inputs (REL_X +5, -5) that start the quiet; the PC's own clock is not used
sleep 1
$C -n "$IP" cmd hid rel 5 0 >/dev/null
$C -n "$IP" cmd hid rel -5 0 >/dev/null
echo "quiet for 24 s: expect nudges at about 10 s and 20 s after the marker"
sleep 24
$C -n "$IP" cmd jiggle | tail -1
# Typing of two long messages, so that it lasts longer than the 10 s interval. Pings keep the
# connection alive (they are not input); the script stops when the key events have stopped.
$PY - "$IP" "$PW" "$OUT/events.jsonl" <<'PY'
import asyncio, json, os, sys, time, aiohttp
ip, pw, ev = sys.argv[1:4]
async def main():
    async with aiohttp.ClientSession(f"http://{ip}", cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:
        (await s.post("/api/login", json={"password": pw})).raise_for_status()
        async with s.ws_connect("/ws", headers={"Origin": f"http://{ip}"}) as ws:
            base = os.path.getsize(ev)
            for _ in range(2):
                await ws.send_str(json.dumps({"t": "type", "s": "abcdefghij" * 400}))
            last, last_t, t0 = base, time.time(), time.time()
            while time.time() - t0 < 60:
                await ws.send_str('{"t":"ping","id":1}')
                await asyncio.sleep(1)
                size = os.path.getsize(ev)
                if size != last:
                    last, last_t = size, time.time()
                elif size > base and time.time() - last_t > 3:
                    break
            print(f"typing lasted about {last_t - t0:.0f} s")
asyncio.run(main())
PY
echo "quiet for 14 s after the typing: the nudge comes about 10 s after the last key"
sleep 14
$C -n "$IP" cmd jiggle | tail -1
wait $W 2>/dev/null
$C -n "$IP" cmd cfg jiggle 0 >/dev/null
$PY - "$OUT/events.jsonl" <<'PY'
import json, sys
ev = [json.loads(l) for l in open(sys.argv[1]) if l.strip().startswith('{"dev"')]
rx = [(e["t"], e["value"]) for e in ev if e["type"] == "REL" and e["code"] == 0]
keys = [e["t"] for e in ev if e["type"] == "KEY"]
ok = True
def check(label, cond, detail=""):
    global ok
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"  ({detail})"))
    ok &= bool(cond)
mk = [t for t, v in rx if abs(v) == 5]
check("marker REL_X +5 and -5 arrived", len(mk) == 2 and [v for _, v in rx if abs(v) == 5] == [5, -5], str(rx[:6]))
tm = mk[-1] if mk else 0
# pairs: REL_X +1 immediately followed by -1
pairs = []
i = 0
while i < len(rx) - 1:
    if rx[i][1] == 1 and rx[i + 1][1] == -1 and rx[i + 1][0] - rx[i][0] < 0.5:
        pairs.append(rx[i][0]); i += 2
    else:
        i += 1
singles = [x for x in rx if abs(x[1]) == 1]
check("every +1 is followed by a -1 (the pointer ends where it was)", len(singles) == 2 * len(pairs), f"{len(singles)} unit steps, {len(pairs)} pairs")
t0 = keys[0] if keys else 0
t1 = keys[-1] if keys else 0
# Nudges after the marker only: one can land just before it, the jiggler having been idle since
# USB-C became HID.
before = [p - tm for p in pairs if tm + 0.5 < p < t0]
check("first nudge 9-14 s after the marker", bool(before) and 9 <= before[0] <= 14, f"nudges before typing at {before}")
check("second nudge 9-13 s after the first", len(before) >= 2 and 9 <= before[1] - before[0] <= 13, f"{before}")
print(f"INFO typing from {t0 - tm:.1f} s to {t1 - tm:.1f} s after the marker ({t1 - t0:.1f} s long)" if keys else "INFO no key events")
check("typing happened", len(keys) > 2000, f"{len(keys)} key events")
if t1 - t0 < 10:
    print("INFO typing was shorter than the 10 s interval: the 'idle starts when typing ends' part is weaker than intended")
during = [p for p in pairs if t0 - 0.01 <= p <= t1 + 9.5]
check("no nudge while typing or in the first 9.5 s after it", not during, f"nudges at {[round(p - t1, 1) for p in during]} s after the last key")
after = [p - t1 for p in pairs if p > t1 + 9.5]
# The idle count restarts at the last input of any kind, and the test's WebSocket closes up to
# about 3.5 s after the last key: that close releases everything on the device, which counts as
# input. So the first nudge comes 10 s after the close, 10-14 s after the last key (14.0 measured).
check("a nudge 9.5-15 s after the last key", bool(after) and after[0] <= 15, f"{after}")
sys.exit(0 if ok else 1)
PY
R=$?
$C -n "$IP" usb | tail -1
$C -n "$IP" cmd usb console >/dev/null 2>&1; sleep 8
$C wait 30 >/dev/null && $C launcher >/dev/null
exit $R
