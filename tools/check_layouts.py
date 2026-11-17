#!/usr/bin/env python3
"""Check the web client's Type text layouts against how a Linux target reads the keys.

  tools/check_layouts.py [--layout de ...]       the whole check, per layout (needs node)
  tools/check_layouts.py --steps LAYOUT TEXT      print the client's [usage, mods] steps as JSON
  tools/check_layouts.py --events FILE --layout L --text TEXT
                                                  read hidwatch.py output (what a target PC received)
                                                  through libxkbcommon and compare with TEXT
  tools/check_layouts.py --synth-events LAYOUT TEXT
                                                  fake hidwatch output for the steps (tests the line above
                                                  without a board)

The whole check, for every layout in apps/kvm/web/index.html:
  1. runs the client's own text -> steps function (extracted from index.html, run by node) on a
     string made of the printable ASCII, the characters libxkbcommon says the layout's keys type,
     and some accented letters;
  2. replays the steps as key events through an xkb_state of that layout (Shift, AltGr and the other
     modifiers as key presses; dead keys through the en_US Compose table) and compares the text
     with the input minus the characters the client says it cannot type, per character and for the
     string as a whole;
  3. checks that every character a key of the layout types directly is typeable (nothing lost on the
     way), and for US that the steps equal the firmware's hk_ascii.

The HID usage -> Linux key table here is built from the key names in linux/input-event-codes.h,
independently of the numbers tools/gen_layouts.py writes, so an error in that table shows up.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_layouts  # noqa: E402  (only for which xkb layout each id means)
import xkbpy  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
HTML = os.path.join(ROOT, "apps", "kvm", "web", "index.html")

# usage -> KEY_ name; the numbers come from the kernel header
NAMES = {0x28: "ENTER", 0x2B: "TAB", 0x2C: "SPACE", 0x2D: "MINUS", 0x2E: "EQUAL", 0x2F: "LEFTBRACE",
         0x30: "RIGHTBRACE", 0x31: "BACKSLASH", 0x33: "SEMICOLON", 0x34: "APOSTROPHE", 0x35: "GRAVE",
         0x36: "COMMA", 0x37: "DOT", 0x38: "SLASH", 0x64: "102ND", 0x87: "RO",
         0xE0: "LEFTCTRL", 0xE1: "LEFTSHIFT", 0xE2: "LEFTALT", 0xE3: "LEFTMETA",
         0xE4: "RIGHTCTRL", 0xE5: "RIGHTSHIFT", 0xE6: "RIGHTALT", 0xE7: "RIGHTMETA"}
for i in range(26):
    NAMES[0x04 + i] = chr(ord("A") + i)
for i, c in enumerate("1234567890"):
    NAMES[0x1E + i] = c
MOD_BITS = {0x01: 0xE0, 0x02: 0xE1, 0x04: 0xE2, 0x08: 0xE3, 0x10: 0xE4, 0x20: 0xE5, 0x40: 0xE6, 0x80: 0xE7}

NODE = r"""
const fs = require('fs'), vm = require('vm');
const html = fs.readFileSync(process.argv[2], 'utf8');
function between(a, b) {
  const i = html.indexOf(a), j = html.indexOf(b, i);
  if (i < 0 || j < 0) { console.error('markers not found: ' + a); process.exit(2); }
  return html.slice(i, j + b.length);
}
const code = between('/* LAYOUTS BEGIN', '/* LAYOUTS END */') + '\n' + between('/* TYPE STEPS BEGIN', '/* TYPE STEPS END */');
const ctx = vm.createContext({});
vm.runInContext(code, ctx);
const jobs = JSON.parse(fs.readFileSync(0, 'utf8'));
const out = jobs.map(j => j.ids ? vm.runInContext('LAYOUTS.map(function (x) { return x[0]; })', ctx) :
  vm.runInContext('typeSteps(' + JSON.stringify(j.text) + ', ' + JSON.stringify(j.layout) + ')', ctx));
process.stdout.write(JSON.stringify(out));
"""


def keycodes():
    codes = {}
    for m in re.finditer(r"#define\s+KEY_(\w+)\s+(\d+)\s*$", open("/usr/include/linux/input-event-codes.h").read(), re.M):
        codes[m.group(1)] = int(m.group(2))
    return {u: codes[n] for u, n in NAMES.items()}


EVDEV = keycodes()
EVDEV_TO_USAGE = {v: k for k, v in EVDEV.items()}


def run_node(jobs):
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(NODE)
    try:
        r = subprocess.run(["node", f.name, HTML], input=json.dumps(jobs), capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    if r.returncode:
        raise RuntimeError("node failed: " + r.stderr.strip())
    return json.loads(r.stdout)


def replay(layout, steps):
    """The text a Linux target produces for these [usage, mods] steps, as key press events."""
    st = layout.state()
    out = []
    for usage, mods in steps:
        held = [EVDEV[MOD_BITS[b]] for b in sorted(MOD_BITS) if mods & b]
        for k in held:
            st.update(k + 8, True)
        if usage >= 0xE0:
            pass            # a modifier key on its own: nothing typed
        else:
            out.append(st.press(EVDEV[usage] + 8))
            st.release(EVDEV[usage] + 8)
        for k in reversed(held):
            st.update(k + 8, False)
    return "".join(out).replace("\r", "\n")


MODIFIER_CODES = {EVDEV[u] for u in range(0xE0, 0xE8)}


def translate_events(layout, lines):
    """hidwatch.py output (JSON lines) -> text, the way a Linux desktop would read it."""
    st = layout.state()
    out = []
    for line in lines:
        line = line.strip()
        if not line.startswith('{"dev"'):
            continue
        e = json.loads(line)
        if e["type"] != "KEY" or e["code"] >= 0x100 or e["value"] not in (0, 1):
            continue
        k = e["code"] + 8
        if e["code"] in MODIFIER_CODES:
            st.update(k, e["value"] == 1)
        elif e["value"] == 1:
            out.append(st.press(k))
        else:
            st.release(k)
    return "".join(out).replace("\r", "\n")


def synth_events(steps):
    """Fake hidwatch.py lines for steps (modifiers down, key down, key up, modifiers up)."""
    ev, t = [], 0.0

    def add(code, value):
        nonlocal t
        t += 0.002
        ev.append({"dev": "synthetic", "t": round(t, 4), "type": "KEY", "code": code, "value": value})
    for usage, mods in steps:
        held = [EVDEV[MOD_BITS[b]] for b in sorted(MOD_BITS) if mods & b]
        for k in held:
            add(k, 1)
        if usage < 0xE0:
            add(EVDEV[usage], 1)
            add(EVDEV[usage], 0)
        for k in reversed(held):
            add(k, 0)
    return [json.dumps(e) for e in ev]


def direct_chars(layout, iso_key=True):
    """Every character a key of the layout types by itself, found without gen_layouts.py's code."""
    chars = set()
    for usage in EVDEV:
        if usage >= 0xE0 or usage in (0x28, 0x2B, 0x2C) or (usage == 0x64 and not iso_key):
            continue
        kc = EVDEV[usage] + 8
        for mods in ((), (42,), (100,), (42, 100)):
            st = layout.state()
            for m in mods:
                st.update(m + 8, True)
            c = st.raw_utf8(kc)
            if len(c) == 1 and c >= " " and c != "\x7f" and not 0x80 <= ord(c) < 0xA0 and not 0xE000 <= ord(c) < 0xF900 and ord(c) < 0x10000:     # BMP only, by design
                chars.add(c)
    return chars


ACCENTED = "ÀÁÂÃÄÅÇÈÉÊËÌÍÎÏÑÒÓÔÕÖÙÚÛÜÝàáâãäåçèéêëìíîïñòóôõöùúûüýÿ"


def hk_ascii_steps():
    """What firmware hk_ascii does for each ASCII character, from the real C file."""
    d = tempfile.mkdtemp()
    src = os.path.join(d, "t.c")
    open(src, "w").write(
        '#include <stdio.h>\n#include "hid_keys.h"\nint main(void){for(int c=0x20;c<0x7F;c++){uint8_t u,m;'
        'if(hk_ascii((char)c,&u,&m))printf("%d %d %d\\n",c,u,m);}'
        'uint8_t u,m;hk_ascii(10,&u,&m);printf("10 %d %d\\n",u,m);hk_ascii(9,&u,&m);printf("9 %d %d\\n",u,m);return 0;}\n')
    exe = os.path.join(d, "t")
    inc = os.path.join(ROOT, "apps", "kvm", "main")
    subprocess.run(["cc", "-I", inc, "-o", exe, src, os.path.join(inc, "hid_keys.c")], check=True)
    out = subprocess.run([exe], capture_output=True, text=True, check=True).stdout
    return {chr(int(c)): [int(u), int(m)] for c, u, m in (ln.split() for ln in out.splitlines())}


def check_layout(spec, quiet=False):
    lid, label, name, variant, model, iso = spec
    lay = xkbpy.Layout(name, variant, model)
    direct = direct_chars(lay, iso)
    ascii_all = [chr(c) for c in range(0x20, 0x7F)]
    text = "".join(sorted(set(ascii_all) | direct | set(ACCENTED))) + "\n\tLine 2"
    res = run_node([{"layout": lid, "text": text}])[0]
    bad = set(res["bad"])
    problems = []
    steps = res["steps"]
    # protocol limits the firmware enforces
    if any(not (isinstance(s, list) and len(s) == 2 and 4 <= s[0] <= 0xE7 and 0 <= s[1] <= 255) for s in steps):
        problems.append("a step is outside usage 4-231 / mods 0-255")
    # whole string
    want = "".join(c for c in text if c not in bad)
    got = replay(lay, steps)
    if got != want:
        i = next((i for i, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))
        problems.append(f"whole string differs at {i}: typed {got[i:i + 12]!r}, wanted {want[i:i + 12]!r}")
    # each character alone (a failure then names the character)
    singles = run_node([{"layout": lid, "text": c} for c in sorted(set(text) - bad)])
    wrong = []
    for c, r in zip(sorted(set(text) - bad), singles):
        g = replay(lay, r["steps"])
        if g != c.replace("\r", "\n"):
            wrong.append((c, g))
    if wrong:
        problems.append("typed differently alone: " + ", ".join(f"{c!r}->{g!r}" for c, g in wrong[:8]))
    # nothing a key types by itself may be lost
    lost = sorted(direct & bad)
    if lost:
        problems.append("keys type these but the client cannot: " + "".join(lost))
    typeable = len(set(text) - bad)
    composed = len([c for c in set(text) - bad if c not in direct and c not in ascii_all and c not in "\n\t"])
    miss_ascii = "".join(c for c in ascii_all if c in bad)
    if lid == "us":
        ref = hk_ascii_steps()
        diff = [c for c in ref if run_node([{"layout": "us", "text": c}])[0]["steps"] != [ref[c]]]
        if diff:
            problems.append("US differs from firmware hk_ascii for: " + "".join(diff))
    status = "FAIL" if problems else "PASS"
    print(f"{status} {lid:8} {typeable:3} of {len(set(text))} test chars typeable ({len(direct)} on keys, "
          f"{composed} through dead keys); ASCII it cannot type: {miss_ascii or 'none'}"
          + ("".join(f"\n       {p}" for p in problems)))
    return not problems


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--layout", action="append")
    ap.add_argument("--html", help="check this file instead of apps/kvm/web/index.html")
    ap.add_argument("--steps", nargs=2, metavar=("LAYOUT", "TEXT"))
    ap.add_argument("--synth-events", nargs=2, metavar=("LAYOUT", "TEXT"))
    ap.add_argument("--events", metavar="FILE")
    ap.add_argument("--text")
    a = ap.parse_args()
    global HTML
    HTML = a.html or HTML
    specs = {s[0]: s for s in gen_layouts.LAYOUTS}
    if a.steps:
        r = run_node([{"layout": a.steps[0], "text": a.steps[1]}])[0]
        if r["nbad"]:
            print(f"skipped {r['nbad']} characters this layout cannot type: {''.join(r['bad'])}", file=sys.stderr)
        print(json.dumps(r["steps"], separators=(",", ":")))
        return 0
    if a.synth_events:
        r = run_node([{"layout": a.synth_events[0], "text": a.synth_events[1]}])[0]
        print("\n".join(synth_events(r["steps"])))
        return 0
    if a.events:
        if not a.layout or a.text is None:
            ap.error("--events needs --layout and --text")
        s = specs[a.layout[0]]
        r = run_node([{"layout": s[0], "text": a.text}])[0]
        want = "".join(c for c in a.text.replace("\r\n", "\n") if c not in r["bad"])
        got = translate_events(xkbpy.Layout(s[2], s[3], s[4]), open(a.events).read().splitlines())
        ok = got == want
        print(("PASS" if ok else "FAIL") + f" {s[0]}: target typed {got!r}" + ("" if ok else f", wanted {want!r}"))
        if r["nbad"]:
            print(f"     (the client skipped: {''.join(r['bad'])})")
        return 0 if ok else 1
    ids = run_node([{"ids": True}])[0]
    todo = a.layout or ids
    unknown = [i for i in todo if i not in specs]
    if unknown or set(ids) != set(specs):
        print(f"layout ids in index.html {ids} and gen_layouts.py {list(specs)} disagree", file=sys.stderr)
        return 1
    ok = True
    for lid in todo:
        ok &= check_layout(specs[lid])
    print("all layouts pass" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
