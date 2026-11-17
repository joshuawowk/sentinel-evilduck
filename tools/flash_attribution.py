#!/usr/bin/env python3
"""What each component costs in flash: attribute an ESP-IDF ELF's sized code and read-only
data symbols to the component whose source defines them.

Symbol names are matched against identifiers defined in a source tree (functions and
file-scope objects; components/<name>/ and third_party/<name>/ count as <name>). Symbols the
tree does not define (ESP-IDF, libraries) are bucketed by their first name segment. Static
functions with the same name in two components count as "~ambiguous". RAM-only symbols
(bss, data) are left out. Works on a stripped-of-DWARF release ELF, which is all a release
usually ships; see docs/kvm/research/espkvm/README.md for what it found.

  tools/flash_attribution.py ~/.espressif/tools/riscv32-esp-elf/*/riscv32-esp-elf/bin/riscv32-esp-elf-nm \
      apps/kvm/build/sentinel-kvm.elf .
"""
import os, re, subprocess, sys, collections
nm, elf, root = sys.argv[1:4]
defs = collections.defaultdict(set)   # name -> set(component)
rx = re.compile(r'^(?:static\s+|const\s+|inline\s+|IRAM_ATTR\s+|extern\s+|unsigned\s+|signed\s+|struct\s+\w+\s+|enum\s+\w+\s+|[\w\*]+\s+)*\**\s*([A-Za-z_]\w*)\s*(?:\(|\[|=|;)', re.M)
def comp_of(path):
    rel = os.path.relpath(path, root).split(os.sep)
    if rel[0] in ('components', 'third_party') and len(rel) > 1:
        return rel[1]
    return rel[0]
for dp, dn, fn in os.walk(root):
    if '/.git' in dp or '/web' in dp.replace(root, '', 1)[:5]: continue
    for f in fn:
        if not f.endswith(('.c', '.cpp', '.S', '.h')): continue
        p = os.path.join(dp, f)
        try: src = open(p, errors='ignore').read()
        except Exception: continue
        for m in rx.finditer(src):
            n = m.group(1)
            if n in ('if','for','while','switch','return','sizeof','else','do','case'): continue
            defs[n].add(comp_of(p))
out = subprocess.run([nm, '-S', '--size-sort', elf], capture_output=True, text=True).stdout
tot = collections.Counter(); unk = collections.Counter(); kinds = collections.Counter()
for line in out.splitlines():
    parts = line.split()
    if len(parts) < 4: continue
    size = int(parts[1], 16); t = parts[2]; name = parts[3]
    if t in 'bBdD': continue      # RAM only; we want flash cost (text/rodata)
    base = re.sub(r'\.(constprop|isra|part|lto_priv)\.\d+.*$', '', name)
    base = re.sub(r'\.\d+$', '', base)
    c = defs.get(base)
    if c and len(c) == 1:
        tot[next(iter(c))] += size
    elif c:
        tot['~ambiguous'] += size
    else:
        # IDF / library symbols: crude prefix bucket
        pre = re.split(r'[_.]', base.lstrip('_'))[0] or base
        unk[pre] += size
for k, v in tot.most_common(): print(f"{v/1024:9.1f} KB  {k}")
print('--- unattributed (not defined in this tree) top prefixes')
for k, v in unk.most_common(45): print(f"{v/1024:9.1f} KB  {k}")
print(f"total attributed {sum(tot.values())/1024:.0f} KB, unattributed {sum(unk.values())/1024:.0f} KB")
