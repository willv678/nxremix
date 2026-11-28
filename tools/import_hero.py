#!/usr/bin/env python3
"""Import a generated image (Gemini web / Nano Banana, or any PNG / JPEG) as a hero texture set for
one game texture: cleaned, sized, optionally palette-locked, with normal and roughness maps, packed
as KTX2 and judged by core/assets/pbr_qa.py.

  import_hero.py --input <dir or image> --hash <16 hex> --mode tiling|prop [--match-palette [0..1]]
                 [--out <folder>] [--game fire-emblem-three-houses] [--dump-dir D ...]
                 [--scale 4] [--max-size 2048] [--watermark auto|inpaint|crop|flag|off]
                 [--fit auto|crop|stretch] [--profile astc|bc7|rgba8] [--no-ktx2] [--no-gate]

--input is one image, or a folder: every image in it whose name starts with a 16-digit hash is
imported for that hash (`--hash` then picks one; the last file by name wins when a hash has several).

Steps, in order:

1. Border guard. Flat white or black frame lines around the picture are trimmed (--keep-border).
2. Watermark guard. A four-point sparkle where the Gemini web mark sits (bottom right, equally far
   from both edges) is searched for by template correlation, with the other three corners as the
   control. `auto` (default) inpaints it from a matching patch nearby, then searches again to
   confirm it is gone; `crop` cuts it off (tiling only: a prop's layout must not move); `flag`
   reports it and leaves the pixels (the import then fails its gate); `off` skips the search. The
   report always shows the input's bottom-right corner, so a missed mark is easy to spot.
3. Size. The stock texture's aspect ratio and power-of-two sizes are kept exactly: the target is
   stock x scale (scale a power of two, at most --scale, never above --max-size or the input's own
   resolution). A wrong aspect ratio is centre-cropped for a tiling texture and stretched for a prop
   (its content has to stay where the model's UVs expect it); both are reported.
4. Tiling only: seamless wrap. When an edge pair fails the seam gate, the image's periodic component
   (Moisan's periodic plus smooth decomposition, as pbr_learned uses) replaces it on that pair: the
   jump across the edges is carried by a smooth field and removed, interior detail untouched. An edge
   pair the stock texture never tiled on (a wall strip's top and bottom) is left alone.
5. --match-palette [strength]: CIELAB palette lock. L* goes through a smooth monotone curve that
   moves its distribution towards the stock's (tone, not detail: neighbouring texels keep their order
   and edges stay crisp); a* and b* means and spreads move towards the stock's. Fixes the bleached,
   pale look without repainting anything. Without a number the lock is as soft as passes: 0.75, then
   0.9, then 1.0, the first at which the palette gates pass. A number (0..1] is used as given.
6. Maps.
   tiling  hero.py's crafted pipeline on the imported albedo (hero.make_crafted, luminance height, no
           depth model): micro grain, cavity AO bake, height in the normal map's alpha for parallax,
           contrast roughness. The texture's own crafted keys in texture_rules.yaml (relief,
           normal_strength, flat_tops, grain_dir, rough_lo, ...) apply, so it builds on what ships.
   prop    unique surfaces (bulletin board, chalkboard, banner, stained glass): normal and roughness
           from pbr.py computed on a mirror-padded copy, so nothing wraps from one edge to the other;
           no grain, no AO bake (text stays text), and the normal map's alpha is 1.0 = "no height",
           so the shader does no parallax and the picture cannot swim. The stock alpha is kept.
7. QA. pbr_qa.check on the finished albedo against the stock texture (data-map guard on both, wrap
   seam and repetition for tiling, palette drift), a side-by-side sheet and an HTML report.

Output, in --out (default <work>/import_hero/<hash>/; never inside this repo):
  {hash}_albedo.ktx2, {hash}_normal.ktx2, {hash}_rough.ktx2   same contract as build_pbr_cache.py and
                                  hero.py (merge with `hero.py merge <cache> <new> --set HASH <out>`)
  png/{hash}_albedo.png, _normal.png, _rough.png               the same maps, lossless
  qa/{hash}.png, qa/index.html                                 the report
  import_manifest.json                                         what was done, every measurement

Exit status: 0 when every import passes its gates, 1 when one fails (its files are still written, so
the report can be read; --no-gate returns 0), 2 on bad arguments. Never starts the game, no model.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'core' / 'assets'))

import hero  # noqa: E402
import ktx2  # noqa: E402
import pbr  # noqa: E402
import pbr_qa  # noqa: E402
from common import (atomic_write, guard_outside_repo, load_rgba, log, norm_hash,  # noqa: E402
                    read_dump_manifest, save_png, to_f32)
from pbr_learned import periodic_component  # noqa: E402
from upscale import resize, upscale_alpha  # noqa: E402

IMPORT_VERSION = 1
IMAGE_EXT = ('.png', '.jpg', '.jpeg', '.webp')
MANIFEST = 'import_manifest.json'
# The hash's crafted keys in texture_rules.yaml that the tiling route honours.
AUTO_LOCK = (0.75, 0.9, 1.0)     # --match-palette without a number: the softest of these that passes
RULE_KEYS = ('normal_strength', 'relief', 'rough_base', 'rough_lo', 'rough_hi', 'flat_tops', 'grain_dir',
             'grain_len', 'height_hp', 'micro', 'ao')


# ---------------------------------------------------------------- inputs

def find_inputs(path: Path, want: str | None) -> list[tuple[str, Path]]:
    """(hash, image) pairs for --input. A file needs --hash or a name starting with one."""
    path = Path(path)
    if path.is_file():
        h = want or norm_hash(path.name[:16])
        if not h:
            raise SystemExit(f'{path.name}: give --hash (the name does not start with one)')
        return [(h, path)]
    if not path.is_dir():
        raise SystemExit(f'--input {path}: no such file or folder')
    found: dict[str, Path] = {}
    for p in sorted(path.iterdir()):
        if p.is_file() and p.suffix.lower() in IMAGE_EXT:
            h = norm_hash(p.name[:16])
            if h and (want is None or h == want):
                found[h] = p
    if not found:
        raise SystemExit(f'--input {path}: no image named <16 hex>...{"/".join(IMAGE_EXT)}'
                         + (f' for {want}' if want else ''))
    return sorted(found.items())


def work_dir(game: str) -> Path | None:
    """The game's work folder: $NXREMIX_WORK, or `work` in recipes/<game>/game.json."""
    if os.environ.get('NXREMIX_WORK'):
        return Path(os.environ['NXREMIX_WORK']).expanduser()
    cfg = REPO / 'recipes' / game / 'game.json'
    if cfg.is_file():
        w = json.loads(cfg.read_text()).get('work')
        return Path(w).expanduser() if w else None
    return None


def find_stock(h: str, dump_dirs: list[Path]) -> tuple[Path, dict | None] | None:
    """The stock dump PNG for a hash and its manifest row, from the first dump folder that has it."""
    for d in dump_dirs:
        p = Path(d) / f'{h}.png'
        if p.is_file():
            return p, read_dump_manifest(d).get(h)
    return None


# ---------------------------------------------------------------- 1. border guard

def trim_border(rgb: np.ndarray, max_frac: float = 0.08) -> tuple[np.ndarray, dict]:
    """Cut flat near-white or near-black frame lines from each side (at least two lines, at most
    max_frac of the side). A flat frame of any other colour is left: it may be the picture."""
    h, w = rgb.shape[:2]
    cut = {}
    for side, lines, n in (('top', rgb, h), ('bottom', rgb[::-1], h),
                           ('left', rgb.transpose(1, 0, 2), w), ('right', rgb.transpose(1, 0, 2)[::-1], w)):
        k = 0
        while k < int(n * max_frac):
            ln = lines[k]
            m = float(ln.mean())
            if float(ln.std(0).max()) < 2 / 255 and float(np.ptp(ln.mean(0))) < 4 / 255 and (m > 0.96 or m < 0.02):
                k += 1
            else:
                break
        cut[side] = k if k >= 2 else 0
    out = rgb[cut['top']:h - cut['bottom'], cut['left']:w - cut['right']]
    return out, {'trimmed': cut, 'found': any(cut.values())}


# ---------------------------------------------------------------- 2. watermark guard

def _star(r: int, p: float = 0.62) -> np.ndarray:
    """A four-point sparkle (concave sides), soft-edged, (2r+1) square, 0..1."""
    y, x = np.mgrid[-r:r + 1, -r:r + 1].astype(np.float32) / r
    d = np.abs(x) ** p + np.abs(y) ** p
    return np.clip((1 - d) / 0.2, 0, 1).astype(np.float32)


def _ncc_map(img: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Normalised cross-correlation of template t at every position where it fits inside img
    (0 where the image is flat under the template)."""
    th, tw = t.shape
    H, W = img.shape
    t0 = t - t.mean()
    tn = float(np.sqrt((t0 ** 2).sum())) + 1e-9
    shape = (H, W)
    f = np.fft.rfft2(img, shape)
    num = np.fft.irfft2(f * np.conj(np.fft.rfft2(t0, shape)), shape)[:H - th + 1, :W - tw + 1]
    ii = np.pad(img, ((1, 0), (1, 0))).astype(np.float64).cumsum(0).cumsum(1)
    i2 = np.pad(img * img, ((1, 0), (1, 0))).astype(np.float64).cumsum(0).cumsum(1)

    def box(a):
        return a[th:, tw:] - a[:-th, tw:] - a[th:, :-tw] + a[:-th, :-tw]
    n = th * tw
    var = np.maximum(box(i2) - box(ii) ** 2 / n, 0)
    ok = var > n * (1.5 / 255) ** 2
    return np.where(ok, num / (np.sqrt(np.where(ok, var, 1)) * tn), 0).astype(np.float32)


# The Gemini web mark sits at a fixed place: a sparkle 48 px wide 32 px from the right and bottom
# edges (96 and 64 px on images larger than 1024), so its centre is equally far from both edges.
WATERMARK = {'min_ncc': 0.50,            # correlation with the sparkle the bottom-right corner must reach
             'margin': 0.15,             # ... and by how much it must beat the other three corners
             'strong': 0.72,             # a correlation this high counts whatever the other corners say
             'centre': (0.035, 0.105),   # centre distance from each edge, fraction of the shorter side
             'diag_tol': 0.012,          # |distance from right - distance from bottom|, same unit
             'radii': (0.016, 0.019, 0.0235, 0.028, 0.034)}   # sparkle half-size / shorter side


def detect_watermark(rgb: np.ndarray, work: int = 640) -> dict:
    """Look for a light four-point sparkle where the Gemini web mark sits, in the bottom-right corner.

    A white overlay raises a texel's smallest channel more than anything else, so the search runs
    on min(R, G, B): sparkle templates of several sizes are correlated with it at every centre the
    mark could have (equally far from the right and bottom edges, WATERMARK['centre']). The same
    search mirrored into the other three corners is the control: the bottom-right score has to beat
    all of them by WATERMARK['margin'] (or reach WATERMARK['strong'] outright), so a texture full of
    star-like bright spots does not trigger it. -> {found, score, control, box (x0, y0, x1, y1 in input pixels, padded) or None}"""
    h, w = rgb.shape[:2]
    k = min(1.0, work / min(h, w))
    small = pbr_qa.area_resize(rgb[..., :3], max(8, round(w * k)), max(8, round(h * k))) if k < 1 else rgb[..., :3]
    low = small.min(-1).astype(np.float32)
    sh, sw = low.shape
    side = min(sh, sw)
    lo, hi = (int(side * v) for v in WATERMARK['centre'])
    tol = max(1, round(side * WATERMARK['diag_tol']))
    rmax = max(4, round(side * WATERMARK['radii'][-1]))
    win = hi + rmax + 2
    if win >= side // 2:
        return {'found': False, 'score': 0.0, 'control': 0.0, 'box': None}
    # Each corner flipped so that "its" corner is at the bottom right of the window.
    corners = {'br': low[sh - win:, sw - win:], 'bl': low[sh - win:, :win][:, ::-1],
               'tr': low[:win, sw - win:][::-1], 'tl': low[:win, :win][::-1, ::-1]}
    best = {c: (0.0, 0, 0, 0) for c in corners}
    for rf in WATERMARK['radii']:
        r = max(4, round(side * rf))
        t = _star(r)
        for c, patch in corners.items():
            m = _ncc_map(np.ascontiguousarray(patch), t)
            ys, xs = np.mgrid[0:m.shape[0], 0:m.shape[1]]
            dy, dx = win - (ys + r), win - (xs + r)          # centre distance from bottom / right edge
            allowed = (dy >= lo) & (dy <= hi) & (dx >= lo) & (dx <= hi) & (np.abs(dx - dy) <= tol) & (dx > r) & (dy > r)
            m = np.where(allowed, m, -1)
            i = int(np.argmax(m))
            y, x = divmod(i, m.shape[1])
            if float(m[y, x]) > best[c][0]:
                best[c] = (float(m[y, x]), x + r, y + r, r)
    score, cx, cy, r = best['br']
    control = max(best[c][0] for c in ('bl', 'tr', 'tl'))
    found = ((score >= WATERMARK['min_ncc'] and score >= control + WATERMARK['margin'])
             or score >= WATERMARK['strong'])
    out = {'found': bool(found), 'score': round(score, 3), 'control': round(control, 3), 'box': None}
    if found:
        pad = 1.4 * r + 1
        gx, gy = (sw - win + cx), (sh - win + cy)
        out['box'] = [max(0, int((gx - pad) / k)), max(0, int((gy - pad) / k)),
                      min(w, int(np.ceil((gx + pad) / k))), min(h, int(np.ceil((gy + pad) / k)))]
    return out


def inpaint_patch(rgb: np.ndarray, box: list[int], search: int = 40) -> np.ndarray:
    """Replace a box with the nearby patch whose surroundings match best, feathered in.

    The target region is the box plus a ring a third of its size; candidates are same-size regions
    within four region sizes that do not touch it; the cost is the squared difference over the ring
    (means removed), searched on a reduced copy (the region about `search` px) and taken at full
    size. The donor is shifted to the ring's mean colour and blended with a weight that is 1 inside
    the box and falls to 0 across the ring."""
    H, W = rgb.shape[:2]
    x0, y0, x1, y1 = box
    ring = max(4, max(x1 - x0, y1 - y0) // 3)
    rx0, ry0, rx1, ry1 = max(0, x0 - ring), max(0, y0 - ring), min(W, x1 + ring), min(H, y1 + ring)
    rh, rw = ry1 - ry0, rx1 - rx0
    yy, xx = np.mgrid[ry0:ry1, rx0:rx1]
    # Distance outside the box, in ring units: 0 inside, 1 at the region's outer edge.
    d = np.maximum(np.maximum(x0 - xx, xx - (x1 - 1)), np.maximum(y0 - yy, yy - (y1 - 1)))
    d = np.clip(d / ring, 0, 1).astype(np.float32)
    wgt = (0.5 + 0.5 * np.cos(np.pi * d)) * (d < 1)
    ring_m = d > 0
    if not ring_m.any():
        return rgb
    f = max(1, int(np.ceil(max(rh, rw) / search)))          # reduction factor for the search
    sm = rgb[::f, ::f]
    t_s = sm[ry0 // f:ry0 // f + max(2, rh // f), rx0 // f:rx0 // f + max(2, rw // f)]
    m_s = ring_m[::f, ::f][:t_s.shape[0], :t_s.shape[1]]
    th, tw = t_s.shape[:2]
    ty, tx = ry0 // f, rx0 // f
    best, best_cost = None, np.inf
    for cy in range(max(0, ty - 4 * th), min(sm.shape[0] - th, ty + 4 * th) + 1):
        for cx in range(max(0, tx - 4 * tw), min(sm.shape[1] - tw, tx + 4 * tw) + 1):
            if cx < tx + tw and cx + tw > tx and cy < ty + th and cy + th > ty:
                continue
            diff = (sm[cy:cy + th, cx:cx + tw] - t_s)[m_s]
            diff = diff - diff.mean(0)            # the mean is corrected below, so do not charge for it
            cost = float((diff * diff).mean())
            if cost < best_cost:
                best, best_cost = (cy, cx), cost
    if best is None:
        return rgb
    by, bx = min(best[0] * f, H - rh), min(best[1] * f, W - rw)
    target = rgb[ry0:ry1, rx0:rx1]
    donor = rgb[by:by + rh, bx:bx + rw]
    donor = donor + (target[ring_m].mean(0) - donor[ring_m].mean(0))
    out = rgb.copy()
    out[ry0:ry1, rx0:rx1] = np.clip(target * (1 - wgt[..., None]) + donor * wgt[..., None], 0, 1)
    return out


def crop_watermark(rgb: np.ndarray, box: list[int]) -> np.ndarray:
    """The largest top-left region of the same aspect ratio that excludes the box."""
    H, W = rgb.shape[:2]
    k = max(box[0] / W, box[1] / H)       # keep whichever cut loses less
    return rgb[:max(8, int(H * k)), :max(8, int(W * k))]


# ---------------------------------------------------------------- 3. size

def floor_pow2(v: float) -> int:
    return 1 << max(0, int(np.floor(np.log2(max(v, 1)))))


def ceil_pow2(v: int) -> int:
    return 1 << max(0, int(np.ceil(np.log2(max(v, 1)))))


def target_size(stock_w: int, stock_h: int, in_w: int, in_h: int, want_scale: int = 4,
                max_size: int = 2048) -> tuple[int, int, int]:
    """(width, height, scale): the stock's power-of-two size times a power-of-two scale, no larger
    than want_scale, max_size or what the input's resolution supports (never below the stock's)."""
    bw, bh = ceil_pow2(stock_w), ceil_pow2(stock_h)
    s = floor_pow2(max(1, want_scale))
    s = min(s, floor_pow2(max_size / max(bw, bh)), floor_pow2(min(in_w / bw, in_h / bh)))
    s = max(1, s)
    return bw * s, bh * s, s


def fit(rgb: np.ndarray, W: int, H: int, how: str) -> tuple[np.ndarray, dict]:
    """Resize to W x H. how='crop' centre-crops to the target aspect first; 'stretch' does not."""
    h, w = rgb.shape[:2]
    want, have = W / H, w / h
    info = {'input_aspect': round(have, 4), 'target_aspect': round(want, 4), 'fit': how,
            'aspect_mismatch': round(abs(have / want - 1), 4)}
    if how == 'crop' and abs(have / want - 1) > 1e-3:
        if have > want:
            nw = round(h * want)
            rgb = rgb[:, (w - nw) // 2:(w - nw) // 2 + nw]
        else:
            nh = round(w / want)
            rgb = rgb[(h - nh) // 2:(h - nh) // 2 + nh]
    return np.clip(resize(np.ascontiguousarray(rgb, np.float32), W, H), 0, 1), info


# ---------------------------------------------------------------- 4. seamless wrap

def periodic_axes(u: np.ndarray, lr: bool = True, tb: bool = True) -> np.ndarray:
    """pbr_learned.periodic_component for chosen edge pairs only: the smooth field that carries the
    jump across the left/right edges (lr), the top/bottom edges (tb) or both is solved for and
    removed. A wall strip that repeats sideways keeps its top and bottom as they are."""
    if lr and tb:
        return periodic_component(u)
    u = u.astype(np.float64)
    h, w = u.shape
    v = np.zeros_like(u)
    if tb:
        v[0, :] += u[-1, :] - u[0, :]
        v[-1, :] += u[0, :] - u[-1, :]
    if lr:
        v[:, 0] += u[:, -1] - u[:, 0]
        v[:, -1] += u[:, 0] - u[:, -1]
    den = 2 * np.cos(2 * np.pi * np.arange(h)[:, None] / h) + 2 * np.cos(2 * np.pi * np.arange(w)[None, :] / w) - 4
    den[0, 0] = 1.0
    s_hat = np.fft.fft2(v) / den
    s_hat[0, 0] = 0.0
    return (u - np.real(np.fft.ifft2(s_hat))).astype(np.float32)


def make_seamless(rgb: np.ndarray, axes=('lr', 'tb')) -> np.ndarray:
    """The periodic component of each channel on the given edge pairs: the wrap is continuous
    there, interior detail unchanged."""
    if not axes:
        return rgb
    return np.clip(np.stack([periodic_axes(rgb[..., c], 'lr' in axes, 'tb' in axes) for c in range(3)], -1),
                   0, 1).astype(np.float32)


# ---------------------------------------------------------------- 5. palette lock

def palette_lock(rgb: np.ndarray, stock_rgb: np.ndarray, strength: float = 0.75, knots: int = 33,
                 stock_mask: np.ndarray | None = None) -> np.ndarray:
    """Move an image's CIELAB distribution towards the stock texture's, by `strength` (0 = unchanged,
    1 = matched).

    L* is remapped through one monotone curve for the whole image, built from `knots` matching
    quantiles: a tone curve, so every edge and grain keeps its place and its sign, only its
    brightness and contrast follow the stock. a* and b* get their mean shifted and their spread
    scaled (0.6..1.6x) towards the stock's.

    The image's own distribution is measured at the stock's size (averaged down), the size the two
    are compared at: a 2048 px image has more spread than the same picture at 512, and matching at
    full size would leave it flat once the mips average it."""
    s = float(np.clip(strength, 0, 1))
    lab = pbr_qa.srgb_to_lab(rgb)
    sh, sw = stock_rgb.shape[:2]
    small = lab if rgb.shape[0] <= sh or rgb.shape[1] <= sw else pbr_qa.srgb_to_lab(pbr_qa.area_resize(rgb[..., :3], sw, sh))
    ref = pbr_qa.srgb_to_lab(stock_rgb[..., :3])
    if stock_mask is not None and stock_mask.any():
        ref = ref[stock_mask]
        small = small[stock_mask] if small.shape[:2] == stock_mask.shape else small.reshape(-1, 3)
    ref, small = ref.reshape(-1, 3), small.reshape(-1, 3)
    q = np.linspace(0, 100, knots)
    src_q = np.percentile(small[:, 0], q)
    dst_q = (1 - s) * src_q + s * np.percentile(ref[:, 0], q)
    src_q = np.maximum.accumulate(src_q + np.arange(knots) * 1e-4)     # strictly rising knots
    # Beyond the end knots (full-size texels brighter or darker than any averaged one) the curve
    # continues with the end segments' slopes instead of clipping flat.
    lo = (dst_q[1] - dst_q[0]) / (src_q[1] - src_q[0])
    hi = (dst_q[-1] - dst_q[-2]) / (src_q[-1] - src_q[-2])
    L = lab[..., 0]
    out = np.empty_like(lab)
    out[..., 0] = np.clip(np.where(L < src_q[0], dst_q[0] + (L - src_q[0]) * lo,
                                   np.where(L > src_q[-1], dst_q[-1] + (L - src_q[-1]) * hi,
                                            np.interp(L, src_q, dst_q))), 0, 100)
    for c in (1, 2):
        m, sd = float(small[:, c].mean()), float(small[:, c].std())
        rm, rsd = float(ref[:, c].mean()), float(ref[:, c].std())
        k = 1 + s * (float(np.clip(rsd / max(sd, 1e-3), 0.6, 1.6)) - 1)
        out[..., c] = (lab[..., c] - m) * k + m + s * (rm - m)
    return pbr_qa.lab_to_srgb(out)


# ---------------------------------------------------------------- 6. maps

def tiling_maps(albedo_rgb: np.ndarray, stock: np.ndarray, scale: int, entry: dict, seed: int):
    """hero.py's crafted route on an imported albedo. -> (albedo HxWx4, normal HxWx4 with height in
    alpha, rough HxW, info)."""
    e = dict(entry)
    e.update({'chroma_src': False, 'chroma': 0.0})   # colour is the import's own, not the source's
    albedo0 = np.concatenate([albedo_rgb, np.ones_like(albedo_rgb[..., :1])], -1).astype(np.float32)
    albedo, normal, rough, info = hero.make_crafted(stock, albedo0, scale, e, None, None, seed)
    if entry.get('height') is False:
        normal[..., 3] = pbr.HEIGHT_FLAT
    return albedo, normal, rough, {**info, 'route': 'hero.make_crafted', 'height': entry.get('height') is not False}


def prop_maps(albedo_rgb: np.ndarray, stock: np.ndarray, scale: int, entry: dict):
    """Normal and roughness for a surface that does not repeat. Everything pbr.py filters wraps
    around the edges, so the albedo is mirror-padded first and the result cropped: no edge reaches
    the opposite one. Height is left out (alpha 1.0), so there is no parallax to distort the picture."""
    H, W = albedo_rgb.shape[:2]
    px = float(scale)
    pad = int(min(max(8, 16 * px), H // 2, W // 2))
    big = np.pad(albedo_rgb, ((pad, pad), (pad, pad), (0, 0)), mode='reflect')
    hgt = pbr.height_from_albedo(big)
    n = pbr.normal_from_height(hgt, float(entry.get('normal_strength', 1.0)), px_scale=px)
    rough = pbr.roughness_from(hgt, big, base=float(entry.get('rough_base', 0.78)), px_scale=px)
    crop = (slice(pad, pad + H), slice(pad, pad + W))
    normal = pbr.with_height(n[crop] * 0.5 + 0.5, None)
    a = stock[..., 3]
    alpha = upscale_alpha(a, W, H) if float(a.min()) < 1.0 else np.ones((H, W), np.float32)
    albedo = np.concatenate([albedo_rgb, alpha[..., None]], -1).astype(np.float32)
    return albedo, normal.astype(np.float32), rough[crop].astype(np.float32), {'route': 'pbr.py, mirror-padded',
                                                                               'height': False, 'pad': pad}


# ---------------------------------------------------------------- 7. report

def _cell(img: np.ndarray, size: int, text: str) -> np.ndarray:
    """An image fitted into a size x size cell (aspect kept, nearest when enlarging) under a label."""
    from PIL import Image, ImageDraw
    x = (np.clip(img[..., :3] if img.ndim == 3 else np.stack([img] * 3, -1), 0, 1) * 255 + 0.5).astype(np.uint8)
    h, w = x.shape[:2]
    k = size / max(h, w)
    nw, nh = max(1, round(w * k)), max(1, round(h * k))
    im = Image.fromarray(x).resize((nw, nh), Image.NEAREST if k > 1 else Image.LANCZOS)
    cell = Image.new('RGB', (size, size + 18), (24, 24, 24))
    cell.paste(im, ((size - nw) // 2, 18 + (size - nh) // 2))
    ImageDraw.Draw(cell).text((4, 3), text, fill=(235, 235, 235))
    return np.asarray(cell, np.float32) / 255


def _tiled(img: np.ndarray, reps: int, size: int) -> np.ndarray:
    """reps x reps copies at size px in total: the texture as it reads at mid distance."""
    h, w = img.shape[:2]
    t = max(8, size // reps)
    small = pbr_qa.area_resize(img[..., :3], t, max(8, round(t * h / w)))
    return np.tile(small, (reps, reps, 1))


def qa_sheet(stock: np.ndarray, raw: np.ndarray, albedo: np.ndarray, normal: np.ndarray, rough: np.ndarray,
             mode: str, corners: tuple | None = None, size: int = 360) -> np.ndarray:
    """Side by side: stock, raw input, imported albedo, normal, roughness; then, for tiling, the stock
    and the import repeated 4 x 4, and the watermark corner before and after when one was found."""
    row1 = [_cell(stock, size, f'stock {stock.shape[1]}x{stock.shape[0]}'),
            _cell(raw, size, f'input {raw.shape[1]}x{raw.shape[0]}'),
            _cell(albedo, size, f'imported albedo {albedo.shape[1]}x{albedo.shape[0]}'),
            _cell(normal, size, 'normal' + (' (height in alpha)' if float(normal[..., 3].min()) < 0.99 else ' (no height)')),
            _cell(rough, size, 'roughness')]
    row2 = []
    if mode == 'tiling':
        row2 += [_cell(_tiled(stock, 4, size), size, 'stock, 4 x 4 tiles'),
                 _cell(_tiled(albedo, 4, size), size, 'import, 4 x 4 tiles')]
    else:
        row2 += [_cell(np.abs(pbr_qa.area_resize(albedo[..., :3], stock.shape[1], stock.shape[0]) - stock[..., :3]) * 4,
                       size, '|import - stock| x 4, at stock size')]
    if corners:
        row2.append(_cell(corners[0], size, 'watermark found: corner, input'))
        if corners[1] is not None:
            row2.append(_cell(corners[1], size, 'watermark corner, after'))
    else:
        c = max(16, min(raw.shape[:2]) // 7)
        row2.append(_cell(raw[-c:, -c:], size, 'input, bottom-right corner (no watermark found)'))
    while len(row2) < len(row1):
        row2.append(np.full_like(row1[0], 24 / 255))
    return np.concatenate([np.concatenate(row1, 1), np.concatenate(row2[:len(row1)], 1)], 0)


def _metric_rows(qa: dict) -> list[tuple[str, str, str]]:
    """(measure, value, limit) rows for the report table."""
    g = pbr_qa.GATES
    rows = [('data-map guard, input', f"{qa['guard']['kind']} ({qa['guard']['verdict']})", 'color')]
    if 'stock_guard' in qa:
        rows.append(('data-map guard, stock', f"{qa['stock_guard']['kind']} ({qa['stock_guard']['verdict']})", 'color'))
    d = qa.get('drift')
    if d:
        rows += [('mean L* shift', f"{d['dL']:+.2f}", f"+-{g['dL']}"),
                 ('mean a*, b* shift', f"{d['da']:+.2f}, {d['db']:+.2f}", f"{g['dab']} (distance)"),
                 ('shadow / highlight L* shift', f"{d['shadow_shift']:+.2f} / {d['highlight_shift']:+.2f}",
                  f"+{g['tone_shift']} / -{g['tone_shift']}"),
                 ('contrast (L* spread) ratio', f"{d['contrast_ratio']:.2f}", f"{g['contrast_lo']}..{g['contrast_hi']}"),
                 ('chroma ratio', f"{d['chroma_ratio']:.2f}", f"{g['chroma_lo']}..{g['chroma_hi']}"),
                 ('sharpness ratio at stock size', f"{d['sharpness_ratio']:.2f}", f">= {g['sharp_lo']}")]
    t = qa.get('tiling')
    if t:
        s, r = t['seam'], t['repetition']
        ref = t.get('stock_repetition')
        lim = {n: f"{s[f'{n}_limit']}x" if s[f'{n}_limit'] is not None else 'not judged (stock does not tile)'
               for n in ('lr', 'tb')}
        rows += [('wrap seam left/right', f"{s['lr_ratio']:.2f}x, {s['lr_dE']:.1f} dE", lim['lr']),
                 ('wrap seam top/bottom', f"{s['tb_ratio']:.2f}x, {s['tb_dE']:.1f} dE", lim['tb']),
                 ('low-frequency spread (macro dE)', f"{r['macro_dE']:.2f}" + (f" (stock {ref['macro_dE']:.2f})" if ref else ''),
                  f"{g['macro_vs_stock']} x stock + {g['macro_slack_dE']}" if ref else f"{g['macro_dE']}"),
                 ('autocorrelation side peak', f"{r['ac_peak']:.2f} at {r['ac_period']}" + (f" (stock {ref['ac_peak']:.2f})" if ref else ''),
                  f"stock + {g['ac_vs_stock']}" if ref else f"{g['ac_peak']}")]
    return rows


def write_html(out_dir: Path, entries: dict[str, dict]):
    """qa/index.html: one section per imported hash, its sheet and its numbers. Plain and local."""
    parts = ['<!doctype html><meta charset="utf-8"><title>Hero import QA</title>',
             '<style>body{font:14px/1.45 -apple-system,Helvetica,Arial,sans-serif;margin:24px;background:#16171a;'
             'color:#e6e6e6}h1{font-size:20px}h2{font-size:16px;margin:28px 0 6px}img{max-width:100%;border:1px solid #333}'
             'table{border-collapse:collapse;margin:8px 0}td,th{border:1px solid #3a3a3a;padding:3px 10px;text-align:left}'
             '.pass{color:#7bd88f}.fail{color:#ff7b72}.warn{color:#e3b341}code{color:#9cdcfe}</style>',
             '<h1>Hero import QA</h1>']
    for h, e in entries.items():
        qa = e['qa']
        ok = qa['pass']
        parts.append(f'<h2><code>{h}</code> {html.escape(e.get("name") or "")} &middot; {e["mode"]} &middot; '
                     f'<span class="{"pass" if ok else "fail"}">{"PASS" if ok else "FAIL"}</span></h2>')
        parts.append(f'<p>input <code>{html.escape(Path(e["input"]).name)}</code> {e["input_size"][0]}x{e["input_size"][1]}'
                     f' &rarr; {e["out_size"][0]}x{e["out_size"][1]} (stock {e["stock_size"][0]}x{e["stock_size"][1]}, '
                     f'x{e["scale"]}). Steps: {html.escape("; ".join(e["steps"]) or "none")}.</p>')
        for cls, key in (('fail', 'fails'), ('warn', 'warns')):
            for msg in qa.get(key, []):
                parts.append(f'<p class="{cls}">{key[:-1]}: {html.escape(msg)}</p>')
        for msg in qa.get('tiling', {}).get('notes', []):
            parts.append(f'<p>note: {html.escape(msg)}</p>')
        parts.append('<table><tr><th>measure</th><th>value</th><th>limit</th></tr>'
                     + ''.join(f'<tr><td>{html.escape(a)}</td><td>{html.escape(b)}</td><td>{html.escape(c)}</td></tr>'
                               for a, b, c in _metric_rows(qa)) + '</table>')
        parts.append(f'<img src="{h}.png" alt="{h} side by side">')
    atomic_write(Path(out_dir) / 'qa' / 'index.html', '\n'.join(parts).encode())


# ---------------------------------------------------------------- one import

def import_one(h: str, image: Path, stock_path: Path, out_dir: Path, mode: str, manifest_row: dict | None = None,
               rule: dict | None = None, match_palette: float | str | None = None, scale: int = 4,
               max_size: int = 2048,
               watermark: str = 'auto', fit_how: str = 'auto', keep_border: bool = False, profile: str = 'astc',
               quality: str = 'medium', threads: int = 4, write_ktx2: bool = True, overrides: dict | None = None,
               name: str = '') -> dict:
    """Run every step for one image and write its files. -> the manifest entry (with `qa`)."""
    if mode not in ('tiling', 'prop'):
        raise ValueError(f'mode {mode!r}: tiling or prop')
    t0 = time.time()
    stock = to_f32(load_rgba(stock_path))
    raw_u8 = load_rgba(image)
    raw = to_f32(raw_u8)[..., :3]
    steps: list[str] = []
    sh, sw = stock.shape[:2]

    rgb = raw
    border = {'found': False}
    if not keep_border:
        rgb, border = trim_border(rgb)
        if border['found']:
            steps.append(f"trimmed frame {border['trimmed']}")

    wm = {'found': False, 'action': 'off'}
    corners = None
    if watermark != 'off':
        wm = detect_watermark(rgb)
        wm['action'] = 'none'
        if wm['found']:
            act = 'inpaint' if watermark == 'auto' else watermark
            if act == 'crop' and mode == 'prop':
                act = 'flag'                     # cropping would move a prop's layout
            wm['action'] = act
            x0, y0, x1, y1 = wm['box']
            view = (slice(max(0, y0 - (y1 - y0)), None), slice(max(0, x0 - (x1 - x0)), None))
            before = rgb[view]
            if act == 'inpaint':
                rgb = inpaint_patch(rgb, wm['box'])
                wm['still_found'] = detect_watermark(rgb)['found']     # the fix is checked, not assumed
            elif act == 'crop':
                rgb = crop_watermark(rgb, wm['box'])
            corners = (before, rgb[view] if act == 'inpaint' else None)
            steps.append(f"watermark found (score {wm['score']}, other corners {wm['control']}): {act}")

    W, H, s = target_size(sw, sh, rgb.shape[1], rgb.shape[0], scale, max_size)
    how = ('crop' if mode == 'tiling' else 'stretch') if fit_how == 'auto' else fit_how
    rgb, fit_info = fit(rgb, W, H, how)
    if fit_info['aspect_mismatch'] > 0.02:
        steps.append(f"aspect {fit_info['input_aspect']} against the stock's {fit_info['target_aspect']}: {how}")

    seam_before = None
    if mode == 'tiling':
        seam_before = pbr_qa.tiling_gate(rgb, stock)['seam']
        if not seam_before['pass']:
            rgb = make_seamless(rgb, seam_before['seam_axes'])
            steps.append(f"made seamless on {'+'.join(seam_before['seam_axes'])} "
                         f"(wrap step was {seam_before['ratio']:.1f}x the interior step)")

    if match_palette:
        mask = stock[..., 3] >= 0.5 if (stock[..., 3] < 0.5).any() else None
        tries = AUTO_LOCK if match_palette == 'auto' else (float(match_palette),)
        for strength in tries:
            locked = palette_lock(rgb, stock, strength, stock_mask=mask)
            if strength == tries[-1] or pbr_qa.palette_drift(locked, stock)['pass']:
                break
        rgb, match_palette = locked, strength
        steps.append(f'palette lock {strength:g}' + (' (softest that passes)' if len(tries) > 1 else ''))

    entry = {k: rule[k] for k in RULE_KEYS + ('height',) if rule and k in rule}
    entry.update(overrides or {})
    if mode == 'tiling':
        albedo, normal, rough, info = tiling_maps(rgb, stock, s, entry, seed=int(h[:8], 16))
        steps.append(f"hero crafted maps (micro {info['micro']:g}, AO {info['ao']:g})")
    else:
        albedo, normal, rough, info = prop_maps(rgb, stock, s, entry)
        steps.append('prop maps (mirror-padded, no height)')

    qa = pbr_qa.check(albedo[..., :3], stock, mode, manifest_row)
    # The guard also reads the untouched input: a normal map dropped in by mistake is refused.
    raw_guard = pbr_qa.data_map_guard(raw_u8)
    if raw_guard['verdict'] == 'block' and qa['guard']['verdict'] != 'block':
        qa['fails'].append(f"input looks like a data map ({raw_guard['kind']}): {raw_guard['reason']}")
        qa['pass'] = False
    if wm.get('found') and wm['action'] == 'flag':
        qa['fails'].append('watermark in the bottom-right corner left in place (--watermark flag)')
        qa['pass'] = False
    if wm.get('still_found'):
        qa['fails'].append('watermark still detected after inpainting: fix the corner by hand or use --watermark crop')
        qa['pass'] = False
    if mode == 'prop' and fit_info['aspect_mismatch'] > 0.02:
        qa['warns'].append(f"input aspect {fit_info['input_aspect']} was stretched to the stock's "
                           f"{fit_info['target_aspect']}: check the layout against the stock")

    out_dir = Path(out_dir)
    srgb = manifest_row['srgb'] if manifest_row else True
    files = []
    for role, img in (('albedo', albedo), ('normal', normal), ('rough', rough)):
        save_png(out_dir / 'png' / f'{h}_{role}.png', img)
        if write_ktx2:
            kv = {'NXRemix.source': h, 'NXRemix.class': 'ENV_PBR', 'NXRemix.hero': f'import-{mode}', 'NXRemix.role': role}
            if role == 'normal':
                kv.update({'NXRemix.normal': 'tangent,opengl+y', 'NXRemix.height': 'alpha' if info['height'] else 'none'})
            ktx2.pack_texture(out_dir / f'{h}_{role}.ktx2', img, role, profile, '4x4', quality, threads, kv,
                              **({'srgb': srgb} if role == 'albedo' else {}))
            files.append(f'{h}_{role}.ktx2')
    save_png(out_dir / 'qa' / f'{h}.png', qa_sheet(stock, raw, albedo, normal, rough, mode, corners))
    return {'name': name or (rule or {}).get('note', ''), 'mode': mode, 'input': str(image),
            'input_sha256': hashlib.sha256(Path(image).read_bytes()).hexdigest(),
            'input_size': [raw.shape[1], raw.shape[0]], 'stock': str(stock_path), 'stock_size': [sw, sh],
            'out_size': [W, H], 'scale': s, 'srgb': srgb, 'profile': profile if write_ktx2 else None, 'files': files,
            'border': border, 'watermark': wm, 'fit': fit_info, 'seam_before': seam_before,
            'match_palette': match_palette, 'maps': info, 'settings': entry, 'steps': steps, 'qa': qa,
            'seconds': round(time.time() - t0, 2)}


# ---------------------------------------------------------------- CLI

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--input', type=Path, required=True, help='an image, or a folder of <hash>*.png/jpg')
    ap.add_argument('--hash', help='the stock texture this replaces (16 hex digits)')
    ap.add_argument('--mode', choices=('tiling', 'prop'), required=True)
    ap.add_argument('--match-palette', nargs='?', const='auto', default=None, metavar='STRENGTH',
                    help='CIELAB palette lock to the stock texture: a strength in (0, 1], or no value for the '
                         'softest of 0.75 / 0.9 / 1.0 that passes the palette gates')
    ap.add_argument('--out', type=Path, help='output folder (default <work>/import_hero/<hash>)')
    ap.add_argument('--game', default='fire-emblem-three-houses')
    ap.add_argument('--dump-dir', type=Path, action='append', help='where {hash}.png stock dumps are '
                    '(repeatable; default every <work>/texdump* folder)')
    ap.add_argument('--rules', type=Path, help='texture_rules.yaml to read crafted keys from (default the recipe\'s)')
    ap.add_argument('--scale', type=int, default=4)
    ap.add_argument('--max-size', type=int, default=2048)
    ap.add_argument('--watermark', choices=('auto', 'inpaint', 'crop', 'flag', 'off'), default='auto')
    ap.add_argument('--fit', choices=('auto', 'crop', 'stretch'), default='auto')
    ap.add_argument('--keep-border', action='store_true')
    ap.add_argument('--profile', choices=ktx2.PROFILES, default='astc')
    ap.add_argument('--quality', default='medium')
    ap.add_argument('--threads', type=int, default=4)
    ap.add_argument('--no-ktx2', action='store_true', help='PNG maps and the report only')
    ap.add_argument('--micro', type=float, help='tiling: grain amount (hero default 0.4)')
    ap.add_argument('--ao', type=float, help='tiling: AO bake strength (hero default 0.2)')
    ap.add_argument('--normal-strength', type=float)
    ap.add_argument('--relief', type=float, help='tiling: stored height range, 1 = as built')
    ap.add_argument('--name', default='')
    ap.add_argument('--no-gate', action='store_true', help='exit 0 even when a gate fails')
    ap.add_argument('--force', action='store_true', help='import even when the stock texture is a data map')
    ap.add_argument('--allow-repo', action='store_true', help=argparse.SUPPRESS)
    a = ap.parse_args(argv)

    want = None
    if a.hash:
        want = norm_hash(a.hash)
        if not want:
            ap.error(f'--hash {a.hash!r} is not 16 hex digits')
    if a.match_palette not in (None, 'auto'):
        try:
            a.match_palette = float(a.match_palette)
        except ValueError:
            ap.error(f'--match-palette {a.match_palette!r}: a number in (0, 1], or no value')
        if not 0 < a.match_palette <= 1:
            ap.error('--match-palette strength must be in (0, 1]')
    inputs = find_inputs(a.input, want)
    work = work_dir(a.game)
    dumps = a.dump_dir or (sorted(work.glob('texdump*')) if work and work.is_dir() else [])
    if not dumps:
        raise SystemExit('no dump folder: give --dump-dir (or set NXREMIX_WORK)')
    rules_path = a.rules or REPO / 'recipes' / a.game / 'texture_rules.yaml'
    rules = pbr_qa._load_rules(rules_path) if rules_path.is_file() else {}
    overrides = {k: v for k, v in (('micro', a.micro), ('ao', a.ao), ('normal_strength', a.normal_strength),
                                   ('relief', a.relief)) if v is not None}
    status = 0
    for h, image in inputs:
        st = find_stock(h, dumps)
        if not st:
            log(f'{h}: no stock dump {h}.png in {[str(d) for d in dumps][:3]}..., skipped')
            status = 1
            continue
        stock_path, row = st
        sg = pbr_qa.data_map_guard(load_rgba(stock_path), row)
        if sg['verdict'] == 'block' and not a.force:
            log(f"{h}: refused, the stock texture is a data map ({sg['kind']}: {sg['reason']}). --force overrides.")
            status = 1
            continue
        if not a.out and not work:
            raise SystemExit('no work folder known: give --out')
        out_dir = a.out or work / 'import_hero' / h
        guard_outside_repo(out_dir, 'imported textures', a.allow_repo)
        e = import_one(h, image, stock_path, out_dir, a.mode, row, rules.get(h), a.match_palette, a.scale,
                       a.max_size, a.watermark, a.fit, a.keep_border, a.profile, a.quality, a.threads,
                       not a.no_ktx2, overrides, a.name)
        mpath = out_dir / MANIFEST
        man = json.loads(mpath.read_text()) if mpath.exists() else {'version': IMPORT_VERSION, 'textures': {}}
        man['textures'][h] = e
        man['textures'] = dict(sorted(man['textures'].items()))
        atomic_write(mpath, (json.dumps(man, indent=1) + '\n').encode())
        write_html(out_dir, man['textures'])
        qa = e['qa']
        log(f"{h} {a.mode} {e['input_size'][0]}x{e['input_size'][1]} -> {e['out_size'][0]}x{e['out_size'][1]} "
            f"{'PASS' if qa['pass'] else 'FAIL'} ({e['seconds']}s)  report: {out_dir / 'qa' / 'index.html'}")
        for msg in qa['fails']:
            log(f'  fail: {msg}')
        for msg in qa['warns']:
            log(f'  warn: {msg}')
        if not qa['pass'] and not a.no_gate:
            status = 1
    return status


if __name__ == '__main__':
    sys.exit(main())
