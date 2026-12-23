"""The few AArch64 instruction encodings a resolution patch needs, with their decoders.

Every encoder returns the 32-bit instruction word (the file stores it little endian). Every decoder
returns None for a word that is not that instruction, so a patcher can tell "a value we wrote" from
"bytes we do not understand".

  movz   mov  wD/xD, #imm16 [, lsl #16*hw]       any 16-bit value, always encodable
  movk   movk wD/xD, #imm16, lsl #16*hw          replaces one 16-bit field, keeps the rest
  orr    mov  wD/xD, #bitmask (orr D, zr, #imm)  only "rotated run of ones" patterns: 0x780 and 0xf00
                                                 encode, 0xa00 (2560) and 0xc80 (3200) do not
  cmp    cmp  wN, #imm12                         a compare against a size, below 4096
"""

MASK64 = (1 << 64) - 1


def movz(rd: int, imm16: int, hw: int = 0, sf: int = 0) -> int:
    """mov wD, #imm16 << (16*hw)   (sf=1: xD). The other bits of the register become zero."""
    if not (0 <= imm16 <= 0xffff and 0 <= rd <= 30 and 0 <= hw <= (3 if sf else 1)): raise ValueError(f'movz: rd={rd} imm16={imm16:#x} hw={hw} sf={sf}')
    return (sf << 31) | 0x52800000 | (hw << 21) | (imm16 << 5) | rd


def movk(rd: int, imm16: int, hw: int = 0, sf: int = 0) -> int:
    """movk wD, #imm16, lsl #(16*hw)   (sf=1: xD). Only that 16-bit field changes."""
    if not (0 <= imm16 <= 0xffff and 0 <= rd <= 30 and 0 <= hw <= (3 if sf else 1)): raise ValueError(f'movk: rd={rd} imm16={imm16:#x} hw={hw} sf={sf}')
    return (sf << 31) | 0x72800000 | (hw << 21) | (imm16 << 5) | rd


def decode_mov_wide(word: int):
    """→ ('movz' | 'movk', sf, rd, imm16, hw) or None."""
    kind = {0x52800000: 'movz', 0x72800000: 'movk'}.get(word & 0x7f800000)
    if kind is None: return None
    sf, hw = word >> 31, (word >> 21) & 3
    if not sf and hw > 1: return None
    return kind, sf, word & 31, (word >> 5) & 0xffff, hw


def _ror(v: int, r: int, size: int) -> int:
    r %= size
    return ((v >> r) | (v << (size - r))) & ((1 << size) - 1)


def bitmask_fields(value: int, regsize: int):
    """Logical-immediate fields (N, immr, imms) for `value` in a 32- or 64-bit register, or None.

    A logical immediate is one element of 2..64 bits, repeated across the register, holding a single
    run of ones rotated by any amount. All zeros and all ones cannot be encoded.
    """
    value &= (1 << regsize) - 1
    if value == 0 or value == (1 << regsize) - 1: return None
    size = 2
    while size <= regsize:
        elem = value & ((1 << size) - 1)
        if all((value >> s) & ((1 << size) - 1) == elem for s in range(0, regsize, size)): break
        size *= 2
    else:
        return None
    ones = bin(elem).count('1')
    run = (1 << ones) - 1
    for immr in range(size):
        if _ror(run, immr, size) == elem:
            n = 1 if size == 64 else 0
            imms = (ones - 1) if size == 64 else ((~(size * 2 - 1)) & 0x3f) | (ones - 1)
            return n, immr, imms
    return None


def orr_imm(rd: int, value: int, sf: int = 0):
    """mov wD/xD, #value as `orr D, zr, #value`, or None when value is not a logical immediate."""
    f = bitmask_fields(value, 64 if sf else 32)
    if f is None or (f[0] and not sf): return None
    n, immr, imms = f
    return (sf << 31) | 0x32000000 | (n << 22) | (immr << 16) | (imms << 10) | (31 << 5) | rd


def decode_orr_imm(word: int):
    """→ (sf, rd, value) for `orr D, zr, #value`, or None."""
    if word & 0x7f800000 != 0x32000000 or (word >> 5) & 31 != 31: return None
    sf, n, immr, imms = word >> 31, (word >> 22) & 1, (word >> 16) & 0x3f, (word >> 10) & 0x3f
    if n and not sf: return None
    length = ((n << 6) | (~imms & 0x3f)).bit_length() - 1
    if length < 1: return None
    size = 1 << length
    s, r = imms & (size - 1), immr & (size - 1)
    if s == size - 1: return None
    elem = _ror((1 << (s + 1)) - 1, r, size)
    regsize = 64 if sf else 32
    value = 0
    for shift in range(0, regsize, size): value |= elem << shift
    return sf, word & 31, value


def mov_imm32(rd: int, value: int, prefer_orr: bool = False) -> int:
    """mov wD, #value for a value below 65536: movz, or the orr form where it exists and is asked for."""
    if prefer_orr:
        w = orr_imm(rd, value, 0)
        if w is not None: return w
    return movz(rd, value)


def pair_lo(rd: int, lo: int) -> int:
    """First half of `xD = lo | (hi << 32)` with lo, hi < 65536; `pair_hi` is the second half.

    The game's compiler wrote `mov xD, #(lo | lo << 32)` (an orr) and then replaced bits 32..47 with a
    movk. Where lo is a logical immediate the same form is kept, so 1920 and 3840 give the bytes that
    are already in the game and in the 4K patch. Elsewhere `movz xD, #lo` does the same job: it leaves
    bits 16..63 zero and the movk fills in hi.
    """
    if not 0 <= lo <= 0xffff: raise ValueError(f'pair_lo: {lo:#x} does not fit 16 bits')
    w = orr_imm(rd, lo | (lo << 32), 1)
    return w if w is not None else movz(rd, lo, 0, 1)


def pair_hi(rd: int, hi: int) -> int:
    """movk xD, #hi, lsl #32."""
    return movk(rd, hi, 2, 1)


def decode_pair_lo(word: int):
    """→ (rd, lo) for either form `pair_lo` writes, or None."""
    d = decode_orr_imm(word)
    if d and d[0] == 1 and d[2] >> 32 == d[2] & 0xffffffff and d[2] & 0xffffffff <= 0xffff: return d[1], d[2] & 0xffffffff
    m = decode_mov_wide(word)
    if m and m[0] == 'movz' and m[1] == 1 and m[4] == 0: return m[2], m[3]
    return None


def size_movz(rd: int, size: int) -> int:
    """mov wD, #size for a byte count that is a multiple of 64 KB and below 4 GB (movz ..., lsl #16)."""
    if size & 0xffff or not 0 < size <= 0xffff0000: raise ValueError(f'size {size:#x} is not a multiple of 0x10000 below 4 GB')
    return movz(rd, size >> 16, 1)


def cmp_imm(rn: int, value: int) -> int:
    """cmp wN, #value (subs wzr, wN, #value) for a value below 4096."""
    if not (0 <= value <= 0xfff and 0 <= rn <= 30): raise ValueError(f'cmp: rn={rn} value={value:#x} does not fit 12 bits')
    return 0x7100001f | (value << 10) | (rn << 5)


def decode_cmp_imm(word: int):
    """→ (rn, value) for `cmp wN, #imm12`, or None."""
    return ((word >> 5) & 31, (word >> 10) & 0xfff) if word & 0xffc0001f == 0x7100001f else None
