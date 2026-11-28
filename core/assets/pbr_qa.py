#!/usr/bin/env python3
"""Deterministic quality gates for replacement textures. NumPy and Pillow only: no model, no GPU.

  pbr_qa.py guard  <dump dir> [<dump dir> ...] [--rules texture_rules.yaml] [--json out.json] [--list]
                   classify every {hash}.png as colour or data map; with --rules, score the guard
                   against the hand labels (skip: true = not an albedo)
  pbr_qa.py tiling <image> [--stock <png>]            wrap seam + repetition scores for one image
  pbr_qa.py drift  <candidate> <stock>                CIELAB palette / contrast / sharpness drift
  pbr_qa.py check  <candidate> --stock <png> [--mode tiling|prop]     every gate, one verdict
  pbr_qa.py audit  <cache dir> <dump dir> [<dump dir> ...] [--hash H ...] [--json out.json]
                   every {hash}_albedo.ktx2 of an override folder against its stock dump

Three failure modes of replacing a game's textures with generated or CC0 material, each with a
measure and a gate (thresholds in GATES, calibrated on FE3H: docs/assets_v2_handoff.md):

1. A data map treated as a colour texture. `data_map_guard` reads the pixels and names what it sees:

     data_format   the dump manifest says one/two-channel, signed or float (common.DATA_METAL_FORMATS)
     flat          one colour everywhere
     font_atlas    one colour everywhere in RGB, the picture is in alpha (glyph sheets)
     normal_map    tangent-space normals: blue dominant, RGB*2-1 of unit length, red/green centred
     packed_mask   channel-packed masks: a channel that never changes while the others do, or large
                   areas of pure saturated primaries (red / yellow / green data, not paint)
     grey_mask     R = G = B nearly everywhere (light maps, occlusion, line art, cutout masks)
     alpha_atlas   transparent regions with soft (antialiased) alpha: UI sheets, effects
     alpha_cutout  transparent regions with hard alpha: foliage, thatch edges, face cutouts
     color         none of the above

   verdict: `block` (never give it PBR maps), `review` (alpha_cutout: a colour texture, but relief
   and parallax on a cutout need a look) or `pass`.

2. A tile that shows its repeat. `seam_score` measures the jump across the wrap edges (left/right
   and top/bottom) in CIELAB against the texture's own neighbour steps; `repetition_score` measures
   what survives at mid distance, when the mips have removed the fine detail: the tile's
   low-frequency CIELAB spread (`macro_dE`, at most 4 cycles per tile; this is what the eye picks
   up as a grid) and the highest side peak of its autocorrelation (`ac_peak`, by FFT: a tile that
   contains copies of itself).

3. An albedo that drifted from the game's palette. `palette_drift` compares candidate and stock at
   the stock's size in CIELAB: mean L*, a*, b*, contrast (L* spread), chroma, and sharpness
   (variance of the Laplacian of L*). Catches bleached, flat and over-smoothed outputs.

Everything takes arrays (HxWx3/4, uint8 or float 0..1), so the importer and tests call it directly.
Reading a dump or a cache never writes to it; --json output must be outside this repo.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (data_format_name, guard_outside_repo, list_dumps, load_rgba, log,  # noqa: E402
                    read_dump_manifest, srgb_to_linear, linear_to_srgb)

QA_VERSION = 1

# Every threshold in one place. docs/assets_v2_handoff.md has the measurements behind them.
GATES = {
    # data-map guard
    'flat_std': 1.5 / 255,        # a channel that moves less than this is constant
    'normal_unit': 0.85,          # share of texels whose decoded vector has length 1 +- 0.12
    'normal_blue': 0.85,          # share of texels with blue >= red, green and > 0.5
    'normal_rg_centre': 0.10,     # |mean(red, green) - 0.5| at most this
    'grey_share': 0.85,           # share of texels with max - min channel <= 2.5/255
    'neon_share': 0.20,           # share of texels with saturation > 0.85 and value > 0.35
    'alpha_clear': 0.02,          # share of fully transparent texels that makes it a cutout / atlas
    'alpha_soft': 0.02,           # share of partly transparent texels that makes it an atlas
    # wrap seam
    'seam_ratio': 2.0,            # wrap step / median interior step (worst axis), and ...
    'seam_dE': 2.5,               # ... the wrap step itself, mean CIELAB dE across the edge
    'seam_vs_stock': 1.5,         # with stock: an axis may be this x the stock's own ratio (a joint on
                                  # the tile border is a step the game's texture has too)
    'seam_stock_open': 4.0,       # a stock ratio above this: the texture never tiled on that axis
                                  # (wall strips, panels, atlases), so the axis is not judged
    # repetition
    'macro_dE': 7.0,              # no stock given: low-frequency spread above this shows a grid
    'macro_vs_stock': 1.35,       # with stock: candidate macro_dE <= this x stock ...
    'macro_slack_dE': 1.0,        # ... + this
    'ac_peak': 0.80,              # no stock: a side peak above this is a cloned tile
    'ac_vs_stock': 0.20,          # with stock: candidate peak <= stock peak + this
    # palette drift, candidate against stock
    'dL': 6.0,                    # |mean L* shift|
    'dab': 5.0,                   # mean (a*, b*) shift, Euclidean
    'contrast_lo': 0.85,          # L* spread ratio, candidate / stock
    'contrast_hi': 1.50,
    'tone_shift': 2.5,            # shift of the 5th (shadows) or 95th (highlights) L* percentile
    'chroma_lo': 0.65,            # mean chroma ratio (only judged when the stock has colour)
    'chroma_hi': 1.60,
    'sharp_lo': 0.30,             # Laplacian variance ratio at the stock's size: below = over-smoothed.
                                  # Low on purpose: a BC1 stock's Laplacian is partly block noise, and a
                                  # clean replacement of the same detail measures 0.4 to 0.6
    'sharp_hi': 6.0,              # above = noise or over-sharpening (warning only)
}

BLOCK_KINDS = ('data_format', 'flat', 'font_atlas', 'normal_map', 'packed_mask', 'grey_mask', 'alpha_atlas')
REVIEW_KINDS = ('alpha_cutout',)
KINDS = BLOCK_KINDS + REVIEW_KINDS + ('color',)


# ---------------------------------------------------------------- colour

_M_RGB2XYZ = np.array([[0.4124564, 0.3575761, 0.1804375],
                       [0.2126729, 0.7151522, 0.0721750],
                       [0.0193339, 0.1191920, 0.9503041]], np.float32)
_WHITE = np.array([0.95047, 1.0, 1.08883], np.float32)   # D65


def as_float(img: np.ndarray) -> np.ndarray:
    """HxW[xC] uint8 or float -> float32 in 0..1."""
    a = np.asarray(img)
    return a.astype(np.float32) / 255.0 if a.dtype == np.uint8 else a.astype(np.float32)


def srgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """sRGB (0..1, last axis RGB) -> CIELAB D65 (L* 0..100)."""
    xyz = srgb_to_linear(np.clip(as_float(rgb)[..., :3], 0, 1)) @ _M_RGB2XYZ.T / _WHITE
    f = np.where(xyz > 216 / 24389, np.cbrt(np.maximum(xyz, 1e-9)), (24389 / 27 * xyz + 16) / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])],
                    -1).astype(np.float32)


def lab_to_srgb(lab: np.ndarray) -> np.ndarray:
    """CIELAB D65 -> sRGB in 0..1 (out-of-gamut values are clipped)."""
    lab = np.asarray(lab, np.float32)
    fy = (lab[..., 0] + 16) / 116
    f = np.stack([fy + lab[..., 1] / 500, fy, fy - lab[..., 2] / 200], -1)
    xyz = np.where(f ** 3 > 216 / 24389, f ** 3, (116 * f - 16) * 27 / 24389) * _WHITE
    return linear_to_srgb(xyz @ np.linalg.inv(_M_RGB2XYZ).T)


def area_resize(img: np.ndarray, w: int, h: int) -> np.ndarray:
    """Float image -> w x h. Shrinking averages whole source texels (box), so no detail aliases in;
    enlarging is bicubic."""
    from PIL import Image
    x = as_float(img)
    if x.shape[0] == h and x.shape[1] == w:
        return x
    shrink = w <= x.shape[1] and h <= x.shape[0]
    flt = Image.BOX if shrink else Image.BICUBIC
    planes = x[..., None] if x.ndim == 2 else x
    out = np.stack([np.asarray(Image.fromarray(np.ascontiguousarray(planes[..., c]), 'F').resize((w, h), flt))
                    for c in range(planes.shape[2])], -1)
    return out[..., 0] if x.ndim == 2 else out


# ---------------------------------------------------------------- 1. data-map guard

def _sample(rgba: np.ndarray, max_px: int = 1 << 19) -> np.ndarray:
    """A regular subsample of at most about max_px texels (statistics do not need 16 M of them)."""
    h, w = rgba.shape[:2]
    step = int(np.ceil(np.sqrt(h * w / max_px))) if h * w > max_px else 1
    return rgba[::step, ::step]


def data_map_features(rgba: np.ndarray) -> dict:
    """The numbers the guard decides on, from an RGBA8 (or RGB) texture. Colour statistics are taken
    over visible texels (alpha >= 0.5) when there are any."""
    a = np.asarray(rgba)
    if a.ndim == 2:
        a = np.stack([a, a, a], -1)
    a = _sample(a)
    x = as_float(a)
    rgb = x[..., :3]
    al = x[..., 3] if x.shape[2] > 3 else np.ones(x.shape[:2], np.float32)
    f = {'alpha_clear': float((al < 0.03).mean()), 'alpha_soft': float(((al >= 0.03) & (al <= 0.97)).mean())}
    vis = al >= 0.5
    p = rgb[vis] if vis.mean() > 0.02 else rgb.reshape(-1, 3)
    sd = p.std(0)
    f['rgb_std'] = float(sd.max())
    f['const_channels'] = int((sd < GATES['flat_std']).sum())
    n = p * 2 - 1
    f['normal_unit'] = float((np.abs(np.linalg.norm(n, axis=1) - 1) < 0.12).mean())
    f['normal_blue'] = float(((p[:, 2] >= p[:, 0] - 0.02) & (p[:, 2] >= p[:, 1] - 0.02) & (p[:, 2] > 0.5)).mean())
    f['normal_rg_centre'] = float(np.abs(p[:, :2].mean(0) - 0.5).max())
    mx, mn = p.max(1), p.min(1)
    sat = (mx - mn) / np.maximum(mx, 1e-3)
    f['sat_mean'] = float(sat.mean())
    f['neon_share'] = float(((sat > 0.85) & (mx > 0.35)).mean())
    f['grey_share'] = float(((mx - mn) <= 2.5 / 255).mean())
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in f.items()}


def data_map_guard(rgba: np.ndarray, manifest_row: dict | None = None) -> dict:
    """-> {kind, verdict ('block' | 'review' | 'pass'), reason, features}. See the module text."""
    f = data_map_features(rgba)
    g = GATES
    has_alpha = f['alpha_clear'] > g['alpha_clear'] or f['alpha_soft'] > g['alpha_soft']
    fmt = data_format_name(manifest_row)
    if fmt:
        kind, why = 'data_format', f'source format {fmt}: the PNG is not the texture'
    elif f['const_channels'] == 3:
        kind = 'font_atlas' if has_alpha else 'flat'
        why = 'RGB is one colour; the picture is in alpha' if has_alpha else 'one colour everywhere'
    elif (f['normal_unit'] >= g['normal_unit'] and f['normal_blue'] >= g['normal_blue']
          and f['normal_rg_centre'] <= g['normal_rg_centre']):
        kind = 'normal_map'
        why = (f"{f['normal_unit']:.0%} of texels decode to unit vectors, blue dominant in "
               f"{f['normal_blue']:.0%}")
    elif f['grey_share'] >= g['grey_share']:
        kind, why = 'grey_mask', f"R = G = B in {f['grey_share']:.0%} of texels"
    elif f['const_channels'] in (1, 2):
        kind, why = 'packed_mask', f"{f['const_channels']} channel(s) constant while the rest vary"
    elif f['neon_share'] >= g['neon_share'] and not has_alpha:
        kind, why = 'packed_mask', f"{f['neon_share']:.0%} of texels are pure saturated primaries"
    elif has_alpha:
        soft = f['alpha_soft'] >= g['alpha_soft']
        kind = 'alpha_atlas' if soft else 'alpha_cutout'
        why = (f"{f['alpha_clear']:.0%} transparent, {f['alpha_soft']:.0%} partly transparent"
               + (' (soft edges: UI sheet or effect)' if soft else ' (hard edges: cutout)'))
    else:
        kind, why = 'color', 'reads as a colour texture'
    verdict = 'block' if kind in BLOCK_KINDS else 'review' if kind in REVIEW_KINDS else 'pass'
    return {'kind': kind, 'verdict': verdict, 'reason': why, 'features': f}


def guard_dump(dump_dirs: list[Path]) -> dict[str, dict]:
    """hash -> guard result for every texture in the dump folders (a hash seen twice is read once)."""
    out: dict[str, dict] = {}
    for d in dump_dirs:
        man = read_dump_manifest(d)
        for h, p in list_dumps(d):
            if h not in out:
                r = data_map_guard(load_rgba(p), man.get(h))
                r['dump'] = Path(d).name
                out[h] = r
    return out


def is_data_label(rule: dict | None) -> bool | None:
    """The hand label a rules entry carries: True = not a colour albedo (`skip: true`, or a UI/font
    sheet), False = a colour texture, None = no label."""
    if not rule or 'class' not in rule:
        return None
    return bool(rule.get('skip')) or rule['class'] == 'UI_FONT'


def _prf(tp: int, fp: int, fn: int, tn: int) -> dict:
    return {'tp': tp, 'fp': fp, 'fn': fn, 'tn': tn,
            'precision': round(tp / (tp + fp), 4) if tp + fp else None,
            'recall': round(tp / (tp + fn), 4) if tp + fn else None}


def score_guard(results: dict[str, dict], rules: dict[str, dict]) -> dict:
    """Precision and recall of the guard against the rules file's hand labels.

    Two populations: `all` (every labelled texture; positive = skip: true or class UI_FONT) and
    `env_pbr` (textures the rules class as ENV_PBR; positive = skip: true), which is the failure this
    guard exists for: a data map that the classifier called a world surface. Each is scored twice:
    `block` counts only block verdicts as detections, `block_or_review` also counts alpha cutouts."""
    out = {}
    for pop in ('all', 'env_pbr'):
        rows = []
        for h, r in results.items():
            rule = rules.get(h)
            truth = is_data_label(rule)
            if truth is None or (pop == 'env_pbr' and rule['class'] != 'ENV_PBR'):
                continue
            if pop == 'env_pbr':
                truth = bool(rule.get('skip'))
            rows.append((h, truth, r))
        sc = {'n': len(rows), 'positives': sum(t for _, t, _ in rows)}
        for name, hit in (('block', ('block',)), ('block_or_review', ('block', 'review'))):
            tp = sum(1 for _, t, r in rows if t and r['verdict'] in hit)
            fp = sum(1 for _, t, r in rows if not t and r['verdict'] in hit)
            fn = sum(1 for _, t, r in rows if t and r['verdict'] not in hit)
            sc[name] = _prf(tp, fp, fn, len(rows) - tp - fp - fn)
        sc['missed'] = sorted(h for h, t, r in rows if t and r['verdict'] == 'pass')
        sc['false_block'] = sorted(h for h, t, r in rows if not t and r['verdict'] == 'block')
        sc['review_on_color'] = sorted(h for h, t, r in rows if not t and r['verdict'] == 'review')
        kinds: dict[str, list[int]] = {}
        for _, t, r in rows:
            kinds.setdefault(r['kind'], [0, 0])[0 if t else 1] += 1
        sc['kinds'] = {k: {'labelled_data': v[0], 'labelled_color': v[1]} for k, v in sorted(kinds.items())}
        out[pop] = sc
    return out


# ---------------------------------------------------------------- 2. seam and repetition

def _lab_of(img: np.ndarray) -> np.ndarray:
    x = as_float(img)
    if x.ndim == 2:
        x = np.stack([x, x, x], -1)
    return srgb_to_lab(x[..., :3])


def seam_score(img: np.ndarray, stock_seam: dict | None = None) -> dict:
    """The jump across each wrap edge, in CIELAB.

    For an axis, the wrap step is the mean dE between the last line and the first (what bilinear
    filtering blends when the texture repeats); the interior steps are the same measure between every
    pair of neighbouring lines. `*_ratio` = wrap step / median interior step: about 1 for a texture
    that tiles. `lr` is the left/right edge pair, `tb` top/bottom. An axis fails when its ratio is
    above its limit and its step above GATES['seam_dE'] (a large ratio of two tiny numbers is not a
    visible seam). The limit is GATES['seam_ratio'], or, given the stock texture's own seam_score,
    GATES['seam_vs_stock'] x the stock's ratio on that axis when that is larger (a joint on the tile
    border is a step the game's texture has too). An axis whose stock ratio is above
    GATES['seam_stock_open'] is not judged (limit None): wall strips, panels and atlases never tiled
    on it."""
    lab = _lab_of(img)
    out = {}
    for name, ax in (('lr', 1), ('tb', 0)):
        d = np.linalg.norm(lab - np.roll(lab, 1, axis=ax), axis=-1)   # index 0: wrap, last -> first
        per_line = d.mean(axis=1 - ax)
        wrap, inner = float(per_line[0]), per_line[1:]
        med = float(np.median(inner)) + 1e-4
        out[f'{name}_dE'] = round(wrap, 3)
        out[f'{name}_ratio'] = round(wrap / med, 3)
        out[f'{name}_pctile'] = round(float((inner < wrap).mean()), 4)   # where the wrap step ranks
    out['ratio'] = max(out['lr_ratio'], out['tb_ratio'])
    out['dE'] = max(out['lr_dE'], out['tb_dE'])
    for n in ('lr', 'tb'):
        ref = stock_seam[f'{n}_ratio'] if stock_seam else 0.0
        out[f'{n}_limit'] = (None if ref > GATES['seam_stock_open']
                             else round(max(GATES['seam_ratio'], GATES['seam_vs_stock'] * ref), 3))
    bad = [n for n in ('lr', 'tb') if out[f'{n}_limit'] is not None
           and out[f'{n}_ratio'] > out[f'{n}_limit'] and out[f'{n}_dE'] > GATES['seam_dE']]
    out['seam_axes'] = bad
    out['pass'] = not bad
    return out


def repetition_score(img: np.ndarray, size: int = 256) -> dict:
    """How strongly a tile will read as a grid once it repeats, from its spectrum.

    The image is averaged down to size x size first, so scores do not depend on resolution.

    macro_dE     RMS CIELAB distance from the tile's mean colour after a low-pass at 4 cycles per
                 tile: the light and dark (or warm and cool) patches that are still there at mid
                 distance, after the mips have removed stones and grain. These repeat with the tile's
                 period, so a large value is a visible grid.
    macro_share  the same low band's share of the L* variance.
    ac_peak      highest local maximum of the normalised autocorrelation of L* (detail above 2 cycles
                 per tile; Wiener-Khinchin, so wrap-around lags) at least 1/16 of a tile from zero
                 lag: near 1 when the tile contains shifted copies of itself.
    ac_period    that peak's lag as (x, y) fractions of the tile."""
    lab = _lab_of(area_resize(as_float(img)[..., :3] if np.asarray(img).ndim == 3 else as_float(img), size, size))
    fy = np.fft.fftfreq(size, 1 / size)[:, None]
    fx = np.fft.fftfreq(size, 1 / size)[None, :]
    rad = np.hypot(fx, fy)
    low = (rad <= 4.0) & (rad > 0)
    spec = [np.fft.fft2(lab[..., c]) for c in range(3)]
    n2 = float(size * size) ** 2
    macro_var = [float((np.abs(s[low]) ** 2).sum()) / n2 for s in spec]
    total_l = float((np.abs(spec[0][rad > 0]) ** 2).sum()) / n2
    hp = np.where(rad > 2.0, spec[0], 0)
    ac = np.real(np.fft.ifft2(np.abs(hp) ** 2))
    ac = ac / max(float(ac[0, 0]), 1e-12)
    dy = np.minimum(np.arange(size), size - np.arange(size))[:, None]
    dx = np.minimum(np.arange(size), size - np.arange(size))[None, :]
    far = np.hypot(dx, dy) >= size / 16
    nb = np.max([np.roll(ac, s, (0, 1)) for s in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (-1, -1), (1, -1), (-1, 1))], 0)
    cand = np.where(far & (ac >= nb), ac, -1.0)
    i = int(np.argmax(cand))
    py, px = divmod(i, size)
    peak = float(cand[py, px])
    return {'macro_dE': round(float(np.sqrt(sum(macro_var))), 3),
            'macro_dL': round(float(np.sqrt(macro_var[0])), 3),
            'macro_share': round(macro_var[0] / max(total_l, 1e-9), 4),
            'ac_peak': round(max(peak, 0.0), 4),
            'ac_period': [round(min(px, size - px) / size, 4), round(min(py, size - py) / size, 4)]}


def tiling_gate(img: np.ndarray, stock: np.ndarray | None = None) -> dict:
    """Seam and repetition for a texture meant to tile. With the stock texture, repetition is judged
    against it (a brick wall is periodic by nature; the question is whether the replacement is more
    so); without, against absolute limits."""
    g = GATES
    stock_seam = seam_score(stock) if stock is not None else None
    at = np.asarray(img)
    if stock is not None and at.shape[0] >= stock.shape[0] and at.shape[1] >= stock.shape[1]:
        # The ratio depends on resolution (an upscale has smaller neighbour steps), so the two are
        # compared at the stock's size. Averaging down keeps a step across the edge a step.
        at = area_resize(as_float(at)[..., :3], stock.shape[1], stock.shape[0])
    seam = seam_score(at, stock_seam)
    rep = repetition_score(img)
    fails, notes = [], []
    for n in seam['seam_axes']:
        fails.append(f"wrap seam on {n}: step {seam[f'{n}_dE']:.1f} dE, {seam[f'{n}_ratio']:.1f}x the interior "
                     f"step (limit {seam[f'{n}_limit']:.1f}x)")
    if rep['ac_peak'] > g['ac_peak']:
        notes.append(f"the tile repeats inside itself (autocorrelation {rep['ac_peak']:.2f} at lag "
                     f"{rep['ac_period']} of a tile): its visible period is shorter than the tile")
    out = {'seam': seam, 'repetition': rep}
    if stock is not None:
        ref = repetition_score(stock)
        out['stock_repetition'] = ref
        out['stock_seam'] = stock_seam
        for n in ('lr', 'tb'):
            if seam[f'{n}_limit'] is None:
                notes.append(f"the stock texture does not tile on {n} ({stock_seam[f'{n}_ratio']:.1f}x): "
                             f"that edge is not judged")
        lim = g['macro_vs_stock'] * ref['macro_dE'] + g['macro_slack_dE']
        if rep['macro_dE'] > lim:
            fails.append(f"mid-distance repeat: low-frequency spread {rep['macro_dE']:.1f} dE against the "
                         f"stock's {ref['macro_dE']:.1f} (limit {lim:.1f})")
        if rep['ac_peak'] > ref['ac_peak'] + g['ac_vs_stock']:
            fails.append(f"self-similar tile: autocorrelation peak {rep['ac_peak']:.2f} at {rep['ac_period']} "
                         f"against the stock's {ref['ac_peak']:.2f}")
    else:
        if rep['macro_dE'] > g['macro_dE']:
            fails.append(f"mid-distance repeat: low-frequency spread {rep['macro_dE']:.1f} dE "
                         f"(limit {g['macro_dE']:.1f})")
        if rep['ac_peak'] > g['ac_peak']:
            fails.append(f"self-similar tile: autocorrelation peak {rep['ac_peak']:.2f} at {rep['ac_period']}")
    out.update({'fails': fails, 'notes': notes, 'pass': not fails})
    return out


# ---------------------------------------------------------------- 3. palette and contrast drift

def _laplacian_var(L: np.ndarray, mask: np.ndarray | None = None) -> float:
    """Variance of the 4-neighbour Laplacian of L*, interior texels only (no wrap assumed). With a
    mask, only texels whose whole neighbourhood is inside it count."""
    lap = (L[:-2, 1:-1] + L[2:, 1:-1] + L[1:-1, :-2] + L[1:-1, 2:] - 4 * L[1:-1, 1:-1])
    if mask is not None:
        m = mask[1:-1, 1:-1] & mask[:-2, 1:-1] & mask[2:, 1:-1] & mask[1:-1, :-2] & mask[1:-1, 2:]
        if m.any():
            return float(lap[m].var())
    return float(lap.var())


def lab_stats(img: np.ndarray, mask: np.ndarray | None = None) -> dict:
    """Mean L*, a*, b*, the L* spread (standard deviation and 5..95 percentile range), mean chroma
    and Laplacian sharpness of one image. mask: texels to count (e.g. visible ones)."""
    lab = _lab_of(img)
    p = lab[mask] if mask is not None and mask.any() else lab.reshape(-1, 3)
    lo, hi = (float(v) for v in np.percentile(p[:, 0], (5, 95)))
    return {'L': round(float(p[:, 0].mean()), 3), 'a': round(float(p[:, 1].mean()), 3),
            'b': round(float(p[:, 2].mean()), 3), 'L_std': round(float(p[:, 0].std()), 3),
            'L_p5': round(lo, 3), 'L_p95': round(hi, 3), 'L_range': round(hi - lo, 3), 'chroma': round(float(np.hypot(p[:, 1], p[:, 2]).mean()), 3),
            'sharpness': round(_laplacian_var(lab[..., 0], mask), 4)}


def palette_drift(candidate: np.ndarray, stock: np.ndarray) -> dict:
    """Candidate albedo against the stock albedo, both at the stock's size (the candidate is averaged
    down, so its extra resolution is not counted as sharpness or as contrast).

    -> {stock, candidate (lab_stats each), dL, da, db, dab, dE (mean-colour distance), shadow_shift,
        highlight_shift, contrast_ratio, chroma_ratio, sharpness_ratio, fails [...], warns [...], pass}

    Fails: `bleached` / `darkened` (mean L* moved more than GATES['dL']), `lifted shadows` / `dulled
    highlights` (the 5th / 95th L* percentile moved towards the middle by more than
    GATES['tone_shift']: the pale, flat look with the mean unchanged), `colour cast` (a*, b* mean
    moved more than GATES['dab']), `flat` / `harsh` (L* spread ratio outside contrast_lo..hi),
    `desaturated` / `oversaturated` (chroma ratio, when the stock has colour to compare),
    `over-smoothed` (sharpness ratio under sharp_lo). A sharpness ratio above sharp_hi is a warning:
    usually real added detail, sometimes noise."""
    g = GATES
    s = as_float(stock)
    c = as_float(candidate)
    sh, sw = s.shape[:2]
    c = area_resize(c[..., :3], sw, sh)
    mask = s[..., 3] >= 0.5 if s.ndim == 3 and s.shape[2] > 3 and (s[..., 3] < 0.5).any() else None
    a, b = lab_stats(s, mask), lab_stats(c, mask)
    d = {'stock': a, 'candidate': b,
         'dL': round(b['L'] - a['L'], 3), 'da': round(b['a'] - a['a'], 3), 'db': round(b['b'] - a['b'], 3)}
    d['dab'] = round(float(np.hypot(d['da'], d['db'])), 3)
    d['dE'] = round(float(np.sqrt(d['dL'] ** 2 + d['dab'] ** 2)), 3)
    d['shadow_shift'] = round(b['L_p5'] - a['L_p5'], 3)
    d['highlight_shift'] = round(b['L_p95'] - a['L_p95'], 3)
    d['contrast_ratio'] = round(b['L_std'] / max(a['L_std'], 1e-3), 3)
    d['range_ratio'] = round(b['L_range'] / max(a['L_range'], 1e-3), 3)
    d['chroma_ratio'] = round(b['chroma'] / max(a['chroma'], 1e-3), 3)
    d['sharpness_ratio'] = round(b['sharpness'] / max(a['sharpness'], 1e-6), 3)
    fails, warns = [], []
    if d['dL'] > g['dL']:
        fails.append(f"bleached: mean L* {d['dL']:+.1f} (limit {g['dL']:.0f})")
    elif d['dL'] < -g['dL']:
        fails.append(f"darkened: mean L* {d['dL']:+.1f} (limit {g['dL']:.0f})")
    if d['shadow_shift'] > g['tone_shift'] and d['dL'] <= g['dL']:
        fails.append(f"lifted shadows (pale): 5th percentile L* {d['shadow_shift']:+.1f} (limit {g['tone_shift']})")
    if d['highlight_shift'] < -g['tone_shift'] and d['dL'] >= -g['dL']:
        fails.append(f"dulled highlights: 95th percentile L* {d['highlight_shift']:+.1f} (limit {g['tone_shift']})")
    if d['dab'] > g['dab']:
        fails.append(f"colour cast: a* {d['da']:+.1f}, b* {d['db']:+.1f} (limit {g['dab']:.0f})")
    if d['contrast_ratio'] < g['contrast_lo']:
        fails.append(f"flat: L* spread {d['contrast_ratio']:.2f}x the stock's (limit {g['contrast_lo']})")
    elif d['contrast_ratio'] > g['contrast_hi']:
        fails.append(f"harsh: L* spread {d['contrast_ratio']:.2f}x the stock's (limit {g['contrast_hi']})")
    if a['chroma'] >= 4.0:
        if d['chroma_ratio'] < g['chroma_lo']:
            fails.append(f"desaturated: chroma {d['chroma_ratio']:.2f}x the stock's (limit {g['chroma_lo']})")
        elif d['chroma_ratio'] > g['chroma_hi']:
            fails.append(f"oversaturated: chroma {d['chroma_ratio']:.2f}x the stock's (limit {g['chroma_hi']})")
    if d['sharpness_ratio'] < g['sharp_lo']:
        fails.append(f"over-smoothed: sharpness {d['sharpness_ratio']:.2f}x the stock's at the stock's size "
                     f"(limit {g['sharp_lo']})")
    elif d['sharpness_ratio'] > g['sharp_hi']:
        warns.append(f"much sharper than the stock ({d['sharpness_ratio']:.1f}x): check for noise")
    d.update({'fails': fails, 'warns': warns, 'pass': not fails})
    return d


# ---------------------------------------------------------------- all gates

def check(candidate: np.ndarray, stock: np.ndarray | None = None, mode: str = 'tiling',
          manifest_row: dict | None = None) -> dict:
    """Every gate for one candidate albedo. mode 'tiling' judges the wrap seam and repetition; mode
    'prop' (a unique, non-repeating surface) skips them. The guard runs on the candidate and, when
    given, on the stock texture it replaces (a candidate for a data map is refused whatever it looks
    like). -> {mode, guard, stock_guard, tiling, drift, fails, warns, pass}."""
    if mode not in ('tiling', 'prop'):
        raise ValueError(f'mode {mode!r}: tiling or prop')
    out: dict = {'version': QA_VERSION, 'mode': mode}
    fails, warns = [], []
    cg = data_map_guard(candidate)
    out['guard'] = cg
    # Transparency is judged on the stock (an upscaled cutout has soft edges and would read as a sheet).
    alpha_kind = cg['kind'] in ('alpha_atlas', 'alpha_cutout')
    if cg['verdict'] == 'block' and not (alpha_kind and stock is not None):
        fails.append(f"candidate looks like a data map ({cg['kind']}): {cg['reason']}")
    if stock is not None:
        sg = data_map_guard(stock, manifest_row)
        out['stock_guard'] = sg
        if sg['verdict'] == 'block':
            fails.append(f"the stock texture is a data map ({sg['kind']}): {sg['reason']}")
        elif sg['verdict'] == 'review':
            warns.append(f"the stock texture is an alpha cutout: {sg['reason']}")
        dr = palette_drift(candidate, stock)
        out['drift'] = dr
        fails += dr['fails']
        warns += dr['warns']
    if mode == 'tiling':
        tg = tiling_gate(candidate, stock)
        out['tiling'] = tg
        fails += tg['fails']
    out.update({'fails': fails, 'warns': warns, 'pass': not fails})
    return out


# ---------------------------------------------------------------- cache audit

def _decode_albedo(path: Path, max_px: int = 1024) -> np.ndarray:
    """An albedo KTX2's largest level no wider or taller than max_px, as RGBA8."""
    import ktx2
    k = ktx2.read_ktx2(path)
    dims = ktx2.mip_dims(k.width, k.height)
    i = next((j for j, (w, h) in enumerate(dims) if max(w, h) <= max_px), len(dims) - 1)
    return ktx2.decode_level(k, min(i, len(k.levels) - 1))


def audit(cache_dir: Path, dump_dirs: list[Path], hashes: list[str] | None = None,
          rules: dict[str, dict] | None = None) -> dict[str, dict]:
    """check() for every {hash}_albedo.ktx2 in an override folder that has a stock dump (the
    largest level up to 1024 px is decoded). Judged as tiling, where an axis the stock does not tile
    on is only held to the stock's own seam. Only world surfaces are judged: with rules, hashes whose
    class is not ENV_PBR, and skipped ones, are left out."""
    stock_of: dict[str, tuple[Path, dict | None]] = {}
    for d in dump_dirs:
        man = read_dump_manifest(d)
        for h, p in list_dumps(d):
            stock_of.setdefault(h, (p, man.get(h)))
    out = {}
    for p in sorted(Path(cache_dir).glob('*_albedo.ktx2')):
        h = p.name[:16]
        if h not in stock_of or (hashes and h not in hashes):
            continue
        rule = (rules or {}).get(h, {})
        if rule.get('class', 'ENV_PBR') != 'ENV_PBR' or rule.get('skip'):
            continue
        sp, row = stock_of[h]
        stock = load_rgba(sp)
        r = check(_decode_albedo(p), stock, 'tiling', row)
        r['file'] = p.name
        out[h] = r
    return out


# ---------------------------------------------------------------- CLI

def _load_rules(path: Path | None) -> dict:
    if not path:
        return {}
    from classify_mlx import load_rules
    return load_rules(path)


def _emit(obj, json_path: Path | None):
    if json_path:
        guard_outside_repo(json_path, 'QA results')
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(obj, indent=1) + '\n')
        log(f'wrote {json_path}')


def _print_score(sc: dict):
    for pop, s in sc.items():
        print(f"\n{pop}: {s['n']} labelled textures, {s['positives']} labelled data / not-albedo")
        for name in ('block', 'block_or_review'):
            m = s[name]
            print(f"  {name:16} precision {m['precision']}  recall {m['recall']}  "
                  f"(tp {m['tp']} fp {m['fp']} fn {m['fn']} tn {m['tn']})")
        print('  kinds (labelled data / labelled colour): '
              + ', '.join(f"{k} {v['labelled_data']}/{v['labelled_color']}" for k, v in s['kinds'].items()))
        for key in ('missed', 'false_block'):
            if s[key]:
                print(f"  {key}: {' '.join(s[key])}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    g = sub.add_parser('guard')
    g.add_argument('dump_dirs', type=Path, nargs='+')
    g.add_argument('--rules', type=Path)
    g.add_argument('--json', type=Path)
    g.add_argument('--list', action='store_true', help='print every texture, not only the totals')
    t = sub.add_parser('tiling')
    t.add_argument('image', type=Path)
    t.add_argument('--stock', type=Path)
    d = sub.add_parser('drift')
    d.add_argument('candidate', type=Path)
    d.add_argument('stock', type=Path)
    c = sub.add_parser('check')
    c.add_argument('candidate', type=Path)
    c.add_argument('--stock', type=Path)
    c.add_argument('--mode', choices=('tiling', 'prop'), default='tiling')
    c.add_argument('--json', type=Path)
    a = sub.add_parser('audit')
    a.add_argument('cache_dir', type=Path)
    a.add_argument('dump_dirs', type=Path, nargs='+')
    a.add_argument('--hash', nargs='*')
    a.add_argument('--rules', type=Path)
    a.add_argument('--json', type=Path)
    o = ap.parse_args(argv)

    if o.cmd == 'guard':
        res = guard_dump(o.dump_dirs)
        counts: dict[str, int] = {}
        for r in res.values():
            counts[r['kind']] = counts.get(r['kind'], 0) + 1
        if o.list:
            for h, r in sorted(res.items()):
                print(f"{h} {r['verdict']:6} {r['kind']:12} {r['reason']}")
        print(f'{len(res)} textures: ' + ', '.join(f'{k} {v}' for k, v in sorted(counts.items())))
        out = {'version': QA_VERSION, 'textures': res}
        rules = _load_rules(o.rules)
        if rules:
            out['score'] = score_guard(res, rules)
            _print_score(out['score'])
        _emit(out, o.json)
        return 0
    if o.cmd == 'tiling':
        r = tiling_gate(load_rgba(o.image), load_rgba(o.stock) if o.stock else None)
        print(json.dumps(r, indent=1))
        return 0 if r['pass'] else 1
    if o.cmd == 'drift':
        r = palette_drift(load_rgba(o.candidate), load_rgba(o.stock))
        print(json.dumps(r, indent=1))
        return 0 if r['pass'] else 1
    if o.cmd == 'check':
        r = check(load_rgba(o.candidate), load_rgba(o.stock) if o.stock else None, o.mode)
        print(json.dumps(r, indent=1))
        _emit(r, o.json)
        return 0 if r['pass'] else 1
    if o.cmd == 'audit':
        res = audit(o.cache_dir, o.dump_dirs, o.hash, _load_rules(o.rules))
        for h, r in res.items():
            dr = r.get('drift', {})
            rep = r.get('tiling', {}).get('repetition', {})
            print(f"{h} {'PASS' if r['pass'] else 'FAIL'} dL {dr.get('dL', 0):+5.1f} "
                  f"dab {dr.get('dab', 0):4.1f} contrast {dr.get('contrast_ratio', 0):4.2f} "
                  f"sharp {dr.get('sharpness_ratio', 0):5.2f} macro {rep.get('macro_dE', 0):4.1f}"
                  + ('  ' + '; '.join(r['fails']) if r['fails'] else ''))
        bad = sum(1 for r in res.values() if not r['pass'])
        print(f'{len(res)} audited, {bad} fail')
        _emit({'version': QA_VERSION, 'textures': res}, o.json)
        return 0
    return 2


if __name__ == '__main__':
    sys.exit(main())
