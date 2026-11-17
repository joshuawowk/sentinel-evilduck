#!/usr/bin/env bash
# The local view's touch gestures, buttons and key bar. Run inside tools/devrun.py (the KVM
# started, its USB console answering). Fingers go in through the console ("tap", "hold",
# "holddrag", "touch2"), which reach the view's own touch reading (gfx_inject_points) as
# the panel would; the view's state and what it sent to the target come back from "local info"
# (counted where the view emits, so it holds with the target unplugged or USB-C in console
# mode). With the KVM in HID mode, tools/hidwatch.py on the PC shows the same as input events;
# the events each step must produce are in the comments (the pointer is the absolute one:
# ABS_X/ABS_Y; "wheel +n" is REL_WHEEL, "hwheel +n" REL_HWHEEL; keys are KEY_*):
#   - direct: tap = ABS move, BTN_LEFT down+up; hold 700 ms = BTN_RIGHT down+up while the finger
#     is still down, nothing on lift; drag = BTN_LEFT down, ABS moves, BTN_LEFT up
#   - two fingers down 200 px = wheel +5; left 120 px = hwheel +3; spread to 2x = zoom 2x, no wheel;
#     the same drag while zoomed = pan (the crop moves, no wheel); the chip resets to 1x
#   - trackpad (mode button): drag 100 px = REL_X +150, no button; tap = BTN_LEFT; hold then lift =
#     BTN_RIGHT on the lift; hold then move = BTN_LEFT down, REL moves, BTN_LEFT up; scroll as above
#   - key bar: Esc = KEY_ESC; Ctrl then Tab = KEY_LEFTCTRL down, KEY_TAB down+up, KEY_LEFTCTRL up;
#     Ctrl+Alt+Del = LEFTCTRL, LEFTALT, DELETE down, then up; a tap on the bar never clicks
#   - the way out: Exit and Esc leave with the bar open, zoomed, in trackpad mode, and with
#     Shift latched (KEY_ESC from the keyboard still leaves)
# Leaves the touch mode as it found it and returns to the launcher (KEEP=1 leaves the KVM running).
set -u
cd "$(dirname "$0")/../.."
C="python3 tools/sappctl.py"
$C wait 30 >/dev/null || { echo "FAIL app did not answer"; exit 1; }
$C info 2>/dev/null | grep -q "project sentinel-kvm" || { echo "FAIL this is not the KVM (the launcher?)"; exit 1; }
R=0
pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; R=1; }
info() { $C cmd "local info" | tr ' ' '\n' | sed -n "s/^$1=//p" | head -1; }
rect() { $C cmd "local rect $1" | awk '/^ok:/{print $5, $6}'; }          # centre x y
tap_on() { local xy; xy=$(rect "$1"); $C cmd "tap $xy ${2:-120}" >/dev/null; sleep 0.5; }
want() {        # want FIELD VALUE what...
    local f=$1 w=$2; shift 2
    local g; g=$(info "$f")
    if [ "$g" = "$w" ]; then pass "$* -> $f=$g"; else fail "$* -> $f=$g (wanted $w)"; fi
}
within() {      # within FIELD LO HI what...
    local f=$1 lo=$2 hi=$3; shift 3
    local g; g=$(info "$f")
    if [ -n "$g" ] && [ "$g" -ge "$lo" ] && [ "$g" -le "$hi" ]; then pass "$* -> $f=$g"; else fail "$* -> $f=$g (wanted $lo..$hi)"; fi
}
fresh() { $C cmd "local off" >/dev/null; $C cmd "local on" >/dev/null; sleep 2; $C cmd "local reset" >/dev/null; }
# The picture's place on the panel, once a frame is on it: right after an install the first frame
# can take a few seconds, and a 0x0 picture would send every touch to the letterbox.
pic() {
    for i in $(seq 1 40); do
        IFS=, read -r PX PY PW PH <<<"$(info pic)"
        [ "${PW:-0}" -gt 0 ] && [ "${PH:-0}" -gt 0 ] && { CX=$((PX + PW / 2)); CY=$((PY + PH / 2)); return 0; }
        sleep 0.5
    done
    echo "FAIL no picture in the local view after 20 s"; exit 1
}
settle() { sleep 0.6; }

fresh
MODE0=$(info mode)
[ "$MODE0" = direct ] || { tap_on mode; want mode direct "mode button back to direct to begin"; }
pic
echo "     picture $PX,$PY ${PW}x${PH}, centre $CX,$CY"

# ---- direct mode
$C cmd "tap $CX $CY 80" >/dev/null; settle
want left 1 "direct: a tap"; want right 0 "direct: a tap is no right click"
$C cmd "local reset" >/dev/null
$C cmd "hold $CX $CY 700" >/dev/null; settle
want right 1 "direct: a hold of 700 ms"; want left 0 "direct: a hold is not a left click"
$C cmd "local reset" >/dev/null
$C cmd "drag $((CX - 100)) $((CY - 50)) $((CX + 100)) $((CY + 50)) 400" >/dev/null; settle
want left 1 "direct: a drag presses once"; want drags 1 "direct: a drag"; want right 0 "direct: a drag"
$C cmd "local reset" >/dev/null
$C cmd "tap $((CX + 20)) $((CY + 20)) 30" >/dev/null; settle
want left 1 "direct: a 30 ms tap (shorter than a pass of the loop)"
$C cmd "local reset" >/dev/null

# ---- two fingers: scroll
# Distances sit between notch boundaries: the view samples touch every ~30 ms and does not see
# the first few pixels of an injected move, so an exact multiple of 40 px can come out a notch
# short (seen on the Tab5: 200 px gave 4).
$C cmd "touch2 $((CX - 60)) $CY $((CX + 60)) $CY 0 220 600" >/dev/null; settle
want wheelv 5 "two fingers 220 px down"; want zooms 0 "scroll is no pinch"; want left 0 "scroll is no click"
$C cmd "touch2 $((CX - 60)) $CY $((CX + 60)) $CY -140 0 600" >/dev/null; settle
want wheelh 3 "two fingers 140 px left"
$C cmd "touch2 $((CX - 60)) $CY $((CX + 60)) $CY 0 -100 400" >/dev/null; settle
want wheelv 3 "then 100 px up (5 - 2)"
$C cmd "local reset" >/dev/null
$C cmd "touch2 $((CX - 60)) $CY $((CX + 60)) $CY 0 20 300" >/dev/null; settle
want wheels 0 "two fingers 20 px: under one notch"

# ---- pinch zoom and pan
$C cmd "touch2 $((CX - 50)) $CY $((CX + 50)) $CY 0 0 600 200" >/dev/null; settle
Z=$(info zoom)
awk -v z="$Z" 'BEGIN { exit !(z >= 1.8 && z <= 2.2) }' && pass "a pinch to 200 % -> zoom=$Z (the PPA's 1/16 steps round it)" || fail "a pinch to 200 % -> zoom=$Z"
want wheels 0 "a pinch scrolls nothing"
CW1=$(info crop | cut -d, -f3)
[ "$CW1" -lt "$((PW * 3 / 4))" ] 2>/dev/null && pass "the source crop shrank (width $CW1 of the picture)" || fail "crop width $CW1"
SX0=$(info crop | cut -d, -f1)
$C cmd "touch2 $((CX - 50)) $CY $((CX + 50)) $CY -160 0 500" >/dev/null; settle
SX1=$(info crop | cut -d, -f1)
[ "$SX1" -gt "$SX0" ] && pass "pan: the crop moved right ($SX0 -> $SX1) when the fingers moved left" || fail "pan: crop x $SX0 -> $SX1"
want wheels 0 "a pan while zoomed scrolls nothing"
$C cmd "tap $CX $CY 80" >/dev/null; settle
want left 1 "a tap while zoomed (pointer mapped through the crop)"
tap_on chip
want zoom 1.00 "tap on the zoom chip"
# Pinch in below 1x stays at 1x
$C cmd "touch2 $((CX - 100)) $CY $((CX + 100)) $CY 0 0 500 40" >/dev/null; settle
want zoom 1.00 "pinching in at 1x"

# ---- trackpad
$C cmd "local reset" >/dev/null
tap_on mode
want mode trackpad "the mode button"
fresh
want mode trackpad "the mode survives a restart of the view (setting local_touch)"
pic
$C cmd "drag $((CX - 50)) $CY $((CX + 50)) $CY 400" >/dev/null; settle
within relx 142 153 "trackpad: 100 px right x1.5 (a few px unseen at the start)"; want left 0 "trackpad: a drag is no click"; want ptr 0 "trackpad: no absolute pointer"
$C cmd "local reset" >/dev/null
$C cmd "tap $CX $CY 80" >/dev/null; settle
want left 1 "trackpad: a tap"; want relx 0 "trackpad: a tap moves nothing"
$C cmd "local reset" >/dev/null
$C cmd "hold $CX $CY 700" >/dev/null; settle
want right 1 "trackpad: a hold, then lift"; want left 0 "trackpad: a hold is no left click"
$C cmd "local reset" >/dev/null
$C cmd "holddrag $((CX - 50)) $CY $((CX + 30)) $CY 700 300" >/dev/null; settle
want left 1 "trackpad: hold then move"; want drags 1 "trackpad: hold then move drags"; want right 0 "trackpad: hold then move"
within relx 60 120 "trackpad: the drag's travel (80 px less the dead zone, x1.5)"
$C cmd "local reset" >/dev/null
$C cmd "touch2 $((CX - 60)) $CY $((CX + 60)) $CY 0 220 600" >/dev/null; settle
want wheelv 5 "trackpad: two fingers scroll"; want rel 0 "trackpad: scroll does not move the pointer"
[ "$MODE0" = trackpad ] || { tap_on mode; want mode direct "mode button back to where it was"; }

# ---- key bar
fresh
tap_on keys
want keybar open "the Keys button"
$C cmd "tap $CX $((CY - 200)) 80" >/dev/null; settle
want left 1 "a tap above the bar still clicks the target"
$C cmd "local reset" >/dev/null
tap_on keys
tap_on Esc
want keys 1 "bar Esc"; want lastkey 29 "bar Esc is usage 29"; want on 1 "bar Esc sends Esc to the target, it does not leave"
want left 0 "a tap on the bar does not click the target"; want ptr 0 "a tap on the bar does not move the pointer"
tap_on Ctrl
want latched 1 "Ctrl latches"
tap_on Tab
want latched 0 "the latch is used up by the next key"; want lastkey 2b "Tab"; want keys 2 "Ctrl is not a key of its own"
tap_on Ctrl; tap_on Alt
want latched 5 "Ctrl and Alt latched"
tap_on Del
want latched 0 "latches cleared"; want lastkey 4c "Del after Ctrl+Alt"
tap_on CAD
want lastkey 4c "Ctrl+Alt+Del"; want keys 4 "Ctrl+Alt+Del is one key press of the bar"
tap_on keys
want keybar closed "the Keys button again"

# ---- the way out from every state
fresh
tap_on keys; tap_on Shift; tap_on mode
want latched 2 "Shift latched, bar open, trackpad toggled"
tap_on mode
$C cmd "touch2 $((CX - 50)) $CY $((CX + 50)) $CY 0 0 600 200" >/dev/null; settle
$C cmd "key 29" >/dev/null; sleep 1
want on 0 "Esc leaves with the bar open, Shift latched and zoomed"
fresh; tap_on keys
$C cmd "touch2 $((CX - 50)) $CY $((CX + 50)) $CY 0 0 600 200" >/dev/null; settle
$C cmd "tap 70 40 150" >/dev/null; sleep 1
want on 0 "Exit leaves with the bar open and zoomed"
fresh; tap_on mode
$C cmd "tap 70 40 150" >/dev/null; sleep 1
want on 0 "Exit leaves in trackpad mode"
# A second finger taps Exit while the first stays down, and the first lifts first; each of the
# fingers rests on something else. The view must go, and let go of what the other held
# (HID: no button or key left down). rest2 AX AY BX BY A_UP_MS B_UP_MS.
fresh
$C cmd "rest2 $CX $CY 70 40 700 200" >/dev/null; sleep 1
want on 0 "Exit tapped by a second finger while one rests on the picture"
fresh
$C cmd "rest2 70 40 $CX $CY 200 700" >/dev/null; sleep 1
want on 0 "Exit finger lifts first, the picture finger stays down (the controller's list closes up)"
fresh; tap_on keys
$C cmd "rest2 $(rect F1) 70 40 700 200" >/dev/null; sleep 1
want on 0 "Exit tapped while a key bar key is held (F1 is not sent)"
want keys 0 "the held bar key was not sent"
fresh
$C cmd "rest2 1275 715 70 40 700 200" >/dev/null; sleep 1
want on 0 "Exit tapped while a finger rests on the letterbox corner"
fresh
$C cmd "rest2 $(rect keys) 70 40 700 200" >/dev/null; sleep 1
want on 0 "Exit tapped while a finger rests on the Keys button"
fresh
[ "$(info mode)" = "$MODE0" ] || tap_on mode
want mode "$MODE0" "the touch mode left as it was found"
$C cmd "local off" >/dev/null

[ "${KEEP:-0}" = 1 ] || $C launcher >/dev/null 2>&1
exit $R
