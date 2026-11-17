#!/usr/bin/env bash
# The local view's ways out, and Esc on the KVM's own screens. Run inside tools/devrun.py
# (the KVM started, its USB console answering). Touch goes in through "tap" (which reaches the
# local view's own touch reading, gfx_inject_points) and keys through "key", as if typed on a
# Tab5 Keyboard. Works with a capture device or with the test cards.
#   - Exit button: a tap on it leaves; a tap on the picture does not
#   - Esc leaves; Shift+Esc does not (the target gets a plain Esc)
#   - "local off" then "local on" straight away ends with the view on
#   - Esc closes the Wi-Fi screen (screenshots compared)
# Screenshots go to $OUT. Leaves the KVM at its screen and returns to the launcher (KEEP=1
# leaves the KVM running).
set -u
cd "$(dirname "$0")/../.."
C="python3 tools/sappctl.py"
OUT=${OUT:-/tmp/kvm-local-view}
mkdir -p "$OUT"
$C wait 30 >/dev/null || { echo "FAIL app did not answer"; exit 1; }
# Not "wifi ant": the launcher answers that too. Its info names no project.
$C info 2>/dev/null | grep -q "project sentinel-kvm" || { echo "FAIL this is not the KVM (the launcher?)"; exit 1; }
R=0
pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; R=1; }
state() { $C cmd local | sed -n 's/^ok: local //p'; }
closed_by() { $C cmd "log 30" | grep "local view closed" | tail -1; }
expect() {      # expect WANT what...
    local want=$1; shift
    local got; got=$(state)
    if [ "$got" = "$want" ]; then pass "$* -> local $got"; else fail "$* -> local $got (wanted $want)"; fi
}
start() { $C cmd "local off" >/dev/null; $C cmd "local on" >/dev/null; sleep 2; }

# The panel's logical layout is 1280x720; the Exit button sits at (16,16), about 120x48.
start
$C shot "$OUT/local.png" >/dev/null || fail "screenshot in the local view"
$C cmd "tap 640 400 120" >/dev/null; sleep 1
expect on "a tap on the picture"
$C cmd "tap 70 40 150" >/dev/null; sleep 1
expect off "a tap on Exit"
L=$(closed_by); echo "     $L"
case "$L" in *"(Exit button)"*) ;; *) fail "the log does not name the Exit button";; esac
case "$L" in *" after 0 frames"*) fail "the view showed no picture";; esac

start
$C cmd "tap 70 40 20" >/dev/null; sleep 1
expect off "a 20 ms tap on Exit (shorter than one pass of the view's loop)"

start
$C cmd "key 29 2" >/dev/null; sleep 1
expect on "Shift+Esc"
$C cmd "key 29" >/dev/null; sleep 1
expect off "Esc"
case "$(closed_by)" in *"(Esc)"*) ;; *) fail "the log does not name Esc";; esac

$C cmd "local on" >/dev/null; sleep 1
$C cmd "local off" >/dev/null
$C cmd "local on" >/dev/null; sleep 1
expect on "local off, then local on at once"
$C cmd "local off" >/dev/null; sleep 1

# Esc on the Wi-Fi screen: open it with its button (bottom bar), Esc, compare screenshots.
$C shot "$OUT/home.png" >/dev/null
$C cmd "tap 535 670" >/dev/null; sleep 3
$C shot "$OUT/wifi.png" >/dev/null
$C cmd "key 29" >/dev/null; sleep 1
$C shot "$OUT/wifi_esc.png" >/dev/null
python3 - "$OUT" <<'PY' || R=1
import sys
from PIL import Image, ImageChops
d = sys.argv[1]
def differ(a, b):
    x = ImageChops.difference(Image.open(f"{d}/{a}").convert("L"), Image.open(f"{d}/{b}").convert("L"))
    return sum(x.histogram()[25:]) / (x.width * x.height)
# Both screens are mostly the same dark background: the Wi-Fi screen changes about 9% of the
# pixels (measured), the KVM screen after Esc about none (status text may change a little).
opened, closed = differ("home.png", "wifi.png"), differ("home.png", "wifi_esc.png")
ok = opened > 0.04 and closed < 0.015
print(("PASS" if ok else "FAIL") + f" Esc closes the Wi-Fi screen (opening changed {opened:.0%} of the screen,"
      f" after Esc {closed:.1%} differs from before)")
sys.exit(0 if ok else 1)
PY

[ "${KEEP:-0}" = 1 ] || $C launcher >/dev/null 2>&1
exit $R
