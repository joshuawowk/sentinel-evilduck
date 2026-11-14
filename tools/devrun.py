#!/usr/bin/env python3
"""Install an app build through Sentinel, start it and run a command against it, all inside
one hold of the shared Tab5 lock (other sessions may flash the same board). Development aid.

  tools/devrun.py apps/kvm/build/sentinel-kvm.bin "Sentinel KVM" -- <command...>
  tools/devrun.py --no-install "Sentinel KVM" -- <command...>     start what is installed
  tools/devrun.py --lock-only -- <command...>                      just hold the lock

The command runs with SAPP_APP_ID set to the firmware's id and SCTL to sentinelctl.py. It
should end by returning to the launcher (sappctl.py launcher). If the app stopped answering
on USB the lock is released anyway, and the Tab5 may need its reset button.
"""
import fcntl
import os
import re
import subprocess
import sys
import time

SCTL = os.environ.get("SENTINELCTL", os.path.expanduser("~/Repos/sentinel-bootloader/tools/sentinelctl.py"))
LOCK = os.environ.get("TAB5_LOCK", os.path.expanduser("~/.cache/tab5-device.lock"))


def sctl(*args, check=True, capture=False):
    r = subprocess.run([sys.executable, SCTL, *args], text=True, capture_output=capture)
    if check and r.returncode:
        if capture:
            sys.stderr.write(r.stdout + r.stderr)
        sys.exit(f"sentinelctl {' '.join(args)} failed ({r.returncode})")
    return r.stdout if capture else r.returncode


def ensure_launcher():
    """If a Sentinel app (not the launcher) holds the console, send it back to the launcher."""
    r = subprocess.run([sys.executable, SCTL, "raw", "info"], text=True, capture_output=True)
    if " project " in r.stdout and "app " in r.stdout:
        print("== an app is running; returning to the launcher", file=sys.stderr)
        subprocess.run([sys.executable, SCTL, "raw", "launcher"], text=True, capture_output=True)
        time.sleep(6)


def find_id(name):
    # The launcher may still be starting (its boot banner then answers the first command).
    for attempt in range(4):
        r = subprocess.run([sys.executable, SCTL, "apps"], text=True, capture_output=True)
        if r.returncode == 0:
            break
        time.sleep(3)
    else:
        sys.exit("sentinelctl apps failed: " + (r.stdout + r.stderr).strip()[-300:])
    for line in r.stdout.splitlines():
        m = re.match(r'app (\d+) "(.*?)"', line)
        if m and m.group(2) == name:
            return m.group(1)
    return None


def main():
    argv = sys.argv[1:]
    if "--" not in argv:
        sys.exit(__doc__)
    i = argv.index("--")
    opts, cmd = argv[:i], argv[i + 1:]
    lock_only = "--lock-only" in opts
    no_install = "--no-install" in opts
    opts = [o for o in opts if not o.startswith("--")]

    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT, 0o664)
    t0 = time.time()
    print(f"== waiting for {LOCK}", file=sys.stderr)
    fcntl.flock(fd, fcntl.LOCK_EX)
    print(f"== lock held after {time.time() - t0:.0f} s", file=sys.stderr)
    env = dict(os.environ, SCTL=SCTL)
    if not lock_only:
        ensure_launcher()
        if no_install:
            name = opts[0]
            app_id = find_id(name)
            if not app_id:
                sys.exit(f"{name} is not installed")
        else:
            binpath, name = opts[0], opts[1]
            app_id = find_id(name)
            if app_id:
                sctl("install", binpath, name, "--replace", app_id, "--force")
            else:
                sctl("install", binpath, name)
                app_id = find_id(name)
        print(f"== {name} is #{app_id}; starting it", file=sys.stderr)
        sctl("raw", f"boot {app_id}", check=False)
        env["SAPP_APP_ID"] = app_id
    rc = subprocess.run(cmd, env=env).returncode
    os.close(fd)
    return rc


if __name__ == "__main__":
    sys.exit(main())
