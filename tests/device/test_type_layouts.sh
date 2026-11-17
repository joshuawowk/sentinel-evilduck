#!/usr/bin/env bash
# End to end: "keys" messages over the WebSocket -> USB HID -> this PC's input devices, read back
# through libxkbcommon for each layout. The text goes through the web client's own text -> steps
# function (tools/check_layouts.py --steps runs it under node), so this covers the table, the
# "keys" message, the firmware's typing and the USB path, with the PC as the target.
# Run inside tools/devrun.py (it holds the device lock and starts the app). Needs the udev rule
# (tools/70-sentinel-kvm.rules), sudo for tools/hidwatch.py, node, aiohttp and libxkbcommon.
#   LAYOUTS="de fr" tests/device/test_type_layouts.sh      (default: de fr es se gb us-intl us)
set -u
cd "$(dirname "$0")/../.."
OUT=${OUT:-/tmp/kvm-type-layouts}
LAYOUTS=${LAYOUTS:-"de fr es se gb us-intl us"}
mkdir -p "$OUT"
C="python3 tools/sappctl.py"
PY=/usr/bin/python3
$C wait 30 >/dev/null || { echo "FAIL app did not answer"; exit 1; }
$C usb boot console >/dev/null
for i in $(seq 1 25); do $C wifi | grep -q " ip [0-9]" && break; sleep 1; done
IP=$($C wifi | sed -n "s/.* ip \([0-9.]*\) .*/\1/p")
PW=$($C password | sed -n "s/^ok: password //p")
export SAPP_PASSWORD="$PW"
$C -n "$IP" cmd usb hid 400 >/dev/null     # dead-man: back to the console after 400 s
# One string per layout: letters, digits, the punctuation that moves between layouts, AltGr
# characters, and a line break. check_layouts.py drops what the layout cannot type from the
# expectation, so the same string serves every layout.
TEXT=$'Hello, World! 0123456789 @#$%^&*()_+-=[]{};:\'"\\|,.<>/?`~ \xc3\xa4\xc3\xb6\xc3\xbc\xc3\x9f \xc3\xa9\xc3\xa8\xc3\xa0\xc3\xa7 \xc3\xb1 \xc2\xa3 \xe2\x82\xac {x}\nEnd'
RC=0
for L in $LAYOUTS; do
  STEPS=$($PY tools/check_layouts.py --steps "$L" "$TEXT") || { echo "FAIL $L: could not build steps"; RC=1; continue; }
  sudo -n $PY tools/hidwatch.py --wait 25 --seconds 14 --quiet-syn > "$OUT/$L.jsonl" 2>&1 &
  W=$!
  for i in $(seq 1 50); do grep -q grabbed "$OUT/$L.jsonl" && break; sleep 0.5; done
  $PY - "$IP" "$PW" "$STEPS" <<'PY'
import asyncio, json, sys, aiohttp
ip, pw, steps = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
async def main():
    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(f"http://{ip}", cookie_jar=jar) as s:
        r = await s.post("/api/login", json={"password": pw})
        r.raise_for_status()
        async with s.ws_connect("/ws", headers={"Origin": f"http://{ip}"}) as ws:
            for i in range(0, len(steps), 4096):         # KVM_KEYS_MAX per message, 4 hex digits a step
                k = "".join("%02x%02x" % tuple(s) for s in steps[i:i + 4096])
                await ws.send_str(json.dumps({"t": "keys", "k": k}, separators=(",", ":")))
            for i in range(10):                          # keep the connection alive while it types
                await ws.send_str(json.dumps({"t": "ping", "id": i}))
                await asyncio.sleep(1)
            await ws.send_str('{"t":"release"}')       # plain release: must not have cut anything short
            while True:                                  # print any error the device sent
                try:
                    m = await ws.receive(timeout=0.3)
                except asyncio.TimeoutError:
                    break
                if m.type == aiohttp.WSMsgType.TEXT and '"error"' in m.data:
                    print("device said:", m.data)
asyncio.run(main())
PY
  wait $W 2>/dev/null
  $PY tools/check_layouts.py --events "$OUT/$L.jsonl" --layout "$L" --text "$TEXT" || RC=1
done
$C -n "$IP" usb | tail -1
$C -n "$IP" cmd usb console >/dev/null 2>&1; sleep 8
$C wait 30 >/dev/null && $C launcher >/dev/null
exit $RC
