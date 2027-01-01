#!/usr/bin/env python3
"""A pass dump cut down to what `draft-light` reads, small enough to keep as a test.

  python3 -m core.scanner.shrink_dump <log.txt> <out.txt> [--blocks <folder>]

What stays: shader hashes, sizes and formats of what is drawn to and read from there, the state of each kind of draw, and the camera's rows out of the
number blocks. Every other number is 0, textures of the game are not named, and of the things in the world a pass keeps eight.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from collections import Counter
from pathlib import Path

from core.scanner import draft_light as dl
from core.scanner.draw_list import Frame
from core.scanner.frame_inputs import rows_of, turn

KEEP = 1024                                         # bytes of a block that are looked at


def camera_only(data: bytes, aspect: float) -> dict | None:
    """{row: numbers} of the camera in a block, None when it has none"""
    rows = set(); r = rows_of(data)
    for p in dl.projections(data[:KEEP], aspect)[:2]: rows |= set(range(p['row'], p['row'] + 4))
    for x in dl.ranges(data[:KEEP], aspect)[:1]: rows |= {x['range'], x['view']}
    if not rows:
        for p in dl.world_views(data[:KEEP], aspect)[:1]: rows |= set(range(p['row'], p['row'] + 4))
    if not rows: return None
    rows |= {k for i in range(min(8, len(r) - 2)) if turn(r, i) for k in range(i, i + 3)}
    return {str(i): [float(f'{v:.8g}') for v in r[i]] for i in sorted(rows)}


def shrink(log: Path, blocks: Path | None) -> tuple[list[str], dict]:
    f = Frame(log); w = dl.World(f); out, data, names = [], {}, {}; ident = lambda t: names.setdefault(t.id, len(names) + 1); count, begun, kept = Counter(), set(), set()
    def cam(d):
        for k, (size, _) in d.blocks.items():
            if (b := f.read(d, k, blocks)) and (c := camera_only(b, w.aspect)): yield k, size, c
    copies = {at: (a, b) for at, a, b in f.copies if a == w.scene.id}
    vk = lambda t: f'0x{ident(t):x} {t.w}x{t.h} VkFormat {t.fmt} (x), 1 samples'
    for i, d in enumerate(f.draws):
        if i in copies: out.append(f'[pass] F9 t src={ident(w.scene)} lv0 sl0 dst=999 lv0 sl0')
        t = f.onto(d) or f.passes[d.at].depth; much = not dl.screen(d) and i not in w.lights
        if d.fs == '-' or not t or t.w < 0.1 * w.size[0] or (d.at, d.fs) in kept or much and count[d.at] >= 8: continue
        kept.add((d.at, d.fs)); count[d.at] += much
        p = f.passes[d.at]
        if d.at not in begun:
            begun.add(d.at)
            if f.api == 'vulkan': out.append(f'[pass] F9 P {d.at} x' + ''.join(f' | colour{n} {vk(t)}' for n, t in enumerate(p.colours)) + (f' | depth {vk(p.depth)}' if p.depth else ''))
            else: out += [f'[pass] F9 P {d.at} {n} ser={ident(t)} fmt={t.fmt} {t.w}x{t.h}' for n, t in [*((f'c{n}', t) for n, t in enumerate(p.colours)), *([('d', p.depth)] if p.depth else [])]]
        tex = {s: t for s, t in d.tex.items() if t.id in w.made}; v = d.view or (0, 0, 0, 0); cams = list(cam(d))
        if f.api == 'vulkan':
            out.append(f'[pass] F9 D {d.at} fs {d.fs} vs {d.vs}, {d.n} vertices x1, depth test {d.test:d} write {d.write:d}, {"blended" if d.blend else "opaque"}, viewport {v[0]},{v[1]} {v[2]}x{v[3]} depth {d.range[0]:g}..{d.range[1]:g}')
            for (st, slot), size, c in cams:
                s = 'fs' if st == 'pixel' else 'vs'; out.append(f'[pass] F9   {s} cb {slot}, {size} bytes')
                out += [f'[pass] F9   {s} cb {slot} +{16 * r}: ' + ' '.join(f'{x:g}' for x in c.get(str(r), [0, 0, 0, 0])) for r in range(max(map(int, c)) + 1)]
            out += [f'[pass] F9   fs tex {s} {vk(t)}' for s, t in tex.items()]; continue
        out.append(f'[pass] F9 j {d.at} draw-entry vs={d.vs} fs={d.fs} count={d.n}')
        for st, key in (('vertex', d.vs), ('pixel', d.fs)):
            n = int(st == 'pixel')
            if n or any(k[0] == st for k, _, _ in cams): out.append(f'[pass] F9 K {d.at} st{n} key={key} nb=0')
            if n: out += [f'[pass] F9 B {d.at} st1 tex reg{s} tid=1 real ser={ident(t)} fmt={t.fmt} {t.w}x{t.h}x1 array={t.n}' for s, t in tex.items()]
            for (s, slot), size, c in cams:
                if s != st: continue
                at = next((k for k, x in data.items() if x == {'bytes': size, 'rows': c}), f'{len(data) + 1:x}'); data[at] = {'bytes': size, 'rows': c}
                out.append(f'[pass] F9 B {d.at} st{n} cb reg{slot} addr=0x{at} size={size}')
        if d.test is not None: out.append(f'[pass] F9 d {d.at} blend={int(d.blend)} dt={d.test:d} dw={d.write:d} vp={v[0]},{v[1]},{v[2]},{v[3]}')
    with open(log, errors='replace') as h: out += [next((f'[dm] [nvn] depth mode near={"0" if "near=0" in l else "-w"}' for l in h if 'depth mode' in l and 'near=' in l), '')]
    return [x for x in out if x], data


def unpack(log: Path, folder: Path) -> None:
    """Write the blocks a small dump names, from the .json beside it, as DM_NVN_CBDUMP would have"""
    side = log.with_suffix('.json')
    if not side.is_file(): return
    data = json.loads(side.read_text()); folder.mkdir(parents=True, exist_ok=True)
    for d in Frame(log).draws:
        for _, name in d.blocks.values():
            x = data[name.rsplit('_', 1)[1][:-4]]; b = bytearray(min(x['bytes'], KEEP))
            for r, v in x['rows'].items(): struct.pack_into('<4f', b, 16 * int(r), *v)
            (folder / name).write_bytes(b)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('log', type=Path); ap.add_argument('out', type=Path); ap.add_argument('--blocks', type=Path); a = ap.parse_args(argv)
    lines, data = shrink(a.log, a.blocks); a.out.write_text('\n'.join(lines) + '\n')
    if data: a.out.with_suffix('.json').write_text(json.dumps(data, separators=(',', ':')) + '\n')
    print(f'{a.out}: {len(lines)} lines, {a.out.stat().st_size // 1024} KB, {len(data)} blocks'); return 0


if __name__ == '__main__':
    sys.exit(main())
