"""KTX2 packing: full mip chains, ASTC / BC7 / BC4 / uncompressed encoders, and a strict reader.

Written from the Khronos KTX 2.0 spec and the Khronos Data Format spec (basic descriptor block); no
supercompression, 2D textures only (one layer, one face). All three encoders are local and free:
  - ASTC through `astc-encoder-py` (ARM's astcenc), native on every Apple GPU
  - BC7 / BC4 through `etcpak`, native on Apple Silicon Macs
  - RGBA8 / R8 raw, for tests and as a fallback that any loader can read

Profiles (what Track 3's loader maps vkFormat to a MTLPixelFormat for):

  profile  albedo (sRGB)          normal (linear)         rough (linear, value in R)
  astc     ASTC_4x4_SRGB (158)    ASTC_4x4_UNORM (157)    ASTC_4x4_UNORM (157), RRR1
  bc7      BC7_SRGB (146)         BC7_UNORM (145)         BC4_UNORM (139)
  rgba8    R8G8B8A8_SRGB (43)     R8G8B8A8_UNORM (37)     R8G8B8A8_UNORM (37), RRR1

Every vkFormat here is in the list nvn_mtl's override loader accepts (nvn_remix.inc nxr_vk_format:
37, 43, 131-141, 145, 146, 157-184). R8_UNORM is not, so the raw profile stores roughness as RGBA8.
An albedo whose source texture is not sRGB (manifest.tsv srgb=0) is written with the UNORM twin
(37, 145, 157...) and mip-filtered in stored values; the loader picks sRGB decoding from the game's
own view either way, so this only keeps the file honest and the mips right.

A normal map's alpha is its height (1 = top of the surface; 1.0 everywhere = no height). All three
normal formats store four channels, so it is kept under every profile.

ASTC block sizes 6x6 and 8x8 are available for albedo with `astc_block`; normal and roughness stay
4x4 (larger blocks smear normals).
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from common import atomic_write, linear_to_srgb, srgb_to_linear, to_f32, to_u8

IDENTIFIER = bytes([0xAB, 0x4B, 0x54, 0x58, 0x20, 0x32, 0x30, 0xBB, 0x0D, 0x0A, 0x1A, 0x0A])
WRITER = 'NXRemix asset factory ktx2.py v1'

# Khronos Data Format constants (khr_df.h).
MODEL_RGBSDA, MODEL_BC4, MODEL_BC7, MODEL_ASTC = 1, 131, 134, 162
PRIMARIES_BT709 = 1
TRANSFER_LINEAR, TRANSFER_SRGB = 1, 2
CH_R, CH_G, CH_B, CH_A = 0, 1, 2, 15
QUAL_LINEAR = 0x10


@dataclass(frozen=True)
class Fmt:
    name: str
    vk: int
    model: int          # DFD color model
    block: tuple        # texel block (w, h)
    block_bytes: int
    srgb: bool
    channels: int       # channels in the uncompressed input this format stores (1 or 4)


def _astc_formats():
    # VK_FORMAT_ASTC_{w}x{h}_{UNORM,SRGB}_BLOCK, Vulkan order starting at 157.
    sizes = [(4, 4), (5, 4), (5, 5), (6, 5), (6, 6), (8, 5), (8, 6), (8, 8)]
    out = {}
    for i, (w, h) in enumerate(sizes):
        out[f'astc{w}x{h}'] = Fmt(f'ASTC_{w}x{h}_UNORM', 157 + 2 * i, MODEL_ASTC, (w, h), 16, False, 4)
        out[f'astc{w}x{h}_srgb'] = Fmt(f'ASTC_{w}x{h}_SRGB', 158 + 2 * i, MODEL_ASTC, (w, h), 16, True, 4)
    return out


FORMATS = {
    'rgba8': Fmt('R8G8B8A8_UNORM', 37, MODEL_RGBSDA, (1, 1), 4, False, 4),
    'rgba8_srgb': Fmt('R8G8B8A8_SRGB', 43, MODEL_RGBSDA, (1, 1), 4, True, 4),
    'bc4': Fmt('BC4_UNORM', 139, MODEL_BC4, (4, 4), 8, False, 1),
    'bc7': Fmt('BC7_UNORM', 145, MODEL_BC7, (4, 4), 16, False, 4),
    'bc7_srgb': Fmt('BC7_SRGB', 146, MODEL_BC7, (4, 4), 16, True, 4),
    **_astc_formats(),
}
BY_VK = {f.vk: f for f in FORMATS.values()}

PROFILES = ('astc', 'bc7', 'rgba8')


def format_for(profile: str, role: str, astc_block: str = '4x4', srgb: bool = True) -> Fmt:
    """The format a role is stored in under a profile (table in the module docstring). srgb=False
    picks the UNORM albedo for a source texture that is not sRGB."""
    s = '_srgb' if srgb else ''
    if profile == 'astc':
        return FORMATS[f'astc{astc_block}{s}' if role == 'albedo' else 'astc4x4']
    if profile == 'bc7':
        return FORMATS[{'albedo': 'bc7' + s, 'normal': 'bc7', 'rough': 'bc4'}[role]]
    if profile == 'rgba8':
        return FORMATS[{'albedo': 'rgba8' + s, 'normal': 'rgba8', 'rough': 'rgba8'}[role]]
    raise ValueError(f'unknown profile {profile!r}; one of {PROFILES}')


# ---------------------------------------------------------------- data format descriptor

def build_dfd(f: Fmt) -> bytes:
    """dfdTotalSize followed by one basic descriptor block for the format."""
    transfer = TRANSFER_SRGB if f.srgb else TRANSFER_LINEAR
    if f.model == MODEL_RGBSDA:
        ids = [CH_R] if f.channels == 1 else [CH_R, CH_G, CH_B, CH_A]
        samples = []
        for i, ch in enumerate(ids):
            ctype = ch | (QUAL_LINEAR if (f.srgb and ch == CH_A) else 0)
            samples.append((8 * i, 8, ctype, 0, 255))
    else:
        # One opaque sample covering the whole compressed block (channel id 0 = the format's data).
        samples = [(0, f.block_bytes * 8, 0, 0, 0xFFFFFFFF)]
    block_size = 24 + 16 * len(samples)
    words = [
        0,                                                  # vendorId 0 (Khronos), descriptorType 0
        2 | (block_size << 16),                             # versionNumber 2 (KDF 1.3)
        f.model | (PRIMARIES_BT709 << 8) | (transfer << 16),  # flags 0 = straight alpha
        (f.block[0] - 1) | ((f.block[1] - 1) << 8),         # texelBlockDimension0..3, each minus one
        f.block_bytes,                                      # bytesPlane0 (bytesPlane1..3 = 0)
        0,                                                  # bytesPlane4..7
    ]
    body = struct.pack('<6I', *words)
    for off, bits, ctype, lo, hi in samples:
        body += struct.pack('<4I', off | ((bits - 1) << 16) | (ctype << 24), 0, lo, hi)
    return struct.pack('<I', 4 + len(body)) + body


def parse_dfd(data: bytes) -> dict:
    total, = struct.unpack_from('<I', data, 0)
    w = struct.unpack_from('<6I', data, 4)
    block_size = w[1] >> 16
    nsamples = (block_size - 24) // 16
    samples = []
    for i in range(nsamples):
        s0, s1, lo, hi = struct.unpack_from('<4I', data, 4 + 24 + 16 * i)
        samples.append({'bit_offset': s0 & 0xFFFF, 'bit_length': ((s0 >> 16) & 0xFF) + 1,
                        'channel_type': s0 >> 24, 'lower': lo, 'upper': hi})
    return {'total': total, 'vendor': w[0] & 0x1FFFF, 'type': w[0] >> 17, 'version': w[1] & 0xFFFF,
            'block_size': block_size, 'model': w[2] & 0xFF, 'primaries': (w[2] >> 8) & 0xFF,
            'transfer': (w[2] >> 16) & 0xFF, 'flags': w[2] >> 24,
            'block_dims': tuple(((w[3] >> (8 * i)) & 0xFF) + 1 for i in range(2)),
            'bytes_plane0': w[4] & 0xFF, 'samples': samples}


# ---------------------------------------------------------------- container

def _pad(n: int, a: int) -> int:
    return (a - n % a) % a


def level_size(f: Fmt, w: int, h: int) -> int:
    return math.ceil(w / f.block[0]) * math.ceil(h / f.block[1]) * f.block_bytes


def mip_dims(w: int, h: int) -> list[tuple[int, int]]:
    """Full chain down to 1x1, Vulkan rule: each level is max(1, floor(previous / 2))."""
    out = [(w, h)]
    while out[-1] != (1, 1):
        pw, ph = out[-1]
        out.append((max(1, pw // 2), max(1, ph // 2)))
    return out


def _kvd(kv: dict[str, str]) -> bytes:
    out = b''
    for k in sorted(kv, key=lambda s: s.encode()):
        v = kv[k].encode() + b'\0'
        entry = k.encode() + b'\0' + v
        out += struct.pack('<I', len(entry)) + entry + b'\0' * _pad(len(entry), 4)
    return out


def write_ktx2(path: Path | None, f: Fmt, width: int, height: int, levels: list[bytes],
               kv: dict[str, str] | None = None) -> bytes:
    """Pack encoded levels (level 0 = full size first) into a KTX2 file. Returns the bytes and writes
    them atomically when a path is given."""
    dims = mip_dims(width, height)
    if len(levels) != len(dims):
        raise ValueError(f'{len(levels)} levels given, a full chain for {width}x{height} has {len(dims)}')
    for i, ((w, h), data) in enumerate(zip(dims, levels)):
        if len(data) != level_size(f, w, h):
            raise ValueError(f'level {i} ({w}x{h}) is {len(data)} bytes, {f.name} needs {level_size(f, w, h)}')
    n = len(levels)
    kv = {'KTXorientation': 'rd', 'KTXwriter': WRITER, **(kv or {})}
    dfd = build_dfd(f)
    kvd = _kvd(kv)
    dfd_off = 80 + 24 * n
    kvd_off = dfd_off + len(dfd)
    pos = kvd_off + len(kvd)
    align = math.lcm(f.block_bytes, 4)
    # Level data goes smallest mip first; each level starts on a multiple of lcm(block bytes, 4).
    offsets = [0] * n
    body = bytearray()
    for i in reversed(range(n)):
        pad = _pad(pos, align)
        body += b'\0' * pad
        pos += pad
        offsets[i] = pos
        body += levels[i]
        pos += len(levels[i])
    head = IDENTIFIER + struct.pack('<9I', f.vk, 1, width, height, 0, 0, 1, n, 0)
    head += struct.pack('<4I2Q', dfd_off, len(dfd), kvd_off if kvd else 0, len(kvd), 0, 0)
    for i in range(n):
        head += struct.pack('<3Q', offsets[i], len(levels[i]), len(levels[i]))
    data = head + dfd + kvd + bytes(body)
    if path is not None:
        atomic_write(path, data)
    return data


@dataclass
class Ktx2:
    fmt: Fmt
    width: int
    height: int
    levels: list[bytes]
    kv: dict[str, str]
    dfd: dict
    offsets: list[int] = field(default_factory=list)


def read_ktx2(src: Path | bytes) -> Ktx2:
    """Parse and validate a KTX2 file this module can write. Raises ValueError on anything off-spec
    for that subset (identifier, header fields, index ranges, alignment, level order and sizes, DFD)."""
    b = Path(src).read_bytes() if isinstance(src, (str, Path)) else bytes(src)
    if b[:12] != IDENTIFIER:
        raise ValueError('not a KTX2 file (bad identifier)')
    vk, type_size, w, h, d, layers, faces, nlev, scheme = struct.unpack_from('<9I', b, 12)
    dfd_off, dfd_len, kvd_off, kvd_len, sgd_off, sgd_len = struct.unpack_from('<4I2Q', b, 48)
    if vk not in BY_VK:
        raise ValueError(f'vkFormat {vk} is not one this pipeline writes')
    f = BY_VK[vk]
    if type_size != 1 or d != 0 or layers != 0 or faces != 1 or scheme != 0 or sgd_len != 0 or sgd_off != 0:
        raise ValueError('expected a plain 2D texture: typeSize 1, depth 0, layers 0, faces 1, no supercompression')
    if w < 1 or h < 1 or nlev < 1:
        raise ValueError('zero size or level count')
    dims = mip_dims(w, h)
    if nlev != len(dims):
        raise ValueError(f'levelCount {nlev}, full chain needs {len(dims)}')
    if dfd_off != 80 + 24 * nlev or dfd_off % 4:
        raise ValueError('dfd does not follow the level index')
    dfd_bytes = b[dfd_off:dfd_off + dfd_len]
    if dfd_bytes != build_dfd(f):
        raise ValueError(f'DFD does not match the canonical descriptor for {f.name}')
    kv = {}
    if kvd_len:
        if kvd_off != dfd_off + dfd_len:
            raise ValueError('kvd does not follow the dfd')
        p, end = kvd_off, kvd_off + kvd_len
        while p < end:
            n, = struct.unpack_from('<I', b, p)
            entry = b[p + 4:p + 4 + n]
            k, _, v = entry.partition(b'\0')
            kv[k.decode()] = v.rstrip(b'\0').decode()
            p += 4 + n + _pad(n, 4)
        if p != end:
            raise ValueError('kvd length mismatch')
    align = math.lcm(f.block_bytes, 4)
    levels, offsets, prev = [], [], None
    for i in range(nlev):
        off, length, ulength = struct.unpack_from('<3Q', b, 80 + 24 * i)
        lw, lh = dims[i]
        if length != level_size(f, lw, lh) or ulength != length:
            raise ValueError(f'level {i} length {length}, expected {level_size(f, lw, lh)}')
        if off % align or off + length > len(b):
            raise ValueError(f'level {i} offset {off} misaligned or out of range')
        if prev is not None and off >= prev:
            raise ValueError('levels must be stored smallest first')
        prev = off
        offsets.append(off)
        levels.append(b[off:off + length])
    return Ktx2(f, w, h, levels, kv, parse_dfd(dfd_bytes), offsets)


# ---------------------------------------------------------------- mip chains

def _resize_f(arr: np.ndarray, w: int, h: int, flt) -> np.ndarray:
    """Resize a float HxWxC array channel by channel in 32-bit float (PIL mode F)."""
    chans = [np.asarray(Image.fromarray(np.ascontiguousarray(arr[..., c])).resize((w, h), flt))
             for c in range(arr.shape[2])]
    return np.stack(chans, axis=-1).astype(np.float32)


def box_down(arr: np.ndarray, w: int, h: int) -> np.ndarray:
    return _resize_f(arr, w, h, Image.BOX)


def mip_chain(img: np.ndarray, kind: str) -> list[np.ndarray]:
    """Float images for every level from a level-0 float image in [0, 1], HxWxC.

    kind 'color': sRGB color plus straight alpha; averaged in linear light with premultiplied alpha
      so transparent texels do not bleed dark fringes into smaller levels.
    kind 'normal': tangent-space normals encoded n*0.5+0.5; averaged then renormalized.
    kind 'color_linear': color plus straight alpha for a non-sRGB texture: premultiplied average
      of the stored values.
    kind 'linear': plain average (roughness).
    Each level is box-filtered from the one above it.
    """
    h, w = img.shape[:2]
    levels = [img.astype(np.float32)]
    if kind in ('color', 'color_linear'):
        a = img[..., 3:4]
        rgb0 = srgb_to_linear(img[..., :3]) if kind == 'color' else img[..., :3]
        work = np.concatenate([rgb0 * a, a], axis=-1)
    else:
        work = img.astype(np.float32)
    for lw, lh in mip_dims(w, h)[1:]:
        work = box_down(work, lw, lh)
        if kind in ('color', 'color_linear'):
            a = np.clip(work[..., 3:4], 0, 1)
            rgb = np.where(a > 1e-6, work[..., :3] / np.maximum(a, 1e-6), 0.0)
            rgb = linear_to_srgb(rgb) if kind == 'color' else np.clip(rgb, 0, 1)
            levels.append(np.concatenate([rgb, a], axis=-1).astype(np.float32))
        elif kind == 'normal':
            n = work[..., :3] * 2 - 1
            ln = np.linalg.norm(n, axis=-1, keepdims=True)
            n = np.where(ln > 1e-6, n / np.maximum(ln, 1e-6), np.array([0, 0, 1], np.float32))
            out = np.concatenate([n * 0.5 + 0.5, work[..., 3:]], axis=-1) if work.shape[2] > 3 else n * 0.5 + 0.5
            levels.append(out.astype(np.float32))
        else:
            levels.append(np.clip(work, 0, 1))
    return levels


# ---------------------------------------------------------------- block encoders

_ASTC_CTX: dict = {}


def _astc_ctx(f: Fmt, quality: str, threads: int):
    import astc_encoder as a
    key = (f.vk, quality, threads)
    if key not in _ASTC_CTX:
        profile = a.ASTCProfile.LDR_SRGB if f.srgb else a.ASTCProfile.LDR
        preset = getattr(a.ASTCQualityPreset, quality.upper())
        cfg = a.ASTCConfig(profile, f.block[0], f.block[1], 1, preset)
        _ASTC_CTX[key] = a.ASTCContext(cfg, threads=threads)
    return _ASTC_CTX[key]


def _pad_to_blocks(rgba: np.ndarray, bw: int, bh: int) -> np.ndarray:
    h, w = rgba.shape[:2]
    ph, pw = _pad(h, bh), _pad(w, bw)
    return np.pad(rgba, ((0, ph), (0, pw), (0, 0)), mode='edge') if (ph or pw) else rgba


def encode_level(level_u8: np.ndarray, f: Fmt, quality: str = 'medium', threads: int = 4) -> bytes:
    """Encode one HxWxC uint8 level (C = 1 or 4) into the format's block bytes."""
    if level_u8.ndim == 2:
        level_u8 = level_u8[..., None]
    h, w, c = level_u8.shape
    if f.model == MODEL_RGBSDA:
        if f.channels == 1:
            return np.ascontiguousarray(level_u8[..., 0]).tobytes()
        return np.ascontiguousarray(_as_rgba(level_u8)).tobytes()
    rgba = np.ascontiguousarray(_as_rgba(level_u8))
    if f.model == MODEL_ASTC:
        import astc_encoder as a
        img = a.ASTCImage(a.ASTCType.U8, w, h, 1, rgba.tobytes())
        swz = a.ASTCSwizzle.from_str('RRR1' if c == 1 else 'RGBA')
        return _astc_ctx(f, quality, threads).compress(img, swz)
    import etcpak
    padded = np.ascontiguousarray(_pad_to_blocks(rgba, 4, 4))
    ph, pw = padded.shape[:2]
    if f.model == MODEL_BC7:
        return etcpak.compress_bc7(padded.tobytes(), pw, ph, etcpak.BC7CompressBlockParams())
    if f.model == MODEL_BC4:
        return etcpak.compress_bc4(padded.tobytes(), pw, ph)
    raise ValueError(f'no encoder for {f.name}')


def _as_rgba(x: np.ndarray) -> np.ndarray:
    c = x.shape[2]
    if c == 4:
        return x
    if c == 1:
        return np.concatenate([x, x, x, np.full_like(x, 255)], axis=-1)
    if c == 3:
        return np.concatenate([x, np.full_like(x[..., :1], 255)], axis=-1)
    raise ValueError(f'{c} channels')


def pack_texture(path: Path | None, img: np.ndarray, role: str, profile: str, astc_block: str = '4x4',
                 quality: str = 'medium', threads: int = 4, kv: dict | None = None, srgb: bool = True) -> bytes:
    """Build the full mip chain for one role and write it as KTX2.

    img: float level 0 in [0, 1]. albedo: HxWx4 sRGB + alpha. normal: HxWx3 encoded normals, or
    HxWx4 with the height in alpha (pbr.height_unorm; three channels get alpha 1.0 = no height).
    Each smaller level's height is the average of the level above. rough: HxW or HxWx1.
    """
    f = format_for(profile, role, astc_block, srgb)
    if role == 'rough' and img.ndim == 2:
        img = img[..., None]
    kind = {'albedo': 'color' if srgb else 'color_linear', 'normal': 'normal', 'rough': 'linear'}[role]
    if role == 'normal' and img.shape[2] == 3:
        img = np.concatenate([img, np.ones_like(img[..., :1])], axis=-1)
    chain = mip_chain(img, kind)
    levels = [encode_level(to_u8(lv), f, quality, threads) for lv in chain]
    h, w = img.shape[:2]
    return write_ktx2(path, f, w, h, levels, kv)


def decode_level(k: Ktx2, i: int = 0) -> np.ndarray:
    """Decode one level to HxWx4 uint8 RGBA (raw formats need no decoder; compressed ones use
    texture2ddecoder, an independent decoder, so tests do not just trust the encoder)."""
    w, h = mip_dims(k.width, k.height)[i]
    data = k.levels[i]
    f = k.fmt
    if f.model == MODEL_RGBSDA:
        arr = np.frombuffer(data, np.uint8).reshape(h, w, f.channels)
        return _as_rgba(arr.copy())
    import texture2ddecoder as t
    if f.model == MODEL_ASTC:
        raw = t.decode_astc(data, w, h, f.block[0], f.block[1])
        bgra = np.frombuffer(raw, np.uint8).reshape(h, w, 4)
    else:
        pw, ph = w + _pad(w, 4), h + _pad(h, 4)
        raw = (t.decode_bc7 if f.model == MODEL_BC7 else t.decode_bc4)(data, pw, ph)
        bgra = np.frombuffer(raw, np.uint8).reshape(ph, pw, 4)[:h, :w]
    rgba = bgra[..., [2, 1, 0, 3]].copy()
    if f.model == MODEL_BC4:
        rgba[..., 1] = rgba[..., 2] = rgba[..., 0]
        rgba[..., 3] = 255
    return rgba
