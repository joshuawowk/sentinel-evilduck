#!/usr/bin/env bash
# Sentinel EvilDuck on the Tab5, end to end. Run inside tools/devrun.py (it holds the device
# lock, installs + starts EvilDuck, and provisions Wi-Fi from WIFI_SSID/WIFI_PSK).
#
# Checks, in order (HID + web need Wi-Fi and are skipped without it):
#   1. it boots under Sentinel and identifies as sentinel-evilduck
#   2. the embedded payload library is listed (duck list)
#   3. the on-screen UI renders (a screenshot comes back non-empty)
#   4. USB-C enumerates as a USB HID keyboard, and an INERT DuckScript STRING is typed and
#      captured by hidwatch (EVIOCGRAB, so nothing reaches the desktop). No Enter, no combos.
#   5. the web API answers after an app-password login
#
# The Tab5's USB-C plugs into this PC, so the payload is deliberately inert: a plain string,
# never an Enter or a Ctrl/GUI combo, and hidwatch grabs the device before anything is typed.
set -u
cd "$(dirname "$0")/../.."
OUT=${OUT:-/tmp/evilduck-hw}
mkdir -p "$OUT"
C="python3 tools/sappctl.py"
PY=/usr/bin/python3
R=0

APP=$($C wait 30) || { echo "FAIL app did not answer on USB"; exit 1; }
echo "     $APP"
echo "$APP" | grep -qE 'project "?sentinel-evilduck' && echo "PASS boots and is sentinel-evilduck" \
    || { echo "FAIL not evilduck"; R=1; }

LIB=$($C duck list 2>&1)
echo "$LIB" | grep -q "hello.txt" && echo "PASS duck list shows the embedded library" \
    || { echo "FAIL duck list: $(echo "$LIB" | head -1)"; R=1; }

if ($C --timeout 25 shot "$OUT/ui.png" >/dev/null 2>&1 || $C --timeout 25 shot "$OUT/ui.png" >/dev/null 2>&1) \
        && [ -s "$OUT/ui.png" ]; then
    echo "PASS on-screen UI screenshot ($(stat -c %s "$OUT/ui.png") bytes -> $OUT/ui.png)"
else
    echo "FAIL on-screen UI screenshot"; R=1
fi

# Join Wi-Fi ourselves (devrun's single attempt right after boot can race the C6 bring-up).
# The PSK comes from the environment and is never echoed.
if ! $C wifi | grep -q " ip [0-9]" && [ -n "${WIFI_SSID:-}" ] && [ -n "${WIFI_PSK:-}" ]; then
    for i in 1 2 3 4 5 6; do
        out=$($C --timeout 40 cmd "wifi connect $WIFI_SSID \"$WIFI_PSK\"" 2>&1 | tail -1)
        case "$out" in
            *INVALID_STATE*|*TIMEOUT*) echo "     wifi connect retry $i"; sleep 4 ;;
            *) echo "     wifi connect: ${out/$WIFI_PSK/<psk>}"; break ;;
        esac
    done
fi
for i in $(seq 1 25); do $C wifi | grep -q " ip [0-9]" && break; sleep 1; done
IP=$($C wifi | sed -n "s/.* ip \([0-9.]*\) .*/\1/p")
if [ -z "$IP" ]; then
    echo "SKIP HID and web checks need Wi-Fi (set WIFI_SSID/WIFI_PSK for devrun)"
    echo "RESULT=$R"; $C launcher >/dev/null 2>&1; exit $R
fi
echo "     Wi-Fi $IP"
export SAPP_PASSWORD=$($C password | sed -n "s/^ok: password //p")

# ---- HID: switch USB-C to a keyboard over the network, grab it, then type an inert string
$C -n "$IP" cmd usb hid 150 >/dev/null
sudo -n $PY tools/hidwatch.py --wait 25 --seconds 20 --quiet-syn > "$OUT/events.jsonl" 2>&1 &
W=$!
for i in $(seq 1 50); do grep -q grabbed "$OUT/events.jsonl" && break; sleep 0.5; done
if grep -q grabbed "$OUT/events.jsonl"; then
    echo "PASS USB-C enumerates as a keyboard (grabbed): $(head -1 "$OUT/events.jsonl")"
else
    echo "FAIL USB-C not seen as a keyboard: $(head -1 "$OUT/events.jsonl" 2>/dev/null)"; R=1
fi
$C -n "$IP" cmd "duck send STRING SentinelDuck" >/dev/null     # inert: no Enter, no combo
sleep 2
$C -n "$IP" cmd "usb console" >/dev/null 2>&1
wait $W 2>/dev/null
$PY - "$OUT/events.jsonl" <<'PY'
import json, sys
LET = {30:'a',48:'b',46:'c',32:'d',18:'e',33:'f',34:'g',35:'h',23:'i',36:'j',37:'k',38:'l',
       50:'m',49:'n',24:'o',25:'p',16:'q',19:'r',31:'s',20:'t',22:'u',47:'v',17:'w',45:'x',21:'y',44:'z'}
ev = [json.loads(l) for l in open(sys.argv[1]) if l.strip().startswith('{"dev"')]
down = [LET[e["code"]] for e in ev if e["type"] == "KEY" and e["value"] == 1 and e["code"] in LET]
typed = "".join(down)
want = set("sentinelduck")
ok = want <= set(typed)
print(("PASS " if ok else "FAIL ") + f"typed letters captured: '{typed}' (want letters of 'SentinelDuck')")
alldown = {e["code"] for e in ev if e["type"] == "KEY" and e["value"] == 1}
rel = all(any(e["type"] == "KEY" and e["code"] == c and e["value"] == 0 for e in ev) for c in alldown)
print(("PASS " if rel else "FAIL ") + "every key released")
sys.exit(0 if ok and rel else 1)
PY
[ $? -ne 0 ] && R=1

# ---- web API: login with the app password, then read status
CK="$OUT/cookie"
curl -s -c "$CK" -X POST "http://$IP/api/login" -H 'Content-Type: application/json' \
    --data-binary "{\"password\":\"$SAPP_PASSWORD\"}" | grep -q '"ok":true' \
    && echo "PASS web login" || { echo "FAIL web login"; R=1; }
ST=$(curl -s -b "$CK" "http://$IP/api/status")
echo "$ST" | grep -q '"ok":true' && echo "PASS web /api/status: $ST" || { echo "FAIL web /api/status: $ST"; R=1; }

echo "RESULT=$R"
$C wait 20 >/dev/null 2>&1
$C launcher >/dev/null 2>&1
exit $R
