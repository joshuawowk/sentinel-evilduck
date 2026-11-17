#!/usr/bin/env python3
"""Generate the keyboard-layout table of the Sentinel KVM web client (Type text).

For each layout, compile its keymap with libxkbcommon (xkeyboard-config), press every key a USB
keyboard has with Shift and AltGr held in turn, and write what each key types as a 4-character
group (plain, Shift, AltGr, Shift+AltGr) per key position. The client turns text into
[usage, modifiers] steps from that (see "TYPE STEPS" in apps/kvm/web/index.html).

  tools/gen_layouts.py            rewrite the block between the LAYOUTS markers in index.html
  tools/gen_layouts.py --check    exit 1 if index.html differs from what this would write
  tools/gen_layouts.py --stats    per-layout counts, dead keys; writes nothing
  tools/gen_layouts.py --raw      write UTF-8 letters instead of \\u escapes (smaller, non-ASCII file)

Written from xkeyboard-config only: no other project's layout tables are used.

Dead keys: a character that no key types directly is typed as the layout's dead key followed by
Space (the spacing accent: ^ ` ~ and so on), or as the dead key followed by a base letter (the
accented letter) when the en_US Compose table has that sequence. Linux, Windows and macOS all
read a dead key that way. The Compose pairs are written once, shared by every layout; a layout's
data only marks which key position is which dead key (a private-use character U+E000 + kind).
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xkbpy  # noqa: E402

HTML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "apps", "kvm", "web", "index.html")
BEGIN = "/* LAYOUTS BEGIN"
END = "/* LAYOUTS END */"

# (id, label, xkb layout, variant, model, has the ISO key 0x64). Order is the order in the menu;
# the first is the default.
LAYOUTS = [
    ("us", "US", "us", "", "pc105", False),
    ("us-intl", "US international", "us", "intl", "pc105", False),
    ("gb", "UK", "gb", "", "pc105", True),
    ("de", "German", "de", "", "pc105", True),
    ("fr", "French", "fr", "", "pc105", True),
    ("es", "Spanish", "es", "", "pc105", True),
    ("it", "Italian", "it", "", "pc105", True),
    ("pt", "Portuguese", "pt", "", "pc105", True),
    ("ch", "Swiss (German)", "ch", "", "pc105", True),
    ("be", "Belgian", "be", "", "pc105", True),
    ("nl", "Dutch", "nl", "", "pc105", True),
    ("se", "Swedish", "se", "", "pc105", True),
    ("no", "Norwegian", "no", "", "pc105", True),
    ("dk", "Danish", "dk", "", "pc105", True),
    ("fi", "Finnish", "fi", "", "pc105", True),
    ("pl", "Polish", "pl", "", "pc105", False),
    ("cz", "Czech", "cz", "", "pc105", True),
    ("hu", "Hungarian", "hu", "", "pc105", True),
    ("tr", "Turkish (Q)", "tr", "", "pc105", True),
    ("br", "Brazilian (ABNT2)", "br", "", "abnt2", True),
]

# HID keyboard usage -> Linux evdev keycode (the kernel's hid-input table), for the keys that type a
# character. 0x64 is the ISO key next to left Shift, 0x87 the ABNT2 key left of right Shift. The ISO
# key left of Enter (usage 0x32) is the same Linux key as the ANSI backslash, and the browser's
# KeyboardEvent.code "Backslash" sends 0x31 for both, so only 0x31 is used.
LETTERS = {"a": 30, "b": 48, "c": 46, "d": 32, "e": 18, "f": 33, "g": 34, "h": 35, "i": 23, "j": 36, "k": 37,
           "l": 38, "m": 50, "n": 49, "o": 24, "p": 25, "q": 16, "r": 19, "s": 31, "t": 20, "u": 22, "v": 47,
           "w": 17, "x": 45, "y": 21, "z": 44}
EVDEV = {0x04 + i: LETTERS[c] for i, c in enumerate("abcdefghijklmnopqrstuvwxyz")}
EVDEV.update({0x1E + i: 2 + i for i in range(10)})                      # 1..9, 0
EVDEV.update({0x2D: 12, 0x2E: 13, 0x2F: 26, 0x30: 27, 0x31: 43, 0x33: 39, 0x34: 40, 0x35: 41,
              0x36: 51, 0x37: 52, 0x38: 53, 0x64: 86, 0x87: 89})
POSITIONS = sorted(EVDEV)
KEY_LSHIFT, KEY_RALT = 42, 100
LEVELS = [(), (KEY_LSHIFT,), (KEY_RALT,), (KEY_LSHIFT, KEY_RALT)]       # plain, Shift, AltGr, both


# Dead keys worth carrying: the accents of the European layouts. The rest (Vietnamese hook and horn,
# belowdot, Greek, currency ...) only occur on AltGr levels of a few layouts and would cost a
# Compose table each.
DEAD_KINDS = ("acute", "grave", "circumflex", "tilde", "diaeresis", "caron", "abovering", "cedilla", "ogonek",
              "doubleacute", "breve", "abovedot", "macron")


def good_char(s):
    return len(s) == 1 and s != " " and ord(s) >= 0x20 and ord(s) != 0x7F and ord(s) < 0x10000 \
        and not 0x80 <= ord(s) < 0xA0 and not 0xE000 <= ord(s) < 0xF900


def key_levels(layout, usage, kinds, altgr_dead=()):
    """The four things this key types, as 4 chars (' ' = nothing new). Dead keys are U+E000+kind."""
    out, seen = [], set()
    kc = EVDEV[usage] + 8
    for mods in LEVELS:
        st = layout.state()
        for m in mods:
            st.update(m + 8, True)
        sym = st.sym(kc)
        name = xkbpy.keysym_name(sym) if sym else ""
        if name.startswith("dead_"):
            kind = name[5:]
            if kind not in DEAD_KINDS or (KEY_RALT in mods and kind not in altgr_dead):
                c = " "
            else:
                if kind not in kinds:
                    kinds.append(kind)
                c = chr(0xE000 + kinds.index(kind))
        else:
            c = st.raw_utf8(kc)
            c = c if good_char(c) else " "
        # a level that repeats a simpler one on the same key (AltGr on a layout without it) says nothing
        out.append(" " if c in seen else c)
        if c != " ":
            seen.add(c)
    return "".join(out)


def needed_altgr_dead(layout, pos):
    """AltGr dead keys are mostly xkb extras (gb has a dozen) that Windows lacks, so they are only
    used for what a layout has no other way to type: ~ ` ^ (the Nordic, Swiss and Belgian layouts
    put the tilde on a dead key under AltGr)."""
    have, kinds = set(), []
    for u in pos:
        for c in key_levels(layout, u, kinds):
            have.add(c)
    need = []
    for kind, accent in (("tilde", "~"), ("grave", "`"), ("circumflex", "^")):
        if accent in have or (kind in kinds and chr(0xE000 + kinds.index(kind)) in have):
            continue        # a key (or a dead key without AltGr) already gives it
        need.append(kind)
    return need


def dead_tables(kinds):
    """Per dead kind: its spacing accent, and the Compose pairs 'base letter -> result'."""
    table = xkbpy.compose_table()
    out = []
    for kind in kinds:
        sym = xkbpy.keysym_from_name("dead_" + kind)
        space = xkbpy.compose_lookup(table, [sym, xkbpy.keysym_from_name("space")])
        pairs = []
        for base in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ":
            r = xkbpy.compose_lookup(table, [sym, xkbpy.keysym_from_name(base)])
            if r and len(r) == 1 and 0xC0 <= ord(r) < 0x180:   # Latin-1 and Latin Extended-A letters, not the stacked ones
                pairs.append(base + r)
        out.append((space or "", "".join(pairs)))
    return out


def js_str(s, raw):
    out = []
    for c in s:
        o = ord(c)
        if c == "'" or c == "\\":
            out.append("\\" + c)
        elif 0x20 <= o < 0x7F:
            out.append(c)
        elif raw and o >= 0xA0 and not 0xE000 <= o < 0xF900:
            out.append(c)
        else:
            out.append("\\u%04x" % o)
    return "'" + "".join(out) + "'"


def build(raw=False):
    kinds, rows, stats = [], [], []
    for lid, label, name, variant, model, iso in LAYOUTS:
        lay = xkbpy.Layout(name, variant, model)
        pos = [u for u in POSITIONS if iso or u != 0x64]
        extra = needed_altgr_dead(lay, pos)
        data = "".join(key_levels(lay, u, kinds, extra) if u in pos else "    " for u in POSITIONS)
        rows.append((lid, label, data))
        stats.append((lid, label, data))
    dead = dead_tables(kinds)
    lines = [BEGIN + ", written by tools/gen_layouts.py from xkeyboard-config: edit that, not this */",
             "var LAYOUT_KEYS = [" + ",".join(str(u) for u in POSITIONS) + "]; /* HID usages, 4 chars each below: plain, Shift, AltGr, Shift+AltGr */",
             "var LAYOUT_DEAD = [" + ",".join("[%s,%s]" % (js_str(a, raw), js_str(b, raw)) for a, b in dead) + "]; /* dead keys: spacing accent, base letter + result pairs */",
             "var LAYOUTS = ["]
    for i, (lid, label, data) in enumerate(rows):
        lines.append("  [%s, %s, %s]%s" % (js_str(lid, False), js_str(label, False), js_str(data, raw),
                                           "," if i < len(rows) - 1 else ""))
    lines += ["];", END]
    return "\n".join(lines), kinds, dead, stats


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--html", default=HTML)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--raw", action="store_true")
    a = ap.parse_args()
    block, kinds, dead, stats = build(a.raw)
    if a.stats:
        for lid, label, data in stats:
            chars = set()
            deadk = set()
            for c in data:
                if 0xE000 <= ord(c) < 0xE100:
                    deadk.add(kinds[ord(c) - 0xE000])
                elif c != " ":
                    chars.add(c)
            print(f"{lid:8} {len(chars):3} chars typed directly; dead keys: {', '.join(sorted(deadk)) or '-'}")
        print(f"dead kinds: {len(kinds)}; compose pairs: {sum(len(b) // 2 for _, b in dead)}; block {len(block)} bytes")
        return 0
    html = open(a.html, encoding="utf-8").read()
    m = re.search(re.escape(BEGIN) + r".*?" + re.escape(END), html, re.S)
    if not m:
        print(f"error: no '{BEGIN} ... {END}' block in {a.html}", file=sys.stderr)
        return 2
    new = html[:m.start()] + block + html[m.end():]
    if a.check:
        if new != html:
            print("index.html differs from the generator output: run tools/gen_layouts.py", file=sys.stderr)
            return 1
        print("index.html layout block is up to date")
        return 0
    if new != html:
        open(a.html, "w", encoding="utf-8").write(new)
    print(f"layout block: {len(block)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
