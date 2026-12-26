"""Read and edit AAMP files: the light, shadow, fog, bloom and depth-of-field settings of Nintendo's own engine.

    python3 -m core.assets.aamp show <file> [--names <binary>] [--grep <text>]
    python3 -m core.assets.aamp set <file> <output> <path>=<value> ... [--names <binary>]

A file holds lists of objects of values, and every name in it is a CRC-32. `--names` takes a program (the game's unpacked
`main`): its strings give most names back; the rest stay as hashes, which work as names too. A vector is written as
`1.0,0.5,0`. Edits are made in place, so the file keeps its size.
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
        try: self._list(0x30 + root, '')
        except (struct.error, IndexError) as e: raise FormatError(f'broken AAMP: {e}') from None

    def _name(self, h: int) -> str: return self.names.get(h, f'{h:08x}')

    def _put(self, path: str, item):
        p, n = path, 1
        while p in self.values: n += 1; p = f'{path}#{n}'
        self.values[p] = item

    def _list(self, o: int, path: str, depth=0):
        if depth > 16: raise FormatError('lists nested too deep')
        _, lo, ln, oo, on = struct.unpack_from('<I4H', self.data, o)
        for i in range(on):
            at = o + oo * 4 + i * 8; h, po, pn = struct.unpack_from('<I2H', self.data, at)
            for k in range(pn):
                pa = at + po * 4 + k * 8; ph, w = struct.unpack_from('<2I', self.data, pa)
                kind, d = w >> 24, pa + (w & 0xffffff) * 4
                self._put(f'{path}{self._name(h)}/{self._name(ph)}', (kind, self._value(kind, d), d))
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

    def set(self, path: str, value):
        if path not in self.values: raise KeyError(f'no value {path!r} in this file')
        kind, old, d = self.values[path]
        if kind == BOOL: struct.pack_into('<I', self.data, d, value if isinstance(value, bool) else str(value).lower() in ('1', 'true', 'yes', 'on'))
        elif kind in (INT, U32): struct.pack_into('<i' if kind == INT else '<I', self.data, d, int(str(value), 0))
        elif kind in FLOATS:
            v = [float(x) for x in (value.split(',') if isinstance(value, str) else value if isinstance(value, (tuple, list)) else [value])]
            if len(v) != FLOATS[kind]: raise FormatError(f'{path} takes {FLOATS[kind]} numbers, not {len(v)}')
            struct.pack_into(f'<{len(v)}f', self.data, d, *v)
        elif STRINGS.get(kind):
            b = str(value).encode()
            if len(b) > len(str(old).encode()): raise FormatError(f'{path}: a new text cannot be longer than the old one')
            self.data[d:d + len(str(old).encode())] = b.ljust(len(str(old).encode()), b'\0')
        else: raise FormatError(f'{path}: a value of type {kind} cannot be edited here')
        self.values[path] = (kind, self._value(kind, d), d)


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
