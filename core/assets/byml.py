"""Read and edit the settings files of Nintendo's own games: BYML values, inside SARC packs, inside zstd files with a shared
dictionary (Tears of the Kingdom's `.bgyml` / `.pack.zs`; Breath of the Wild's BYML and SARC are the same formats).

A game's draw distances, resolutions, light and grass are often plain numbers in these files. An edit here writes the new
number over the old one, so the file keeps its size and layout: the game reserves memory by size, and a file that grows can
crash it.

  python3 -m core.assets.byml ls    <file> [--dic ZsDic.pack.zs]                 a pack's members
  python3 -m core.assets.byml show  <file>[//<member>] [--dic ...] [--grep word]  every value with its path
  python3 -m core.assets.byml set   <file>[//<member>] <out file> path=value ... [--dic ...]

The output is for the user's own machine (a folder in DM_ROMFS_OVERLAY). Never put a game's file in the repository.
"""
from __future__ import annotations

import argparse
import ast
import operator
import re
import struct
import sys
from pathlib import Path

ZSTD_MAGIC = b'\x28\xb5\x2f\xfd'
STRING, BINARY, ARRAY, DICT, STRINGS = 0xa0, 0xa1, 0xc0, 0xc1, 0xc2
BOOL, INT, FLOAT, UINT, INT64, UINT64, DOUBLE, NULL = 0xd0, 0xd1, 0xd2, 0xd3, 0xd4, 0xd5, 0xd6, 0xff
HASH32, HASH64 = 0x20, 0x21
INLINE = {INT: 'i', FLOAT: 'f', UINT: 'I'}
WIDE = {INT64: 'q', UINT64: 'Q', DOUBLE: 'd'}


class FormatError(ValueError): pass


# ---- zstd with the game's dictionaries ----

class Zstd:
    """Opens and writes `.zs` files. `dic` is the game's ZsDic.pack.zs, itself a plain zstd SARC of dictionaries"""

    def __init__(self, dic: bytes | None = None):
        try: from compression import zstd as z                   # Python 3.14 and later
        except ImportError: z = None
        if not z:
            try: import zstandard
            except ImportError: raise RuntimeError('this needs Python 3.14, or the zstandard package: python3 -m pip install zstandard') from None
        self.new, self.z, self.dicts = bool(z), z or zstandard, {}
        if dic:
            for data in Sarc(self.open(dic)).files().values():
                d = self.z.ZstdDict(data) if self.new else self.z.ZstdCompressionDict(data)
                self.dicts[d.dict_id if self.new else d.dict_id()] = d

    def dict_of(self, data: bytes):
        want = self.z.get_frame_info(data).dictionary_id if self.new else self.z.get_frame_parameters(data).dict_id
        if want and want not in self.dicts: raise FormatError(f'this file needs zstd dictionary {want}: give the game\'s ZsDic.pack.zs with --dic')
        return self.dicts.get(want)

    def open(self, data: bytes) -> bytes:
        if data[:4] != ZSTD_MAGIC: return data
        d = self.dict_of(data)
        return self.z.ZstdDecompressor(zstd_dict=d).decompress(data) if self.new else self.z.ZstdDecompressor(dict_data=d).decompressobj().decompress(data)

    def close(self, data: bytes, like: bytes) -> bytes:
        """`data` packed the way `like` is: same dictionary, content size in the header; as it is when `like` was not packed"""
        if like[:4] != ZSTD_MAGIC: return data
        if self.new: d = self.dict_of(like); return self.z.compress(data, level=16, zstd_dict=d and d.as_digested_dict)
        return self.z.ZstdCompressor(level=16, dict_data=self.dict_of(like), write_content_size=True).compress(data)


# ---- SARC ----

class Sarc:
    def __init__(self, data: bytes):
        if data[:4] != b'SARC': raise FormatError(f'not a SARC pack (starts with {bytes(data[:4])!r})')
        self.data = bytearray(data)
        self.e = '<' if data[6:8] == b'\xff\xfe' else '>'
        self.head = struct.unpack_from(self.e + 'H', data, 4)[0]
        self.base = struct.unpack_from(self.e + 'I', data, 0xc)[0]
        fat, n = struct.unpack_from(self.e + 'HH', data, self.head + 4)
        nodes = self.head + fat
        names = nodes + 16 * n
        names += struct.unpack_from(self.e + 'H', data, names + 4)[0]
        self.where, self.node = {}, {}
        for i in range(n):
            h, attr, a, b = struct.unpack_from(self.e + 'IIII', data, nodes + 16 * i)
            if attr >> 24:
                o = names + 4 * (attr & 0xffff)
                name = data[o:data.index(b'\0', o)].decode('utf-8', 'replace')
            else: name = f'{h:08x}'
            if not 0 <= a <= b <= len(data) - self.base: raise FormatError(f'{name}: outside the pack')
            self.where[name] = (self.base + a, self.base + b); self.node[name] = nodes + 16 * i

    def files(self) -> dict[str, bytes]: return {n: bytes(self.data[a:b]) for n, (a, b) in self.where.items()}

    def put(self, name: str, data: bytes, grow=False):
        """Write a member over itself. The same size only, so nothing else in the pack moves; with `grow` a longer one goes to
        the end of the pack, and the game's own size table has to know (core/assets/rstb.py)"""
        a, b = self.where[name]
        if len(data) != b - a:
            if not grow: raise FormatError(f'{name}: {len(data)} bytes do not fit the {b - a} of the original')
            if len(data) > b - a: self.data += bytes(-len(self.data) % 0x2000); a = len(self.data); self.data += data
            b = a + len(data); self.where[name] = (a, b)
            struct.pack_into(self.e + 'II', self.data, self.node[name] + 8, a - self.base, b - self.base)
            struct.pack_into(self.e + 'I', self.data, 8, len(self.data))
        self.data[a:b] = data


# ---- BYML ----

class Byml:
    """`values` maps a path ("A/B/3/C") to (type, value, offset of the value)"""

    def __init__(self, data: bytes):
        if data[:2] not in (b'YB', b'BY'): raise FormatError(f'not a BYML file (starts with {bytes(data[:4])!r})')
        self.data = bytearray(data)
        self.e = '<' if data[:2] == b'YB' else '>'
        self.version, keys, strings, root = struct.unpack_from(self.e + 'HIII', data, 2)
        self.keys, self.strings = self.table(keys), self.table(strings)
        self.values: dict[str, tuple[int, object, int]] = {}
        if root: self.walk(data[root], root, '', 0)

    def u32(self, o): return struct.unpack_from(self.e + 'I', self.data, o)[0]
    def u24(self, o): return int.from_bytes(self.data[o:o + 3], 'little' if self.e == '<' else 'big')

    def table(self, o) -> list[str]:
        if not o: return []
        if self.data[o] != STRINGS: raise FormatError(f'no string table at {o:#x}')
        out = []
        for i in range(self.u24(o + 1)):
            a = o + self.u32(o + 4 + 4 * i)
            out.append(self.data[a:self.data.index(b'\0', a)].decode('utf-8', 'replace'))
        return out

    def walk(self, kind, o, path, depth):
        """A container at `o`"""
        if depth > 64: raise FormatError('nested too deep')
        n, sub = self.u24(o + 1), (path + '/' if path else '')
        if kind == ARRAY:
            vals = o + 4 + (n + 3 & ~3)
            for i in range(n): self.item(self.data[o + 4 + i], vals + 4 * i, f'{sub}{i}', depth)
        elif kind == DICT:
            for i in range(n):
                p = o + 4 + 8 * i
                self.item(self.data[p + 3], p + 4, sub + self.keys[self.u24(p)], depth)
        elif kind in (HASH32, HASH64):
            w = 4 if kind == HASH32 else 8
            types = o + 4 + (w + 4) * n
            for i in range(n):
                p = o + 4 + (w + 4) * i
                key = int.from_bytes(self.data[p:p + w], 'little' if self.e == '<' else 'big')
                self.item(self.data[types + i], p + w, f'{sub}#{key:0{2 * w}x}', depth)
        else: raise FormatError(f'node type {kind:#x} at {o:#x}')

    def item(self, kind, o, path, depth):
        raw = self.u32(o)
        if kind in (ARRAY, DICT, HASH32, HASH64): self.walk(kind, raw, path, depth + 1)
        elif kind == STRING: self.values[path] = (kind, self.strings[raw], o)
        elif kind == BOOL: self.values[path] = (kind, bool(raw), o)
        elif kind in INLINE: self.values[path] = (kind, struct.unpack_from(self.e + INLINE[kind], self.data, o)[0], o)
        elif kind in WIDE: self.values[path] = (kind, struct.unpack_from(self.e + WIDE[kind], self.data, raw)[0], raw)
        elif kind == NULL: self.values[path] = (kind, None, o)
        else: self.values[path] = (kind, f'<data at {raw:#x}>', o)

    def set(self, path: str, value):
        if path not in self.values: raise KeyError(f'no value {path!r} in this file')
        kind, _, o = self.values[path]
        if kind == BOOL: value = value if isinstance(value, bool) else str(value).lower() in ('1', 'true', 'yes', 'on'); struct.pack_into(self.e + 'I', self.data, o, value)
        elif kind == STRING:   # another string this file already holds: the table does not grow
            if value not in self.strings: raise FormatError(f'{path}: {value!r} is not one of this file\'s strings')
            struct.pack_into(self.e + 'I', self.data, o, self.strings.index(value))
        elif kind in INLINE or kind in WIDE:
            f = INLINE.get(kind) or WIDE[kind]
            value = float(value) if f in 'fd' else int(str(value), 0)
            struct.pack_into(self.e + f, self.data, o, value)
            value = struct.unpack_from(self.e + f, self.data, o)[0]
        else: raise FormatError(f'{path}: a value of type {kind:#x} cannot be edited here')
        self.values[path] = (kind, value, o)


def edit(raw: bytes, changes: dict[str, object], z: Zstd, member: str | None = None) -> bytes:
    """The file `raw` (packed or not) with `changes` made in it, or in one member of the pack it is. AAMP files too, their
    names as CRC-32 of the words in the path"""
    plain = z.open(raw)
    if member:
        pack = Sarc(plain); inner = pack.files()[member]
        pack.put(member, edit(inner, changes, z))
        out = bytes(pack.data)
    else:
        if plain[:4] == b'AAMP':
            from core.assets import aamp
            b = aamp.Aamp(plain); changes = {'/'.join(w if re.fullmatch('[0-9a-f]{8}', w) else f'{aamp.crc(w):08x}' for w in k.split('/')): v for k, v in changes.items()}
        else: b = Byml(plain)
        for k, v in changes.items(): b.set(k, v)
        out = bytes(b.data)
    if len(out) != len(plain): raise FormatError('the file changed size')
    return z.close(out, raw)


OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def work_out(rule: str, x, names: dict):
    """A number from a rule such as `x * 1.5` or `x + 0.1 * (FogEnd - x)`: x is the value as it is, a name is another
    value of the same file (its path with _ for /). Arithmetic only"""
    def go(n):
        if isinstance(n, ast.Constant) and type(n.value) in (int, float): return n.value
        if isinstance(n, ast.Name) and (n.id == 'x' or n.id in names): return x if n.id == 'x' else names[n.id]
        if isinstance(n, ast.BinOp) and type(n.op) in OPS: return OPS[type(n.op)](go(n.left), go(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub): return -go(n.operand)
        raise FormatError(f'cannot work out the rule {rule!r}')
    return go(ast.parse(rule, mode='eval').body)


def edit_where(raw: bytes, where: str, rules: dict[str, str], z: Zstd) -> tuple[bytes, int]:
    """The pack `raw` with `rules` ({path: rule}) applied in every BYML member whose name matches `where`, and how many. Every
    rule sees the values as they were. A member without one of the values keeps what it has"""
    plain = z.open(raw); pack = Sarc(plain); n = 0
    for name, data in list(pack.files().items()):
        if not re.search(where, name): continue
        b = Byml(z.open(data)); was = {k: v for k, (_, v, _) in b.values.items() if type(v) in (int, float)}
        new = {k: work_out(r, was[k], {p.replace('/', '_'): v for p, v in was.items()}) for k, r in rules.items() if k in was}
        for k, v in new.items(): b.set(k, v)
        pack.put(name, z.close(bytes(b.data), data)); n += bool(new)
    return z.close(bytes(pack.data), raw), n


def edit_rows(raw: bytes, most: dict[str, float], rules: dict[str, str], z: Zstd, names: dict[str, str] | None = None) -> tuple[bytes, int]:
    """A table (a BYML list of records) with `rules` ({field: rule}) applied in every record that has all the fields of
    `most` with a value no higher than given there and whose text fields fit `names` ({field: pattern}), and how many. In a
    rule, a name is another field of the same record"""
    b = Byml(z.open(raw)); rows: dict[str, dict] = {}; text: dict[str, dict] = {}; n = 0
    for k, (_, v, _) in b.values.items():
        row, _, field = k.partition('/')
        if type(v) in (int, float): rows.setdefault(row, {})[field] = v
        elif isinstance(v, str): text.setdefault(row, {})[field] = v
    for row, was in rows.items():
        if not all(k in was and was[k] <= v for k, v in most.items()): continue
        if not all(re.search(v, text.get(row, {}).get(k, '')) for k, v in (names or {}).items()): continue
        new = {k: work_out(r, was[k], was) for k, r in rules.items() if k in was}
        for k, v in new.items(): b.set(f'{row}/{k}', v)
        n += bool(new)
    return z.close(bytes(b.data), raw), n


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('what', choices=('ls', 'show', 'set'))
    ap.add_argument('file'); ap.add_argument('rest', nargs='*')
    ap.add_argument('--dic'); ap.add_argument('--grep')
    a = ap.parse_args(argv)
    name, _, member = a.file.partition('//')
    z = Zstd(Path(a.dic).read_bytes() if a.dic else None)
    raw = Path(name).read_bytes(); data = z.open(raw)
    if a.what == 'ls':
        for n, d in sorted(Sarc(data).files().items()): print(f'{len(d):>9} {n}')
    elif a.what == 'show':
        if member: data = z.open(Sarc(data).files()[member])
        for path, (kind, v, _) in Byml(data).values.items():
            if not a.grep or a.grep.lower() in path.lower(): print(f'{path} = {v!r}')
    else:
        if len(a.rest) < 2: ap.error('set needs an output file and path=value')
        out = edit(raw, dict(s.split('=', 1) for s in a.rest[1:]), z, member or None)
        Path(a.rest[0]).parent.mkdir(parents=True, exist_ok=True); Path(a.rest[0]).write_bytes(out)
        print(f'{a.rest[0]}: {len(a.rest) - 1} value(s) changed')
    return 0


if __name__ == '__main__':
    try: sys.exit(main())
    except (FormatError, KeyError, OSError) as e: sys.exit(f'byml: {e}')
