#!/usr/bin/env python3
"""Read what the Sentinel KVM sends to this computer, without it reaching the desktop.

Finds the KVM's input devices (USB 303a:4004/4005, or --vid/--pid), grabs each one
exclusively (EVIOCGRAB: no other reader - X, libinput, the console - gets its events) and
prints every event as a JSON line. Needs read access to /dev/input (run with sudo).

  sudo tools/hidwatch.py [--wait 30] [--seconds 20] [--quiet-syn]

It waits up to --wait seconds for the devices to appear, prints {"grabbed": [...]} once all
are held, then events until --seconds pass.
"""
import argparse
import fcntl
import glob
import json
import os
import select
import struct
import sys
import time

EVIOCGRAB = 0x40044590
EV_FMT = "llHHi"            # struct input_event on 64-bit Linux
EV_SIZE = struct.calcsize(EV_FMT)
EV_TYPES = {0: "SYN", 1: "KEY", 2: "REL", 3: "ABS", 4: "MSC", 17: "LED"}


def usb_ids(event):
    p = os.path.realpath(f"/sys/class/input/{event}/device")
    while p != "/":
        v, d = os.path.join(p, "idVendor"), os.path.join(p, "idProduct")
        if os.path.exists(v) and os.path.exists(d):
            return open(v).read().strip(), open(d).read().strip()
        p = os.path.dirname(p)
    return None, None


def find(vid, pids):
    out = []
    for path in sorted(glob.glob("/sys/class/input/event*")):
        ev = os.path.basename(path)
        v, d = usb_ids(ev)
        if v == vid and d in pids:
            name = open(f"{path}/device/name").read().strip()
            out.append((f"/dev/input/{ev}", name))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vid", default="303a")
    ap.add_argument("--pid", action="append")
    ap.add_argument("--wait", type=float, default=30)
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--expect", type=int, default=0, help="wait until this many devices exist")
    ap.add_argument("--quiet-syn", action="store_true")
    a = ap.parse_args()
    pids = a.pid or ["4004", "4005"]
    end = time.time() + a.wait
    devs, settle = [], None
    while time.time() < end:
        devs = find(a.vid, pids)
        if devs and (len(devs) >= a.expect if a.expect else True):
            # give udev a moment to create every node of the composite device
            settle = settle or time.time() + 1.0
            if time.time() >= settle:
                devs = find(a.vid, pids)
                break
        time.sleep(0.1)
    if not devs:
        print(json.dumps({"error": "no KVM input devices"}), flush=True)
        return 1
    fds = {}
    for path, name in devs:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        fcntl.ioctl(fd, EVIOCGRAB, 1)
        fds[fd] = (path, name)
    print(json.dumps({"grabbed": [n for _, n in devs]}), flush=True)
    stop = time.time() + a.seconds
    try:
        while time.time() < stop:
            r, _, _ = select.select(list(fds), [], [], 0.2)
            for fd in r:
                try:
                    data = os.read(fd, EV_SIZE * 64)
                except BlockingIOError:
                    continue
                except OSError:
                    print(json.dumps({"gone": fds[fd][1]}), flush=True)
                    del fds[fd]
                    continue
                for i in range(0, len(data) - EV_SIZE + 1, EV_SIZE):
                    sec, usec, typ, code, val = struct.unpack_from(EV_FMT, data, i)
                    if typ == 0 and a.quiet_syn:
                        continue
                    print(json.dumps({"dev": fds[fd][1], "t": round(sec + usec / 1e6, 4),
                                      "type": EV_TYPES.get(typ, typ), "code": code, "value": val}), flush=True)
            if not fds:
                break
    finally:
        for fd in fds:
            try:
                fcntl.ioctl(fd, EVIOCGRAB, 0)
            except OSError:
                pass
            os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
