#!/usr/bin/env python3
"""Where a game keeps what the added passes read (docs/added_passes.md): a first answer from one dumped frame.

  python3 -m core.scanner.frame_inputs <log.txt> [--blocks <folder>] [--dry <log.txt>=<folder>]... [--rows 6]

<log.txt> is the log of a run that took `passdump 1` in a 3D scene with DM_NVN_PASSDUMP_ALL=1, <folder> what DM_NVN_CBDUMP
wrote in it. `nxremix.py dump` takes both and calls this. With --dry (dumps of dry places) the first dump is one in rain, and
the numbers only it has are listed: one of them says how wet the world is.

It names slots and rows by their form, not by what they mean: every line is a candidate to prove with the SHOW settings.
"""
from __future__ import annotations

import argparse
import math
import re
import struct
import sys
from collections import Counter, OrderedDict
from pathlib import Path

FORMATS = {10: 'r8', 20: 'r16', 25: 'r16f', 30: 'rg8', 55: 'r32f', 60: 'rg16', 62: 'rg16 signed', 65: 'rg16f', 70: 'rgba8', 71: 'rgba8 srgb', 80: 'bgra8', 81: 'bgra8 srgb', 90: 'rgb10a2',
           92: 'rg11b10f', 110: 'rgba16', 115: 'rgba16f', 125: 'rgba32f', 250: 'depth16', 252: 'depth32', 260: 'depth32 stencil'}
DEPTHS, HDR, LAST = (250, 252, 255, 260), (92, 93, 115), (70, 71, 80, 81, 90, 94)       # Metal pixel formats: distances, light, what a tone map writes
_T = re.compile(r'\[pass\] F(\d+) P (\d+) (c\d|d) ser=(\d+) fmt=(\d+) (\d+)x(\d+)')
_J = re.compile(r'\[pass\] F(\d+) j (\d+) draw-entry vs=(\w+?)(?:_b)? fs=(\w+?|-)(?:_b)? ')
_K = re.compile(r'\[pass\] F(\d+) K (\d+) st(\d) key=(\w+?)(?:_b)? nb=')
_B = re.compile(r'\[pass\] F(\d+) B (\d+) st(\d) (?:tex reg(\d+) tid=\d+ real ser=(\d+) fmt=(\d+) (\d+)x(\d+)x(\d+).*? array=(\d+)|cb reg(\d+) addr=0x([0-9a-f]+) size=(\d+))')


class Frame:
    """One frame: `passes` {id: {'colors', 'depth', 'draws': Counter of fragment shaders}}, `tex` {fragment shader: {slot: texture}} and
    `blocks` {(shader, stage): {slot: (size, file name)}} as each shader last had them, `order` the fragment shaders by first draw"""
    def __init__(self, log: Path):
        self.passes, self.tex, self.blocks, self.order, self.where, self.vs = OrderedDict(), {}, {}, [], {}, {}
        key, frame = {}, None
        with open(log, errors='replace') as f:
            for l in f:
                if not l.startswith('[pass] F'): continue
                if m := _T.match(l):
                    if frame is None: frame = m[1]
                    if m[1] != frame: break                                      # one frame is enough
                    p = self._pass(int(m[2])); t = {'ser': int(m[4]), 'fmt': int(m[5]), 'w': int(m[6]), 'h': int(m[7])}
                    if m[3] == 'd': p['depth'] = t
                    elif all(c['ser'] != t['ser'] for c in p['colors']): p['colors'].append(t)
                elif m := _J.match(l):
                    p = self._pass(int(m[2])); p['draws'][m[4]] += 1
                    if m[4] == '-': continue                                     # casters into a shadow map: no fragment shader
                    self.vs.setdefault(m[4], Counter())[m[3]] += 1
                    if m[4] not in self.where: self.order.append(m[4])
                    self.where.setdefault(m[4], []).append(int(m[2]))
                elif m := _K.match(l): key[m[3]] = m[4]
                elif (m := _B.match(l)) and m[3] in key:
                    k = key[m[3]]
                    if m[4]: self.tex.setdefault(k, {})[int(m[4])] = {'ser': int(m[5]), 'fmt': int(m[6]), 'w': int(m[7]), 'h': int(m[8]), 'n': max(int(m[9]), int(m[10]))}
                    else: self.blocks.setdefault((k, int(m[3])), {})[int(m[11])] = (int(m[13]), f'F{m[1]}_p{m[2]}_st{m[3]}_cb{m[11]}_{m[12]}.bin')

    def _pass(self, i): return self.passes.setdefault(i, {'colors': [], 'depth': None, 'draws': Counter()})

    def onto(self, fs) -> list: return [self.passes[i] for i in dict.fromkeys(self.where.get(fs, []))]


def inputs(f: Frame) -> dict:
    """The parts of the frame the added passes need: {'size', 'gbuffer', 'lights', 'scene', 'after', 'copy', 'tone', 'distance', 'shadow'}"""
    many = [p for p in f.passes.values() if len(p['colors']) >= 3 and p['draws'] and p['depth']]
    solid = max(many or [p for p in f.passes.values() if p['colors'] and p['depth'] and p['draws']], key=lambda p: (sum(p['draws'].values()) > 20, p['colors'][0]['w'], sum(p['draws'].values())), default=None)
    if not solid: return {}
    w, h = solid['colors'][0]['w'], solid['colors'][0]['h']; full = lambda t: (t['w'], t['h']) == (w, h)
    wrote = {c['ser'] for p in many for c in p['colors'] if full(c)}; made = {p['depth']['ser'] for p in f.passes.values() if p['depth'] and not p['colors'] and p['draws']}
    def lit(k, own=None): return (len({t['ser'] for t in f.tex.get(k, {}).values() if t['ser'] in wrote and t['ser'] != own}) >= 2
                                  and any(full(p['colors'][0]) and p['colors'][0]['fmt'] in HDR and len(p['colors']) < 3 for p in f.onto(k) if p['colors']))
    scenes = Counter(p['colors'][0]['ser'] for k in f.order if lit(k) for p in f.onto(k) if p['colors'] and full(p['colors'][0]))
    if not scenes: scenes = Counter({solid['colors'][0]['ser']: 1})
    scene = scenes.most_common(1)[0][0]; lights = [k for k in f.order if lit(k, scene)]
    readers = [(k, r) for k in f.order for r, t in f.tex.get(k, {}).items() if t['ser'] == scene]
    last = max((f.order.index(k) for k in lights), default=-1)
    copy = next(((k, r) for k, r in readers if last >= 0 and f.where[k][0] > f.where[f.order[last]][0]), None)
    after = next((k for k in f.order[last + 1:] if k not in lights and any(p['colors'] and full(p['colors'][0]) for p in f.onto(k)) and (f.where[k][0] > f.where[lights[-1]][0] if lights else True)), None)
    tone = [(k, r, f.onto(k)[0]['colors'][0]) for k, r in readers if any(0 < len(p['colors']) < 3 and p['colors'][0]['w'] >= w and p['colors'][0]['fmt'] in LAST and p['colors'][0]['ser'] != scene for p in f.onto(k))]
    far = [(k, r, t) for k in f.order for r, t in sorted(f.tex.get(k, {}).items()) if full(t) and (t['fmt'] in DEPTHS or t['fmt'] == 55 or t['fmt'] == 25 and k in lights)]
    shadow = [(k, r, t) for k in f.order for r, t in sorted(f.tex.get(k, {}).items()) if t['fmt'] in DEPTHS and t['w'] == t['h'] >= 256 and t['ser'] in made]
    return {'size': (w, h), 'gbuffer': solid, 'lights': lights, 'scene': scene, 'after': after, 'copy': copy, 'tone': tone, 'distance': far, 'shadow': shadow, 'wrote': wrote, 'readers': readers}


# ---- number blocks ------------------------------------------------------------------------------
def dot(a, b): return sum(x * y for x, y in zip(a, b))


def rows_of(data: bytes) -> list: return [struct.unpack_from('<4f', data, i) for i in range(0, len(data) - 15, 16)]


def turn(r, i) -> bool:
    """Whether the three rows from i turn directions without changing their length"""
    m = [x[:3] for x in r[i:i + 3]]
    return len(m) == 3 and all(abs(dot(a, a) - 1) < 2e-3 for a in m) and all(abs(dot(m[a], m[b])) < 2e-3 for a, b in ((0, 1), (0, 2), (1, 2)))


def tidy(x): return f'{x:.6g}'


def describe(data: bytes, aspect: float) -> list[str]:
    """What the rows of a block could be"""
    r, out, used = [tuple(v if math.isfinite(v) else 0.0 for v in x) for x in rows_of(data)], [], set()
    for i in range(len(r) - 3):
        for across in (0, 1):
            m = r[i:i + 4] if not across else [tuple(r[i + k][c] for k in range(4)) for c in range(4)]
            if m[3][:2] == (0, 0) and m[3][3] == 0 and abs(abs(m[3][2]) - 1) < 1e-4 and m[0][1] == m[1][0] == m[0][3] == m[1][3] == 0 and m[0][0] and m[1][1] and m[2][:2] == (0, 0) and m[2][3]:
                a, b, s = m[2][2] * -m[3][2], m[2][3], abs(m[1][1] / m[0][0])
                near, far = (abs(b / a) if a else 0, abs(b / (a + 1)) if a + 1 else math.inf)
                if abs(a) < 0.5: said = f'reversed depth, near {tidy(abs(b))}'     # seen in no game yet
                else:
                    gl = abs(b / (a - 1)); row = next((x[0] for x in r if x[0] > 0 and x[1] > 100 * x[0] and min(abs(x[0] / near - 1), abs(x[0] / gl - 1)) < 0.01), None)
                    said = (f'depth from {"-1 to 1 (NXR_CAM_GL 1)" if abs(row / gl - 1) < 0.01 else "0 to 1"}: near is {tidy(row)}, as this block says itself' if row
                            else f'near is {tidy(gl)} if depth runs from -1 to 1 (NXR_CAM_GL 1, as in 4 of the 5 games looked at), {tidy(near)} if from 0 to 1')
                out.append(f'row {i}: projection matrix{" lying across (NXR_CAM_ACROSS 1)" if across else ""}, NXR_CAM_PROJ {i}; ratio {s:.3f}; {said}; far {tidy(far)}'); used |= set(range(i, i + 4))
                break
    turns = 0
    for i in range(len(r) - 2):
        if i in used or not turn(r, i): continue
        if any(all(abs(abs(x) - 1) < 1e-6 or abs(x) < 1e-6 for x in y[:3]) for y in r[i:i + 3]): continue        # no turn at all says nothing
        w = [x[3] for x in r[i:i + 3]]; turns += 1; used |= set(range(i, i + 3))
        if turns <= 4: out.append(f'rows {i} to {i + 2}: a turn with a place ({", ".join(map(tidy, w))}): world to view, or view to world when the place is where the camera stands' if any(w)
                   else f'rows {i} to {i + 2}: a turn without a place')
    if turns > 4: out.append(f'and {turns - 4} more turns: the bones of a figure, or other views')
    for i in range(len(r) - 3):
        m = [x[:3] for x in r[i:i + 3]]; n = [dot(a, a) for a in m]
        if used & set(range(i, i + 4)) or r[i + 3] != (0, 0, 0, 1) or min(n) < 1e-14 or turn(r, i): continue
        if abs(dot(m[0], m[1])) < 1e-3 * math.sqrt(n[0] * n[1]): out.append(f'rows {i} to {i + 3}: a place in a flat box, as a layer of the sun\'s shadow map has (NXR_CAM_SHADOW or NXR_ONE_MAP); its width is {tidy(2 / math.sqrt(n[0]))} or half that'); used |= set(range(i, i + 4))
    for i, x in enumerate(r):
        if i in used: continue
        if x[1] and abs(abs(x[0] / x[1]) - aspect) < 0.004 * aspect and 0.1 < abs(x[1]) < 2: out.append(f'row {i}: half the view at distance 1 ({tidy(x[0])}, {tidy(x[1])}), NXR_CAM_VIEW {i}'); used.add(i)
        elif 0.001 <= x[0] <= 100 and x[1] >= 300 * x[0] and x[1] <= 1e7 and x[1] == round(x[1]): out.append(f'row {i}: near and far ({", ".join(map(tidy, x))}), NXR_CAM_RANGE {i}'); used.add(i)
        elif abs(dot(x[:3], x[:3]) - 1) < 1e-4 and min(abs(v) for v in x[:3]) > 1e-4: out.append(f'row {i}: a direction ({", ".join(tidy(v) for v in x[:3])}; w {tidy(x[3])}): the sun\'s?')
    return out


def wind_rows(data: bytes) -> int | None:
    """The row with the way of the wind in the open and its strength (w), when the row before it has in z what of that is left at the player: a level direction, and a share of 0.1 to 1.4"""
    r = rows_of(data)
    for i in range(1, len(r)):
        (x, y, z, w), here = r[i], r[i - 1][2]
        if all(map(math.isfinite, (x, y, z, w, here))) and y == 0 and abs(x * x + z * z - 1) < 1e-3 and 0.3 < w < 60 and 0.1 * w <= here <= 1.4 * w and r[i - 1][0] == 0 and r[i - 1][1] in (0, 1) and 0 <= r[i - 1][3] <= 1: return i
    return None


def wind(f: Frame, folder: Path) -> list[str]:
    """Blocks with such a pair, each once by slot and size: what says how sheltered the player is (NXR_SHELTER). Take the dump outdoors: without wind there is nothing to find"""
    found = OrderedDict()
    for (k, st), slots in f.blocks.items():
        for slot, (size, name) in slots.items():
            b = folder / name
            if size <= 4096 and b.is_file() and (i := wind_rows(d := b.read_bytes())): found.setdefault((slot, size, i), []).append((k, st, rows_of(d)[i - 1][2] / rows_of(d)[i][3]))
    return [f'wind        slot {slot}, {size} bytes: row {i} w is the wind in the open, row {i - 1} z what is left of it here ({v[0][2]:.0%}); bound at ' + ', '.join(dict.fromkeys(f'{k} {"fragment" if st == 1 else "vertex"}' for k, st, _ in v[:4]))
            + '. Near 100% outdoors, a third in a house, no wind in a cave: then watch it as `wind` for NXR_SHELTER' for (slot, size, i), v in found.items()]


def wet(frames: list) -> list[str]:
    """Numbers one frame (the first, in rain) has and all the others (dry places) do not: they agree with each other and not with it"""
    seen = []
    for f, folder in frames:
        vals = {}
        for (k, st), slots in f.blocks.items():
            for slot, (size, name) in slots.items():
                b = folder / name
                if size <= 4096 and b.is_file(): vals[k, st, slot, size] = struct.unpack_from(f'<{b.stat().st_size // 4}f', b.read_bytes())
        seen.append(vals)
    found = {}
    for at in set(seen[0]).intersection(*seen[1:]):
        for i, v in enumerate(seen[0][at]):
            others = [s[at][i] for s in seen[1:] if i < len(s[at])]
            if len(others) == len(seen) - 1 and math.isfinite(v) and 0.02 < v <= 1 and all(abs(o) < 1e-6 for o in others): found.setdefault((at[2], at[1], at[3], i, round(v, 4)), []).append(at[0])
    return [f'{"fragment" if st == 1 else "vertex"} slot {slot}, {size} bytes, row {i // 4} {"xyzw"[i % 4]}: {v:g} in rain, 0 in every dry place; {len(ks)} shader(s), such as {", ".join(sorted(ks)[:4])}'
            for (slot, st, size, i, v), ks in sorted(found.items(), key=lambda x: -len(x[1]))]


def tell(f: Frame, blocks: Path | None = None, rows: int = 6) -> list[str]:
    d = inputs(f)
    if not d: return ['No 3D pass in this dump: take it again in a scene with a character in it, with DM_NVN_PASSDUMP_ALL=1']
    w, h = d['size']; name = lambda t: FORMATS.get(t['fmt'], f'format {t["fmt"]}')
    out = [f'3D picture  {w}x{h}, {sum(d["gbuffer"]["draws"].values())} draws in its largest pass']
    if sum(k in f.tex or (k, 1) in f.blocks for k in f.order) < 0.6 * len(f.order): out.append('WARNING     most draws have no slots here: the run needs DM_NVN_PASSDUMP_ALL=1 from its start, or the light passes are missed')
    if len(d['gbuffer']['colors']) >= 3: out.append('surfaces    ' + ', '.join(f'{name(t)} (texdump {t["ser"] * 100})' for t in d['gbuffer']['colors'] if t['ser'] in d['wrote']))
    else: out.append('surfaces    none kept: the game lights while it draws. Use the depth buffer, NXR_CAM_PROJ and NXR_NORMALS 2')
    for k in d['lights'][:rows]:
        slots = {r: t for r, t in sorted(f.tex[k].items()) if t['ser'] in d['wrote'] or t['fmt'] in (25, 55) or t['fmt'] in DEPTHS}
        out.append(f'light       {k}: ' + ', '.join(f'slot {r} {name(t)} {t["ser"] * 100}' + ('' if t['w'] == w else f' {t["w"]}x{t["h"]}') for r, t in slots.items()))
    if len(d['lights']) > rows: out.append(f'            and {len(d["lights"]) - rows} more: {", ".join(d["lights"][rows:rows + 24])}')
    out.append(f'scene       {name(next((t for p in f.passes.values() for t in p["colors"] if t["ser"] == d["scene"]), {"fmt": 0}))} (texdump {d["scene"] * 100}), read by ' + ', '.join(f'{k} slot {r}' for k, r in d['readers'][:rows]))
    out.append(f'after light {d["after"] or "not found"}: the first full-size draw behind the light' + (f'; {d["copy"][0]} is the first behind it that reads the scene, slot {d["copy"][1]}. Either is a place for soft_light' if d['copy'] else ', a place for soft_light'))
    out += [f'tone map    {k}: the scene in slot {r}, writes {name(t)}' for k, r, t in d['tone'][:rows]] or ['tone map    not found: look for the last full-size pass that reads the scene']
    keep = OrderedDict()
    for k, r, t in d['distance']: keep.setdefault((t['ser'], name(t)), []).append(f'{k} slot {r}')
    out += [f'distances   {n} (texdump {s * 100}): {", ".join(v[:4])}{" ..." if len(v) > 4 else ""}' for (s, n), v in keep.items()] or [f'distances   no full-size texture of them: watch the depth buffer of {d["after"] or "a late draw"} ("depth": true)']
    keep = OrderedDict()
    for k, r, t in d['shadow']: keep.setdefault((t['ser'], f'{name(t)} {t["w"]}x{t["h"]}, {t["n"]} layer(s)'), []).append(f'{k} slot {r}')
    out += [f'shadow map  {n}: {", ".join(v[:4])}{" ..." if len(v) > 4 else ""}' for (s, n), v in keep.items()] or ['shadow map  none read in this frame: is the sun out?']
    if not blocks: return out
    out += wind(f, blocks)
    who = list(dict.fromkeys([*d['lights'], *([d['after']] if d['after'] else []), *(k for k, _, _ in d['shadow']), *(k for k, _, _ in d['tone'])]))
    if not d['lights']: who = list(dict.fromkeys([*who, *(k for k, _ in d['gbuffer']['draws'].most_common(3))]))
    told = {}
    for k in who:
        for key, st in ((k, 1), *((v, 0) for v, _ in f.vs.get(k, Counter()).most_common(1))):
            for slot, (size, file) in sorted(f.blocks.get((key, st), {}).items()):
                if (blocks / file).is_file(): told.setdefault(tuple(describe((blocks / file).read_bytes(), w / h)), []).append(f'{k} {"fragment" if st == 1 else "vertex"} slot {slot} ({size} bytes)')
    for lines, at in sorted(told.items(), key=lambda x: -len(x[0])):
        if lines: out += ['', f'numbers     {", ".join(at[:3])}{f" and {len(at) - 3} more" if len(at) > 3 else ""}', *(f'  {l}' for l in lines[:24])]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('log', type=Path); ap.add_argument('--blocks', type=Path, help='the folder DM_NVN_CBDUMP wrote to')
    ap.add_argument('--dry', action='append', default=[], metavar='LOG=FOLDER', help='a dump of a dry place, when the first one is in rain (give two or three)')
    ap.add_argument('--rows', type=int, default=6, help='how many shaders to name for each part')
    a = ap.parse_args(argv); f = Frame(a.log)
    if a.dry:
        if not a.blocks: ap.error('--dry needs --blocks')
        print('\n'.join(wet([(f, a.blocks), *((Frame(Path(x.split('=', 1)[0])), Path(x.split('=', 1)[1])) for x in a.dry)]) or ['No number is above 0 in rain only']))
    else: print('\n'.join(tell(f, a.blocks, a.rows)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
