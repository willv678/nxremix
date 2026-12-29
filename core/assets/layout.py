"""Menus and HUD for another screen shape: Nintendo's layout files (`.bflyt`, `.bflan`), which most first-party games ship.

A game draws its menus in a space of its own, 1920 x 1080 or 1280 x 720. On a 16:10 screen that space is taller, and what was
placed for 16:9 stands off the edges with bare strips above and below. `reshape` goes through every screen's panes:

- a group that lies on one side of the middle and reaches the edge zone moves out with that edge, as one piece;
- a pane as large as the screen grows to the new one: a copy of the picture or a clip in height, artwork evenly;
- a full-width or full-height frame grows by as much at both ends;
- everything else stays. The slide-in animations of what moved follow.

Only numbers change, in place, so every file keeps its size and no code of the game is touched.

    python3 -m core.assets.layout <archive.blarc.zs> --shape 1.6 [--dic ZsDic.pack.zs] [--out <folder>] [--show <layout>]
"""
from __future__ import annotations
import argparse, struct, sys
from dataclasses import dataclass, field
from pathlib import Path
from core.assets.byml import FormatError, Sarc, Zstd

PANES = {'pan1', 'pic1', 'txt1', 'wnd1', 'prt1', 'bnd1', 'cpt1', 'ali1', 'scr1'}
DRAWN = {'pic1', 'txt1', 'wnd1', 'scr1'}
EDGE = 0.74                    # of the half height: from here on a group belongs to the edge
Y, SIZE_X, SIZE_Y = 1, 8, 9    # what an animation curve drives


@dataclass(eq=False)
class Pane:
    kind: str; name: str; at: int; origin: int
    x: float; y: float; turn: tuple; sx: float; sy: float; w: float; h: float
    part: str = ''; kids: list = field(default_factory=list)


def sections(data: bytes, magic: bytes):
    if data[:4] != magic or data[4:6] != b'\xff\xfe': raise FormatError(f'not a little-endian {magic.decode()} file')
    o = struct.unpack_from('<H', data, 6)[0]
    for _ in range(struct.unpack_from('<H', data, 0x10)[0]):
        n = struct.unpack_from('<I', data, o + 4)[0]
        if n < 8 or o + n > len(data): raise FormatError('a section leaves the file')
        yield data[o:o + 4].decode('ascii', 'replace'), o, n
        o += n


def word(data: bytes, o: int, most: int) -> str: return bytes(data[o:o + most]).split(b'\0')[0].decode('utf-8', 'replace')


def read(data: bytes) -> Pane | None:
    """The root pane of a layout file, with everything below it"""
    root = last = None; stack = []
    for kind, o, n in sections(data, b'FLYT'):
        if kind == 'pas1': stack.append(last)
        elif kind == 'pae1': stack.pop()
        elif kind in PANES:
            x, y, _, *turn, sx, sy, w, h = struct.unpack_from('<10f', data, o + 44)
            last = Pane(kind, word(data, o + 12, 24), o, data[o + 9], x, y, tuple(turn), sx, sy, w, h)
            if kind == 'prt1': last.part = word(data, o + 96 + 40 * struct.unpack_from('<I', data, o + 84)[0], 64)
            if stack: stack[-1].kids.append(last)
            else: root = root or last
    return root


def curves(data: bytes):
    """(pane name, what it drives, [offsets of the values]) of each placing curve in an animation file"""
    for kind, o, n in sections(data, b'FLAN'):
        if kind != 'pai1': continue
        count, first = struct.unpack_from('<HI', data, o + 14)
        for i in range(count):
            e = o + struct.unpack_from('<I', data, o + first + 4 * i)[0]
            if data[e + 29]: continue                                   # a material, not a pane
            for t in range(data[e + 28]):
                g = e + struct.unpack_from('<I', data, e + 32 + 4 * t)[0]
                if data[g:g + 4] != b'FLPA': continue
                for c in range(data[g + 4]):
                    k = g + struct.unpack_from('<I', data, g + 8 + 4 * c)[0]
                    keys, at = struct.unpack_from('<H', data, k + 4)[0], k + struct.unpack_from('<I', data, k + 8)[0]
                    if data[k + 2] != 2: raise FormatError('a placing curve of an unknown kind')
                    yield word(data, e, 28), data[k + 1], [at + 12 * j + 4 for j in range(keys)]


class Reshape:
    """What to change in a set of layouts for a screen of `shape` (width over height). `edits`: (layout, pane) -> (move up, taller, wider)"""

    def __init__(self, layouts: dict[str, bytes], shape: float, leave=(), also=()):
        """`leave`: layouts whose inside stays (a map that scrolls), or a `layout/pane` that belongs to the middle; `also`: `layout/pane` that belong to an edge though they
        stand nearer the middle, or `animation/pane` for one that an animation carries there. `near` lists the candidates for it"""
        self.data, self.leave, self.also, self.near = layouts, set(leave), set(also), {}
        self.root = {n: r for n, d in layouts.items() if (r := read(d))}
        self.w, self.h = next(iter(self.root.values())).w, next(iter(self.root.values())).h
        self.k = self.w / self.h / shape; self.d = self.h * (self.k - 1) / 2
        self.wish: dict[tuple, dict] = {}; self.panes = {}; self.boxes = {}
        used = {p.part for r in self.root.values() for p in self.walk(r) if p.part}
        self.screens = [n for n in self.root if n not in used]
        for n in self.screens:
            if n not in self.leave: self.visit(n, self.root[n], (0, 0, 1, 1), n, 0, True)
        # a layout used inside several screens changes only when they all want the same
        self.edits = {k: next(iter(set(v.values()))) for k, v in self.wish.items() if len(set(v.values())) == 1 and any(next(iter(v.values())))}
        self.split = {k: v for k, v in self.wish.items() if len(set(v.values())) > 1}

    def torn(self):
        """Numbered neighbours (`N_Btn_00`, `N_Btn_01`...) of which only some move: often one row that has to stay together"""
        for f, r in self.root.items():
            for p in self.walk(r):
                rows = {}
                for c in p.kids: rows.setdefault((c.name.rstrip('0123456789'), c.kind), []).append((c, self.edits.get((f, c.at), (0, 0, 0))[0]))
                for (n, _), v in rows.items():
                    if len({m for _, m in v}) > 1: yield f, p.name, [(c.name, m) for c, m in v]

    def walk(self, p):
        yield p
        for c in p.kids: yield from self.walk(c)

    def inside(self, f, p):
        """The panes right below `p`, with the layout each one is in"""
        out = [(f, c) for c in p.kids]
        if p.part in self.root and p.part not in self.leave: out += [(p.part, self.root[p.part])]
        return out

    def place(self, p, q, box):
        """Where `p` lies on the screen: x, y, scale x, scale y; `box` = its parent's size"""
        x, y, sx, sy = q; a, b = p.origin >> 4 & 3, p.origin >> 6 & 3
        px, py = p.x + (0, -box[0] / 2, box[0] / 2, 0)[a], p.y + (0, box[1] / 2, -box[1] / 2, 0)[b]
        return x + px * sx, y + py * sy, sx * p.sx, sy * p.sy

    def rect(self, p, at):
        x, y, sx, sy = at; w, h = abs(p.w * sx), abs(p.h * sy); a, b = p.origin & 3, p.origin >> 2 & 3
        x0, y0 = x - w * (.5, 0, 1, .5)[a], y - h * (.5, 1, 0, .5)[b]
        return x0, y0, x0 + w, y0 + h

    def bounds(self, f, p, at, depth=0):
        """The lowest and highest point drawn by `p` and all below it, or None"""
        # an empty pane of some size copies what lies under it (a list's faded ends)
        got = [self.rect(p, at)[1::2]] if (p.kind in DRAWN and p.w * p.h) or (p.kind == 'pan1' and p.w > 64 and p.h > 60 and not p.kids) else []
        if p.kind != 'scr1' and depth < 24:
            for g, c in self.inside(f, p):
                b = self.bounds(g, c, self.place(c, at, (p.w, p.h)), depth + 1)
                if b: got.append(b)
        return (min(b[0] for b in got), max(b[1] for b in got)) if got else None

    def want(self, f, p, screen, move=0., taller=0., wider=0.):
        self.wish.setdefault((f, p.at), {})[screen] = (round(move, 4), round(taller, 4), round(wider, 4)); self.panes[f, p.at] = p

    def visit(self, f, p, at, screen, depth, top=False):
        if top or p is self.root[f]: return self.below(f, p, at, screen, depth)      # a layout's root, on the screen or in a part, is a frame of reference
        x0, y0, x1, y1 = self.rect(p, at); w, h = x1 - x0, y1 - y0; sy = at[3] or 1
        edge = EDGE * self.h / 2; both = y0 <= -edge and y1 >= edge and h < self.h * 1.3 and w < self.w * 1.6
        if both and p.kind not in ('txt1', 'prt1', 'ali1') and (h >= self.h * .98 or p.kind != 'pic1'):
            art = p.kind == 'pic1' and h >= self.h * .98 and w >= self.w * .98 and 'Cap' not in p.name
            if art: self.want(f, p, screen, 0, p.h * (self.k - 1), p.w * (self.k - 1))
            else: self.want(f, p, screen, 0, 2 * self.d / sy)
            if p.kids: self.below(f, p, at, screen, depth, 2 * self.d / sy)
            return
        b = self.bounds(f, p, at)
        if not b or f'{f}/{p.name}' in self.leave: return self.want(f, p, screen)
        up = (at[3] / p.sy if p.sy else 1) or 1
        if f'{f}/{p.name}' in self.also: return self.want(f, p, screen, (self.d if b[0] + b[1] > 0 else -self.d) / up)
        one = b[0] > 0 or b[1] < 0
        if one and max(abs(b[0]), abs(b[1])) < edge * .999 and max(abs(b[0]), abs(b[1])) > self.h / 5: self.near[f, p.at] = (p, b)
        if one and max(abs(b[0]), abs(b[1])) >= edge: return self.want(f, p, screen, (self.d if b[0] > 0 else -self.d) / up)
        flush = (abs(y1 - self.h / 2) < 2) - (abs(y0 + self.h / 2) < 2)          # artwork drawn against one edge of the screen
        if flush and p.kind in ('pic1', 'wnd1') and not p.kids: return self.want(f, p, screen, flush * self.d / up)
        self.want(f, p, screen); self.below(f, p, at, screen, depth)

    def below(self, f, p, at, screen, depth, grown=0.):
        if depth > 24 or any(abs(a % 360) > .01 for a in p.turn): return    # what is turned stays with its group
        rows = {}                                                          # numbered parts are one row or column: all of them move, or none
        for c in p.kids:
            if c.kind == 'prt1' and (b := self.bounds(f, c, self.place(c, at, (p.w, p.h)))): rows.setdefault((c.name.rstrip('0123456789'), c.part), []).append((c.at, b))
        edge = EDGE * self.h / 2; still = set()
        for v in rows.values():
            out = [(b[0] > 0) - (b[1] < 0) if (b[0] > 0 or b[1] < 0) and max(abs(b[0]), abs(b[1])) >= edge else 0 for _, b in v]
            if len(set(out)) > 1: still |= {a for a, _ in v}
        for g, c in self.inside(f, p):
            if g == f and c.at in still: self.want(f, c, screen); continue
            held = c.origin >> 6 & 3                                       # hangs from its parent's edge: moves with it
            if grown and held in (1, 2): self.want(g, c, screen); continue
            self.visit(g, c, self.place(c, at, (p.w, p.h)), screen, depth + 1)

    def layout(self, name: str) -> bytes:
        d = bytearray(self.data[name]); at = self.root[name].at if name in self.root else 0
        # the space itself: the size in the file's header, which the game's menu camera and backdrop copies follow, and the root's
        for kind, o, _ in sections(self.data[name], b'FLYT'):
            if kind == 'lyt1': struct.pack_into('<f', d, o + 16, struct.unpack_from('<f', d, o + 16)[0] * self.k)
        if at: struct.pack_into('<f', d, at + 80, struct.unpack_from('<f', d, at + 80)[0] * self.k)
        for (f, at), (move, taller, wider) in self.edits.items():
            if f != name: continue
            for o, v in ((at + 48, move), (at + 80, taller), (at + 76, wider)):
                if v: struct.pack_into('<f', d, o, struct.unpack_from('<f', d, o)[0] + v)
            if taller and self.panes[f, at].kind == 'wnd1': self.frame(d, at, self.panes[f, at].h, taller)
        return bytes(d)

    @staticmethod
    def frame(d: bytearray, at: int, h: float, taller: float):
        """A window's borders have sizes of their own: some hold one piece as tall as the window, some two of half its height"""
        top, bottom = struct.unpack_from('<2H', d, at + 96); t = round(taller)
        if round(h) in (top, bottom): top += t * (top == round(h)); bottom += t * (bottom == round(h))
        elif top + bottom == round(h): top, bottom = top + t // 2, bottom + t - t // 2
        struct.pack_into('<2H', d, at + 96, top, bottom)

    def animation(self, name: str, anim: str, data: bytes) -> bytes:
        """An animation of layout `name`: the curves that drive a changed pane follow it"""
        mine = {self.panes[k].name: (v, self.panes[k]) for k, v in self.edits.items() if k[0] == name}; d = bytearray(data)
        for pane, what, at in curves(data):
            (move, taller, wider), p = mine.get(pane, ((0, 0, 0), None))
            for o in at:
                x = struct.unpack_from('<f', d, o)[0]
                if what == Y: v = move or (f'{anim}/{pane}' in self.also and abs(x) > self.h / 5 and (self.d if x > 0 else -self.d))
                # a size only where it is the full one: the same pane may be drawn small too (a map as the HUD's minimap)
                elif what in (SIZE_X, SIZE_Y): v = {SIZE_X: wider, SIZE_Y: taller}[what] if p and abs(x) >= .74 * (p.w if what == SIZE_X else p.h) else 0
                else: v = 0
                if v: struct.pack_into('<f', d, o, x + v)
        return bytes(d)


def owner(anim: str, layouts) -> str | None:
    """The layout an animation file belongs to: `AppMap_00_In.bflan` -> `AppMap_00`"""
    n = Path(anim).stem
    while n and n not in layouts: n = n.rpartition('_')[0]
    return n or None


def reshape(packs: dict[str, bytes], shape: float, z: Zstd, leave=(), also=()) -> tuple[dict[str, bytes], Reshape]:
    """The layout archives {path: file} for a screen of `shape`. They are read together: one may use the parts of another"""
    plain = {p: Sarc(z.open(d)) for p, d in packs.items()}; files = {p: s.files() for p, s in plain.items()}; layouts = {}
    for p, fs in files.items():
        for n, d in fs.items():
            if n.endswith('.bflyt'):
                if layouts.setdefault(Path(n).stem, d) != d: raise FormatError(f'{Path(n).stem}: two different layouts of one name')
    r = Reshape(layouts, shape, leave, also); out = {}
    for p, fs in files.items():
        for n, d in fs.items():
            if n.endswith('.bflyt'): new = r.layout(Path(n).stem)
            elif n.endswith('.bflan') and (o := owner(n, layouts)): new = r.animation(o, Path(n).stem, d)
            else: continue
            if new != d: plain[p].put(n, new)
        out[p] = z.close(bytes(plain[p].data), packs[p])
    return out, r


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('archive', nargs='+'); ap.add_argument('--shape', type=float, default=1.6, help='width over height of the screen'); ap.add_argument('--dic'); ap.add_argument('--out'); ap.add_argument('--show', help='only this layout')
    a = ap.parse_args(argv); z = Zstd(Path(a.dic).read_bytes() if a.dic else None)
    out, r = reshape({p: Path(p).read_bytes() for p in a.archive}, a.shape, z)
    for (f, at), (move, taller, wider) in sorted(r.edits.items()):
        if not a.show or a.show == f: print(f'{f:28} {r.panes[f, at].kind[:3]} {r.panes[f, at].name:26}' + (f' moves {move:+.0f}' if move else '') + (f' taller {taller:+.0f}' if taller else '') + (f' wider {wider:+.0f}' if wider else ''))
    for (f, at), v in sorted(r.split.items()): print(f'{f:28} {r.panes[f, at].name:26} left alone: {len(v)} screens want different things')
    if a.out:
        for p, d in out.items(): t = Path(a.out) / Path(p).name; t.parent.mkdir(parents=True, exist_ok=True); t.write_bytes(d)
    return 0


if __name__ == '__main__': sys.exit(main())
