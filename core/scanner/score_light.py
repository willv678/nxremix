#!/usr/bin/env python3
"""How good `draft-light` is: its draft of a game beside the passes.json that game really uses.

  python3 -m core.scanner.score_light <slug> <log.txt> [--blocks <folder>] [--pictures <folder>] [--truth <passes.json>] [--shader-map <shader_map.tsv>]

For every input it says `first` (the draft has it), `2`, `3`, ... (it is that alternative, --pick would take it), `no`, or `-` (the dump cannot tell).
Textures count as right when they are the same one in the dump, by whatever shader and slot; the camera when it gives the same near, far and view.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from core.scanner import draft_light as dl
from core.scanner.frame_inputs import rows_of

REPO = Path(__file__).resolve().parents[2]
NAMES = {'scene': ('scene', 'lit'), 'distance': ('distance', 'depth'), 'normals': ('normals',), 'colour': ('colour',), 'camera': ('camera',)}


def truth_of(doc: dict, f, slug: str, shader_map) -> dict:
    """What passes.json means in this dump: {'at', 'key', 'draw', 'scene', 'distance', 'normals', 'colour' (texture numbers), 'camera' (near, far, half view), 'mode', 'gl', 'gamma', 'unit'}"""
    from core import added_passes
    patches = REPO / 'recipes' / slug / 'shader_patches.json'; patches = json.loads(patches.read_text())['patches'] if patches.is_file() else []
    p = next(x for x in doc['passes'] if x['id'] == 'soft_light'); d = p.get('defines', {}); view = doc.get('view', 0); step = {s['kernel' if 'kernel' in s else 'fragment']: s for s in p['steps']}
    wide = lambda x: (t := f.onto(x)) and t.w >= view
    def draws(w): keys = set(added_passes.watch_keys('x', w, patches, shader_map)); return [(i, x) for i, x in enumerate(f.draws) if x.fs in keys and wide(x)]
    def texture(name):
        if name == 'target': return out['draw'] is not None and f.onto(f.draws[out['draw']]).id
        w = doc['watch'][name]; on = draws(w)
        if w.get('depth'): return next((f.passes[x.at].depth.id for _, x in reversed(on) if f.passes[x.at].depth), None)
        return next((x.tex[w['texture']].id for i, x in on if w['texture'] in x.tex and (place == 'before' or i == out['draw'] or out['draw'] not in {j for j, _ in on})), None)
    place = 'after' if 'after' in p else 'before'; at = p[place]
    on = draws(at if isinstance(at, dict) else {'keys': [at] if isinstance(at, str) else at})
    if place == 'after':                             # a file of variants may hold helpers too: the light is the draw that has all the watched textures
        slots = [w['texture'] for n, w in doc['watch'].items() if 'texture' in w and n in p['steps'][0]['in']]; on = [x for x in on if all(s in x[1].tex for s in slots)] or on
    out = {'at': place, 'key': {x.fs for _, x in on}, 'draw': on[0][0] if on else None, 'mode': d.get('NXR_NORMALS', 0), 'gl': d.get('NXR_CAM_GL', 0) if 'NXR_CAM_PROJ' in d else None, 'gamma': d.get('NXR_SL_GAMMA', 0), 'unit': d.get('NXR_UNIT', 1)}
    small, gather, add = step['sl_small']['in'], step['sl_gather']['in'], step['sl_add']['in']
    out |= {'scene': texture(gather[0]), 'distance': texture(small[0]), 'normals': texture(small[1]) if out['mode'] != 2 else None, 'colour': texture(add[3]) if add[3] in doc['watch'] else None}
    c = doc['watch'][small[2]]; out['camera'] = lambda folder: next((numbers(b[c['offset'] if 'offset' in c else 0:], d) for _, x in draws(c) if (b := f.read(x, ('vertex' if c.get('stage') == 'vertex' else 'pixel', c['block']), folder))), None)
    return out


def numbers(data: bytes, d: dict) -> tuple:
    """What soft_light takes from the block: (near, far, half the view) or the projection's own numbers"""
    r = rows_of(data); at = d.get('NXR_CAM_PROJ')
    if at is None: a, b = r[d.get('NXR_CAM_RANGE', 14)], r[d.get('NXR_CAM_VIEW', 17)]; return tuple(round(abs(x), 5) for x in (a[0], a[1], b[0], b[1]))
    m = r[at:at + 4]
    if d.get('NXR_CAM_ACROSS'): m = [tuple(m[k][c] for k in range(4)) for c in range(4)]
    return tuple(round(abs(x), 5) for x in (m[0][0], m[1][1], m[2][2], m[2][3]))


def score(draft: dl.Draft, truth: dict, blocks) -> dict:
    w, f = draft.facts['world'], draft.facts['world'].f; out = {}; parts = draft.parts
    rank = lambda part, same: next(('first' if i == 1 else str(i) for i, o in enumerate(parts.get(part, []), 1) if same(o)), 'no')
    def same_moment(o):
        v = o.value
        if truth['draw'] is None: return False
        a, b = v['draw'] + (v['at'] == 'after'), truth['draw'] + (truth['at'] == 'after'); lo, hi = sorted((a, b))
        return v['key'] in truth['key'] and v['at'] == truth['at'] or not any((t := f.onto(x)) and t.id in (w.scene.id, truth['scene']) for x in f.draws[lo:hi])
    out['place'] = rank('place', same_moment) if truth['draw'] is not None else '-'
    out['picture'] = '-' if not truth['scene'] else 'first' if draft.facts['scene'] == truth['scene'] else 'no'
    out['distances'] = '-' if not truth['distance'] else rank('distance', lambda o: o.value['tex'].id == truth['distance'])
    cam = truth['camera'](blocks); defines = draft.doc['passes'][0]['defines']
    if cam is None or not parts.get('camera'): out['camera'] = '-' if cam is None else 'no'
    else:
        def same(o):
            (st, slot), who, x = o.value[:3]; data = next(b for y in f.draws if y.fs in who and (st, slot) in y.blocks and (b := f.read(y, (st, slot), blocks)))
            d = {'NXR_CAM_RANGE': x['range'], 'NXR_CAM_VIEW': x['view']} if 'range' in x else {'NXR_CAM_PROJ': x['row'], 'NXR_CAM_ACROSS': x['across']}
            got = numbers(data, d); return len(got) == len(cam) and all(abs(a - b) <= 0.02 * max(abs(a), abs(b), 1e-4) for a, b in zip(got, cam))
        out['camera'] = rank('camera', same)
    out['depth runs'] = '-' if truth['gl'] is None or 'depth_range' not in parts else rank('depth_range', lambda o: o.value == truth['gl'])
    out['directions'] = rank('normals', lambda o: o.value['mode'] == truth['mode'] and (truth['mode'] == 2 or o.value['tex'].id == truth['normals'])) if truth['mode'] == 2 or truth['normals'] else '-'
    out['colours'] = '-' if not truth['colour'] else rank('colour', lambda o: o.value.id == truth['colour'])
    out['gamma'] = 'first' if defines.get('NXR_SL_GAMMA', 0) == truth['gamma'] else 'no'
    out['length'] = '-' if not parts.get('unit') else rank('unit', lambda o: o.value == truth['unit'])
    return out


def main(argv=None) -> int:
    from core import nxn
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('slug'); ap.add_argument('log', type=Path); ap.add_argument('--blocks', type=Path); ap.add_argument('--pictures', type=Path); ap.add_argument('--truth', type=Path); ap.add_argument('--shader-map', type=Path)
    a = ap.parse_args(argv)
    if a.blocks and not a.blocks.is_dir(): ap.error(f"no folder {a.blocks}")
    m = nxn.read_shader_map('', path=a.shader_map) if a.shader_map else None
    try: d = dl.draft(a.log, a.blocks, a.pictures, shader_map=m)
    except dl.NoDraft as e: print(f'{a.slug}: no draft: {e}'); return 1
    doc = json.loads((a.truth or REPO / 'recipes' / a.slug / 'passes.json').read_text()); f = d.facts['world'].f
    s = score(d, truth_of(doc, f, a.slug, m), a.blocks); print(f'{a.slug:<24}' + ' '.join(f'{k}={v}' for k, v in s.items())); return 0


if __name__ == '__main__':
    sys.exit(main())
