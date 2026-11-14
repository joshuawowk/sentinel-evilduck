#!/usr/bin/env bash
# The KVM's default start: with usb_boot not set, USB-C must become the target's keyboard and
# mouse once the start-up grace period (usb_grace, 4 s) passes with no console command.
# Run inside tools/devrun.py. After the restart nothing may touch the USB console (a command
# in the grace period keeps USB-C as the console), so the checks go over the network console.
# Needs sudo for tools/hidwatch.py, which grabs the KVM's input devices (nothing is typed).
# Leaves usb_boot unset (the default) and returns to the launcher over the network.
set -u
cd "$(dirname "$0")/../.."
C="python3 tools/sappctl.py"
OUT=${OUT:-/tmp/kvm-default-boot}
mkdir -p "$OUT"
$C wait 30 >/dev/null || { echo "FAIL app did not answer"; exit 1; }
for i in $(seq 1 25); do $C wifi | grep -q " ip [0-9]" && break; sleep 1; done
IP=$($C wifi | sed -n "s/.* ip \([0-9.]*\) .*/\1/p")
[ -n "$IP" ] || { echo "FAIL no Wi-Fi (set WIFI_SSID/WIFI_PSK for devrun)"; exit 1; }
export SAPP_PASSWORD=$($C password | sed -n "s/^ok: password //p")
$C cmd "cfg -d usb_boot" >/dev/null 2>&1
sudo -n /usr/bin/python3 tools/hidwatch.py --wait 30 --seconds 5 --expect 3 > "$OUT/events.jsonl" 2>&1 &
W=$!
$C cmd restart >/dev/null
wait $W
N="$C -n $IP"
for i in $(seq 1 20); do $N info >/dev/null 2>&1 && break; sleep 1; done
USB=$($N usb | tail -1)
BOOT=$($N cmd "log 300" | grep -E "usbdev: (usb_boot|the USB console|switched back)|TinyUSB" | head -3)
R=0
if grep -q grabbed "$OUT/events.jsonl"; then
    echo "PASS this PC sees the KVM's input devices: $(head -1 "$OUT/events.jsonl")"
else
    echo "FAIL this PC sees no KVM input devices: $(head -1 "$OUT/events.jsonl")"; R=1
fi
if echo "$USB" | grep -q "usb hid mounted 1"; then
    echo "PASS the KVM reports USB-C as the keyboard: $USB"
else
    echo "FAIL the KVM reports: $USB"; R=1
fi
[ -n "$BOOT" ] && echo "     log: $BOOT"
$N launcher >/dev/null 2>&1
exit $R
