"""Read and edit AAMP files: the light, shadow, fog, bloom and depth-of-field settings of Nintendo's own engine.

    python3 -m core.assets.aamp show <file> [--names <binary>] [--grep <text>]
    python3 -m core.assets.aamp set <file> <output> <path>=<value> ... [--names <binary>]

A file holds lists of objects of values, and every name in it is a CRC-32. `--names` takes a program (the game's unpacked
`main`): its strings give most names back; the rest stay as hashes, which work as names too. A vector is written as
`1.0,0.5,0`. Equal values are stored once and shared, even between things that have nothing to do with each other. An edit
is made in place when nothing else reads those bytes; else the value goes into room nothing uses any more, where the same bytes already stand, or to the end of the file.
"""
from __future__ import annotations
import argparse, re, struct, sys, zlib
from pathlib import Path

BOOL, FLOAT, INT, U32 = 0, 1, 2, 17
FLOATS = {1: 1, 3: 2, 4: 3, 5: 4, 6: 4, 16: 4}               # value, vectors, colour, quaternion
CURVES = {9: 1, 10: 2, 11: 3, 12: 4}                         # each curve: two u32 and 30 floats
STRINGS = {7: 32, 8: 64, 15: 256, 20: 0}                     # room for the text; 0: a shared string, not edited here


class FormatError(ValueError): pass


def crc(name: str) -> int: return zlib.crc32(name.encode())


def names_from(data: bytes) -> dict[int, str]:
    """CRC-32 -> name for every identifier in a program. A `%d` in a name stands for the numbers 0 to 63"""
    out = {}
    for m in re.finditer(rb'[A-Za-z_][A-Za-z0-9_%\-]{1,63}(?=\x00)', data):
        s = m.group().decode()
        for t in ([s % i for i in range(64)] if s.count('%') == 1 and re.search(r'%0?\d?d', s) else [s]): out.setdefault(crc(t), t)
    return out


class Aamp:
    def __init__(self, data: bytes, names: dict[int, str] | None = None):
        self.data = bytearray(data); self.names = names or {}
        if len(data) < 0x34 or data[:4] != b'AAMP': raise FormatError('not an AAMP file')
        ver, _, size, _, root = struct.unpack_from('<5I', data, 4)
        if ver != 2: raise FormatError(f'AAMP version {ver}, only 2 is known')
        if size > len(data): raise FormatError('the file is cut short')
        self.values: dict[str, tuple[int, object, int]] = {}     # path -> kind, value, place in the file
        self.entry: dict[str, int] = {}                          # path -> where the file says where the value is
        try: self._list(0x30 + root, '')
        except (struct.error, IndexError) as e: raise FormatError(f'broken AAMP: {e}') from None

    def _name(self, h: int) -> str: return self.names.get(h, f'{h:08x}')

    def _put(self, path: str, item, entry: int):
        p, n = path, 1
        while p in self.values: n += 1; p = f'{path}#{n}'
        self.values[p] = item; self.entry[p] = entry

    @staticmethod
    def _size(kind: int, value) -> int:
        if kind in FLOATS: return 4 * FLOATS[kind]
        if kind in CURVES: return 128 * CURVES[kind]
        if kind in STRINGS: return STRINGS[kind] or len(str(value).encode()) + 1
        return 4

    def write(self, new: dict[str, bytes]):
        """Values in their raw form, {path: bytes}, all at once. Equal values are stored once, so a value may only be written over
        when nothing else reads those bytes. The new values take the room that the old ones leave; if that is not enough, they
        also share equal bytes that stand elsewhere, and what is left goes to the end of the file"""
        new = {p: r for p, r in new.items() if bytes(self.data[self.values[p][2]:self.values[p][2] + len(r)]) != r}
        kept, freed = set(), set()
        for p, (k, v, d) in self.values.items(): (freed if p in new else kept).update(range(d // 4, (d + self._size(k, v) + 3) // 4))
        def place(share: bool):
            data, used, free, at = bytearray(self.data), set(kept), sorted(freed - kept), {}
            for raw in sorted(set(new.values()), key=lambda r: (-len(r), r)):
                n = len(raw) // 4; d = data.find(raw) if share else -1
                while d >= 0 and (d % 4 or not used.issuperset(range(d // 4, d // 4 + n))): d = data.find(raw, d + 1)
                if d < 0:
                    have = set(free); w = next((w for w in free if have.issuperset(range(w, w + n))), None)
                    if w is None: data += bytes(-len(data) % 4); d = len(data); data += raw
                    else: d = w * 4; data[d:d + len(raw)] = raw; free = [x for x in free if not w <= x < w + n]
                    used.update(range(d // 4, d // 4 + n))
                at[raw] = d
            return data, at
        data, at = place(False)
        if len(data) > len(self.data): data, at = place(True)
        self.data = data
        struct.pack_into('<I', self.data, 0xc, max(len(self.data), struct.unpack_from('<I', self.data, 0xc)[0]))
        for p, raw in new.items():
            kind, e, d = self.values[p][0], self.entry[p], at[raw]
            if not 0 <= (d - e) // 4 <= 0xffffff or (d - e) % 4: raise FormatError(f'{p}: no room for a place of its own')
            struct.pack_into('<I', self.data, e + 4, kind << 24 | (d - e) // 4); self.values[p] = (kind, self._value(kind, d), d)

    def _list(self, o: int, path: str, depth=0):
        if depth > 16: raise FormatError('lists nested too deep')
        _, lo, ln, oo, on = struct.unpack_from('<I4H', self.data, o)
        for i in range(on):
            at = o + oo * 4 + i * 8; h, po, pn = struct.unpack_from('<I2H', self.data, at)
            for k in range(pn):
                pa = at + po * 4 + k * 8; ph, w = struct.unpack_from('<2I', self.data, pa)
                kind, d = w >> 24, pa + (w & 0xffffff) * 4
                self._put(f'{path}{self._name(h)}/{self._name(ph)}', (kind, self._value(kind, d), d), pa)
        for i in range(ln):
            at = o + lo * 4 + i * 12; self._list(at, f'{path}{self._name(struct.unpack_from("<I", self.data, at)[0])}/', depth + 1)

    def _value(self, kind: int, d: int):
        if kind == BOOL: return bool(struct.unpack_from('<I', self.data, d)[0])
        if kind == INT: return struct.unpack_from('<i', self.data, d)[0]
        if kind == U32: return struct.unpack_from('<I', self.data, d)[0]
        if kind in FLOATS:
            v = struct.unpack_from(f'<{FLOATS[kind]}f', self.data, d); return v[0] if kind == FLOAT else v
        if kind in CURVES: return tuple(struct.unpack_from('<2I30f', self.data, d + 128 * i) for i in range(CURVES[kind]))
        if kind in STRINGS: return bytes(self.data[d:self.data.index(0, d)]).decode('utf-8', 'replace')
        return None                                              # buffers: not read

    def raw(self, path: str, value) -> bytes:
        if path not in self.values: raise KeyError(f'no value {path!r} in this file')
        kind, old, _ = self.values[path]
        if kind == BOOL: return struct.pack('<I', value if isinstance(value, bool) else str(value).lower() in ('1', 'true', 'yes', 'on'))
        if kind in (INT, U32): return struct.pack('<i' if kind == INT else '<I', int(str(value), 0))
        if kind in FLOATS:
            v = [float(x) for x in (value.split(',') if isinstance(value, str) else value if isinstance(value, (tuple, list)) else [value])]
            if len(v) != FLOATS[kind]: raise FormatError(f'{path} takes {FLOATS[kind]} numbers, not {len(v)}')
            return struct.pack(f'<{len(v)}f', *v)
        raise FormatError(f'{path}: a value of type {kind} cannot be edited here')

    def set(self, path: str, value):
        kind, old, d = self.values.get(path, (None, None, 0))
        if not STRINGS.get(kind): self.write({path: self.raw(path, value)}); return
        a, b = str(old).encode(), str(value).encode()
        if len(b) > len(a): raise FormatError(f'{path}: a new text cannot be longer than the old one')
        if any(p != path and o < d + len(a) and d < o + self._size(k, x) for p, (k, x, o) in self.values.items()): raise FormatError(f'{path}: other values share this text')
        self.data[d:d + len(a)] = b.ljust(len(a), b'\0'); self.values[path] = (kind, self._value(kind, d), d)


def edit_groups(data: bytes, groups: list[str], rules: dict[str, str]) -> tuple[bytes, int]:
    """The file with `rules` ({value: rule}) applied in each of the named groups that has them, and in how many. A rule is the
    arithmetic of core/assets/byml.py `work_out`: x is the value as it is, another name a value of the same group. A part of a
    colour is called Name_R, _G, _B or _A. Every rule sees the values as they were"""
    from core.assets.byml import work_out
    words = set(re.findall(r'[A-Za-z]\w*', ' '.join([*rules, *rules.values()])))
    a = Aamp(data, {crc(w): w for g in (groups, words, {re.sub(r'_[RGBA]$', '', w) for w in words}) for w in g}); n = 0; out = {}
    for g in groups:
        was, whole = {}, {}
        for path, (kind, v, _) in a.values.items():
            head, _, name = path.rpartition('/')
            if head.rpartition('/')[2] != g: continue
            if isinstance(v, tuple) and kind not in CURVES: whole[name] = (path, list(v)); was.update({f'{name}_{c}': x for c, x in zip('RGBA', v)})
            elif type(v) in (int, float): whole[name] = (path, v); was[name] = v
        new = {k: work_out(r, was[k], was) for k, r in rules.items() if k in was}
        for k, v in new.items():
            if k in whole: whole[k] = (whole[k][0], v if isinstance(whole[k][1], float) else round(v)); out[whole[k][0]] = a.raw(*whole[k])
            else: whole[k[:-2]][1]['RGBA'.index(k[-1])] = v
        for name in {k[:-2] for k in new if k not in whole}: out[whole[name][0]] = a.raw(*whole[name])
        n += bool(new)
    a.write(out)
    return bytes(a.data), n


def show(v) -> str:
    if isinstance(v, float): return f'{v:.6g}'
    if isinstance(v, tuple) and v and isinstance(v[0], float): return ', '.join(f'{x:.6g}' for x in v)
    return repr(v)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('what', choices=('show', 'set')); ap.add_argument('file'); ap.add_argument('rest', nargs='*')
    ap.add_argument('--names'); ap.add_argument('--grep')
    a = ap.parse_args(argv)
    f = Aamp(Path(a.file).read_bytes(), names_from(Path(a.names).read_bytes()) if a.names else None)
    if a.what == 'show':
        for p, (_, v, _) in f.values.items():
            if not a.grep or a.grep.lower() in p.lower(): print(f'{p} = {show(v)}')
        return 0
    if len(a.rest) < 2: ap.error('set needs an output file and path=value')
    for s in a.rest[1:]: f.set(*s.split('=', 1))
    Path(a.rest[0]).parent.mkdir(parents=True, exist_ok=True); Path(a.rest[0]).write_bytes(f.data)
    return 0


if __name__ == '__main__': sys.exit(main())
