#!/usr/bin/env python3
"""Sample KTX2 files for testing nvn_mtl's C reader (nvn_remix.inc nxr_ktx2_load) against this
packer's output, without a game.

  ktx2_interop.py [out dir]        (default /tmp/nxremix_ktx2_interop)

Writes one override set per profile, each an albedo, a normal and a roughness map, named the way
DM_TEX_OVERRIDE_DIR wants them:

  a0a0a0a0a0a0a001_{albedo,normal,rough}.ktx2   rgba8   vkFormat 43 / 37 / 37
  a0a0a0a0a0a0a002_{albedo,normal,rough}.ktx2   bc7     vkFormat 146 / 145 / 139 (BC4)
  a0a0a0a0a0a0a003_{albedo,normal,rough}.ktx2   astc    vkFormat 158 / 157 / 157

All are 304x176 (not a power of two, so the 1-pixel clamp and partial blocks are exercised) with
the full 9-level chain. Content is built to be checked texel by texel:
  - level 0: four flat quadrants (top-left, top-right, bottom-left, bottom-right), so a flipped
    orientation or a wrong row pitch shows
  - levels 1..8: one flat color each, different per level, so a swapped level order or offset shows

expected.tsv lists, per file and level: size, byte offset and length in the file, and the RGBA8 of
the top-left and bottom-right texels as decoded by an independent decoder (texture2ddecoder), i.e.
the stored values before any sRGB decode. Flat ASTC blocks decode exactly; BC7 may differ from the
intended color by a step or two, which is why the decoded value is what is listed.

Only the files above, expected.tsv and README.txt are written; nothing else in the folder is touched.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402

import ktx2  # noqa: E402
from common import atomic_write  # noqa: E402

DEFAULT_OUT = Path('/tmp/nxremix_ktx2_interop')
W, H = 304, 176
SETS = {'rgba8': 'a0a0a0a0a0a0a001', 'bc7': 'a0a0a0a0a0a0a002', 'astc': 'a0a0a0a0a0a0a003'}

# Level-0 quadrants (TL, TR, BL, BR) and one flat value per smaller level, per role. RGBA8.
QUADS = {
    'albedo': [(220, 40, 40, 255), (40, 200, 60, 255), (40, 70, 220, 255), (240, 240, 240, 255)],
    # +X, +Y, -X, flat normals (OpenGL +Y), encoded n * 0.5 + 0.5
    'normal': [(218, 128, 218, 255), (128, 218, 218, 255), (38, 128, 218, 255), (128, 128, 255, 255)],
    'rough': [(51, 51, 51, 255), (102, 102, 102, 255), (153, 153, 153, 255), (204, 204, 204, 255)],
}
LEVEL_COLORS = {
    'albedo': [(255, 128, 0, 255), (0, 255, 255, 255), (255, 0, 255, 255), (255, 255, 0, 255),
               (128, 0, 255, 255), (0, 128, 64, 255), (64, 64, 64, 255), (200, 160, 120, 255)],
    'normal': [(128, 128, 255, 255)] * 8,
    'rough': [(v, v, v, 255) for v in (24, 48, 72, 96, 120, 144, 168, 192)],
}


def level_image(role: str, level: int, w: int, h: int) -> np.ndarray:
    out = np.empty((h, w, 4), np.uint8)
    if level == 0:
        q = QUADS[role]
        out[:h // 2, :w // 2] = q[0]
        out[:h // 2, w // 2:] = q[1]
        out[h // 2:, :w // 2] = q[2]
        out[h // 2:, w // 2:] = q[3]
    else:
        out[:] = LEVEL_COLORS[role][level - 1]
    if role == 'rough':
        out = out[..., :1]       # one channel in; the encoder stores it as RRR1 (or BC4 R)
    return out


def write_set(out: Path, profile: str, h: str) -> list[str]:
    rows = []
    dims = ktx2.mip_dims(W, H)
    for role in ('albedo', 'normal', 'rough'):
        f = ktx2.format_for(profile, role)
        levels = [ktx2.encode_level(level_image(role, i, lw, lh), f) for i, (lw, lh) in enumerate(dims)]
        name = f'{h}_{role}.ktx2'
        ktx2.write_ktx2(out / name, f, W, H, levels,
                        {'NXRemix.source': h, 'NXRemix.role': role, 'NXRemix.class': 'INTEROP_TEST'})
        k = ktx2.read_ktx2(out / name)
        for i, (lw, lh) in enumerate(dims):
            d = ktx2.decode_level(k, i)
            tl, br = d[0, 0], d[lh - 1, lw - 1]
            rows.append('\t'.join(map(str, [name, f.vk, f.name, i, lw, lh, k.offsets[i], len(k.levels[i]),
                                            ','.join(map(str, tl)), ','.join(map(str, br))])))
    return rows


def write_all(out: Path = DEFAULT_OUT) -> Path:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rows = ['file\tvk_format\tformat\tlevel\twidth\theight\toffset\tlength\ttop_left_rgba\tbottom_right_rgba']
    for profile, h in SETS.items():
        rows += write_set(out, profile, h)
    atomic_write(out / 'expected.tsv', ('\n'.join(rows) + '\n').encode())
    atomic_write(out / 'README.txt', (__doc__.split('\n', 1)[1].strip() + '\n').encode())
    return out


if __name__ == '__main__':
    p = write_all(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT)
    print(f'wrote 9 KTX2 files, expected.tsv and README.txt to {p}')
