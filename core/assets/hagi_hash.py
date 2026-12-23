"""The texture ID that Nintendo's GameCube emulator "Hagi" (Pikmin 1) uses for its replacement textures.

An AES-based hash over the texture's raw GameCube bytes, one mip after another, folded to 64 bits. Read
from the code (Pikmin 1.0.0: main+0x393e48, called from 0x16c564) and checked against the shipped IDs.
"""
from __future__ import annotations
import struct


def _tables():
    exp, log, x = [0] * 512, [0] * 256, 1
    for i in range(255):
        exp[i] = exp[i + 255] = x; log[x] = i
        x ^= (x << 1) ^ (0x11b if x & 0x80 else 0)
    sbox = []
    for i in range(256):
        v = exp[255 - log[i]] if i else 0
        r = v
        for s in range(1, 5): r ^= (v << s | v >> (8 - s)) & 255
        sbox.append(r ^ 0x63)
    T = [[], [], [], []]
    for s in sbox:
        d = ((s << 1) ^ (0x1b if s & 0x80 else 0)) & 255
        w = d | s << 8 | s << 16 | (d ^ s) << 24                    # MixColumns of one byte, little endian
        for r in range(4): T[r].append((w << 8 * r | w >> (32 - 8 * r)) & 0xffffffff)
    return T


_T0, _T1, _T2, _T3 = _tables()


def _round(s, d):
    """AESE + AESMC: SubBytes, ShiftRows and MixColumns of (s xor d)."""
    a, b, c, e = s[0] ^ d[0], s[1] ^ d[1], s[2] ^ d[2], s[3] ^ d[3]
    return (_T0[a & 255] ^ _T1[b >> 8 & 255] ^ _T2[c >> 16 & 255] ^ _T3[e >> 24],
            _T0[b & 255] ^ _T1[c >> 8 & 255] ^ _T2[e >> 16 & 255] ^ _T3[a >> 24],
            _T0[c & 255] ^ _T1[e >> 8 & 255] ^ _T2[a >> 16 & 255] ^ _T3[b >> 24],
            _T0[e & 255] ^ _T1[a >> 8 & 255] ^ _T2[b >> 16 & 255] ^ _T3[c >> 24])


def _xor(a, b): return a[0] ^ b[0], a[1] ^ b[1], a[2] ^ b[2], a[3] ^ b[3]


_K = [struct.unpack('<4I', bytes.fromhex(h)) for h in ('0d13171d25292b353b4f535965676d71', '6b67676561534f4947433d352f1f0701', '550000000000009a0000005f00005300')]


def update(state, data: bytes):
    """One call of the game's hash: `state` is four u32, zero at the start."""
    tail = len(data) % 16
    w = list(struct.iter_unpack('<4I', data + bytes(-len(data) % 16)))
    n = len(data) // 64 * 4
    if n:
        lanes = [state, *_K]
        for i in range(0, n, 4):
            for k in range(4):
                d = w[i + k]; lanes[k] = _xor(_round(_round(lanes[k], d), d), lanes[k])
        v = state
        for lane in lanes: v = _round(v, lane)
        state = _xor(v, state)
    for d in w[n:]: state = _xor(_round(state, d), state)
    return _xor(_round(_round(state, (tail, 0, 0, 0)), _K[0]), state)


def texture_id(mips) -> int:
    """The ID of a texture, given the raw bytes of each mip (each padded to 32 bytes)."""
    s = (0, 0, 0, 0)
    for m in mips: s = update(s, m)
    lo, hi = s[0] | s[1] << 32, s[2] | s[3] << 32
    return lo ^ hi or lo or hi
