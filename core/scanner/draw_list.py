"""One dumped frame as a plain list of draws, the same for a game on NVN and one on Vulkan. core/scanner/draft_light.py reads it.

The dump is what `passdump 1` writes into a run's log: `nxremix.py dump`, or DM_CTL by hand. An NVN run needs DM_NVN_PASSDUMP_ALL=1 from its start.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

DEPTH, HDR, COLOUR, FAR, OTHER = 'depth', 'hdr', 'colour', 'far', 'other'          # what a texture can hold, by its format alone
METAL = {**dict.fromkeys((250, 252, 255, 260), DEPTH), **dict.fromkeys((92, 93, 115), HDR), **dict.fromkeys((70, 71, 80, 81, 90, 94), COLOUR), **dict.fromkeys((25, 55), FAR)}
VULKAN = {**dict.fromkeys(range(124, 131), DEPTH), **dict.fromkeys((97, 122, 123), HDR), **dict.fromkeys((37, 43, 44, 50, 51, 57, 58, 64), COLOUR), **dict.fromkeys((76, 100), FAR)}
PLAIN8 = {('metal', f) for f in (70, 71, 80, 81)} | {('vulkan', f) for f in (37, 43, 44, 50, 51, 57)}      # eight bits a channel


@dataclass(frozen=True)
class Tex:
    id: str
    api: str
    fmt: int
    w: int
    h: int
    n: int = 1

    @property
    def kind(self): return (METAL if self.api == 'metal' else VULKAN).get(self.fmt, OTHER)
    @property
    def size(self): return self.w, self.h
    @property
    def plain(self): return (self.api, self.fmt) in PLAIN8


@dataclass
class Draw:
    fs: str
    vs: str
    at: int                                         # the pass it belongs to
    n: int = 0                                      # vertices
    test: bool | None = None                        # depth test, depth write, blending. None: the dump does not say
    write: bool | None = None
    blend: bool | None = None
    view: tuple | None = None                       # x, y, width, height
    range: tuple = (0.0, 1.0)                       # the viewport's near and far depth
    tex: dict = field(default_factory=dict)         # {slot: Tex}, of the fragment shader
    blocks: dict = field(default_factory=dict)      # {(stage, slot): (size, file name or None)}, stage `pixel` or `vertex`
    data: dict = field(default_factory=dict)        # {(stage, slot): bytes} where the log itself has the numbers


@dataclass
class Pass:
    colours: list = field(default_factory=list)
    depth: Tex | None = None


class Frame:
    """`passes` {id: Pass}, `draws` in order, `copies` [(place in draws, from, to)], `api` metal (NVN) or vulkan"""
    def __init__(self, log: Path):
        self.passes, self.draws, self.copies, self.api, self.full = {}, [], [], 'metal', True
        with open(log, errors='replace') as f: lines = [l for l in f if l.startswith('[pass] F')]
        frames = list(dict.fromkeys(m[1] for l in lines if (m := re.match(r'\[pass\] F(\d+) P ', l))))
        if not frames: return
        most = max(frames, key=lambda n: sum(l.startswith(f'[pass] F{n} ') for l in lines)) if len(frames) > 1 else frames[0]
        head = f'[pass] F{most} '; self.no = most; lines = [l[len(head):].rstrip('\n') for l in lines if l.startswith(head)]
        if any(l.startswith('D ') and ' fs ' in l for l in lines): self.api = 'vulkan'; self._vulkan(lines)
        else: self._nvn(lines)

    def _nvn(self, lines):
        key, tex, blocks, last, told = {}, {}, {}, None, 0
        for l in lines:
            c = l[0]
            if c == 'P' and (m := _P.match(l)):
                p = self.passes.setdefault(int(m[1]), Pass()); t = Tex(m[3], 'metal', int(m[4]), int(m[5]), int(m[6]))
                if m[2] == 'd': p.depth = t
                elif all(x.id != t.id for x in p.colours): p.colours.append(t)
            elif c == 'j' and (m := _J.match(l)):
                last = Draw(m[3], m[2], int(m[1]), int(m[4] or 0)); self.draws.append(last)
                self.passes.setdefault(last.at, Pass()); last.tex, last.blocks = tex.get(last.fs, {}), {**blocks.get(('vertex', last.vs), {}), **blocks.get(('pixel', last.fs), {})}
            elif c == 'K' and (m := _K.match(l)):
                st = 'pixel' if m[1] == '1' else 'vertex'; key[st] = m[2]; blocks[st, m[2]] = {}
                if st == 'pixel': tex[m[2]] = {}
                if last and m[2] == (last.fs if st == 'pixel' else last.vs):
                    if st == 'pixel': last.tex = tex[m[2]]; told += 1
                    last.blocks = {k: v for k, v in last.blocks.items() if k[0] != st}
            elif c == 'B' and (m := _BT.match(l)):
                if m[1] == '1' and 'pixel' in key: tex[key['pixel']][int(m[2])] = Tex(m[3], 'metal', int(m[4]), int(m[5]), int(m[6]), max(int(m[7]), int(m[8])))
            elif c == 'B' and (m := _BC.match(l)):
                st = 'pixel' if m[2] == '1' else 'vertex'
                if st in key:
                    v = (int(m[5]), f'F{self.no}_p{m[1]}_st{m[2]}_cb{m[3]}_{m[4]}.bin'); blocks[st, key[st]][st, int(m[3])] = v
                    if last and key[st] == (last.fs if st == 'pixel' else last.vs): last.blocks[st, int(m[3])] = v
            elif c in 'dD' and last and (m := _S.search(l)):
                last.blend, last.test, last.write = int(m[1], 16) != 0, m[2] == '1', m[3] == '1'
                if v := _V.search(l): last.view = tuple(int(x) for x in v.groups()[:4])
                if v := _R.search(l): last.range = (float(v[1]), float(v[2]))
            elif c in 'tT' and (m := _C.match(l)): self.copies.append((len(self.draws), m[1], m[2]))
        for d in self.draws:
            if d.view is None and (p := self.passes[d.at]) and (t := (p.colours or [p.depth])[0]): d.view = (0, 0, t.w, t.h)
        seen = {d.fs for d in self.draws if d.fs != '-'}; self.full = len([k for k in seen if k in tex]) >= 0.6 * len(seen)

    def _vulkan(self, lines):
        ids, last, rows = {}, None, {}
        def tex(s):
            m = _VT.search(s); return m and Tex(m[1], 'vulkan', int(m[5]), int(m[2]), int(m[3]), 6 if ' cube' in m[4] else 2 if ' array' in m[4] else 1)
        for l in lines:
            if l.startswith('P '):
                p = self.passes.setdefault(int(l.split()[1]), Pass())
                for part in l.split(' | ')[1:]:
                    name, _, rest = part.partition(' '); t = tex(rest)
                    if t and name == 'depth': p.depth = t
                    elif t and all(x.id != t.id for x in p.colours): p.colours.append(t)
            elif m := _VD.match(l):
                last = Draw(m[2], m[3], int(m[1]), int(m[4]), m[5] == '1', m[6] == '1', m[7] == 'blended', tuple(round(float(x)) for x in m.groups()[7:11]), (float(m[12]), float(m[13])))
                self.passes.setdefault(last.at, Pass()); self.draws.append(last)
            elif last and (m := _VB.match(l)):
                st = 'pixel' if m[1] == 'fs' else 'vertex'; last.blocks[st, m[2]] = (int(m[3]), f'F{self.no}_p{last.at}_{m[1]}_{last.fs if m[1] == "fs" else last.vs}_cb{m[2]}.bin')
            elif last and (m := _VR.match(l)):
                k = ('pixel' if m[1] == 'fs' else 'vertex', m[2]); was = last.data.get(k, b'')
                if len(was) == int(m[3]): last.data[k] = was + struct.pack('<4f', *(float(x) for x in m[4].split()))
            elif last and l.startswith('  fs tex ') and (t := tex(l)): last.tex[l.split()[2]] = t

    def onto(self, d: Draw) -> Tex | None:
        c = self.passes[d.at].colours; return c[0] if c else None

    def read(self, d: Draw, k: tuple, folder: Path | None) -> bytes | None:
        """The numbers of block `k` as this draw had them, from the folder of blocks or the log"""
        size, name = d.blocks.get(k, (0, None)); f = folder / name if folder and name else None
        return f.read_bytes() if f and f.is_file() else d.data.get(k)


_P = re.compile(r'P (\d+) (c\d|d) ser=(\d+) fmt=(\d+) (\d+)x(\d+)')
_J = re.compile(r'j (\d+) draw-entry vs=(\w+?|-)(?:_b)? fs=(\w+?|-)(?:_b)? .*?(?:count|n)=(\d+)')
_K = re.compile(r'K \d+ st(\d) key=(\w+?)(?:_b)? nb=')
_BT = re.compile(r'B \d+ st(\d) tex reg(\d+) tid=\d+ real ser=(\d+) fmt=(\d+) (\d+)x(\d+)x(\d+).*? array=(\d+)')
_BC = re.compile(r'B (\d+) st(\d) cb reg(\d+) addr=0x([0-9a-f]+) size=(\d+)')
_S = re.compile(r' blend=(0x[0-9a-f]+|\d+) .*?dt=(\d) dw=(\d)')
_V = re.compile(r' vp=(-?\d+),(-?\d+),(-?\d+),(-?\d+)')
_R = re.compile(r' dr=([-\d.e]+),([-\d.e]+)')
_C = re.compile(r't src=(\d+) lv0 .*?dst=(\d+) lv0 ')
_VT = re.compile(r'(0x[0-9a-f]+) (\d+)x(\d+)((?: array| cube)*) VkFormat (-?\d+) ')
_VD = re.compile(r'D (\d+) fs (\w+) vs (\w+), (\d+) vertices x\d+, depth test (\d) write (\d), (\w+), viewport ([-\d.e]+),([-\d.e]+) ([-\d.e]+)x([-\d.e]+) depth ([-\d.e]+)\.\.([-\d.e]+)')
_VB = re.compile(r'  (vs|fs) cb (\S+), (\d+) bytes')
_VR = re.compile(r'  (vs|fs) cb (\S+) \+(\d+): (.+)')
