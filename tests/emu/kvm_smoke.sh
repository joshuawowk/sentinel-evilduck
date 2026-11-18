#!/usr/bin/env bash
# Boot a Sentinel KVM merged image in Espressif's ESP32-P4 emulator (esp-emu) and check its
# console: a pre-screen that needs neither the shared Tab5 nor its device lock.
#
#   tests/emu/kvm_smoke.sh [apps/kvm/build/sentinel-kvm-merged.bin]
#
# Uses the emulated Tab5 of sentinel-bootloader (its tests/emu/emu.py: the P4 rev 1.3 eFuses,
# PSRAM and the I2C parts board_init() needs; it downloads esp-emu once). Set
# SENTINEL_BOOTLOADER if that repository is not in ~/Repos/sentinel-bootloader.
# The merged image (bootloader, partition table, app) boots from 0x0 as a standalone image.
#
# What it shows: the image starts, its console answers with the expected version, and the test
# card source produces frames (the JPEG encoder runs). What it cannot: Wi-Fi (no C6 runs beside
# the P4), USB-C and USB-A, the display; the Tab5 stays the test that counts.
set -u
cd "$(dirname "$0")/../.."
IMG=${1:-apps/kvm/build/sentinel-kvm-merged.bin}
BL=${SENTINEL_BOOTLOADER:-$HOME/Repos/sentinel-bootloader}
[ -f "$IMG" ] || { echo "no image $IMG (tools/package_app.sh apps/kvm makes it)"; exit 2; }
[ -f "$BL/tests/emu/emu.py" ] || { echo "no $BL/tests/emu/emu.py (set SENTINEL_BOOTLOADER)"; exit 2; }
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
python3 - "$IMG" "$WORK/flash.bin" <<'PY'
import sys
d = open(sys.argv[1], "rb").read()
size = 16 * 1024 * 1024
if len(d) > size:
    sys.exit("image larger than 16 MiB")
open(sys.argv[2], "wb").write(d + b"\xff" * (size - len(d)))
PY
WANT=$(python3 - "$IMG" <<'PY'
import struct, sys
d = open(sys.argv[1], "rb").read()
i = d.find(struct.pack("<I", 0xABCD5432))      # esp_app_desc_t magic
print(d[i + 16:i + 48].split(b"\0")[0].decode() if i >= 0 else "")
PY
)
SAPP="$PWD/tools/sappctl.py"
OUT="$WORK/out.txt"
python3 "$BL/tests/emu/emu.py" run --flash "$WORK/flash.bin" --timeout 240 -- sh -c "
  export SAPP_PORT=\$SENTINEL_PORT
  python3 '$SAPP' wait 120 >/dev/null || { echo 'no answer'; exit 1; }
  python3 '$SAPP' info; sleep 5; python3 '$SAPP' cmd cap" > "$OUT" 2>&1
R=0
check() { if grep -qE "$2" "$OUT"; then echo "PASS $1"; else echo "FAIL $1"; R=1; fi; }
check "the app answers on its console" "^app Sentinel KVM project sentinel-kvm"
check "version $WANT" "^app .* version $WANT "
check "no crash recorded" "^last_crash none"
check "the test card source produces frames" "^ok: cap test .* frames [1-9][0-9]* .* errors 0"
[ $R = 0 ] || sed 's/^/  | /' "$OUT" | tail -20
exit $R
