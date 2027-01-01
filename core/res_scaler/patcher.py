"""Resolution patcher: a game profile's sites, encoded for any 16:9 target, applied to one file.

A profile (see `games/`) lists sites. Each site knows its stock word and how to encode itself for a
target. Applying is all-or-nothing and idempotent; reverting restores the stock words byte for byte.
A site that holds neither its stock word nor a word this module could have written stops the run
before anything is changed.

Site kinds
  u32      a 32-bit int in a data table                         arg: 'w' | 'h'
  mov32    mov wD, #value (movz)                                arg: (rd, 'w' | 'h')
  pair_lo  first half of xD = w | h << 32 (orr, else movz)      arg: (rd, 'w')
  pair_hi  movk xD, #value, lsl #32                             arg: (rd, 'h')
  cmp32    cmp wN, #value (a clamp against the stock size)      arg: (rn, 'w' | 'h')
  size32   mov wD, #bytes (movz ..., lsl #16)                   arg: (rd, size name)
  u64         a 64-bit byte count in a data table                  arg: size name
  f32_aspect  a 32-bit float aspect ratio (w/h or h/w)               arg: 'wh' | 'hw'
  f64_aspect  a 64-bit float aspect ratio (w/h or h/w)               arg: 'wh' | 'hw'
  mov_f32  mov wD, #float bits (movz ..., lsl #16)               arg: (rd, 'gc_w' | 'gc_h')
  mov64    mov xD, #value (movz)                                arg: (rd, 'w' | 'h')
  mov64_f32   mov xD, #float bits (movz ..., lsl #16)              arg: (rd, 'w' | 'h')
  movk64_f32  the float in the high half of xD (movk ..., lsl #48) arg: (rd, 'w' | 'h')
  fixed       one replacement word, the same at every resolution     arg: the word
  mov64_hi    mov xD, #value << 32 (movz ..., lsl #32)               arg: (rd, 'bar')
  code        our own code over the game's (asm.py)                  arg: the words; `stock` is a checksum of what was there

`bar` and `bar_end`: where a 16:9 picture starts and ends in a taller target (a movie's black bars).
"""
from __future__ import annotations
import struct
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import arm64
from .asm import digest
from .tiers import MemoryModel, MemoryPlan, is_tall, memory_plan, validate

# Nintendo's GameCube emulator draws the world at a whole multiple of the console's 640x528, whatever the output size.
# `mov32` and `mov_f32` take 'gc_w' and 'gc_h': that buffer at the smallest multiple that fills the target's width.
GC = {'gc_w': 640, 'gc_h': 528}


def sizes(size):
    """→ every file size a recipe takes, from one number or several"""
    return size if isinstance(size, tuple) else (size,)


def gc_scale(w: int) -> int: return -(-w // GC['gc_w'])


# where a float's top half sits: instruction, 64-bit register, 16-bit field
F32_HALF = {'mov_f32': ('movz', 0, 1), 'mov64_f32': ('movz', 1, 1), 'movk64_f32': ('movk', 1, 3)}

PROTECTED = ('/Applications/', '_build/')     # the installed app and nxnative's build folder: patch a clone


@dataclass(frozen=True)
class Site:
    group: str
    offset: int
    kind: str
    stock: int | str
    arg: object
    note: str

    @property
    def width(self) -> int: return 4 * len(self.arg) if self.kind == 'code' else 8 if self.kind in ('u64', 'f64_aspect') else 4


@dataclass(frozen=True)
class Profile:
    name: str
    file_size: int | tuple           # the binary this profile was written against; several when newer hosts add their own code behind the game's
    memory: MemoryModel
    sites: tuple
    groups: dict                     # group → one line on what it does
    default_groups: tuple
    fixed_groups: frozenset = field(default_factory=frozenset)   # groups whose words do not depend on the target
    shape_group: str | None = None   # what a 16:10 target needs besides its size: patched for one, stock for any other


@dataclass(frozen=True)
class Target:
    w: int
    h: int
    memory: MemoryPlan

    def dim(self, key: str) -> int:
        if key in GC: return GC[key] * gc_scale(self.w)
        if key == 'bar': return (self.h - self.w * 9 // 16) // 2
        if key == 'bar_end': return self.h - self.dim('bar')
        return self.w if key == 'w' else self.h


def target_for(profile: Profile, w: int, h: int, allow_aspect: bool = False) -> Target:
    allow_aspect = allow_aspect or bool(profile.shape_group) and is_tall(w, h)
    validate(w, h, profile.memory.base, allow_aspect=allow_aspect)
    return Target(w, h, memory_plan(profile.memory, w, h, allow_aspect=allow_aspect))


def read(data, site: Site) -> int:
    if site.kind == 'code': return int.from_bytes(data[site.offset:site.offset + site.width], 'little')
    return struct.unpack_from('<Q' if site.width == 8 else '<I', data, site.offset)[0]


def encode(site: Site, target: Target, stock_res: bool) -> int:
    """The word a site holds for a target. At the stock resolution every site holds its stock word."""
    if stock_res: return site.stock
    k, a = site.kind, site.arg
    if k == 'code': return _code_word(a)
    if k == 'mov64_hi': return arm64.movz(a[0], target.dim(a[1]), 2, 1)
    if k == 'u32': return target.dim(a)
    if k == 'mov32': return arm64.movz(a[0], target.dim(a[1]))
    if k == 'pair_lo': return arm64.pair_lo(a[0], target.dim(a[1]))
    if k == 'pair_hi': return arm64.pair_hi(a[0], target.dim(a[1]))
    if k == 'cmp32': return arm64.cmp_imm(a[0], target.dim(a[1]))
    if k == 'size32': return arm64.size_movz(a[0], target.memory.sizes[a[1]])
    if k == 'u64': return target.memory.sizes[a]
    if k == 'f32_aspect':
        ratio = (target.w / target.h) if a == 'wh' else (target.h / target.w)
        return struct.unpack('<I', struct.pack('<f', ratio))[0]
    if k == 'f64_aspect':
        ratio = (target.w / target.h) if a == 'wh' else (target.h / target.w)
        return struct.unpack('<Q', struct.pack('<d', ratio))[0]
    if k == 'mov_f32': return arm64.movz(a[0], _f32_top(target.dim(a[1])), 1)
    if k == 'mov64': return arm64.movz(a[0], target.dim(a[1]), 0, 1)
    if k == 'mov64_f32': return arm64.movz(a[0], _f32_top(target.dim(a[1])), 1, 1)
    if k == 'movk64_f32': return arm64.movk(a[0], _f32_top(target.dim(a[1])), 3, 1)
    if k == 'fixed': return a
    raise ValueError(f'unknown site kind `{k}`')


def _code_word(words) -> int: return int.from_bytes(struct.pack(f'<{len(words)}I', *words), 'little')


def _f32_top(v: int) -> int:
    bits = struct.unpack('<I', struct.pack('<f', v))[0]
    if bits & 0xffff: raise ValueError(f'{v} as a float needs two instructions')
    return bits >> 16


def _plausible_dim(v: int, key: str, base) -> bool:
    if key in GC: return v % GC[key] == 0 and v // GC[key] >= gc_scale(base[0])
    if key in ('bar', 'bar_end'): return 0 < v < 0x2000
    return (v % 64 == 0 and v >= base[0]) if key == 'w' else ((v % 36 == 0 or v % 40 == 0) and v >= base[1])


def decode(site: Site, word: int, base) -> str | None:
    """'stock', a short description of a value this module writes, or None for anything else."""
    k, a = site.kind, site.arg
    if k == 'code': return 'patched' if word == _code_word(a) else 'stock' if digest(word.to_bytes(site.width, 'little')) == site.stock else None
    if word == site.stock: return 'stock'
    if k == 'u32':
        return str(word) if word <= 0xffff and _plausible_dim(word, a, base) else None
    if k == 'mov32':
        m = arm64.decode_mov_wide(word)
        return str(m[3]) if m and m[:3] == ('movz', 0, a[0]) and m[4] == 0 and _plausible_dim(m[3], a[1], base) else None
    if k == 'mov64_hi':
        m = arm64.decode_mov_wide(word)
        return str(m[3]) if m and m[:3] == ('movz', 1, a[0]) and m[4] == 2 and _plausible_dim(m[3], a[1], base) else None
    if k == 'mov64':
        m = arm64.decode_mov_wide(word)
        return str(m[3]) if m and m[:3] == ('movz', 1, a[0]) and m[4] == 0 and _plausible_dim(m[3], a[1], base) else None
    if k in F32_HALF:
        m = arm64.decode_mov_wide(word)
        op, sf, hw = F32_HALF[k]
        if not (m and m[:3] == (op, sf, a[0]) and m[4] == hw): return None
        v = struct.unpack('<f', struct.pack('<I', m[3] << 16))[0]
        return str(int(v)) if v == v and 0 < v < 65536 and v == int(v) and _plausible_dim(int(v), a[1], base) else None
    if k == 'pair_lo':
        d = arm64.decode_pair_lo(word)
        return str(d[1]) if d and d[0] == a[0] and _plausible_dim(d[1], a[1], base) and arm64.pair_lo(a[0], d[1]) == word else None
    if k == 'pair_hi':
        m = arm64.decode_mov_wide(word)
        return str(m[3]) if m and m[:3] == ('movk', 1, a[0]) and m[4] == 2 and _plausible_dim(m[3], a[1], base) else None
    if k == 'cmp32':
        d = arm64.decode_cmp_imm(word)
        return str(d[1]) if d and d[0] == a[0] and _plausible_dim(d[1], a[1], base) else None
    if k == 'size32':
        m = arm64.decode_mov_wide(word)
        if not (m and m[:3] == ('movz', 0, a[0]) and m[4] == 1): return None
        return f'{m[3] << 16:#x}' if m[3] > arm64.decode_mov_wide(site.stock)[3] else None   # pools only grow
    if k == 'u64':
        return f'{word:#x}' if site.stock < word <= 0xffff0000 and word & 0xffff == 0 else None
    if k == 'f32_aspect':
        v = struct.unpack('<f', struct.pack('<I', word))[0]
        lo, hi = (1.2, 3.7) if a == 'wh' else (0.27, 0.85)
        return f'{v:.4f}' if lo <= v <= hi else None
    if k == 'f64_aspect':
        v = struct.unpack('<d', struct.pack('<Q', word))[0]
        lo, hi = (1.2, 3.7) if a == 'wh' else (0.27, 0.85)
        return f'{v:.4f}' if lo <= v <= hi else None
    if k == 'fixed':
        return 'patched' if word == a else None
    return None


def states(profile: Profile, data) -> list:
    """[(site, current word, 'stock' | value text | None)] for every site."""
    return [(s, read(data, s), decode(s, read(data, s), profile.memory.base)) for s in profile.sites]


def plan(profile: Profile, data, target: Target | None, groups, original=None) -> tuple[list, list]:
    """→ ([(site, new word)], [problems]). target None = stock. Nothing is written here.
    `original`: the untouched file, which a `code` site is put back from."""
    writes, problems = [], []
    if len(data) not in sizes(profile.file_size):
        problems.append(f'file is {len(data)} bytes, expected {" or ".join(map(str, sizes(profile.file_size)))}: not the binary `{profile.name}` was written for')
        return writes, problems
    unknown = [g for g in groups if g not in profile.groups]
    if unknown: return writes, [f'no group `{g}` in {profile.name} (have: {", ".join(profile.groups)})' for g in unknown]
    stock_res = target is None or (target.w, target.h) == profile.memory.base
    shaped = target is not None and is_tall(target.w, target.h)
    if profile.shape_group: groups = [g for g in groups if g != profile.shape_group] + [profile.shape_group]
    for site, cur, st in states(profile, data):
        if site.group not in groups: continue
        if st is None:
            problems.append(f'{site.offset:#x} ({site.note}): unknown bytes' + ('' if site.kind == 'code' else f' {cur:#0{2 + 2 * site.width}x}, stock is {site.stock:#x}'))
            continue
        back = not shaped if site.group == profile.shape_group else stock_res
        if back and site.kind == 'code':
            if st == 'stock': continue
            if original is None or decode(site, read(original, site), profile.memory.base) != 'stock':
                problems.append(f'{site.offset:#x} ({site.note}): the original file is needed to undo this'); continue
            writes.append((site, read(original, site))); continue
        new = encode(site, target, back)
        if new != cur: writes.append((site, new))
    return writes, problems


def apply_to(data: bytearray, writes) -> None:
    for site, new in writes: data[site.offset:site.offset + site.width] = new.to_bytes(site.width, 'little')


def describe(profile: Profile, data) -> list[str]:
    lines = []
    for site, cur, st in states(profile, data):
        word = f'{site.width // 4} words' if site.kind == 'code' else f'{cur:#0{2 + 2 * site.width}x}'
        lines.append(f'{site.group:7s} {site.offset:#09x}  {word}  {st or "UNKNOWN":8s} {site.note}')
    return lines


SIZED = ('mov32', 'mov64_hi', 'pair_lo', 'pair_hi', 'cmp32', 'mov64', 'mov64_f32', 'movk64_f32')


def _own_size(site: Site, base) -> str | None:
    """The number a size site's stock word holds, or None."""
    return decode(replace(site, stock=-1), site.stock, base) if site.kind in ('u32', *SIZED) else None


def _keeps_stock(site: Site, w: int, h: int) -> bool:
    """A patch to w x h leaves this site's stock word as it is."""
    if site.kind in ('size32', 'u64', 'code'): return False
    try: return encode(site, Target(w, h, None), False) == site.stock
    except ValueError: return False


def summary(profile: Profile, data) -> dict:
    """group → 'stock' | 'patched' | '<w>x<h>' | 'mixed' | 'unknown', from what the sites hold."""
    out = {}
    for g in profile.groups:
        sts = [(s, st) for s, _, st in states(profile, data) if s.group == g]
        if any(st is None for _, st in sts): out[g] = 'unknown'; continue
        if all(st == 'stock' for _, st in sts): out[g] = 'stock'; continue
        if g == profile.shape_group: out[g] = 'mixed' if any(st == 'stock' for _, st in sts) else 'patched'; continue
        # A game can hold sizes above its base already (Breath of the Wild: a 1920x1080 picture of a 1600x900 world), so a
        # stock word can be the target's own. It counts only when the patch to that size would leave it as it is.
        kept = [s for s, st in sts if st == 'stock']
        sts = [(s, _own_size(s, profile.memory.base) if st == 'stock' else st) for s, st in sts]
        dims = {}
        for s, st in sts:
            key = s.arg if s.kind == 'u32' else s.arg[1] if s.kind in SIZED else None
            if key in ('w', 'h') and st: dims.setdefault(key, set()).add(st)
        if dims and all(len(v) == 1 for v in dims.values()) and set(dims) == {'w', 'h'}:
            w, h = (int(next(iter(dims[d]))) for d in 'wh')
            out[g] = f'{w}x{h}' if all(_keeps_stock(s, w, h) for s in kept) else 'mixed'
        else:
            out[g] = 'mixed' if dims or kept else 'patched'
    return out


def table(profile: Profile, target: Target, groups, title: str = '') -> str:
    """The same patch as a tab-separated table: offset, kind, was, now, note. Rows that do not change are left out."""
    stock_res = (target.w, target.h) == profile.memory.base
    lines = [f'# {profile.name}: {title or f"{target.w}x{target.h}"}. Offsets are in main.patched.bin.',
             '# kind: u32 = one little-endian 32-bit word (an instruction or an int), u64 = one 64-bit word.',
             f'# Groups: {", ".join(groups)}. Generated by core/res_scaler (python3 -m core.res_scaler --table); do not edit by hand.',
             'offset\tkind\twas\tnow\tnote']
    for site in profile.sites:
        if site.group not in groups or site.kind == 'code': continue
        new = encode(site, target, stock_res)
        if new == site.stock: continue
        lines.append(f'{site.offset:#x}\t{"u64" if site.width == 8 else "u32"}\t{site.stock:#x}\t{new:#x}\t{site.group}: {site.note}')
    return '\n'.join(lines) + '\n'


def patch_file(profile: Profile, path: Path, target: Target | None, groups, dry_run: bool = False) -> tuple[int, list]:
    """Apply (or with target None, revert) to a file. → (words written, problems)."""
    p = Path(path).expanduser().resolve()
    if any(s in str(p) for s in PROTECTED):
        return 0, [f'refusing to modify {p}: patch a work-folder clone of the dm folder, not the app or the build']
    data = bytearray(p.read_bytes())
    writes, problems = plan(profile, data, target, groups)
    if problems: return 0, problems
    if writes and not dry_run:
        apply_to(data, writes)
        p.write_bytes(data)
    return len(writes), []
