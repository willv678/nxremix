#!/usr/bin/env python3
"""Patch FE3H 1.2.0's `main.patched.bin` in a work-folder clone of the app's `dm` folder.

  patch_binary.py <main.patched.bin> --status
  patch_binary.py <main.patched.bin> [--res4k] [--shadow {1024,2048,4096}]
  patch_binary.py <main.patched.bin> --revert [--res4k] [--shadow 1024]

The file is nxnative's rewritten `main` (build 89048449...), which keeps data and these
instructions at the offsets of the decompressed image. The patch holds offsets and 4-byte words
only; no game code is stored here.

Idempotent and all-or-nothing: every site must hold either its stock word or one of the words this
tool writes, or nothing is changed. Running the same command twice changes nothing the second time.
It refuses to touch the installed app or nxnative's build folder: clone `Resources/dm` into the
work folder first (docs/res4k.md) and start with `nxr.py start <run> --dm <clone>`.

Groups
  res4k   the game's own render size 1920x1080 → 3840x2160 (docs/res4k.md, run live by Track 1).
  shadow  the square shadow-map target, 1024 → 2048 or 4096. Located and encoded offline; not yet
          run live (see playbooks/shadow_unlock.md for the checks it still needs).
"""
import argparse, sys
from pathlib import Path

SIZE = 35778496   # main.patched.bin of the 1.2.0 build this was written against

# offset: (what, stock word, {choice: word}); words are the file's bytes in order, as hex
RES4K = {
    0x1a2f750: ('dynamic-resolution ladder, entry 0 width 1920 → 3840', '80070000', {'on': '000f0000'}),
    0x1a2f754: ('dynamic-resolution ladder, entry 0 height 1080 → 2160', '38040000', {'on': '70080000'}),
    0xcb9f50: ('docked display width 1920 → 3840', '80070000', {'on': '000f0000'}),
    0xcb9f54: ('docked display height 1080 → 2160', '38040000', {'on': '70080000'}),
    0x4c94e4: ('render target setup row 4: mov w16,#0x780 → #0xf00', 'f00f1932', {'on': '10e08152'}),
    0x4c94e8: ('render target setup row 4: mov w0,#0x438 → #0x870', '00878052', {'on': '000e8152'}),
    0x4c8978: ('swap chain init: mov x8,#0x78000000780 → #0xf0000000f00', 'e80f19b2', {'on': 'e80f18b2'}),
    0x4c897c: ('swap chain init: movk x8,#0x438,lsl #32 → #0x870', '0887c0f2', {'on': '080ec1f2'}),
}
# Render target setup (0x4c92f0) builds a table of fixed square sizes for target rows 5..8:
# 1024, 2048, 768, 32. Row 5 is the only source of 1024x1024 targets, and the frame's only
# 1024x1024 targets are the shadow map's colour + depth pair. The word is
# `mov x8,#(size << 32)` (orr x8,xzr,#imm with one bit set: immr 22 / 21 / 20).
SHADOW = {
    0x4c931c: ('square target row 5 (shadow map) size', 'e80356b2', {'2048': 'e80355b2', '4096': 'e80354b2'}),
}
GROUPS = {'res4k': RES4K, 'shadow': SHADOW}
PROTECTED = ('/Applications/', '_build/')


def state(data, table):
    """→ {offset: 'stock' | <choice> | None (unknown bytes)}"""
    out = {}
    for off, (_, stock, choices) in table.items():
        w = data[off:off + 4].hex()
        out[off] = 'stock' if w == stock else next((c for c, v in choices.items() if v == w), None)
    return out


def plan(data, wanted):
    """wanted: {group: choice or 'stock'} → ([(offset, new bytes)], [problems]). Nothing is written here."""
    writes, problems = [], []
    if len(data) != SIZE: problems.append(f'file is {len(data)} bytes, expected {SIZE}: not the 1.2.0 main.patched.bin this patch was written for')
    for group, choice in wanted.items():
        table = GROUPS[group]
        for off, st in state(data, table).items():
            what, stock, choices = table[off]
            if st is None: problems.append(f'{off:#x} ({what}): unknown bytes {data[off:off + 4].hex()}, expected {stock}'); continue
            new = stock if choice == 'stock' else choices.get(choice)
            if new is None: problems.append(f'{off:#x}: no `{choice}` word in group {group}'); continue
            if data[off:off + 4].hex() != new: writes.append((off, bytes.fromhex(new)))
    return writes, problems


def describe(data):
    lines = []
    for group, table in GROUPS.items():
        for off, st in state(data, table).items():
            lines.append(f'{group:7s} {off:#09x}  {data[off:off + 4].hex()}  {st or "UNKNOWN"}  {table[off][0]}')
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('path'); ap.add_argument('--status', action='store_true'); ap.add_argument('--revert', action='store_true')
    ap.add_argument('--res4k', action='store_true'); ap.add_argument('--shadow', choices=['1024', '2048', '4096'])
    a = ap.parse_args(argv)
    p = Path(a.path).expanduser().resolve()
    data = bytearray(p.read_bytes())
    if a.status or not (a.res4k or a.shadow):
        print('\n'.join(describe(data))); return 0
    if any(s in str(p) for s in PROTECTED):
        print(f'refusing to modify {p}: patch a work-folder clone of the dm folder, not the app or the build', file=sys.stderr); return 2
    wanted = {}
    if a.res4k: wanted['res4k'] = 'stock' if a.revert else 'on'
    if a.shadow: wanted['shadow'] = 'stock' if a.revert or a.shadow == '1024' else a.shadow
    writes, problems = plan(data, wanted)
    if problems:
        print('nothing changed:\n  ' + '\n  '.join(problems), file=sys.stderr); return 1
    for off, new in writes: data[off:off + 4] = new
    if writes: p.write_bytes(data)
    print(f'{len(writes)} word(s) written' if writes else 'already in that state, nothing written')
    print('\n'.join(describe(data)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
