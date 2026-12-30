#!/usr/bin/env python3
"""A first passes.json for `soft_light` from one dumped frame: `nxremix.py draft-light`.

  python3 -m core.scanner.draft_light <log.txt> [--blocks <folder>] [--pictures <folder>] [--pick normals=2]...

It works out where the solid world ends in the frame, which texture is the picture at that point, where distances, directions, colours and the camera
are, and says for each how sure it is, why, and what else it could be. Rules go by what a draw does (writes depth, covers the screen, reads what the
world was drawn to), never by the name of a shader. A draft is a proposal: the check pictures it lists prove or refute it in the game.
"""
from __future__ import annotations

import argparse
import json
import math
from itertools import product
import struct
import sys
import zlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from core.scanner.draw_list import COLOUR, DEPTH, FAR, HDR, Draw, Frame, Tex
from core.scanner.frame_inputs import rows_of, tidy, turn

SURE, LIKELY, GUESS = 'sure', 'likely', 'a guess'
PARTS = ('place', 'scene', 'distance', 'depth_range', 'camera', 'normals', 'colour', 'unit')
SRGB = (71, 81)


@dataclass
class Option:
    said: str                                       # what it is, in words
    why: str = ''
    value: object = None
    sure: str = LIKELY


@dataclass
class Draft:
    doc: dict = field(default_factory=dict)
    parts: dict = field(default_factory=dict)       # {part: [Option, best first]}
    notes: list = field(default_factory=list)
    checks: list = field(default_factory=list)
    facts: dict = field(default_factory=dict)       # what the tests and the score compare: textures by their number in the dump


class NoDraft(ValueError):
    pass


# ---- what a draw does ---------------------------------------------------------------------------
def solid(d: Draw) -> bool: return bool(d.write and not d.blend and d.fs not in ('-', 'none') and d.test)
def screen(d: Draw) -> bool: return 0 < d.n <= 12 and not solid(d) and d.fs not in ('-', 'none')      # covers the picture: a triangle or a few of them


class World:
    """The parts of the frame every choice starts from"""
    def __init__(self, f: Frame):
        self.f = f; runs = Counter()
        for d in f.draws:
            t = f.onto(d)
            if solid(d) and t and t.w > t.h * 1.1 and t.w >= 480: runs[t.id] += 1
        if not runs: raise NoDraft('no solid things are drawn in this dump. Take it in a 3D scene with a character in it, an NVN game with DM_NVN_PASSDUMP_ALL=1 from its start')
        first = runs.most_common(1)[0][0]
        self.solids = [i for i, d in enumerate(f.draws) if solid(d) and f.onto(d) and f.onto(d).id == first]
        self.main = f.onto(f.draws[self.solids[0]]); self.size = self.main.size
        p = Counter(f.draws[i].view for i in self.solids).most_common(1)[0][0]; self.view = p
        self.part = p[:2] == (0, 0) and (p[2] < 0.98 * self.main.w or p[3] < 0.98 * self.main.h)        # the world fills only a part of a larger buffer
        self.depth = Counter(f.passes[f.draws[i].at].depth for i in self.solids).most_common(1)[0][0]
        self.wrote = {c.id: c for i in self.solids if len(p := f.passes[f.draws[i].at].colours) >= 2 for c in p if c.size == self.size}
        self.aspect = p_[2] / p_[3] if (p_ := self.view) and p_[3] else self.main.w / self.main.h
        found = [i for i, d in enumerate(f.draws) if self._light(d)]
        cover = [i for i in found if screen(f.draws[i])] or found
        lit = Counter((f.onto(f.draws[i]).kind == HDR, f.onto(f.draws[i]).id) for i in cover)
        self.scene = next(f.onto(f.draws[i]) for i in cover if f.onto(f.draws[i]).id == max(lit, key=lambda k: (k[0], lit[k]))[1]) if lit else self.main
        self.lights = [i for i in cover if f.onto(f.draws[i]).id == self.scene.id]
        self.all_lights = {f.draws[i].fs for i in found}
        self.made = {c.id for p in f.passes.values() for c in p.colours} | {p.depth.id for p in f.passes.values() if p.depth}

    def _light(self, d: Draw) -> bool:
        """Reads two or more of the surfaces the world was drawn to, and puts something onto a picture as large"""
        p = self.f.passes[d.at].colours
        return (not d.write and 0 < len(p) <= 2 and p[0].size == self.size and p[0].kind in (HDR, COLOUR) and d.fs != '-'
                and len({t.id for t in d.tex.values() if t.id in self.wrote and t.id != p[0].id}) >= 2)

    def touches(self, d: Draw) -> bool: return bool((t := self.f.onto(d)) and t.id == self.scene.id) or self.slot(d, self.scene) is not None

    def slot(self, d: Draw, t: Tex): return next((s for s, x in d.tex.items() if t and x.id == t.id), None)


def slots_of(w: World, draws: list, t: Tex) -> tuple[object, list]:
    """The slot most of these draws read a texture in, and the shaders that do"""
    c = Counter(s for i in draws if (s := w.slot(w.f.draws[i], t)) is not None)
    if not c: return None, []
    s = c.most_common(1)[0][0]; return s, sorted({w.f.draws[i].fs for i in draws if w.slot(w.f.draws[i], t) == s})


# ---- where it goes ------------------------------------------------------------------------------
def places(w: World) -> list[Option]:
    """Where the solid world is finished and lit, best first. value: {'at': 'before' | 'after', 'key', 'draw': index, 'reads': slot or None}"""
    f, out = w.f, []
    if w.lights: end = w.lights[-1]
    else:                                           # lit while drawn: behind nearly all solid things. A few may come late, such as what stands in front of the HUD
        many = [i for i in w.solids if f.draws[i].n > 12] or w.solids; end = many[int(0.95 * (len(many) - 1))]
    late = next((i for i in range(end + 1, len(f.draws)) if solid(f.draws[i]) and f.draws[i].n > 12 and f.onto(f.draws[i]) and f.onto(f.draws[i]).id == w.scene.id), None) if w.lights else None
    copied = next((at for at, a, _ in f.copies if a == w.scene.id and at > end), None)
    changed = min((x for x in (late, copied) if x is not None), default=len(f.draws))
    drawn_before = lambda i: any(d.fs == f.draws[i].fs and f.onto(d) and f.onto(d).w >= 0.9 * w.size[0] for d in f.draws[:i])
    for i in range(end + 1, len(f.draws)):
        d = f.draws[i]; r = w.slot(d, w.scene); onto = f.onto(d)
        if not screen(d) or not w.touches(d) or d.fs in w.all_lights or d.fs in {o.value['key'] for o in out}: continue
        if r is None and d.blend and not any(t.id in w.made and t.id not in w.wrote and t.kind in (HDR, COLOUR) for t in d.tex.values()): continue       # a flat thing in the world, such as a flare or smoke: it lays no picture of the frame on this one. One that does not blend covers all of it, such as the sky
        if r is None and not w.lights: continue
        if drawn_before(i): continue
        what = f'reads the picture in slot {r}' if r is not None else 'lays something over the picture'
        if onto and onto.kind == DEPTH: continue
        between = sum(1 for x in f.draws[end + 1:i] if f.onto(x) and f.onto(x).id == w.scene.id and not solid(x))
        why = (f'the first draw over the whole picture behind {"the light" if w.lights else "the solid world"} that {what}' if not out else f'a later one that {what}')
        why += f'; {between} see-through things are drawn onto the picture in between' if between else '; nothing see-through comes onto the picture in between'
        out.append(Option(f'before {d.fs}', why, {'at': 'before', 'key': d.fs, 'draw': i, 'reads': r}, SURE if not between and not out else LIKELY))
        if len(out) == 4: break
    alone = w.lights and len(w.lights) == 1 and out and any(f.onto(x) and f.onto(x).id == w.scene.id for x in f.draws[end + 1:out[0].value['draw']])
    if w.lights and (not out or changed <= out[0].value['draw'] or alone):
        d = f.draws[end]; what = 'more solid things such as water are drawn onto it' if changed == late and late is not None else 'the game copies it to bend it behind water or glass' if changed == copied and copied is not None else 'see-through things are drawn onto it' if alone else 'no draw over the whole picture follows'
        out.insert(0, Option(f'after {d.fs}', f'the last light over the whole picture. Right behind it {what}, so a later place has things without a distance of their own', {'at': 'after', 'key': d.fs, 'draw': end, 'reads': None}, LIKELY))
        for o in out[1:]: o.sure = GUESS
    if not out: raise NoDraft('no draw behind the solid world covers the picture: the game may show it as it is. Dump a frame with the HUD on, or look for the place by hand')
    return out


# ---- numbers of the camera ----------------------------------------------------------------------
def projections(data: bytes, aspect: float) -> list[dict]:
    """Every perspective projection in a block that fits the picture's shape: row, whether it lies across, near for both kinds of depth, far"""
    r, out = rows_of(data), []
    for i in range(len(r) - 3):
        for across in (0, 1):
            m = r[i:i + 4] if not across else [tuple(r[i + k][c] for k in range(4)) for c in range(4)]
            if not all(math.isfinite(v) for x in m for v in x) or m[3][:2] != (0, 0) or m[3][3] != 0 or abs(abs(m[3][2]) - 1) > 1e-4: continue
            if m[0][1] or m[1][0] or m[0][3] or m[1][3] or not m[0][0] or not m[1][1] or m[2][:2] != (0, 0) or not m[2][3]: continue
            if not 0.05 < abs(m[0][0]) < 100: continue
            a, b, ratio = m[2][2] * -m[3][2], m[2][3], abs(m[1][1] / m[0][0])
            if abs(ratio / aspect - 1) > 0.01: continue
            zero, gl, far = abs(b / a) if a else math.inf, abs(b / (a - 1)) if a != 1 else math.inf, abs(b / (a + 1)) if a != -1 else math.inf
            turned = abs(a) < 0.5                    # near is 1 and far is 0
            if turned: zero, far = abs(b / (1 + a)), abs(b / a) if a else math.inf
            out.append({'row': i, 'across': across, 'near': zero, 'near_gl': gl, 'far': far, 'turned': turned, 'half': (1 / abs(m[0][0]), 1 / abs(m[1][1]))}); break
    return out


def cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def world_views(data: bytes, aspect: float) -> list[dict]:
    """Every matrix from the world straight to the screen: a view and a projection in one. As `projections`, and `axes`: right, up and back in the world, `zoom`"""
    r, out = rows_of(data), []; dot = lambda a, b: sum(x * y for x, y in zip(a[:3], b[:3])); size = lambda a: math.sqrt(dot(a, a))
    for i in range(len(r) - 3):
        for across in (0, 1):
            m = r[i:i + 4] if not across else [tuple(r[i + k][c] for k in range(4)) for c in range(4)]
            if not all(math.isfinite(v) and abs(v) < 1e9 for x in m for v in x): continue
            x, y, z, w = m; lx, ly = size(x), size(y)
            if abs(size(w) - 1) > 1e-3 or not 0.05 < lx < 100 or abs(ly / lx / aspect - 1) > 0.01: continue
            if max(abs(dot(x, y)) / (lx * ly), abs(dot(x, w)) / lx, abs(dot(y, w)) / ly) > 2e-3: continue                # three ways square to each other
            a = dot(z, w); b = z[3] - a * w[3]
            if abs(size(z) - abs(a)) > 1e-3 or not b or w[:3] == (0, 0, 1) or w[:3] == (0, 0, -1): continue                # depth is counted along the view; a camera that is not turned at all is a plain projection
            # depth is a + b / distance: 0 or -1 near and 1 far, or, turned, 1 near and 0 or -1 far. Turned, the numbers say which of the two
            turned = b > 0; reach = lambda v: min(abs(b / v), 1e7) if v else 1e7
            zero, gl, far = (reach(1 - a), reach(1 - a), reach(a if abs(a) < 0.5 else 1 + a)) if turned else (reach(a), reach(1 + a), reach(1 - a))
            right, back = tuple(v / lx for v in x[:3]), tuple(-v for v in w[:3])
            out.append({'row': i, 'across': across, 'near': zero, 'near_gl': gl, 'far': far, 'turned': turned, 'half': (1 / lx, 1 / ly), 'gl': abs(a) > 0.5 if turned else None, 'world': True, 'axes': (right, cross(back, right), back), 'zoom': (lx, ly), 'where': tuple(round(v, 2) for v in w)}); break
    return out


def ranges(data: bytes, aspect: float) -> list[dict]:
    """Rows with near and far and rows with half the view, of the same camera"""
    r = rows_of(data); near = [i for i, x in enumerate(r) if 0.001 <= x[0] <= 1000 and x[1] >= 300 * x[0] and 100 <= x[1] <= 1e7 and abs(x[1] - round(x[1])) <= 1e-3 * x[0] + 1e-9 * x[1]]
    half = [i for i, x in enumerate(r) if x[1] and abs(abs(x[0] / x[1]) / aspect - 1) < 0.004 and 0.1 < abs(x[1]) < 2]
    proj = projections(data, aspect); fits = lambda i: any(abs(abs(r[i][1]) / p['half'][1] - 1) < 0.02 for p in proj)
    known = lambda i: any(min(abs(r[i][0] / n - 1) for n in (p['near'], p['near_gl'])) < 0.02 for p in proj)
    out = [{'range': i, 'view': j, 'near': r[i][0], 'far': r[i][1], 'agrees': bool(proj) and fits(j) and known(i)} for i in near for j in half]
    return sorted(out, key=lambda x: (not x['agrees'], abs(x['range'] - x['view']), x['range']))


def round_number(x: float) -> float:
    """How far a number is from one a person would type, 0 for exactly one"""
    if not math.isfinite(x) or x <= 0: return 1.0
    p = 10 ** (math.floor(math.log10(x)) - 1); return min(abs(x / (k * p) - 1) for k in (math.floor(x / p), math.ceil(x / p)) if k)


def told(w: World, draws: list, folder, find, most=400) -> list[tuple]:
    """[(shaders, stage, slot, what `find` says)] for the blocks of these draws, those most draws have first"""
    seen, out = {}, {}
    for i in draws[:most]:
        d = w.f.draws[i]
        for k in d.blocks:
            if (data := w.f.read(d, k, folder)) is None: continue
            if data not in seen: seen[data] = find(data[:16384], w.aspect)
            for rank, x in enumerate(seen[data]):
                key = (k, x.get('row'), x.get('across'), x.get('range'), x.get('view')); e = out.setdefault(key, [Counter(), rank, x, set()])
                e[0][d.fs] += 1; e[3].add((round(x['near'], 5), round(x.get('far', 0), 1), x.get('where')))
    # a shader whose draws do not all have the same camera is no safe place to look
    return sorted(((k[0], c, x, rank, len(cams)) for k, (c, rank, x, cams) in out.items()), key=lambda e: (e[4] > 1, e[3], -sum(e[1].values()), e[0][0] != 'pixel', str(e[0][1])))


# ---- pictures of the frame, when the dump has them -----------------------------------------------
def picture(folder: Path | None, t: Tex) -> tuple | None:
    """(width, height, channels, bytes) of a saved picture of this texture: 8 bits, not interlaced, as the host writes them"""
    f = folder / f'{t.id}00.png' if folder else None
    if not f or not f.is_file(): return None
    data, at, idat = f.read_bytes(), 8, b''
    while at + 8 <= len(data):
        n, kind = struct.unpack_from('>I4s', data, at); body = data[at + 8:at + 8 + n]; at += 12 + n
        if kind == b'IHDR': w, h, bits, colour, _, _, lace = struct.unpack('>IIBBBBB', body)
        elif kind == b'IDAT': idat += body
    ch = {2: 3, 6: 4}.get(colour)
    if bits != 8 or lace or not ch: return None
    raw, stride, out, was = zlib.decompress(idat), w * ch, bytearray(), bytearray(w * ch)
    for y in range(h):
        kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        if kind == 1:
            for x in range(ch, stride): line[x] = (line[x] + line[x - ch]) & 255
        elif kind == 2: line = bytearray((a + b) & 255 for a, b in zip(line, was))
        elif kind == 3:
            for x in range(stride): line[x] = (line[x] + ((line[x - ch] if x >= ch else 0) + was[x]) // 2) & 255
        elif kind == 4:
            for x in range(stride):
                a, b, c = (line[x - ch], was[x], was[x - ch]) if x >= ch else (0, was[x], 0); p = a + b - c; pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        out += line; was = line
    return w, h, ch, bytes(out)


def packing(pic: tuple) -> tuple[int | None, float]:
    """How directions are stored, from their picture: (NXR_NORMALS or None, share of the pixels that fit). Plain ones have length 1 everywhere. Packed ones do not, but their first two channels never leave a quarter circle"""
    w, h, ch, px = pic; plain = round_ = n = 0
    for y in range(h // 40, h, max(1, h // 60)):
        for x in range(w // 40, w, max(1, w // 60)):
            r, g, b = px[(y * w + x) * ch:(y * w + x) * ch + 3]
            if r == g == b: continue                # nothing drawn there
            n += 1; plain += abs(math.sqrt(sum((c / 127.5 - 1) ** 2 for c in (r, g, b))) - 1) < 0.06; round_ += r * r + g * g <= 1.02 * 255 * 255
    if n < 50: return None, 0.0
    return (3, plain / n) if plain > 0.8 * n else (0, round_ / n) if plain < 0.6 * n and round_ > 0.97 * n else (None, 0.0)


def fits(pic: tuple, x: dict, kind: int) -> tuple[float, float]:
    """Directions unpacked as `kind` (NXR_NORMALS 1, 3, 4 or 5): the share of the pixels that look towards the camera, as all that is seen does, and the share that is level ground"""
    w, h, ch, px = pic; right, up, back = x['axes']; zx, zy = x['zoom']; n = good = level = 0; world = kind in (1, 4)
    to_x, to_y, to_z = (right, up, back) if world else ((1, 0, 0), (0, 1, 0), (0, 0, 1)); sky = (0, 1, 0) if world else (right[1], up[1], back[1])        # the way up, as the game would store it
    for j in range(h // 40, h, max(1, h // 90)):
        for i in range(w // 40, w, max(1, w // 90)):
            r, g, b = px[(j * w + i) * ch:(j * w + i) * ch + 3]
            if r == g == b: continue
            a, c, d = r / 127.5 - 1, g / 127.5 - 1, b / 127.5 - 1
            if kind in (1, 5):
                d = 1 - abs(a) - abs(c)
                if d < 0: a, c = math.copysign(1 - abs(c), a), math.copysign(1 - abs(a), c)
            size = math.sqrt(a * a + c * c + d * d) or 1.0; a, c, d = a / size, c / size, d / size
            u, v = (2 * (i + 0.5) / w - 1) / zx, (1 - 2 * (j + 0.5) / h) / zy; to = [to_x[k] * u + to_y[k] * v - to_z[k] for k in range(3)]
            n += 1; good += (a * to[0] + c * to[1] + d * to[2]) / math.sqrt(sum(k * k for k in to)) < 0.05; level += a * sky[0] + c * sky[1] + d * sky[2] > 0.99
    return (good / n, level / n) if n >= 50 else (0.0, 0.0)


def world_packing(pic: tuple, x: dict) -> tuple | None:
    """(NXR_NORMALS, share facing the camera, share of level ground) with the camera's turn as the judge, or None. Facing the camera alone proves little: in one view several ways pass.
    Level ground settles it, stored as straight up in the world and tilted with the camera in the view. So the camera must look down or up, over some flat ground"""
    if abs(x['axes'][2][1]) < 0.15: return None
    tried = sorted(((*reversed(fits(pic, x, k)), k) for k in ((3, 4) if packing(pic)[0] == 3 else (1, 5))), reverse=True); level, face, kind = tried[0]
    return (kind, face, level) if face >= 0.9 and level > 0.03 and level > 2 * tried[1][0] else None


# ---- the choices --------------------------------------------------------------------------------
def tex_name(t: Tex) -> str: return f'{t.kind if t.kind != "far" else "one number a pixel"}, {t.w}x{t.h}' + (f', picture {t.id}00.png' if t.api == 'metal' else '')


def surfaces(w: World) -> tuple[list[Option], list[Option]]:
    """Which of the kept surfaces are directions and which colours"""
    f = w.f; read = Counter(t.id for i in w.lights for t in {x.id: x for x in w.f.draws[i].tex.values()}.values() if t.id in w.wrote and t.id != w.scene.id)
    others, masks = Counter(), Counter()             # read by draws over the screen that do not light: shade, shadow and fog need directions, and a pass that writes depth sorts by kind of surface
    for d in f.draws:
        if d.fs in w.all_lights or not 0 < d.n <= 12 or d.fs == '-': continue
        for x in {x.id for x in d.tex.values()} & set(w.wrote): (masks if d.write else others)[x] += 1
    norm, col = [], []
    for i, n in read.items():
        t = w.wrote[i]
        if t.kind in (FAR, HDR): continue
        two = (t.api, t.fmt) in {('metal', 60), ('metal', 62), ('metal', 65), ('vulkan', 77), ('vulkan', 78), ('vulkan', 83)}
        srgb = t.fmt in SRGB if t.api == 'metal' else t.fmt in (43, 50, 57)
        ten = (t.api, t.fmt) in {('metal', 90), ('vulkan', 64), ('vulkan', 58)}
        a = 4 * two + 2 * ten - 4 * srgb + min(others[i], 3) - 2 * bool(masks[i]) + n / max(read.values())
        b = 4 * srgb - 4 * two + (t.kind == COLOUR) - min(others[i], 2) - 2 * bool(masks[i]) + n / max(read.values())
        said = [s for ok, s in ((two, 'two fine channels, as folded directions have'), (ten, 'ten bits a channel, finer than colours need'), (srgb, 'stored as a colour for the eye (sRGB)'), (others[i], f'also read by {others[i]} draws that make shade, shadow or fog'), (masks[i], 'used to sort surfaces by kind')) if ok]
        s = ', '.join(said) or 'read by the light'
        norm.append((a, Option(tex_name(t), s, t))); col.append((b, Option(tex_name(t), s, t)))
    out = []
    for lst in (norm, col):
        lst.sort(key=lambda x: -x[0]); gap = lst[0][0] - lst[1][0] if len(lst) > 1 else 1
        if lst: lst[0][1].sure = SURE if gap >= 4 else LIKELY if gap >= 1 else GUESS
        out.append([o for _, o in lst])
    return out[0], out[1]


def distances(w: World, place: dict, folder) -> list[Option]:
    """Where distances are: a texture with plain ones and the camera's near and far, or the depth buffer and the projection. value: {'watch', 'camera', 'defines'}"""
    f, out = w.f, []; d0 = f.draws[place['draw']]
    if w.lights:
        cams = [c for c in told(w, w.lights, folder, ranges) if min(c[2]['range'], c[2]['view']) < 4096]
        full = {t.id: t for i in w.lights for t in f.draws[i].tex.values() if t.kind == FAR and t.size == w.size}
        for t in full.values():
            how = next((d for d in f.draws if (o := f.onto(d)) and o.id == t.id and screen(d) and any(x.kind == DEPTH for x in d.tex.values())), None); mrt = t.id in w.wrote
            if not how and not mrt: continue
            s, keys = slots_of(w, w.lights, t); why = 'made from the depth buffer right after the world was drawn' if how else 'drawn with the surfaces'
            cam = next((c for c in cams), None)
            if folder and cam is None: continue
            out.append(Option(tex_name(t), f'{why}, and read by {len(keys)} light shader(s) in slot {s}', {'watch': {'texture': s, 'keys': keys}, 'tex': t, 'cam': cam, 'cams': cams, 'plain': True}, SURE if cam and how else LIKELY))
    if w.depth:
        same = lambda d: f.passes[d.at].depth and f.passes[d.at].depth.id == w.depth.id
        who = [place['draw']] if place['at'] == 'before' and same(d0) else []
        look = [*who, *w.lights, *reversed(w.solids)]; cams = told(w, look, folder, projections) or told(w, look, folder, world_views); solids = Counter(f.draws[i].fs for i in w.solids)
        # a shader that also draws into another picture, such as a mirror, may leave that one's numbers behind
        clean = [k for k, _ in solids.most_common() if all(f.onto(d) and f.onto(d).id == w.main.id for d in f.draws if d.fs == k and f.onto(d) and f.onto(d).w >= 0.5 * w.size[0])]
        def usable(c): return [k for k in c[1] if k == d0.fs and who or k in clean]
        cams = [c for c in cams if usable(c)] or cams; cams.sort(key=lambda c: (c[4] > 1, not (who and d0.fs in c[1]), -len(c[1])))
        cam = cams[0] if cams else None; keys = [d0.fs] if who else [k for k in (clean or list(solids)) if not cam or k in cam[1]][:8] or list(solids)[:1]
        said = 'the place itself is drawn with it' if who else f'{len(w.solids)} solid things were drawn with it, {len(keys)} of their shaders are watched'
        out.append(Option(f'the depth buffer, {w.depth.w}x{w.depth.h}', said, {'watch': {'depth': True, 'keys': keys}, 'tex': w.depth, 'cam': cam, 'cams': cams, 'plain': False}, SURE if cam else LIKELY))
    if not out: raise NoDraft('no distances: the world is drawn without a depth buffer here')
    return out


def depth_ranges(f: Frame, log: Path | None, cam: dict | None) -> list[Option]:
    """Whether depth runs from -1 to 1 in the projection. value: NXR_CAM_GL"""
    no, yes = Option('from 0 to 1', value=0), Option('from -1 to 1 (NXR_CAM_GL 1)', value=1)
    says = None
    if cam and cam.get('gl') is not None:
        best = [no, yes][cam['gl']]; best.sure, best.why = SURE, 'near is 1 in the matrix, and what far is there says the rest'; return [best, yes if best is no else no]
    if f.api == 'metal' and log:
        with open(log, errors='replace') as h: says = next((0 if 'near=0' in l else 1 for l in h if 'depth mode' in l and 'near=' in l), None)
    if says is not None: best = [no, yes][says]; best.sure, best.why = SURE, 'the game says so to the graphics driver (the log\'s "depth mode" line)'
    elif f.api == 'vulkan': best = no; best.why = 'Vulkan counts it so'; best.sure = SURE if cam and cam['turned'] else LIKELY
    elif cam and min(round_number(cam['near']), round_number(cam['near_gl'])) < 1e-3 and abs(round_number(cam['near']) - round_number(cam['near_gl'])) > 1e-3:
        best = no if round_number(cam['near']) < round_number(cam['near_gl']) else yes; best.why = f'near is then a round number ({tidy(cam["near"] if best is no else cam["near_gl"])})'
    else: best = yes; best.why = 'usual for this graphics system when the log does not say'
    return [best, yes if best is no else no]


def units(near: float, far: float) -> list[Option]:
    """How long the game's unit is. value: NXR_UNIT"""
    def off(u): n, f = near * u, far * u; return 0.5 * (u != 1) + abs(math.log10(n / 0.3)) + 2 * max(0.0, math.log10(300 / f)) + max(0.0, math.log10(f / 5e4))
    order = sorted((1.0, 0.1, 0.01), key=off); names = {1.0: 'a metre', 0.1: 'ten centimetres', 0.01: 'a centimetre'}
    return [Option(f'one unit is {names[u]}', f'the camera sees from {tidy(near * u)} to {tidy(far * u)} m then', u, LIKELY if off(order[1]) - off(order[0]) > 0.6 and i == 0 else GUESS) for i, u in enumerate(order)]


def program_of(w: World, shader_map: dict | None, keys: list) -> str | None:
    """The game's file these shaders are from, when it holds many variants that all do this one job: then every variant is meant, also those of other places"""
    file = lambda k: shader_map[k]['source'].split('#')[0].rpartition('/')[2] if k in shader_map else None
    if not shader_map or len(names := {file(k) for k in keys}) != 1 or not (name := names.pop()): return None
    many = sum(1 for v in shader_map.values() if v['stage'] == 'pixel' and v['source'].split('#')[0].rpartition('/')[2] == name)
    others = {d.fs for d in w.f.draws if d.fs not in keys and file(d.fs) == name}
    return name if many >= 20 and not others else None


STEPS_HEAD = [{'name': 'soft_small', 'kernel': 'sl_small', 'size': 2, 'most': 900}, {'name': 'soft_gather', 'kernel': 'sl_gather', 'size': 2, 'most': 900},
              {'name': 'soft_smooth', 'kernel': 'sl_smooth'}]
GAMMA = {'NXR_SL_GAMMA': 1, 'NXR_SL_REACH': 2.0, 'NXR_SL_WIDE': 0.2, 'NXR_SL_THICK': 0.8, 'NXR_SL_TAPS': 5, 'NXR_SL_PALE': 0.25, 'NXR_SL_MOST': 0.35}
PACKED = {0: 'packed, towards the camera', 1: 'folded into two channels, in the world', 2: 'none: taken from the slope of the distances', 3: 'plain, 2 * rgb - 1', 4: 'plain, in the world', 5: 'folded into two channels, in the view'}


def draft(log: Path, blocks: Path | None = None, pictures: Path | None = None, picks: dict | None = None, shader_map: dict | None = None) -> Draft:
    f = Frame(log); picks = picks or {}; out = Draft()
    if not f.draws: raise NoDraft('no pass dump in this log')
    if not f.full: raise NoDraft('most draws have no slots in this dump, so the light would be missed. Take it again with DM_NVN_PASSDUMP_ALL=1 from the start of the run, as `dump` does')
    w = World(f); parts = out.parts

    def take(part: str, options: list[Option]) -> Option | None:
        parts[part] = options; n = picks.get(part, 1)
        if n < 1 or options and n > len(options): raise NoDraft(f'--pick {part}={n}: there are {len(options)} to choose from')
        if n > 1: options.insert(0, options.pop(n - 1)); options[0].why = f'your choice, number {n}: {options[0].why}'
        return options[0] if options else None

    place = take('place', places(w)).value; d0 = f.draws[place['draw']]
    reads = place['reads'] if place['at'] == 'before' else None; onto = f.onto(d0); drawn_onto = onto and onto.id == w.scene.id
    kept = w.scene
    take('scene', [Option(f'{tex_name(kept)}, ' + ('drawn onto there' if drawn_onto else f'slot {reads} of {d0.fs}'),
                          (f'{len(w.lights)} lights draw onto it' if w.lights else f'{len(w.solids)} solid things were drawn to it') + ('. It is a colour, not a copy of the depth buffer' if kept.kind != DEPTH else ''), kept, SURE)])
    watch, scene = {}, 'target'
    if not drawn_onto: scene = 'scene'; watch['scene'] = {'texture': reads, 'keys': [d0.fs]}

    far = take('distance', distances(w, place, blocks)); v = far.value; cam = v['cam']; defines = {}
    watch['distance'] = dict(v['watch'])
    def cam_option(c, i):
        (st, slot), who, x = c[0], c[1], c[2]
        if v['plain']: s = f'near and far in row {x["range"]}, half the view in row {x["view"]}'; y = f'near {tidy(x["near"])}, far {tidy(x["far"])}' + ('; the projection in the same block agrees' if x['agrees'] else '')
        else: s = f'{"a view and a projection in one" if x.get("world") else "a projection"} in row {x["row"]}' + (', lying across' if x['across'] else ''); y = f'its shape is the picture\'s, {sum(who.values())} of the draws looked at have it' + (', near is 1 and far is 0' if x['turned'] else '')
        return Option(f'{st} block {slot}: {s}', y + ('; the draws do not all agree on its numbers' if c[4] > 1 else ''), c, (SURE if i == 0 and c[4] == 1 and (x.get('agrees', True)) else LIKELY))
    c = take('camera', [cam_option(c, i) for i, c in enumerate(v['cams'][:5])])
    x = None
    if c:
        (st, slot), who, x = c.value[0], c.value[1], c.value[2]
        want = [k for k in v['watch']['keys'] if k in who] or [k for k, _ in who.most_common(8)]
        if v['plain']:
            low = min(x['range'], x['view']); high = max(x['range'], x['view']); start = 0 if high < 64 else low
            watch['camera'] = {'block': slot, 'offset': 16 * start, 'bytes': 16 * (high - start + 1), 'keys': want}; defines |= {'NXR_CAM_RANGE': x['range'] - start, 'NXR_CAM_VIEW': x['view'] - start}
        else:
            watch['camera'] = {'block': slot, 'offset': 16 * x['row'], 'bytes': 64, 'keys': want}; defines |= {'NXR_CAM_PROJ': 0}
            if x['across']: defines['NXR_CAM_ACROSS'] = 1
            if x.get('world'): defines['NXR_CAM_WORLD'] = 1
        if st == 'vertex': watch['camera']['stage'] = 'vertex'
    else:
        out.notes.append('no camera found' + ('' if blocks else ': give the folder of number blocks with --blocks') + '. Without it the draft cannot run')
    if not v['plain'] and x:
        gl = take('depth_range', depth_ranges(f, log, x)).value
        if gl: defines['NXR_CAM_GL'] = 1
        near = x['near_gl' if gl else 'near']
    else: near = x['near'] if x else 1.0
    if x and (u := take('unit', units(near, x['far'])).value) != 1: defines['NXR_UNIT'] = u

    # directions and colours
    norm, col = surfaces(w) if w.lights else ([], []); opts = []
    for i, o in enumerate(norm[:2]):
        t = o.value; two, ten = 'two fine' in o.why, 'ten bits' in o.why; pic = picture(pictures, t) if not two else None; kind, share = packing(pic) if pic else (None, 0)
        proved = world_packing(pic_, x) if x and x.get('world') and (pic_ := picture(pictures, t)) else None
        if proved: ways = [(proved[0], SURE, f'{proved[1]:.0%} of what is seen looks towards the camera then, and {proved[2]:.0%} is level ground')]
        elif two: ways = [(1, LIKELY, 'two channels hold them only this way in the games seen')]
        elif ten: ways = [(3, LIKELY, 'ten bits leave no room for packing')]
        elif kind is not None: ways = [(kind, SURE if kind == 3 else LIKELY, f'{share:.0%} of its picture fits')]; ways.append((3 - kind, GUESS, 'the other way eight-bit directions were stored so far'))
        else: ways = [(3, GUESS, 'plain ones are the most usual; nothing in the dump tells them from packed ones'), (0, GUESS, 'the other way eight-bit directions were stored so far')]
        s, keys = slots_of(w, w.lights, t)
        opts += [Option(f'{o.said}, {PACKED[k]}', f'{o.why}; {y}', {'mode': k, 'tex': t, 'slot': s, 'keys': keys, 'proved': bool(proved)}, sure if proved else min((o.sure, sure), key=(GUESS, LIKELY, SURE).index)) for k, sure, y in ways]
    opts.sort(key=lambda o: not o.value['proved']); first = opts[:1]; slope = Option(PACKED[2], 'works in every game, but shows the flat sides of things and less of their detail' if opts else 'this game keeps no directions', {'mode': 2}, LIKELY if opts else SURE)
    n = take('normals', [*first, *opts[1:2], slope, *opts[2:]] if opts else [slope]); defines['NXR_NORMALS'] = n.value['mode']
    if n.value['mode'] != 2: watch['normals'] = {'texture': n.value['slot'], 'keys': n.value['keys']}
    if n.value['mode'] == 1 and c and not x.get('world'):                   # turned into the view by three rows of the camera's block
        (st, slot) = c.value[0]; data = next((b for i in w.lights if (b := f.read(f.draws[i], (st, slot), blocks))), b''); r = rows_of(data[:1024]); turns = [i for i in range(len(r) - 2) if turn(r, i)]
        if turns: defines['NXR_CAM_TURN'] = turns[0]; watch['camera']['bytes'] = max(watch['camera']['bytes'], 16 * (turns[0] + 3)); out.notes.append(f'directions are turned by the rows from {turns[0]} of the camera\'s block; other turns there: {", ".join(map(str, turns[1:5])) or "none"}')
        else: out.notes.append('no rows that turn directions into the view were found: pick normals=2, or look by hand')
    plain8 = kept.plain and not (kept.fmt in SRGB if kept.api == 'metal' else kept.fmt in (43, 50, 57))
    if plain8 or not col: defines |= GAMMA
    colour = 'soft_level'
    if col and not plain8:
        k = take('colour', col); s, keys = slots_of(w, w.lights, k.value); watch['colour'] = {'texture': s, 'keys': keys}; colour = 'colour'
    elif not plain8: out.notes.append('the picture holds more than eight bits and the game keeps no colours of its surfaces. No game like that was done yet: the strength of the light will be off')

    # the same shader at another size, a world in the corner of a larger buffer, one file with a variant for every place
    names = {k for x_ in watch.values() for k in x_['keys']} | {d0.fs}; wide = {k: [t.w for d in f.draws if d.fs == k and (t := f.onto(d))] for k in names}
    need = min([onto.w if onto else w.size[0], *(max(v_) for k, v_ in wide.items() if k != d0.fs and v_)]); small = max((x_ for v_ in wide.values() for x_ in v_ if x_ < 0.9 * need), default=0)
    doc = {'how_to_read': 'A draft by `nxremix.py draft-light`, worked out from one dumped frame. Not seen in the game yet. docs/added_passes.md says what each part is.'}
    if small and f.api == 'metal':
        doc['view'] = max(small + 1, min(1000, (small + need) // 2)); out.notes.append(f'some of these shaders also draw a picture {small} wide, which is not the one: `view` keeps it out. Counted at the size of this dump ({need} wide at the narrowest place needed)')
    if w.part and f.api == 'vulkan':
        for k in ('distance', 'scene'):
            if k in watch: watch[k]['crop'] = 'draw' if k == 'distance' else 'distance'
        if watch['distance'].get('depth') and scene == 'target': doc['crop'] = 'distance'
        out.notes.append(f'the world fills {w.view[2]}x{w.view[3]} of a buffer of {w.main.w}x{w.main.h}: only that part is taken')
    elif w.part: out.notes.append(f'the world fills only {w.view[2]}x{w.view[3]} of {w.main.w}x{w.main.h} (a game that changes its size as it goes?). `crop` is for Vulkan games: the light will sit in the wrong place until the two are the same')
    at = place['key']
    if w.lights and shader_map:
        light_keys = sorted({f.draws[i].fs for i in w.lights})
        if p := program_of(w, shader_map, light_keys):
            for x_ in watch.values():
                if set(x_['keys']) <= set(light_keys): x_.pop('keys'); x_['program'] = p
            if place['at'] == 'after' and at in light_keys: at = {'program': p}
            out.notes.append(f'the light is one of many variants of {p}: all of them are watched')
        elif len(light_keys) == 1: out.notes.append('one shader lights the whole picture. If the game has another one in other places, nothing runs there: give a dump of a second place with --also')

    dist = 'distance'; inputs = [[dist, 'normals' if 'normals' in watch else dist, 'camera'], [scene, 'soft_small', 'camera'], ['soft_gather', 'soft_small']]
    steps = [{**s, 'in': i} for s, i in zip(STEPS_HEAD, inputs)]
    if colour == 'soft_level': steps.append({'name': 'soft_level', 'kernel': 'sl_level', 'size': 8, 'format': 'r16f', 'in': [scene]})
    steps.append({'name': 'soft_add', 'fragment': 'sl_add', 'onto': scene, 'in': ['soft_smooth', 'soft_small', dist, colour, 'camera']})
    doc |= {'watch': watch, 'passes': [{'id': 'soft_light', 'module': 'soft_light.metal', place['at']: at, 'defines': defines, 'steps': steps}]}
    out.doc = doc
    out.facts = {'scene': kept.id, 'distance': v['tex'].id, 'plain': v['plain'], 'camera': c and (c.value[0], x), 'normals': n.value.get('tex') and n.value['tex'].id, 'colour': col[0].value.id if colour == 'colour' else None, 'place': place, 'world': w}
    out.checks = checks(parts)
    return out


def join(d: Draft, more: list[tuple[str, Draft]]) -> None:
    """Dumps of other places: the shaders that do the same job there are watched too, and what does not hold there is said"""
    p = d.doc['passes'][0]; place = 'after' if 'after' in p else 'before'; w = d.doc['watch']
    for name, o in more:
        q = o.doc['passes'][0]
        for k, x in w.items():
            y = o.doc['watch'].get(k); same = y and {a: b for a, b in x.items() if a not in ('keys', 'program', 'bytes')} == {a: b for a, b in y.items() if a not in ('keys', 'program', 'bytes')}
            if not same: d.notes.append(f'{name}: {k} is kept in another way there ({json.dumps({a: b for a, b in (y or {}).items() if a not in ("keys", "program")})}). Watch the one that is the same everywhere, or give that place up')
            elif 'keys' in x and 'keys' in y: x['keys'] = list(dict.fromkeys([*x['keys'], *y['keys']]))
        for k in sorted(set(p['defines']) | set(q['defines'])):
            if p['defines'].get(k) != q['defines'].get(k): d.notes.append(f'{name}: {k} would be {q["defines"].get(k, "left out")} there, here it is {p["defines"].get(k, "left out")}')
        a = p[place]; here = {a} if isinstance(a, str) else set(a) if isinstance(a, list) else set(); f = o.facts['world'].f
        if here & {x.fs for x in f.draws} or isinstance(a, dict) and q.get(place) == a: continue
        if isinstance(q.get(place), str) and not isinstance(a, dict) and p['steps'][-1]['onto'] == q['steps'][-1]['onto']: p[place] = sorted({*here, q[place]}); d.notes.append(f'{name}: the place is another shader there, {q[place]}: both are named')
        else: d.notes.append(f'{name}: the place is not drawn there, so nothing would run. There it would be {"after" if "after" in q else "before"} {json.dumps(q.get("after") or q.get("before"))}')


def checks(parts: dict) -> list[dict]:
    """The pictures that prove or refute the draft, in the order to look at them"""
    more = lambda p: len(parts.get(p, [])) > 1
    return [{'name': 'distances', 'define': {'NXR_SL_SHOW': 4}, 'right': 'coloured bands that follow the ground and lie one metre apart, a character is one to two bands high; nothing moves when the camera only turns',
             'wrong': [*(['bands twice or half as wide: depth_range'] if more('depth_range') else []), 'bands ten or a hundred times too wide or narrow: unit', 'one flat colour, or bands that swim: camera, then distance', 'the game\'s own picture: the pass did not run. The log says which part was missing']},
            {'name': 'directions', 'define': {'NXR_SL_SHOW': 3}, 'right': 'level ground is one even green, walls red or blue by where they face, and the green stays while the camera turns and tilts',
             'wrong': ['noise, or colours that change while the camera turns: normals', 'the picture of something else: normals'] if more('normals') else ['noise: distances are wrong, go back to the first check']},
            {'name': 'shade', 'define': {'NXR_SL_SHOW': 1}, 'right': 'white, darker only in corners and under things; the sky and open ground stay white',
             'wrong': ['grey open ground: distances or directions', 'shade that sits beside things: place, or the world fills only a part of the picture']}]


# ---- saying it ----------------------------------------------------------------------------------
TITLES = {'place': 'where it goes', 'scene': 'the picture', 'distance': 'distances', 'depth_range': 'depth runs', 'camera': 'the camera', 'normals': 'directions', 'colour': 'surface colours', 'unit': 'length'}


def tell(d: Draft, game: str = '<game>') -> list[str]:
    w = d.facts['world']; out = [f'3D picture  {w.view[2]}x{w.view[3]}, {len(w.solids)} solid draws, ' + ('surfaces are kept and lit afterwards' if w.lights else 'lit while it is drawn'), '']
    for p in PARTS:
        if not d.parts.get(p): continue
        o = d.parts[p][0]; out += [f'{TITLES[p]:<16}{o.said}', f'{"":<16}{o.sure}: {o.why}']
        out += [f'{"":<16}or {p}={i}: {a.said} ({a.why})' for i, a in enumerate(d.parts[p][1:5], 2)]
    if d.notes: out += ['', *(f'note        {n}' for n in d.notes)]
    out += ['', 'Prove it before you judge a picture, in this order:']
    for i, c in enumerate(d.checks, 1):
        out += [f'{i}. {c["name"]}: compare --game {game} --a stock --b stock+soft_light ' + ' '.join(f'--define-b soft_light:{k}={v}' for k, v in c['define'].items()), f'   right: {c["right"]}', *(f'   {x}' for x in c['wrong'])]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('log', type=Path); ap.add_argument('--also', type=Path, action='append', default=[], metavar='LOG', help='a full dump of another place'); ap.add_argument('--blocks', type=Path); ap.add_argument('--pictures', type=Path)
    ap.add_argument('--pick', action='append', default=[], metavar='PART=N'); ap.add_argument('--json', action='store_true', help='print only the passes.json')
    a = ap.parse_args(argv)
    try: d = draft(a.log, a.blocks, a.pictures, read_picks(a.pick)); join(d, [(str(x), draft(x, a.blocks)) for x in a.also])
    except NoDraft as e: print(f'draft-light: {e}', file=sys.stderr); return 1
    print(json.dumps(d.doc, indent=1) if a.json else '\n'.join([*tell(d), '', json.dumps(d.doc, indent=1)])); return 0


def read_picks(texts) -> dict:
    out = {}
    for t in texts:
        p, _, n = t.partition('=')
        if p not in PARTS or not n.isdigit(): raise NoDraft(f'--pick {t}: say it as <part>=<number>, with one of {", ".join(PARTS)}')
        out[p] = int(n)
    return out


if __name__ == '__main__':
    sys.exit(main())
