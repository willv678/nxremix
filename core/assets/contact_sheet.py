#!/usr/bin/env python3
"""Pack dumped `{hash}.png` textures into labeled contact sheets for VLM classification.

  contact_sheet.py <dump dir> <out dir> [--grid 5] [--size 1024]

Writes <out dir>/sheet_NNNN.png (grid x grid cells on a size x size canvas, 25 per 1024x1024 sheet
by default) and <out dir>/sheets.json, the manifest that maps each cell number back to its hash.

Each cell shows the texture fit to the cell (aspect kept; small textures enlarged with nearest
neighbour so the VLM sees real pixels, not blur) over a checkerboard where it is transparent, and a
label band with the cell number (what the VLM answers with), the first 8 hash digits and the source
size. Order is by hash, so a rerun on the same dump makes the same sheets.

The manifest also carries per-texture statistics (alpha use, saturation, edge density, tileability,
aspect) so classify_mlx.py's heuristic fallback can work without reopening the dumps.

Contact sheets are game-derived: the out dir must be outside this repo.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from common import atomic_write, guard_outside_repo, list_dumps, load_rgba, log  # noqa: E402

LABEL_H = 18
PAD = 3
MANIFEST_VERSION = 1


def texture_stats(rgba: np.ndarray) -> dict:
    """Cheap image statistics the heuristic classifier uses. All in [0, 1] unless noted."""
    h, w = rgba.shape[:2]
    f = rgba.astype(np.float32) / 255.0
    a = f[..., 3]
    rgb = f[..., :3]
    mx, mn = rgb.max(-1), rgb.min(-1)
    sat = np.where(mx > 1e-3, (mx - mn) / np.maximum(mx, 1e-3), 0.0)
    lum = rgb @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    gx = np.abs(np.diff(lum, axis=1)).mean() if w > 1 else 0.0
    gy = np.abs(np.diff(lum, axis=0)).mean() if h > 1 else 0.0
    # Tileability: how much the wrap-around seam differs from an ordinary neighbour step. Near 1 for
    # a tiling texture, large for a non-tiling one.
    if w > 2 and h > 2:
        inner = np.abs(np.diff(lum, axis=1)).mean() + np.abs(np.diff(lum, axis=0)).mean() + 1e-4
        seam = np.abs(lum[:, 0] - lum[:, -1]).mean() + np.abs(lum[0, :] - lum[-1, :]).mean()
        seam_ratio = float(seam / inner)
    else:
        seam_ratio = 1.0
    q = (rgba[..., :3] >> 3).reshape(-1, 3)
    uniq = len(np.unique(q[:, 0].astype(np.int32) << 10 | q[:, 1].astype(np.int32) << 5 | q[:, 2]))
    # Vertical gradient smoothness: skies change slowly down the image and barely across it.
    return {
        'width': int(w), 'height': int(h),
        'aspect': round(w / h, 4),
        'alpha_mean': round(float(a.mean()), 4),
        'alpha_transparent': round(float((a < 0.02).mean()), 4),
        'alpha_binary': round(float(((a < 0.02) | (a > 0.98)).mean()), 4),
        'sat_mean': round(float(sat.mean()), 4),
        'lum_mean': round(float(lum.mean()), 4),
        'edge_x': round(float(gx), 5), 'edge_y': round(float(gy), 5),
        'seam_ratio': round(seam_ratio, 4),
        'colors_5bit': int(uniq),
        'blue_bias': round(float((rgb[..., 2] - rgb[..., 0]).mean()), 4),
    }


def _checker(w: int, h: int, sq: int = 8) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w]
    c = (((xx // sq) + (yy // sq)) % 2).astype(np.uint8)
    out = np.where(c[..., None] == 1, np.uint8(205), np.uint8(150))
    return np.repeat(out, 3, axis=-1)


def _font():
    try:
        return ImageFont.load_default(size=13)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def render_cell(rgba: np.ndarray, cw: int, ch: int) -> tuple[Image.Image, tuple]:
    """The thumbnail composited over a checkerboard, and its box inside the (cw x ch) area."""
    h, w = rgba.shape[:2]
    s = min(cw / w, ch / h)
    tw, th = max(1, int(w * s)), max(1, int(h * s))
    im = Image.fromarray(rgba, 'RGBA')
    im = im.resize((tw, th), Image.NEAREST if s >= 1 else Image.LANCZOS)
    bg = Image.fromarray(_checker(tw, th), 'RGB').convert('RGBA')
    bg.alpha_composite(im)
    return bg.convert('RGB'), ((cw - tw) // 2, (ch - th) // 2, tw, th)


def build_sheets(dump_dir: Path, out_dir: Path, grid: int = 5, size: int = 1024, allow_repo: bool = False) -> dict:
    guard_outside_repo(out_dir, 'contact sheets', allow_repo)
    dumps = list_dumps(dump_dir)
    if not dumps:
        raise SystemExit(f'no {{hash}}.png textures in {dump_dir}')
    out_dir.mkdir(parents=True, exist_ok=True)
    per = grid * grid
    cell = size // grid
    font = _font()
    manifest = {'version': MANIFEST_VERSION, 'grid': grid, 'size': size, 'cell': cell,
                'dump_dir': str(Path(dump_dir).resolve()), 'count': len(dumps), 'sheets': []}
    for si in range(0, len(dumps), per):
        chunk = dumps[si:si + per]
        sheet = Image.new('RGB', (size, size), (32, 32, 36))
        draw = ImageDraw.Draw(sheet)
        cells = []
        for ci, (h, p) in enumerate(chunk):
            rgba = load_rgba(p)
            gx, gy = (ci % grid) * cell, (ci // grid) * cell
            thumb, (bx, by, bw, bh) = render_cell(rgba, cell - 2 * PAD, cell - 2 * PAD - LABEL_H)
            ox, oy = gx + PAD + bx, gy + PAD + by
            sheet.paste(thumb, (ox, oy))
            label = f'{ci + 1:02d}  {h[:8]}  {rgba.shape[1]}x{rgba.shape[0]}'
            ly = gy + cell - PAD - LABEL_H
            draw.rectangle([gx + PAD, ly, gx + cell - PAD - 1, ly + LABEL_H - 1], fill=(0, 0, 0))
            draw.text((gx + PAD + 3, ly + 2), label, fill=(255, 255, 255), font=font)
            draw.rectangle([gx, gy, gx + cell - 1, gy + cell - 1], outline=(70, 70, 78))
            cells.append({'cell': ci + 1, 'hash': h, 'src': p.name, 'box': [ox, oy, bw, bh],
                          'stats': texture_stats(rgba)})
        name = f'sheet_{si // per:04d}.png'
        import io
        buf = io.BytesIO()
        sheet.save(buf, format='PNG')
        atomic_write(out_dir / name, buf.getvalue())
        manifest['sheets'].append({'file': name, 'cells': cells})
    atomic_write(out_dir / 'sheets.json', (json.dumps(manifest, indent=1) + '\n').encode())
    log(f'{len(dumps)} textures -> {len(manifest["sheets"])} sheet(s) in {out_dir}')
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('dump_dir', type=Path)
    ap.add_argument('out_dir', type=Path)
    ap.add_argument('--grid', type=int, default=5, help='cells per side (default 5: 25 per sheet)')
    ap.add_argument('--size', type=int, default=1024, help='sheet edge in pixels (default 1024)')
    ap.add_argument('--allow-repo', action='store_true', help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    build_sheets(a.dump_dir, a.out_dir, a.grid, a.size, a.allow_repo)


if __name__ == '__main__':
    main()
