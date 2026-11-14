#!/usr/bin/env bash
# Build an app and write its two installable images:
#   build/<project>.bin         bare app image (no data partitions)
#   build/<project>-merged.bin  partition table + app, flashable at 0x0; Sentinel keeps
#                               its NVS size and its core dump row
# Usage: tools/package_app.sh apps/kvm      (ESP-IDF v5.4.1 environment active)
set -euo pipefail
APP=${1:?usage: package_app.sh apps/<name>}
cd "$APP"
idf.py build >/dev/null
PROJ=$(python3 -c "import json; print(json.load(open('build/project_description.json'))['project_name'])")
APP_OFF=$(python3 - <<'PY'
import csv
for row in csv.reader(open('partitions.csv')):
    row = [c.strip() for c in row]
    if row and not row[0].startswith('#') and len(row) > 3 and row[1] == 'app':
        print(row[3]); break
PY
)
esptool.py --chip esp32p4 merge_bin -o "build/$PROJ-merged.bin" --flash_mode qio --flash_freq 80m --flash_size 16MB \
    0x2000 build/bootloader/bootloader.bin 0x8000 build/partition_table/partition-table.bin \
    "$APP_OFF" "build/$PROJ.bin" >/dev/null
ls -l "build/$PROJ.bin" "build/$PROJ-merged.bin" | awk '{print $5, $9}'
