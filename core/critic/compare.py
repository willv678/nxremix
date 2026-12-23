#!/usr/bin/env python3
"""Offline visual regression and admission gate: stock frame vs candidate frame.

  compare.py <stock.png> <candidate.png> [--mask ui_masks.json [--scene NAME]] [--strict-ui]
             [--ui-tol N] [--json metrics.json] [--sheet compare.png] [--crops 3]
             [--crop X,Y ...] [--crop-size 256] [--max-crush-increase PP]
             [--max-clip-increase PP] [--min-hf-ratio R]

Prints (or writes) deterministic JSON metrics: the same two PNGs and mask always give the same
bytes. Optionally draws a comparison sheet: both frames side by side, a few 1:1 zoomed crops where
the frames differ most, and a diff heatmap strip with the verdict.

Regions. The mask file lists UI boxes (normalized 0..1 or pixel coordinates). Everything inside a
box is "UI"; everything else is the "3D region". Tone and detail metrics use the 3D region only,
so black text outlines and white menu panels do not count as crushed shadows or clipped highlights.

Gate. --strict-ui fails the run if any UI pixel differs by more than --ui-tol (default 0) in any
channel. The optional --max-*/--min-* flags add tone and detail limits. One tone limit is
always on: a candidate whose darkest tones (1st percentile of the 3D region) rise by more than
--max-black-lift levels has a pale veil over it and fails as washed out. Exit status: 0 pass,
1 fail, 2 bad input.

Sizes. If the frames differ in size (1080p stock vs 4K candidate), metrics are computed at the
smaller size after an area-average downscale of the larger frame, and the JSON says so. Crops are
cut from each frame at its native resolution and shown at the larger frame's pixel size, so the
smaller one is pixel-replicated (nearest neighbour) rather than smoothed.

Needs numpy and Pillow (the work folder's venv). Run with -I.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

TOOL = 'nxremix-critic-compare'
VERSION = 1
LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float64)  # Rec.709 weights on 8-bit sRGB values


class InputError(Exception):
    pass


# ---------------------------------------------------------------- loading

def load_rgb(path: Path) -> np.ndarray:
    """H x W x 3 uint8. Alpha is dropped: the presented frame is opaque."""
    try:
        with Image.open(path) as im:
            return np.asarray(im.convert('RGB'), dtype=np.uint8).copy()
    except (OSError, ValueError) as e:
        raise InputError(f'cannot read image {path}: {e}') from e


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def area_resize(a: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Area-average resize to (w, h). Deterministic (Pillow BOX filter)."""
    return np.asarray(Image.fromarray(a).resize(size, Image.BOX), dtype=np.uint8)


def load_mask(path: Path, scene: str | None, size: tuple[int, int]) -> dict:
    """Read a UI mask file and resolve its boxes to pixel rectangles for an image of `size` (w, h).

    File format (see recipes/fire-emblem-three-houses/ui_masks.json):
      {"version": 1, "units": "norm" | "px", "ref_size": [w, h] (px only),
       "default_scene": "name",
       "scenes": {"name": {"boxes": [{"name", "x", "y", "w", "h"}], "crops": [[cx, cy], ...]}}}
    A file may instead hold "boxes"/"crops" at the top level (one implicit scene). A scene may
    override "units"/"ref_size". Rectangles are rounded outward so a box never shrinks.
    """
    try:
        doc = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as e:
        raise InputError(f'cannot read mask {path}: {e}') from e
    if 'scenes' in doc:
        name = scene or doc.get('default_scene')
        if name is None:
            if len(doc['scenes']) != 1:
                raise InputError(f'{path.name}: several scenes, pass --scene ({", ".join(sorted(doc["scenes"]))})')
            name = next(iter(doc['scenes']))
        if name not in doc['scenes']:
            raise InputError(f'{path.name}: no scene {name!r} ({", ".join(sorted(doc["scenes"]))})')
        sc = doc['scenes'][name]
    else:
        if scene:
            raise InputError(f'{path.name} has no scenes; drop --scene')
        name, sc = None, doc
    units = sc.get('units', doc.get('units', 'norm'))
    w, h = size
    if units == 'norm':
        sx, sy = w, h
    elif units == 'px':
        ref = sc.get('ref_size', doc.get('ref_size', [w, h]))
        sx, sy = w / ref[0], h / ref[1]
    else:
        raise InputError(f'{path.name}: units must be "norm" or "px", not {units!r}')
    boxes = []
    for i, b in enumerate(sc.get('boxes', [])):
        try:
            x0 = math.floor(b['x'] * sx + 1e-9)
            y0 = math.floor(b['y'] * sy + 1e-9)
            x1 = math.ceil((b['x'] + b['w']) * sx - 1e-9)
            y1 = math.ceil((b['y'] + b['h']) * sy - 1e-9)
        except (KeyError, TypeError) as e:
            raise InputError(f'{path.name}: box {i} needs numeric x, y, w, h') from e
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
        if x1 > x0 and y1 > y0:
            boxes.append({'name': str(b.get('name', f'box{i}')), 'rect': [x0, y0, x1, y1]})
    crops = []
    for c in sc.get('crops', []):
        cx, cy = float(c[0]), float(c[1])
        if units == 'px':
            cx, cy = cx * sx / w, cy * sy / h
        crops.append((cx, cy))
    return {'file': path.name, 'scene': name, 'boxes': boxes, 'crops': crops}


# ---------------------------------------------------------------- metrics

def luma(a: np.ndarray) -> np.ndarray:
    return a.astype(np.float64) @ LUMA


def r6(x: float) -> float:
    """Round for stable JSON. -0.0 becomes 0.0."""
    return round(float(x), 6) + 0.0


def pct(n: int | float, d: int | float) -> float:
    return r6(100.0 * n / d) if d else 0.0


def tone_stats(a: np.ndarray, region: np.ndarray) -> tuple[dict, np.ndarray]:
    """Tone stats over `region` (bool H x W). Returns (stats, 256-bin luma histogram)."""
    n = int(region.sum())
    px = a[region]
    y = luma(px) if n else np.zeros(0)
    hist = np.bincount(np.clip(np.rint(y), 0, 255).astype(np.int64), minlength=256)[:256]
    cdf = np.cumsum(hist)

    def q(p: float) -> int:
        return int(np.searchsorted(cdf, p * n, side='left')) if n else 0
    st = {
        'mean_luma': r6(y.mean()) if n else 0.0,
        'p01': q(0.01), 'p05': q(0.05), 'p50': q(0.50), 'p95': q(0.95), 'p99': q(0.99),
        # pure black: every channel 0 (crushed shadow)
        'crush_pct': pct(int((px.max(axis=1) == 0).sum()) if n else 0, n),
        # pure white: every channel 255 (clipped highlight)
        'clip_pct': pct(int((px.min(axis=1) == 255).sum()) if n else 0, n),
        # at least one channel at 255 (hue-shifting clip in saturated highlights)
        'channel_clip_pct': pct(int((px.max(axis=1) == 255).sum()) if n else 0, n),
    }
    return st, hist


def hf_energy(y: np.ndarray, region: np.ndarray) -> float:
    """Mean squared 4-neighbour Laplacian of luma, over pixels whose whole 3x3 neighbourhood is in
    `region` (so UI box edges do not count as detail)."""
    h, w = y.shape
    if h < 3 or w < 3:
        return 0.0
    lap = (4 * y[1:-1, 1:-1] - y[:-2, 1:-1] - y[2:, 1:-1] - y[1:-1, :-2] - y[1:-1, 2:])
    ok = region[1:-1, 1:-1].copy()
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            ok &= region[1 + dy:h - 1 + dy, 1 + dx:w - 1 + dx]
    return float((lap[ok] ** 2).mean()) if ok.any() else 0.0


def ui_mask_array(boxes: list[dict], h: int, w: int) -> np.ndarray:
    m = np.zeros((h, w), dtype=bool)
    for b in boxes:
        x0, y0, x1, y1 = b['rect']
        m[y0:y1, x0:x1] = True
    return m


def compute(stock: np.ndarray, cand: np.ndarray, boxes: list[dict],
            opaque: np.ndarray | None = None) -> tuple[dict, np.ndarray, np.ndarray]:
    """Core metrics on two same-size frames. Returns (metrics, per-pixel max-channel diff, UI mask).
    opaque: optional HxW bool, the pixels of the boxes that are opaque HUD art (see --ui-opaque). Box pixels outside it
    (anti-aliased fringes, the 3D picture through a round element's corners) are left out of the UI and of the 3D region."""
    h, w = stock.shape[:2]
    d = np.abs(stock.astype(np.int16) - cand.astype(np.int16)).max(axis=2).astype(np.uint8)
    boxed = ui_mask_array(boxes, h, w)
    ui = boxed & opaque if opaque is not None else boxed
    world = ~boxed

    def region_diff(m: np.ndarray) -> dict:
        n = int(m.sum())
        if not n:
            return {'pixels': 0, 'max_diff': 0, 'mean_diff': 0.0, 'changed_pixels': 0, 'changed_pct': 0.0}
        dv = d[m]
        changed = int((dv > 0).sum())
        return {'pixels': n, 'max_diff': int(dv.max()), 'mean_diff': r6(dv.mean()),
                'changed_pixels': changed, 'changed_pct': pct(changed, n)}

    ui_m = region_diff(ui)
    ys, xs = np.nonzero(ui & (d > 0))
    ui_m['changed_bbox'] = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1] if len(xs) else None
    ui_m['boxes'] = []
    for b in boxes:
        x0, y0, x1, y1 = b['rect']
        bm = np.zeros_like(ui)
        bm[y0:y1, x0:x1] = True
        if opaque is not None: bm &= opaque
        e = region_diff(bm)
        ui_m['boxes'].append({'name': b['name'], 'rect': b['rect'], 'max_diff': e['max_diff'],
                              'mean_diff': e['mean_diff'], 'changed_pixels': e['changed_pixels']})

    w3 = region_diff(world)
    if w3['pixels']:
        diff3 = (stock[world].astype(np.float64) - cand[world].astype(np.float64))
        mse = float((diff3 ** 2).mean())
        w3['rms'] = r6(math.sqrt(mse))
        w3['psnr_db'] = r6(10 * math.log10(255.0 ** 2 / mse)) if mse > 0 else None
        w3['mean_luma_delta'] = r6(luma(cand[world]).mean() - luma(stock[world]).mean())
    else:
        w3.update({'rms': 0.0, 'psnr_db': None, 'mean_luma_delta': 0.0})

    ts, hs = tone_stats(stock, world)
    tc, hc = tone_stats(cand, world)
    n3 = max(1, int(world.sum()))
    emd = float(np.abs(np.cumsum(hc) - np.cumsum(hs)).sum()) / n3  # in luma levels
    hist16 = lambda hh: [pct(int(v), n3) for v in hh.reshape(16, 16).sum(axis=1)]  # noqa: E731
    tone = {
        'stock': ts, 'candidate': tc,
        'delta': {k: (r6(tc[k] - ts[k]) if isinstance(ts[k], float) else tc[k] - ts[k]) for k in ts},
        'hist_emd_levels': r6(emd),
        'hist16_pct': {'stock': hist16(hs), 'candidate': hist16(hc)},
    }

    es, ec = hf_energy(luma(stock), world), hf_energy(luma(cand), world)
    detail = {'hf_energy_stock': r6(es), 'hf_energy_candidate': r6(ec),
              'hf_ratio': r6(ec / es) if es > 0 else None}

    m = {'identical': bool(d.max() == 0) if d.size else True,
         'ui': ui_m, 'scene_3d': w3, 'tone': tone, 'detail': detail}
    return m, d, ui


def gate(m: dict, a: argparse.Namespace, have_mask: bool) -> dict:
    reasons = []
    if a.strict_ui:
        if not have_mask:
            reasons.append('strict-ui: no UI boxes to check')
        elif m['ui']['max_diff'] > a.ui_tol:
            bad = [b['name'] for b in m['ui']['boxes'] if b['max_diff'] > a.ui_tol]
            reasons.append(f"strict-ui: UI max diff {m['ui']['max_diff']} > {a.ui_tol} "
                           f"({m['ui']['changed_pixels']} px changed in {', '.join(bad)})")
    d = m['tone']['delta']
    if a.max_crush_increase is not None and d['crush_pct'] > a.max_crush_increase:
        reasons.append(f"shadow crush +{d['crush_pct']} pp > {a.max_crush_increase}")
    if a.max_clip_increase is not None and d['clip_pct'] > a.max_clip_increase:
        reasons.append(f"highlight clip +{d['clip_pct']} pp > {a.max_clip_increase}")
    if d['p01'] > a.max_black_lift:
        reasons.append(f"washed out: the darkest tones rose by {d['p01']} levels > {a.max_black_lift} (a pale veil over the picture)")
    r = m['detail']['hf_ratio']
    if a.min_hf_ratio is not None and r is not None and r < a.min_hf_ratio:
        reasons.append(f'detail ratio {r} < {a.min_hf_ratio}')
    return {'strict_ui': bool(a.strict_ui), 'ui_tolerance': a.ui_tol,
            'max_crush_increase': a.max_crush_increase, 'max_clip_increase': a.max_clip_increase,
            'min_hf_ratio': a.min_hf_ratio, 'max_black_lift': a.max_black_lift,
            'verdict': 'FAIL' if reasons else 'PASS', 'reasons': reasons}


# ---------------------------------------------------------------- crops

def pick_crops(d: np.ndarray, ui: np.ndarray, stock_y: np.ndarray, k: int, win: int,
               fixed: list[tuple[float, float]]) -> list[dict]:
    """Up to k crop windows in normalized (x0, y0, x1, y1) on the compare grid.

    Order: configured centers first; then, if a UI pixel changed, a window on the largest UI
    change; then non-overlapping windows with the most squared 3D-region difference; then, if
    slots remain, the most detailed areas of the stock frame."""
    h, w = d.shape
    win = max(8, min(win, w, h))
    out: list[dict] = []

    def add(cx: float, cy: float, why: str) -> None:
        x0 = int(round(cx - win / 2)); y0 = int(round(cy - win / 2))
        x0 = min(max(0, x0), w - win); y0 = min(max(0, y0), h - win)
        out.append({'rect': (x0, y0, x0 + win, y0 + win), 'why': why})

    for cx, cy in fixed[:k]:
        add(cx * w, cy * h, 'configured')
    uid = np.where(ui, d, 0)
    if len(out) < k and uid.max() > 0:
        iy, ix = np.unravel_index(int(np.argmax(uid)), uid.shape)
        add(ix + 0.5, iy + 0.5, 'ui change')
    stride = max(1, win // 4)
    ys = np.arange(0, h - win + 1, stride)
    xs = np.arange(0, w - win + 1, stride)
    if ys[-1] != h - win: ys = np.append(ys, h - win)  # noqa: E701
    if xs[-1] != w - win: xs = np.append(xs, w - win)  # noqa: E701
    Y, X = np.meshgrid(ys, xs, indexing='ij')

    def fill(score: np.ndarray, why: str) -> None:
        ii = np.zeros((h + 1, w + 1))
        ii[1:, 1:] = score.astype(np.float64).cumsum(0).cumsum(1)
        sums = ii[Y + win, X + win] - ii[Y, X + win] - ii[Y + win, X] + ii[Y, X]
        for idx in np.argsort(-sums, axis=None, kind='stable'):
            if len(out) >= k:
                return
            iy, ix = np.unravel_index(idx, sums.shape)
            if sums[iy, ix] <= 0:
                return
            x0, y0 = int(X[iy, ix]), int(Y[iy, ix])
            if any(x0 < r[2] and r[0] < x0 + win and y0 < r[3] and r[1] < y0 + win
                   for r in (o['rect'] for o in out)):
                continue
            out.append({'rect': (x0, y0, x0 + win, y0 + win), 'why': why})

    # squared, so a small hard glitch outranks a broad gentle grade of the same total difference
    fill(np.where(ui, 0, d.astype(np.float64) ** 2), '3d diff')
    if len(out) < k:  # few or no 3D changes: show the most detailed areas of the stock frame
        g = np.zeros_like(stock_y)
        g[1:-1, 1:-1] = np.abs(4 * stock_y[1:-1, 1:-1] - stock_y[:-2, 1:-1] - stock_y[2:, 1:-1]
                               - stock_y[1:-1, :-2] - stock_y[1:-1, 2:])
        fill(np.where(ui, 0, g), 'detail')
    for o in out:
        x0, y0, x1, y1 = o['rect']
        o['norm'] = (x0 / w, y0 / h, x1 / w, y1 / h)
        o['mean_diff'] = r6(d[y0:y1, x0:x1].mean())
    return out


# ---------------------------------------------------------------- sheet

BG = (24, 24, 28)
FG = (225, 225, 230)
DIM = (140, 140, 150)
UI_COL = (90, 200, 220)
CROP_COL = (245, 200, 70)
BAD = (255, 60, 90)
GOOD = (90, 210, 120)


def font(size: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def heatmap(d: np.ndarray, base_y: np.ndarray, size: tuple[int, int], scale: float) -> Image.Image:
    """Dimmed grey stock frame with the difference glowing on top. Downscaled by block max, so a
    single changed pixel still shows in the thumbnail."""
    h, w = d.shape
    tw, th = size
    by, bx = max(1, math.ceil(h / th)), max(1, math.ceil(w / tw))
    ph, pw = math.ceil(h / by) * by, math.ceil(w / bx) * bx
    dp = np.zeros((ph, pw), dtype=np.uint8); dp[:h, :w] = d
    dmax = dp.reshape(ph // by, by, pw // bx, bx).max(axis=(1, 3))
    base = Image.fromarray(np.clip(base_y, 0, 255).astype(np.uint8)).resize((pw // bx, ph // by), Image.BOX)
    b = np.asarray(base, dtype=np.float64)[..., None] * 0.3
    t = np.clip(dmax.astype(np.float64) / scale, 0, 1)[..., None]
    hot = np.concatenate([150 + 105 * t, 40 + 200 * t, 40 + 60 * t], axis=2)  # dull red to yellow
    a = np.where(t > 0, 0.2 + 0.8 * t, 0)
    img = (b * (1 - a) + hot * a).astype(np.uint8)
    return Image.fromarray(img).resize(size, Image.NEAREST)


def auto_heat_scale(d: np.ndarray) -> float:
    """99th percentile of the changed pixels, at least 8 levels: a frame-wide grade reads as a
    mid tone, and anything well above the typical change (a glitch) still reads as full heat."""
    nz = d[d > 0]
    if not nz.size:
        return 8.0
    hist = np.bincount(nz, minlength=256)
    return float(max(8, int(np.searchsorted(np.cumsum(hist), 0.99 * nz.size))))


def build_sheet(stock: np.ndarray, cand: np.ndarray, d: np.ndarray, ui: np.ndarray,
                boxes_cmp: list[dict], crops: list[dict], m: dict, names: tuple[str, str],
                heat_scale: float | None) -> Image.Image:
    hc, wc = d.shape
    if heat_scale is None:
        heat_scale = auto_heat_scale(d)
    panel_w = min(960, max(stock.shape[1], cand.shape[1]))
    panel_h = round(panel_w * hc / wc)
    gap, head = 8, 26
    f_lbl, f_big, f_small = font(16), font(26), font(14)

    def panel(a: np.ndarray) -> Image.Image:
        return Image.fromarray(a).resize((panel_w, panel_h), Image.BOX if a.shape[1] >= panel_w else Image.LANCZOS)

    big = max(stock.shape[1], cand.shape[1])
    crop_px = [round((c['norm'][2] - c['norm'][0]) * big) for c in crops]
    tile = crop_px[0] if crops else 0
    pairs_w = len(crops) * (2 * tile + 4) + max(0, len(crops) - 1) * 16
    width = max(2 * panel_w + gap, pairs_w) + 2 * gap
    strip_h = 280
    height = gap + head + panel_h + gap + (head + tile + gap if crops else 0) + strip_h + gap
    sheet = Image.new('RGB', (width, height), BG)
    dr = ImageDraw.Draw(sheet)

    ui_changed = m['ui']['changed_pixels'] > 0
    # Ring a UI change only when it is small enough to miss by eye; big ones show on their own
    # and the changed boxes are outlined red anyway.
    small_ui = ui_changed and max(m['ui']['changed_bbox'][2] - m['ui']['changed_bbox'][0],
                                  m['ui']['changed_bbox'][3] - m['ui']['changed_bbox'][1]) <= 32
    bad_boxes = {b['name'] for b in m['ui']['boxes'] if b['changed_pixels']}
    sx, sy = panel_w / wc, panel_h / hc
    y = gap
    for i, (a, label) in enumerate(((stock, 'STOCK'), (cand, 'CANDIDATE'))):
        x = gap + i * (panel_w + gap)
        dr.text((x, y + 4), f'{label}  {names[i]}  {a.shape[1]}x{a.shape[0]}', fill=FG, font=f_lbl)
        sheet.paste(panel(a), (x, y + head))
        for b in boxes_cmp:
            x0, y0, x1, y1 = b['rect']
            col = BAD if b['name'] in bad_boxes else UI_COL
            dr.rectangle([x + x0 * sx, y + head + y0 * sy, x + x1 * sx - 1, y + head + y1 * sy - 1], outline=col)
        for n, c in enumerate(crops, 1):
            x0, y0, x1, y1 = c['rect']
            dr.rectangle([x + x0 * sx, y + head + y0 * sy, x + x1 * sx - 1, y + head + y1 * sy - 1],
                         outline=CROP_COL, width=2)
            dr.text((x + x0 * sx + 4, y + head + y0 * sy + 2), str(n), fill=CROP_COL, font=f_lbl)
    y += head + panel_h + gap

    if crops:
        x = gap
        for n, c in enumerate(crops, 1):
            nx0, ny0, nx1, ny1 = c['norm']
            dr.text((x, y + 4), f'{n}  {c["why"]}  mean diff {c["mean_diff"]:.2f}', fill=CROP_COL, font=f_small)
            for j, a in enumerate((stock, cand)):
                h, w = a.shape[:2]
                cut = a[round(ny0 * h):round(ny1 * h), round(nx0 * w):round(nx1 * w)]
                im = Image.fromarray(cut).resize((tile, tile), Image.NEAREST)
                tx0, ty0 = x + j * (tile + 4), y + head
                sheet.paste(im, (tx0, ty0))
                if small_ui:  # ring the changed UI pixels, which may be too faint to see
                    bx0, by0, bx1, by1 = m['ui']['changed_bbox']
                    cx0, cy0, cx1, cy1 = c['rect']
                    ix0, iy0, ix1, iy1 = max(bx0, cx0), max(by0, cy0), min(bx1, cx1), min(by1, cy1)
                    if ix1 > ix0 and iy1 > iy0:
                        k = tile / (cx1 - cx0)
                        dr.rectangle([tx0 + (ix0 - cx0) * k - 6, ty0 + (iy0 - cy0) * k - 6,
                                      tx0 + (ix1 - cx0) * k + 5, ty0 + (iy1 - cy0) * k + 5], outline=BAD, width=2)
            x += 2 * tile + 4 + 16
        y += head + tile + gap

    hm_h = strip_h - 2 * gap
    hm_w = round(hm_h * wc / hc)
    hm = heatmap(d, luma(stock if stock.shape[:2] == d.shape else area_resize(stock, (wc, hc))),
                 (hm_w, hm_h), heat_scale)
    sheet.paste(hm, (gap, y + gap))
    hs, hy = hm_w / wc, hm_h / hc
    for b in boxes_cmp:
        x0, y0, x1, y1 = b['rect']
        dr.rectangle([gap + x0 * hs, y + gap + y0 * hy, gap + x1 * hs - 1, y + gap + y1 * hy - 1],
                     outline=BAD if b['name'] in bad_boxes else UI_COL)
    if small_ui:
        x0, y0, x1, y1 = m['ui']['changed_bbox']
        dr.rectangle([gap + x0 * hs - 3, y + gap + y0 * hy - 3, gap + x1 * hs + 2, y + gap + y1 * hy + 2],
                     outline=BAD, width=2)

    tx = gap + hm_w + 20
    g = m['gate']
    dr.text((tx, y + gap), g['verdict'], fill=BAD if g['verdict'] == 'FAIL' else GOOD, font=f_big)
    ui, w3, t, de = m['ui'], m['scene_3d'], m['tone'], m['detail']
    lines = [
        ('identical frames' if m['identical'] else f"diff heat: full at {heat_scale:g} levels", DIM),
        (f"UI      max {ui['max_diff']}  mean {ui['mean_diff']:.3f}  changed {ui['changed_pixels']} px"
         if ui['pixels'] else 'UI      no mask', BAD if ui_changed else FG),
        (f"3D      mean {w3['mean_diff']:.2f}  rms {w3['rms']:.2f}  changed {w3['changed_pct']:.1f}%"
         f"  luma {w3['mean_luma_delta']:+.2f}", FG),
        (f"crush   {t['stock']['crush_pct']:.2f}% -> {t['candidate']['crush_pct']:.2f}%   "
         f"clip {t['stock']['clip_pct']:.2f}% -> {t['candidate']['clip_pct']:.2f}%", FG),
        (f"luma    p05 {t['stock']['p05']}->{t['candidate']['p05']}  p50 {t['stock']['p50']}->"
         f"{t['candidate']['p50']}  p95 {t['stock']['p95']}->{t['candidate']['p95']}  "
         f"emd {t['hist_emd_levels']:.2f}", FG),
        (f"detail  hf ratio {de['hf_ratio']:.3f}" if de['hf_ratio'] is not None else 'detail  n/a', FG),
    ] + [(r, BAD) for r in g['reasons']]
    for i, (s, col) in enumerate(lines):
        dr.text((tx, y + gap + 36 + i * 20), s, fill=col, font=f_small)
    return sheet


# ---------------------------------------------------------------- driver

def run(a: argparse.Namespace) -> tuple[dict, Image.Image | None]:
    sp, cp = Path(a.stock), Path(a.candidate)
    stock, cand = load_rgb(sp), load_rgb(cp)
    (hs_, ws_), (hc_, wc_) = stock.shape[:2], cand.shape[:2]
    if abs(ws_ / hs_ - wc_ / hc_) > 0.01:
        raise InputError(f'aspect ratios differ: {ws_}x{hs_} vs {wc_}x{hc_}')
    resampled = None
    s_cmp, c_cmp = stock, cand
    if (ws_, hs_) != (wc_, hc_):
        if ws_ * hs_ > wc_ * hc_:
            s_cmp, resampled = area_resize(stock, (wc_, hc_)), 'stock'
        else:
            c_cmp, resampled = area_resize(cand, (ws_, hs_)), 'candidate'
    hc, wc = s_cmp.shape[:2]

    mask = load_mask(Path(a.mask), a.scene, (wc, hc)) if a.mask else None
    boxes = mask['boxes'] if mask else []
    opaque = None
    if getattr(a, 'ui_opaque', None):
        om = Image.open(a.ui_opaque).convert('L')
        if om.size != (s_cmp.shape[1], s_cmp.shape[0]): raise InputError(f'--ui-opaque {om.size} does not match the frames')
        opaque = np.asarray(om) > 127
    m, d, ui = compute(s_cmp, c_cmp, boxes, opaque)
    if opaque is not None: m['ui']['opaque_mask'] = {'file': Path(a.ui_opaque).name, 'excluded_box_pixels': int((ui_mask_array(boxes, *s_cmp.shape[:2]) & ~opaque).sum())}
    if resampled and a.strict_ui and a.ui_tol == 0:
        m.setdefault('notes', []).append('frames differ in size; a 0-level UI gate cannot pass after '
                                         'resampling, set --ui-tol for resolution changes')
    m['gate'] = gate(m, a, bool(boxes))
    out = {
        'tool': TOOL, 'version': VERSION,
        'inputs': {
            'stock': {'name': sp.name, 'sha256': sha256(sp), 'size': [ws_, hs_]},
            'candidate': {'name': cp.name, 'sha256': sha256(cp), 'size': [wc_, hc_]},
            'mask': ({'name': mask['file'], 'scene': mask['scene'], 'boxes': len(boxes)} if mask else None),
        },
        'compared_at': [wc, hc], 'resampled': resampled,
        **m,
    }
    sheet = None
    if a.sheet:
        big = max(ws_, wc_)
        win = max(8, round(a.crop_size * wc / big))
        fixed = list(mask['crops']) if mask else []
        for c in a.crop or []:
            try:
                cx, cy = (float(v) for v in c.split(','))
            except ValueError as e:
                raise InputError(f'--crop wants X,Y, got {c!r}') from e
            fixed.append((cx, cy) if cx <= 1 and cy <= 1 else (cx / ws_, cy / hs_))
        crops = pick_crops(d, ui, luma(s_cmp), a.crops, win, fixed)
        out['crops'] = [{'n': i, 'why': c['why'], 'rect': list(c['rect']), 'mean_diff': c['mean_diff']}
                        for i, c in enumerate(crops, 1)]
        sheet = build_sheet(stock, cand, d, ui, boxes, crops, out, (sp.name, cp.name), a.heat_scale)
    return out, sheet


def dumps(out: dict) -> str:
    return json.dumps(out, indent=2, sort_keys=True, allow_nan=False) + '\n'


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('stock')
    ap.add_argument('candidate')
    ap.add_argument('--mask', help='UI mask JSON (e.g. recipes/fire-emblem-three-houses/ui_masks.json)')
    ap.add_argument('--ui-opaque', help='PNG the size of the frames, white where the boxes hold opaque HUD art: only those pixels '
                                         'count as UI (calibrate it from stock frames only, e.g. pixels identical across scenes)')
    ap.add_argument('--scene', help='scene name inside the mask file')
    ap.add_argument('--strict-ui', action='store_true', help='FAIL if any UI pixel differs by more than --ui-tol')
    ap.add_argument('--ui-tol', type=int, default=0, help='largest allowed UI channel difference (default 0)')
    ap.add_argument('--max-crush-increase', type=float, help='FAIL if pure-black %% of the 3D region rises by more (pp)')
    ap.add_argument('--max-clip-increase', type=float, help='FAIL if pure-white %% of the 3D region rises by more (pp)')
    ap.add_argument('--max-black-lift', type=float, default=12, help='FAIL as washed out if the 1st luma percentile of the 3D region rises by more levels (default 12)')
    ap.add_argument('--min-hf-ratio', type=float, help='FAIL if candidate/stock high-frequency energy falls below')
    ap.add_argument('--json', help='write metrics here instead of stdout')
    ap.add_argument('--sheet', help='write the comparison PNG here (keep it out of the repo)')
    ap.add_argument('--crops', type=int, default=3, help='number of zoomed crops (default 3)')
    ap.add_argument('--crop', action='append', help='crop center X,Y (0..1 normalized, or stock pixels); repeatable')
    ap.add_argument('--crop-size', type=int, default=256, help='crop side in pixels of the larger frame (default 256)')
    ap.add_argument('--heat-scale', type=float, help='difference shown at full heat (default: 99th percentile of changes)')
    return ap


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    try:
        out, sheet = run(a)
    except InputError as e:
        print(f'compare: {e}', file=sys.stderr)
        return 2
    text = dumps(out)
    if a.json:
        Path(a.json).write_text(text)
    else:
        sys.stdout.write(text)
    if sheet is not None:
        sheet.save(a.sheet, format='PNG', optimize=False)
    g = out['gate']
    print(f"compare: {g['verdict']}" + ''.join(f'\n  {r}' for r in g['reasons']), file=sys.stderr)
    return 1 if g['verdict'] == 'FAIL' else 0


if __name__ == '__main__':
    sys.exit(main())
