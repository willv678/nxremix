#!/usr/bin/env python3
"""Patch FE3H 1.2.0's `main.patched.bin` in a work-folder clone of the app's `dm` folder.

  patch_binary.py <main.patched.bin> --status
  patch_binary.py <main.patched.bin> [--res4k] [--pools] [--shadow {1024,2048,4096}]
  patch_binary.py <main.patched.bin> --revert [--res4k] [--pools] [--shadow 1024]

The file is nxnative's rewritten `main` (build 89048449...), which keeps data and these
instructions at the offsets of the decompressed image. The patch holds offsets and 4- or 8-byte
words only; no game code is stored here.

Idempotent and all-or-nothing: every site must hold either its stock word or one of the words this
tool writes, or nothing is changed. Running the same command twice changes nothing the second time.
It refuses to touch the installed app or nxnative's build folder: clone `Resources/dm` into the
work folder first (docs/res4k.md) and start with `nxr.py start <run> --dm <clone>`.

Groups
  res4k   the game's own render size 1920x1080 → 3840x2160 (docs/res4k.md, run live by Track 1).
  pools   the two fixed GPU memory pools, the main heap that holds them and its memory region,
          enlarged so the 4K targets fit (docs/res4k.md). --res4k needs it to get past the title,
          and it needs a host that offers the memory (DM_APP_POOL_MB=6144). The same rows are in
          res4k_patches.tsv for core/patch_table.py; a test keeps the two in step.
  shadow  the square shadow-map target, 1024 → 2048 or 4096, with the caster pass's viewport and
          scissor (playbooks/shadow_unlock.md, docs/phase1.md).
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
# The four rows are linked: the pools are carved from the main heap, the heap from region 1.
# Apply all or none. The last row is a 64-bit size in a data table.
POOLS = {
    0x4c880c: ('GPU pool A (render targets, buffers) 0x13600000 → 0x23600000 (+256 MB)', '086ca252', {'on': '086ca452'}),
    0x4c882c: ('GPU pool B (textures, targets) 0x60800000 → 0xa0800000 (+1024 MB)', '0810ac52', {'on': '0810b452'}),
    0x50d844: ('main heap that holds both pools 0x8c800000 → 0xdc800000 (+1280 MB)', '1590b152', {'on': '1590bb52'}),
    0x1a38fb8: ('memory region 1 that holds the main heap (+1280 MB)', '0000e08c00000000', {'on': '0000e0dc00000000'}),
}
# Render target setup (0x4c92f0) builds a table of fixed square sizes for target rows 5..8:
# 1024, 2048, 768, 32. Row 5 is the only source of 1024x1024 targets, and the frame's only
# 1024x1024 targets are the shadow map's colour + depth pair. The word is
# `mov x8,#(size << 32)` (orr x8,xzr,#imm with one bit set: immr 22 / 21 / 20).
# The caster pass takes its scissor from a constant rectangle {1, 1, 1022, 1022} at 0xcb9c00, and render target
# setup makes one more fixed 1024x1024 object after its 26 target kinds (0x4c9cd8, kept at device +0x2168).
# Neither follows row 5, so the size alone draws the shadow into one quarter of a larger map (seen live,
# docs/phase1.md). Not the viewport: 0x4b6724 `ldr w8,[sp,#0x110]` is a float shadow setting; replacing it
# removed every caster draw.
SHADOW = {
    0x4c931c: ('square target row 5 (shadow map) size', 'e80356b2', {'2048': 'e80355b2', '4096': 'e80354b2'}),
    0x4c9cd8: ('fixed 1024x1024 object after the target loop, width: mov w1,#size', 'e1031632', {'2048': '01008152', '4096': '01008252'}),
    0x4c9cdc: ('fixed 1024x1024 object after the target loop, height: mov w2,#size', 'e2031632', {'2048': '02008152', '4096': '02008252'}),
    0xcb9c08: ('shadow caster scissor width 1022 → size - 2', 'fe030000', {'2048': 'fe070000', '4096': 'fe0f0000'}),
    0xcb9c0c: ('shadow caster scissor height 1022 → size - 2', 'fe030000', {'2048': 'fe070000', '4096': 'fe0f0000'}),
}
# Render target setup (0x4c92f0) builds row 7 as 768x768 (`mov x8, #0x30000000300`).
# All four passdumps confirm 768x768 is used exclusively by the two sky cloud passes
# (CLHEIGHT c85b4ffcde674aba -> CLPLN 7e67ac5a72f644b6); row 6 (2048) is set by movk at 0x4c932c.
CLOUDS = {
    0x4c9324: ('square target row 7 (CLHEIGHT / CLPLN clouds) 768 → 2048', 'e80718b2', {'2048': 'e80315b2'}),
}
# GrassManager (0x4e3120 -> 0x9e9130) reads stage far distance [x9, #0x8] into [x20, #0x4c0]
# (used by CPU frustum cull 0x9ede6c, instance fade in.m_30.x at 0x9eb25c, and LOD at 0x9ec248)
# and caps active chunks [x20, #0x4e4] to 1024 (heap-allocated dynamically at 0x9e92b4..0x9e933c;
# visible tile buffer at 0x9e9f98 accepts 0xfff = 4095 chunks).
GRASS = {
    0x4e31e8: ('grass far distance: ldr w9,[x9,#8] → mov w9,#0x461c0000 (9984.0f ~100m)', '290940b9', {'far': '89c3a852'}),
    0x4e3278: ('grass max visible chunks 1024 → 4096: orr w3,wzr,#0x400 → #0x1000', 'e3031632', {'far': 'e3031432'}),
}
# Entity/NPC cull distance lookup tables (0xcea540, 0xcea564, 0xcea588; read by 0x454190, 0x450d40, 0x451090).
# Tier 0 (0.0) stays untouched so disabled entities remain off; tiers 1..7 are raised 2-5x (25m-400m) so
# Monastery NPCs/students do not pop in along walkways or across the Courtyard.
NPC = {
    0xcea544: ('entity/NPC cull tier 500 -> 2500', '0000fa43', {'far': '00401c45'}),
    0xcea548: ('entity/NPC cull tier 1000 -> 4000', '00007a44', {'far': '00007a45'}),
    0xcea54c: ('entity/NPC cull tier 2000 -> 6000', '0000fa44', {'far': '0080bb45'}),
    0xcea550: ('entity/NPC cull tier 3000 -> 9000', '00803b45', {'far': '00a00c46'}),
    0xcea554: ('entity/NPC cull tier 5000 -> 12000', '00409c45', {'far': '00803b46'}),
    0xcea558: ('entity/NPC cull tier 6000 -> 15000', '0080bb45', {'far': '00606a46'}),
    0xcea55c: ('entity/NPC cull tier 7000 -> 20000', '00c0da45', {'far': '00409c46'}),
    0xcea568: ('entity/NPC cull tier 1000 -> 4000', '00007a44', {'far': '00007a45'}),
    0xcea56c: ('entity/NPC cull tier 2000 -> 6000', '0000fa44', {'far': '0080bb45'}),
    0xcea570: ('entity/NPC cull tier 3000 -> 8000', '00803b45', {'far': '0000fa45'}),
    0xcea574: ('entity/NPC cull tier 4000 -> 10000', '00007a45', {'far': '00401c46'}),
    0xcea578: ('entity/NPC cull tier 5000 -> 12000', '00409c45', {'far': '00803b46'}),
    0xcea57c: ('entity/NPC cull tier 6000 -> 15000', '0080bb45', {'far': '00606a46'}),
    0xcea580: ('entity/NPC cull tier 7000 -> 20000', '00c0da45', {'far': '00409c46'}),
    0xcea58c: ('entity/NPC cull tier 1000 -> 4000', '00007a44', {'far': '00007a45'}),
    0xcea590: ('entity/NPC cull tier 2000 -> 6000', '0000fa44', {'far': '0080bb45'}),
    0xcea594: ('entity/NPC cull tier 3000 -> 9000', '00803b45', {'far': '00a00c46'}),
    0xcea598: ('entity/NPC cull tier 5000 -> 12000', '00409c45', {'far': '00803b46'}),
    0xcea59c: ('entity/NPC cull tier 8000 -> 16000', '0000fa45', {'far': '00007a46'}),
    0xcea5a0: ('entity/NPC cull tier 10000 -> 20000', '00401c46', {'far': '00409c46'}),
    0xcea5a4: ('entity/NPC cull tier 20000 -> 40000', '00409c46', {'far': '00401c47'}),
}
GROUPS = {'res4k': RES4K, 'pools': POOLS, 'shadow': SHADOW, 'clouds': CLOUDS, 'grass': GRASS, 'npc': NPC}
PROTECTED = ('/Applications/', '_build/')


def word(data, off, stock):
    """The file's bytes at a site, as hex; a site is as wide as its stock word (4 or 8 bytes)."""
    return data[off:off + len(stock) // 2].hex()


def state(data, table):
    """→ {offset: 'stock' | <choice> | None (unknown bytes)}"""
    out = {}
    for off, (_, stock, choices) in table.items():
        w = word(data, off, stock)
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
            if st is None: problems.append(f'{off:#x} ({what}): unknown bytes {word(data, off, stock)}, expected {stock}'); continue
            new = stock if choice == 'stock' else choices.get(choice)
            if new is None: problems.append(f'{off:#x}: no `{choice}` word in group {group}'); continue
            if word(data, off, stock) != new: writes.append((off, bytes.fromhex(new)))
    return writes, problems


def describe(data):
    lines = []
    for group, table in GROUPS.items():
        for off, st in state(data, table).items():
            lines.append(f'{group:7s} {off:#09x}  {word(data, off, table[off][1]):16s}  {st or "UNKNOWN"}  {table[off][0]}')
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('path'); ap.add_argument('--status', action='store_true'); ap.add_argument('--revert', action='store_true')
    ap.add_argument('--res4k', action='store_true'); ap.add_argument('--pools', action='store_true'); ap.add_argument('--shadow', choices=['1024', '2048', '4096'])
    ap.add_argument('--clouds', choices=['768', '2048']); ap.add_argument('--grass', choices=['stock', 'far'])
    ap.add_argument('--npc', choices=['stock', 'far'])
    a = ap.parse_args(argv)
    p = Path(a.path).expanduser().resolve()
    data = bytearray(p.read_bytes())
    if a.status or not (a.res4k or a.pools or a.shadow or a.clouds or a.grass or a.npc):
        print('\n'.join(describe(data))); return 0
    if any(s in str(p) for s in PROTECTED):
        print(f'refusing to modify {p}: patch a work-folder clone of the dm folder, not the app or the build', file=sys.stderr); return 2
    wanted = {}
    if a.res4k: wanted['res4k'] = 'stock' if a.revert else 'on'
    if a.pools: wanted['pools'] = 'stock' if a.revert else 'on'
    if a.shadow: wanted['shadow'] = 'stock' if a.revert or a.shadow == '1024' else a.shadow
    if a.clouds: wanted['clouds'] = 'stock' if a.revert or a.clouds == '768' else a.clouds
    if a.grass: wanted['grass'] = 'stock' if a.revert else a.grass
    if a.npc: wanted['npc'] = 'stock' if a.revert else a.npc
    writes, problems = plan(data, wanted)
    if problems:
        print('nothing changed:\n  ' + '\n  '.join(problems), file=sys.stderr); return 1
    for off, new in writes: data[off:off + len(new)] = new
    if writes: p.write_bytes(data)
    print(f'{len(writes)} word(s) written' if writes else 'already in that state, nothing written')
    print('\n'.join(describe(data)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
