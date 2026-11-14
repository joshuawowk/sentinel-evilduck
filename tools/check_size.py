#!/usr/bin/env python3
"""Fail if an app would not fit Sentinel's pool on the reference Tab5.

The footprint Sentinel allocates for a merged image: the app rounded up to 64 KiB, plus
every data row of partitions.csv (NVS at its size, the core dump row capped at 256 KiB).
The budget is the largest free extent on the development unit with its other firmware
installed (2,752,512 bytes on 2026-11-14); override with --budget.

  tools/check_size.py apps/kvm [--budget BYTES]
"""
import argparse
import csv
import json
import os
import sys


def num(s):
    return int(s, 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("app")
    ap.add_argument("--budget", type=num, default=2752512)
    a = ap.parse_args()
    desc = json.load(open(os.path.join(a.app, "build", "project_description.json")))
    binpath = os.path.join(a.app, "build", desc["project_name"] + ".bin")
    app = (os.path.getsize(binpath) + 0xFFFF) & ~0xFFFF
    data = 0
    for row in csv.reader(open(os.path.join(a.app, "partitions.csv"))):
        row = [c.strip() for c in row]
        if not row or row[0].startswith("#") or len(row) < 5 or row[1] != "data":
            continue
        size = num(row[4])
        if row[2] == "coredump":
            size = min(size, 256 * 1024)
        data += size
    total = app + data
    pct = 100 * total / a.budget
    print(f"{desc['project_name']}: app {app} + data {data} = {total} bytes, {pct:.0f}% of the {a.budget} byte budget")
    if total > a.budget:
        print("too big for the pool", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
