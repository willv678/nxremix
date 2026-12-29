"""The table with the memory each file of a game gets (ResourceSizeTable, `RSTB`): Breath of the Wild and its relatives.

A file that grows needs its number raised by as much, or the game has no room to load it. The table is packed as Yaz0; it is
written back unpacked inside the same wrapper, which every reader accepts.
"""
from __future__ import annotations
import struct, zlib


def unpack(d: bytes) -> bytes:
    """Yaz0 -> plain; anything else as it is"""
    if d[:4] != b'Yaz0': return d
    n = struct.unpack_from('>I', d, 4)[0]; out = bytearray(); i = 16
    while len(out) < n:
        c = d[i]; i += 1
        for bit in range(7, -1, -1):
            if len(out) >= n: break
            if c >> bit & 1: out.append(d[i]); i += 1; continue
            a, b = d[i], d[i + 1]; i += 2; size = a >> 4
            if size: size += 2
            else: size = d[i] + 18; i += 1
            at = len(out) - ((a & 15) << 8 | b) - 1
            if at < 0: raise ValueError('broken Yaz0 data')
            for _ in range(size): out.append(out[at]); at += 1
    return bytes(out)


def pack(d: bytes) -> bytes:
    """Plain -> Yaz0 without any packing"""
    return b'Yaz0' + struct.pack('>I', len(d)) + bytes(8) + b''.join(b'\xff' + d[i:i + 8] for i in range(0, len(d), 8))


def grow(raw: bytes, more: dict[str, int], loose=()) -> bytes:
    """The table with {name: bytes} added. Names are as the game asks for them: without the `s` of a packed file. The names in
    `loose` may be missing: packs that the game opens by itself have no number"""
    d = bytearray(unpack(raw))
    if d[:4] != b'RSTB': raise ValueError('not a size table')
    n, m = struct.unpack_from('<2I', d, 4); at = {}
    for i in range(n): at.setdefault(struct.unpack_from('<I', d, 12 + 8 * i)[0], 16 + 8 * i)
    for i in range(m):
        o = 12 + 8 * n + 132 * i; at[bytes(d[o:o + 128]).split(b'\0')[0]] = o + 128
    for name, by in more.items():
        o = at.get(name.encode(), at.get(zlib.crc32(name.encode())))
        if o is None and name in loose: continue
        if o is None: raise ValueError(f'{name} is not in the size table')
        struct.pack_into('<I', d, o, struct.unpack_from('<I', d, o)[0] + (by + 31 & ~31))
    return pack(bytes(d)) if raw[:4] == b'Yaz0' else bytes(d)
