#!/usr/bin/env python3
"""Hero PBR sets: higher-craft albedo / normal+height / roughness for a game's few dominant surfaces,
written as candidate override folders beside the main cache.

  hero.py fetch   <recipe yaml> <cc0 dir>                       download the recipe's CC0 materials
  hero.py build   <dump dir> <recipe yaml> <out root> --variant crafted|cc0|hybrid2k [--hash H ...]
                  [--cc0-dir D] [--rules texture_rules.yaml] [--profile astc|bc7|rgba8]
  hero.py preview <dump dir> <out root> <report dir> [--cache <pbr-cache>] [--hash H ...]
  hero.py ab      <dump dir> <folder A> <folder B> <report dir> --hash H ... [--labels A B]
                  two override folders side by side at a warm low sun: mid, near, grazing, 1:1, maps
  hero.py merge   <base cache> <new folder> --set HASH FOLDER [--set ...]
                  a new override folder: the cache's KTX2 hard-linked, the given hashes from their sets

Each variant folder `<out root>/<variant>/` is a complete override dir for its hashes only, with the
same file contract as build_pbr_cache.py: `{hash}_albedo.ktx2`, `{hash}_normal.ktx2` (tangent
space, OpenGL +Y, height in alpha, 1 = top, 0..0.97), `{hash}_rough.ktx2` (roughness in R), full mip
chains, same size as the cache would build (source x scale, capped at --max-size), plus
`hero_manifest.json`. Merge the chosen files into a copy of the cache to A/B them live.

Variants

  crafted  The game's own texture, better processed. Albedo: Real-ESRGAN x4 locked to the source
           (upscale.Upscaler, as the cache), colour speckle smoothed (luminance detail kept), then a
           light ambient-occlusion bake in the crevices and,
           for muddy sources, a subtle luminance-only micro grain (keeps the palette). Height:
           Depth Anything V2 at the model's own size (stone bodies) plus a second pass at about twice
           that (shapes at the albedo's scale), plus the albedo's luminance detail and a
           high-frequency band; every band wraps, and the model bands are made exactly periodic.
           Roughness with real contrast: tops of stones (high and locally convex) smooth, crevices
           and mortar rough, stretched into [rough_lo, rough_hi].
  cc0      A CC0 material (Poly Haven) in place of the game's pixels for generic surfaces: tiled
           an integer number of times to the game texture's feature size (so it still tiles),
           colour histogram-matched to the game albedo, each detail octave's strength matched to
           the game's upscaled albedo (so photo grit is never stronger than the painted original),
           and the game's own low frequencies put back, so its layout of light and dark patches
           survives. Normal, height and roughness come from the CC0 maps.
  hybrid2k The crafted set kept for the game's layout and painted colour, with genuine micro-surface from a
           CC0 material of the same kind (`hybrid: {cc0: key}`): the crafted height's finest band (the
           upscaler's speckle, which lights as pits, 'orange peel') is replaced by the CC0 height's
           detail finer than `detail_texels` source texels, and the CC0 normal map's fine slopes are
           laid on, full on stone faces and plank tops, less in the joints. Chipped rims (noise along
           the face edges), joints squeezed to shallow beds (no black slots), a luminance-only CC0 grain
           of a few percent (hue never moves), a gentle AO bake with a floor, and dry roughness
           (0.52..0.92: worn tops get a broad soft sheen at grazing light, not a wet highlight). The CC0
           layout never shows: only detail finer than about two source texels is taken. Same sizes as
           crafted. Keys under `hybrid:` (see HYBRID_DEFAULTS): repeat, rotate (wood grain), detail_texels,
           fine_texels, height_detail, normal_detail, albedo_detail, joint_detail, joint_pct, chips,
           chip_depth, joint_floor, floor_pct, ao, ao_floor, rough_lo, rough_hi, rough_detail, micro,
           plus crafted keys (flat_tops, grain_dir, ...) that override the rule's for this variant.
           The rule's crafted keys (texture_rules.yaml) are the base, so it builds on what ships.

The recipe (YAML) holds hashes, settings and CC0 source names/URLs/licences only, never pixels:

  cc0:
    polyhaven/dirt: {source: polyhaven, id: dirt, licence: CC0-1.0, url: https://polyhaven.com/a/dirt}
  hero:
    "010d82eaf8758958": {name: dirt ground, micro: 1.0, cc0: polyhaven/dirt}

Per-hash keys: name, chroma (crafted: colour smoothing radius in source texels, 0 = off), chroma_src (default true: colour taken
from the source texture, luminance from the upscale), micro (0..1+, grain amount), ao (bake strength), rough_lo, rough_hi,
flat_tops (crafted, paving: 0..1, flatten worn stone tops and drop their pitted fine relief),
grain_dir (crafted, wood: h or v, smear fine relief along the grain by grain_len source texels),
height_hp (crafted: drop relief broader than this many source texels, default 16), normal_strength,
relief (as in texture_rules), cc0, cc0_repeat (override the estimate), cc0_rotate
(0/90/180/270), cc0_normal (CC0 normal strength), cc0_detail (gain on the matched detail),
variants (which variants to build; default crafted, plus cc0 when a cc0 source is named, plus hybrid2k
when `hybrid: {cc0: ...}` is), hybrid (hybrid2k settings, above).
Missing normal_strength / relief / rough_base fall back to the hash's texture_rules entry.

Game-derived output (override files, stage files, previews) must be outside this repo; the tools
refuse repo paths. CC0 downloads go to the cc0 dir given, never the repo.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ktx2  # noqa: E402
import pbr  # noqa: E402
import pbr_learned  # noqa: E402
from common import (atomic_write, guard_outside_repo, linear_to_srgb, load_rgba, log,  # noqa: E402
                    luminance, read_dump_manifest, save_png, srgb_to_linear, to_f32)
from pbr import gaussian_wrap  # noqa: E402
from upscale import hist_match, wrap_resize  # noqa: E402

HERO_VERSION = 1
VARIANTS = ('crafted', 'cc0', 'hybrid2k')
MANIFEST = 'hero_manifest.json'
CC0_MAPS = {'diff': 'Diffuse', 'nor_gl': 'nor_gl', 'rough': 'Rough', 'disp': 'Displacement'}


# ---------------------------------------------------------------- small wrap-safe helpers

def unit(x: np.ndarray) -> np.ndarray:
    """Zero mean, unit standard deviation (zeros stay zeros)."""
    x = x - float(x.mean())
    sd = float(x.std())
    return (x / sd if sd > 1e-8 else x * 0).astype(np.float32)


def band(x: np.ndarray, s_fine: float, s_coarse: float) -> np.ndarray:
    """Difference of two wrap-around Gaussians: the detail between the two scales."""
    return gaussian_wrap(x, s_fine) - gaussian_wrap(x, s_coarse)


def seam_ratio(img: np.ndarray) -> float:
    """How much bigger the jump across the wrap edges is than a typical neighbour step (worst of the
    two axes). About 1 for a texture that tiles; much more than 1 shows a seam."""
    x = np.asarray(img, np.float32)
    x = x if x.ndim == 3 else x[..., None]
    out = 0.0
    for ax in (0, 1):
        inner = float(np.abs(np.diff(x, axis=ax)).mean()) + 1e-6
        a = np.take(x, 0, axis=ax)
        b = np.take(x, -1, axis=ax)
        out = max(out, float(np.abs(a - b).mean()) / inner)
    return out


def periodic_noise(shape, sigma_fine: float, sigma_coarse: float, seed: int) -> np.ndarray:
    """Band-limited noise that tiles exactly (filtered in the Fourier domain), unit spread."""
    rng = np.random.default_rng(seed)
    return unit(band(rng.standard_normal(shape).astype(np.float32), sigma_fine, sigma_coarse))


def tile_to(img: np.ndarray, reps: int, W: int, H: int) -> np.ndarray:
    """Repeat a seamless image reps x reps times, resampled to W x H with wrap, so the result tiles."""
    x = img if img.ndim == 3 else img[..., None]
    big = np.tile(x, (reps, reps, 1)) if reps > 1 else x
    # Downsizing a lot in one Lanczos step aliases; halve first with exact box steps.
    from ktx2 import box_down
    while big.shape[1] >= 2 * W and big.shape[0] >= 2 * H and big.shape[0] % 2 == 0 and big.shape[1] % 2 == 0:
        big = box_down(big, big.shape[1] // 2, big.shape[0] // 2)
    out = wrap_resize(np.ascontiguousarray(big, np.float32), W, H) if big.shape[:2] != (H, W) else big
    return out if img.ndim == 3 else out[..., 0]


def feature_size(lum: np.ndarray, size: int = 512) -> float:
    """A texture's characteristic feature size in tile widths: where the autocorrelation of its
    detail (lighting gradients removed) first drops below zero, taking the shorter axis (stone
    courses, plank widths). A rough starting point for the CC0 repeat; the recipe can override it."""
    from ktx2 import box_down
    x = lum.astype(np.float32)
    if x.shape != (size, size):
        x = (box_down(x[..., None], size, size) if x.shape[0] >= size else wrap_resize(x[..., None], size, size))[..., 0]
    x = x - gaussian_wrap(x, size / 8)
    x = x - x.mean()
    ac = np.real(np.fft.ifft2(np.abs(np.fft.fft2(x)) ** 2))
    ac /= max(float(ac[0, 0]), 1e-12)
    zs = []
    for line in (ac[:size // 2, 0], ac[0, :size // 2]):
        neg = np.nonzero(line < 0)[0]
        if neg.size:
            zs.append(int(neg[0]))
    return (min(zs) if zs else size // 2) / size


# ---------------------------------------------------------------- crafted

def cavity(h: np.ndarray, px: float, radii=(1.5, 4.0, 10.0)) -> np.ndarray:
    """How far each texel sits below its surroundings, averaged over a few radii (in source texels
    times px). 0 on tops, larger in crevices."""
    occ = np.zeros_like(h)
    for r in radii:
        occ += np.maximum(gaussian_wrap(h, r * px) - h, 0)
    return (occ / len(radii)).astype(np.float32)


def ao_from_height(h: np.ndarray, px: float) -> np.ndarray:
    """Ambient occlusion in 0..1 (1 = open) from a unit-spread height field."""
    c = cavity(h, px)
    hi = float(np.percentile(c, 99.5)) + 1e-6
    return (1 - np.clip(c / hi, 0, 1)).astype(np.float32)


def bake_ao(albedo_srgb: np.ndarray, ao: np.ndarray, strength: float) -> np.ndarray:
    lin = srgb_to_linear(albedo_srgb[..., :3])
    lin = lin * (1 - strength * (1 - ao))[..., None]
    return linear_to_srgb(lin)


def micro_grain(albedo_srgb: np.ndarray, px: float, amount: float, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """Subtle luminance-only grain finer than a source texel, strongest where the upscale is flat.
    Multiplies all channels alike, so hue and the palette stay. -> (albedo, grain field)."""
    rgb = albedo_srgb[..., :3]
    lum = luminance(rgb)
    hh, ww = lum.shape
    g = 0.65 * periodic_noise((hh, ww), 0.5, 0.6 * px, seed) + 0.35 * periodic_noise((hh, ww), 0.6 * px, 1.8 * px, seed + 1)
    g = unit(g)
    local_sd = np.sqrt(np.maximum(gaussian_wrap(lum * lum, 2 * px) - gaussian_wrap(lum, 2 * px) ** 2, 0))
    flat = np.exp(-local_sd / (float(local_sd.mean()) + 1e-4))          # 1 where muddy, ~0.37 at average detail
    amp = 0.035 * amount * flat
    out = np.clip(rgb * (1 + amp * g)[..., None], 0, 1)
    return out.astype(np.float32), (g * flat).astype(np.float32)


def smooth_chroma(albedo_srgb: np.ndarray, sigma: float) -> np.ndarray:
    """Blur colour ratios (rgb / luminance) by sigma pixels while keeping luminance detail: removes
    the upscaler's coloured speckle so surfaces read as clean painted colour, not sensor noise."""
    rgb = albedo_srgb[..., :3]
    lum = luminance(rgb)[..., None]
    ratio = rgb / np.maximum(lum, 1e-3)
    ratio = np.stack([gaussian_wrap(ratio[..., c], sigma) for c in range(3)], -1)
    return np.clip(ratio * lum, 0, 1).astype(np.float32)


def source_chroma(albedo_srgb: np.ndarray, src_srgb: np.ndarray, sigma: float) -> np.ndarray:
    """Luminance detail from the upscaled albedo, colour from the source texture itself (upsampled and
    blurred by sigma pixels). The upscaler invents coloured speckle in dark joints, where a ratio to
    luminance is unstable; the source has none, so its colour is the safe one to keep."""
    from PIL import Image
    h, w = albedo_srgb.shape[:2]
    up = np.asarray(Image.fromarray((np.clip(src_srgb[..., :3], 0, 1) * 255).astype(np.uint8)).resize((w, h), Image.BICUBIC),
                    np.float32) / 255.0
    up = np.stack([gaussian_wrap(up[..., c], sigma) for c in range(3)], -1)
    lum_up = luminance(up)[..., None]
    ratio = up / np.maximum(lum_up, 0.02)
    lum = luminance(albedo_srgb[..., :3])[..., None]
    return np.clip(ratio * lum, 0, 1).astype(np.float32)


def blur_axis(x: np.ndarray, sigma: float, axis: int) -> np.ndarray:
    """Gaussian blur along one axis only, wrapping (axis 1 = along rows, i.e. horizontal)."""
    n = x.shape[axis]
    f = np.fft.fftfreq(n)
    g = np.exp(-2 * (np.pi * sigma * f) ** 2)
    shape = [1, 1]
    shape[axis] = n
    return np.real(np.fft.ifft(np.fft.fft(x, axis=axis) * g.reshape(shape), axis=axis)).astype(np.float32)


def remove_poly(d: np.ndarray, degree: int = 3) -> np.ndarray:
    return pbr_learned.remove_poly(d, degree)


def learned_band(rgb: np.ndarray, depth_fn, model_px: int = 518, sigma_frac: float = 1 / 8) -> np.ndarray:
    """Unit-spread periodic height from a depth model (pbr_learned.learned_height: four
    half-tile-shifted passes, no border ridge)."""
    return pbr_learned.learned_height(rgb, depth_fn, True, sigma_frac, model_px)


def crafted_height(albedo_srgb: np.ndarray, px: float, depth_fn=None, depth_fn_hi=None,
                   grain: np.ndarray | None = None, hp_texels: float = 16.0) -> np.ndarray:
    """Multi-scale unit-spread height: learned bands (when a depth model is given), the luminance
    detail of pbr.height_from_albedo, and a fine band at about one source texel. All periodic."""
    rgb = albedo_srgb[..., :3]
    lum = luminance(srgb_to_linear(rgb)) ** (1 / 2.2)
    parts = []
    if depth_fn is not None:
        parts.append((0.45, learned_band(rgb, depth_fn)))
        if depth_fn_hi is not None:
            hi = learned_band(rgb, depth_fn_hi, model_px=1036, sigma_frac=1 / 16)
            parts.append((0.25, hi))
    parts.append((0.20 if depth_fn is not None else 0.6, pbr.height_from_albedo(rgb)))
    parts.append((0.10 if depth_fn is not None else 0.3, unit(band(lum, 0.35 * px, 1.5 * px))))
    hgt = sum(w * unit(p) for w, p in parts)
    if grain is not None:
        hgt = hgt + 0.08 * unit(grain)
    # Parallax should show stones and planks, not the painted blotches: drop relief broader than
    # hp_texels source texels (0 keeps everything).
    if hp_texels > 0:
        hgt = hgt - gaussian_wrap(hgt, hp_texels * px)
    return unit(hgt)


def flatten_tops(hgt: np.ndarray, px: float, amount: float) -> np.ndarray:
    """Paving and flagstones: stone tops are worn flat, so the pitted 'cauliflower' relief the
    albedo's speckle gives them is wrong. On the tops (the smoothed height above its 35th
    percentile) the fine relief is removed and the dome is flattened, by `amount` (0..1); joints and
    gaps keep theirs."""
    if amount <= 0:
        return hgt
    body = gaussian_wrap(hgt, 2.5 * px)
    t = float(np.percentile(body, 35))
    top = np.clip((body - t) / (0.5 * float(body.std()) + 1e-6), 0, 1)
    plateau = np.where(body > t, t + (body - t) * (1 - 0.6 * amount), body)
    return unit(plateau + (hgt - body) * (1 - amount * top))


def crafted_roughness(h: np.ndarray, albedo_srgb: np.ndarray, px: float, lo: float = 0.38,
                      hi: float = 0.95) -> np.ndarray:
    """Tops of stones (high, locally convex, bright) smooth; crevices, mortar and dark grime rough.
    The result is stretched so its 2nd..98th percentiles fill [lo, hi]: real contrast."""
    lum = luminance(albedo_srgb[..., :3])
    top = unit(h - gaussian_wrap(h, 8 * px))                # above the local neighbourhood
    convex = unit(gaussian_wrap(h, 1.0 * px) - gaussian_wrap(h, 3 * px))
    cav = unit(cavity(h, px))
    dark = unit(gaussian_wrap(float(lum.mean()) - lum, 0.75 * px))
    r = 0.45 * cav - 0.35 * top - 0.20 * convex + 0.25 * dark
    r = gaussian_wrap(r, 0.5 * px)
    a, b = (float(v) for v in np.percentile(r, (2, 98)))
    return (lo + (hi - lo) * np.clip((r - a) / max(b - a, 1e-6), 0, 1)).astype(np.float32)


# ---------------------------------------------------------------- cc0

def band_stack(x: np.ndarray, sigmas) -> tuple[list[np.ndarray], np.ndarray]:
    """Laplacian-style bands of a 2D field: x = sum(bands) + base, wrap-around Gaussians."""
    bands, prev = [], x
    for s in sigmas:
        g = gaussian_wrap(x, s)
        bands.append(prev - g)
        prev = g
    return bands, prev


def match_detail(cc0_srgb: np.ndarray, ref_srgb: np.ndarray, base_sigma: float, gain: float = 1.0,
                 n_bands: int = 6, max_gain: float = 1.6) -> np.ndarray:
    """Rebuild cc0's albedo on the game's base: every channel = ref's low frequencies (below
    base_sigma, the game's layout of light and dark patches) + cc0's detail octaves, each octave
    scaled so its luminance spread equals the game reference's (never stronger than max_gain x)."""
    sig = [base_sigma / 2 ** k for k in range(n_bands - 1, -1, -1)]   # fine .. coarse
    sig = [s for s in sig if s >= 0.5] or [base_sigma]
    lb, _ = band_stack(luminance(cc0_srgb), sig)
    rb, _ = band_stack(luminance(ref_srgb), sig)
    gains = [min(float(r.std()) / max(float(c.std()), 1e-6), max_gain) * gain for c, r in zip(lb, rb)]
    out = np.empty_like(cc0_srgb[..., :3])
    for ch in range(3):
        cb, _ = band_stack(cc0_srgb[..., ch], sig)
        _, rbase = band_stack(ref_srgb[..., ch], sig)
        out[..., ch] = rbase + sum(g * b for g, b in zip(gains, cb))
    return np.clip(out, 0, 1).astype(np.float32)


def load_cc0(folder: Path) -> dict[str, np.ndarray]:
    """{diff HxWx3 sRGB, nor_gl HxWx3 encoded, rough HxW, disp HxW} in [0, 1] from a fetched folder."""
    from PIL import Image
    out = {}
    for key in CC0_MAPS:
        files = sorted(Path(folder).glob(f'*_{key}_*.png')) or sorted(Path(folder).glob(f'*_{key}_*.jpg'))
        if not files:
            continue
        with Image.open(files[0]) as im:
            a = np.asarray(im)
        a = a.astype(np.float32) / (65535.0 if a.dtype == np.uint16 or a.max() > 255 else 255.0)
        if key in ('rough', 'disp'):
            a = a[..., 0] if a.ndim == 3 else a
        else:
            a = a[..., :3] if a.ndim == 3 else np.repeat(a[..., None], 3, -1)
        out[key] = a.astype(np.float32)
    if 'diff' not in out:
        raise SystemExit(f'no *_diff_* map in {folder}; run hero.py fetch')
    return out


def rotate_maps(m: dict[str, np.ndarray], deg: int) -> dict[str, np.ndarray]:
    """Rotate every map counter-clockwise by deg (multiple of 90). Normals' xy turn with it."""
    k = (int(deg) // 90) % 4
    if not k:
        return m
    out = {key: np.ascontiguousarray(np.rot90(v, k)) for key, v in m.items()}
    if 'nor_gl' in out:
        n = out['nor_gl'] * 2 - 1
        x, y = n[..., 0].copy(), n[..., 1].copy()
        for _ in range(k):                      # (x, y) -> (-y, x) per quarter turn (+y up)
            x, y = -y, x
        n[..., 0], n[..., 1] = x, y
        out['nor_gl'] = n * 0.5 + 0.5
    return out


def cc0_maps(mat: dict[str, np.ndarray], ref_srgb: np.ndarray, src_srgb: np.ndarray, px: float,
             repeat: int | None = None, detail: float = 1.0, normal_strength: float = 1.0,
             base_frac: float = 1 / 32):
    """-> (albedo HxWx3, normal unit HxWx3, height unit-spread HxW, rough HxW, info dict)."""
    H, W = ref_srgb.shape[:2]
    if repeat is None:
        s_game = feature_size(luminance(src_srgb))
        s_cc0 = feature_size(luminance(mat['diff']))
        repeat = max(1, int(round(s_cc0 / max(s_game, 1e-6))))
        info = {'size_game': round(s_game, 4), 'size_cc0': round(s_cc0, 4)}
    else:
        info = {}
    info['repeat'] = int(repeat)
    diff = np.clip(tile_to(mat['diff'], repeat, W, H), 0, 1)
    diff = hist_match(diff, ref_srgb[..., :3])
    base_sigma = max(W, H) * base_frac
    albedo = match_detail(diff, ref_srgb[..., :3], base_sigma, gain=detail)
    if 'disp' in mat:
        hgt = unit(tile_to(mat['disp'], repeat, W, H))
    else:
        hgt = unit(luminance(diff))
    if 'nor_gl' in mat:
        n = tile_to(mat['nor_gl'], repeat, W, H) * 2 - 1
        # Keep the map's own detail but follow the chosen strength (tiling repeat times makes slopes
        # repeat x steeper per texel; the strength knob is relative to the CC0 author's map).
        n[..., :2] *= normal_strength
        n[..., 2] = np.maximum(n[..., 2], 1e-3)
        n /= np.linalg.norm(n, axis=-1, keepdims=True)
    else:
        n = pbr.normal_from_height(hgt, 2.0 * normal_strength, px_scale=px)
    if 'rough' in mat:
        rough = np.clip(tile_to(mat['rough'], repeat, W, H), 0, 1)
    else:
        rough = crafted_roughness(hgt, albedo, px)
    return albedo, n.astype(np.float32), hgt, rough.astype(np.float32), info


# ---------------------------------------------------------------- recipe and sources

def load_recipe(path: Path) -> dict:
    import yaml
    data = yaml.safe_load(Path(path).read_text()) or {}
    hero = {str(k).lower(): (v or {}) for k, v in (data.get('hero') or {}).items()}
    return {'cc0': data.get('cc0') or {}, 'hero': hero}


def variants_for(entry: dict) -> list[str]:
    v = entry.get('variants')
    if v:
        return [x for x in v if x in VARIANTS]
    return ['crafted'] + (['cc0'] if entry.get('cc0') else []) + (['hybrid2k'] if hybrid_source(entry) else [])


def hybrid_source(entry: dict) -> str | None:
    """The CC0 key a hybrid2k entry takes its micro-surface from (`hybrid: {cc0: key, ...}`)."""
    hy = entry.get('hybrid')
    return hy.get('cc0') if isinstance(hy, dict) else None


def cc0_folder(cc0_dir: Path, key: str) -> Path:
    return Path(cc0_dir) / key.replace('/', '__')


def fetch(recipe: Path, cc0_dir: Path, res: str = '2k', timeout: int = 60) -> list[Path]:
    """Download each CC0 source the recipe names (Poly Haven API) into <cc0_dir>/<source>__<id>/,
    checking the API's md5 sums, plus a source.json with the licence and URL."""
    import urllib.request
    guard_outside_repo(cc0_dir, 'CC0 downloads')
    rec = load_recipe(recipe)
    done = []
    ua = {'User-Agent': 'nxremix-hero/1'}
    for key, src in rec['cc0'].items():
        if src.get('source') != 'polyhaven':
            log(f'{key}: source {src.get("source")!r} not supported by fetch; place its maps by hand')
            continue
        folder = cc0_folder(cc0_dir, key)
        folder.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(f'https://api.polyhaven.com/files/{src["id"]}', headers=ua)
        files = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
        for short, api_key in CC0_MAPS.items():
            ent = files.get(api_key, {}).get(res, {}).get('png')
            if not ent:
                continue
            dst = folder / f'{src["id"]}_{short}_{res}.png'
            if dst.exists() and hashlib.md5(dst.read_bytes()).hexdigest() == ent.get('md5'):
                continue
            data = urllib.request.urlopen(urllib.request.Request(ent['url'], headers=ua), timeout=timeout).read()
            if ent.get('md5') and hashlib.md5(data).hexdigest() != ent['md5']:
                raise SystemExit(f'{dst.name}: md5 mismatch')
            atomic_write(dst, data)
            log(f'{key}: {dst.name} ({len(data) // 1024} KB)')
        atomic_write(folder / 'source.json', (json.dumps({'key': key, **src, 'res': res}, indent=1) + '\n').encode())
        done.append(folder)
    return done


# ---------------------------------------------------------------- build

def pick_scale(w: int, h: int, want: int, max_size: int) -> int:
    s = max(1, int(want))
    while s > 1 and max(w, h) * s > max_size:
        s -= 1
    return s


class Stage:
    """ESRGAN albedo cached per source (it is the slow, GPU part and both variants need it)."""

    def __init__(self, root: Path, upscaler):
        self.root = Path(root) / '_stage'
        self.up = upscaler

    def albedo(self, h: str, src: np.ndarray, s: int, src_sha: str) -> np.ndarray:
        p = self.root / f'{h}_x{s}_{src_sha[:12]}.npy'
        if p.exists():
            return np.load(p)
        a = self.up.run('ENV_PBR', src, s)
        self.root.mkdir(parents=True, exist_ok=True)
        np.save(p, a.astype(np.float32))
        return a


class DepthNative:
    """Depth Anything at the size it is handed (rounded to a multiple of 14). The stock processor
    always resizes to 518; this lets a second pass see the texture at about twice that."""

    def __init__(self, base):
        self.base = base

    def __call__(self, rgb: np.ndarray) -> np.ndarray:
        from PIL import Image
        h, w = rgb.shape[:2]
        H, W = max(14, round(h / 14) * 14), max(14, round(w / 14) * 14)
        if (H, W) != (h, w):
            rgb = pbr_learned.rgb_resize(rgb, W, H)
        b = self.base
        im = Image.fromarray((np.clip(rgb, 0, 1) * 255 + 0.5).astype(np.uint8), 'RGB')
        inputs = b.processor(images=im, do_resize=False, return_tensors='pt').to(b.device)
        with b.torch.no_grad():
            d = b.model(**inputs).predicted_depth
        return d[0].float().cpu().numpy()


def finish(normal_unit: np.ndarray, hgt: np.ndarray, px: float, relief: float):
    """Encoded normal with the stored height in alpha (relief < 1 flattens the stored range)."""
    h01 = pbr.height_unorm(hgt, px)
    if relief != 1.0 and float(h01.max()) < pbr.HEIGHT_FLAT:
        h01 = np.clip(1.0 - max(relief, 0.0) * (1.0 - h01), 0.0, pbr.HEIGHT_MAX)
    return pbr.with_height(normal_unit * 0.5 + 0.5, h01)


def crafted_parts(src: np.ndarray, albedo0: np.ndarray, s: int, entry: dict, depth_fn=None, depth_fn_hi=None,
                  seed: int = 0):
    """The crafted albedo before its AO bake and the unit-spread height (tops flattened, wood relief
    smeared along the grain): what make_crafted and make_hybrid share. -> (rgb HxWx3, height HxW, info)."""
    px = float(s)
    rgb = albedo0[..., :3]
    chroma = float(entry.get('chroma', 1.0))
    if entry.get('chroma_src', True):
        rgb = source_chroma(rgb, src, max(chroma, 0.5) * px)     # colour from the source: no invented speckle
    elif chroma > 0:
        rgb = smooth_chroma(rgb, chroma * px)
    micro = float(entry.get('micro', 0.4))
    grain = None
    if micro > 0:
        rgb, grain = micro_grain(rgb, px, micro, seed)
    hgt = crafted_height(rgb, px, depth_fn, depth_fn_hi, grain, float(entry.get('height_hp', 16.0)))
    hgt = flatten_tops(hgt, px, float(entry.get('flat_tops', 0.0)))
    if entry.get('grain_dir') in ('h', 'v'):
        # Wood: smear the fine relief along the grain, so the surface reads as fibres, not pebbles.
        ax = 1 if entry['grain_dir'] == 'h' else 0
        coarse = gaussian_wrap(hgt, 1.5 * px)
        hgt = unit(coarse + blur_axis(hgt - coarse, float(entry.get('grain_len', 6.0)) * px, ax))
    info = {'chroma': chroma, 'micro': micro, 'learned': depth_fn is not None, 'learned_hi': depth_fn_hi is not None}
    return rgb, hgt, info


def make_crafted(src: np.ndarray, albedo0: np.ndarray, s: int, entry: dict, depth_fn=None, depth_fn_hi=None,
                 seed: int = 0):
    """-> (albedo HxWx4, normal HxWx4 with height, rough HxW, info)."""
    px = float(s)
    rgb, hgt, info = crafted_parts(src, albedo0, s, entry, depth_fn, depth_fn_hi, seed)
    ao_s = float(entry.get('ao', 0.2))
    if ao_s > 0:
        rgb = bake_ao(rgb, ao_from_height(hgt, px), ao_s)
    rough = crafted_roughness(hgt, rgb, px, float(entry.get('rough_lo', 0.38)), float(entry.get('rough_hi', 0.95)))
    n = pbr.normal_from_height(hgt, float(entry.get('normal_strength', 2.0)), px_scale=px)
    normal = finish(n, hgt, px, float(entry.get('relief', 1.0)))
    albedo = np.concatenate([rgb, albedo0[..., 3:4]], -1).astype(np.float32)
    info = {'chroma': info['chroma'], 'micro': info['micro'], 'ao': ao_s, 'learned': info['learned'],
            'learned_hi': info['learned_hi']}
    return albedo, normal, rough, info


def make_cc0(src: np.ndarray, albedo0: np.ndarray, s: int, entry: dict, mat: dict[str, np.ndarray]):
    px = float(s)
    mat = rotate_maps(mat, int(entry.get('cc0_rotate', 0)))
    rep = entry.get('cc0_repeat')
    alb, n, hgt, rough, info = cc0_maps(mat, albedo0[..., :3], src[..., :3], px, int(rep) if rep else None,
                                        float(entry.get('cc0_detail', 1.0)), float(entry.get('cc0_normal', 1.0)),
                                        float(entry.get('cc0_base', 1 / 32)))
    ao_s = float(entry.get('ao', 0.2))
    if ao_s > 0:
        alb = bake_ao(alb, ao_from_height(hgt, px), ao_s)
    if 'rough_lo' in entry or 'rough_hi' in entry:
        lo, hi = float(entry.get('rough_lo', 0.38)), float(entry.get('rough_hi', 0.95))
        a, b = (float(v) for v in np.percentile(rough, (2, 98)))
        rough = (lo + (hi - lo) * np.clip((rough - a) / max(b - a, 1e-6), 0, 1)).astype(np.float32)
    normal = finish(n, hgt, px, float(entry.get('relief', 1.0)))
    albedo = np.concatenate([alb, albedo0[..., 3:4]], -1).astype(np.float32)
    return albedo, normal, rough, info


# ---------------------------------------------------------------- hybrid2k

# Crafted keys a texture's rule carries (texture_rules.yaml) that the hybrid builds on.
CRAFTED_KEYS = ('chroma', 'chroma_src', 'micro', 'ao', 'rough_lo', 'rough_hi', 'flat_tops', 'grain_dir', 'grain_len',
                'height_hp', 'normal_strength', 'relief', 'rough_base')
# Hybrid defaults (stone; wood sets chips 0 in the recipe). Every one can be set per hash under `hybrid:`.
HYBRID_DEFAULTS = {
    'repeat': 1,            # CC0 tiles per game tile (integer, so the result still tiles)
    'rotate': 0,            # CC0 turn (0/90/180/270), e.g. to lay wood grain along the planks
    'detail_texels': 2.0,   # transfer CC0 detail finer than this many source texels (what the upscaler cannot invent)
    'fine_texels': 0.75,    # the crafted height's relief finer than this (source texels) is the upscaler's speckle
                            # read as pits ('orange peel'); it is replaced by the CC0 material's real micro relief
    'height_detail': 1.6,   # CC0 micro relief, relative to the spread of the fine relief it replaces
    'micro': 0.0,           # the crafted luminance grain (replaced by the CC0 grain)
    'normal_detail': 1.2,   # CC0 normal map's fine slopes laid over the height's normal (on faces)
    'albedo_detail': 0.06,  # luminance-only CC0 grain, as a fraction of brightness (log std); hue never moves
    'joint_detail': 0.5,    # how much of the CC0 detail the joints and gaps keep (0 = smooth mortar beds)
    'joint_pct': 30.0,      # height percentile under which a texel counts as joint / gap
    'chips': 0.5,           # chipped stone edges: share of a face's rim that is chipped (0 = none)
    'chip_depth': 0.6,      # how deep a chip cuts (unit-spread height)
    'joint_floor': 0.45,    # joints: depth below the floor percentile is squeezed to this fraction (shallow beds)
    'floor_pct': 10.0,
    'ao': 0.16,             # AO bake strength
    'ao_floor': 0.72,       # the bake never darkens a texel below this share of its colour: joints stay colour, not black
    'rough_lo': 0.52,       # dry stone: worn tops get a broad soft sheen at grazing light, never a wet highlight
    'rough_hi': 0.92,
    'rough_detail': 0.04,   # CC0 roughness's fine variation (+-) on faces
}


def face_mask(hgt: np.ndarray, px: float, pct: float) -> np.ndarray:
    """0 in joints and gaps, 1 on stone faces and plank tops, a soft ramp between (from the height's body,
    smoothed by 1.5 source texels)."""
    body = gaussian_wrap(hgt, 1.5 * px)
    t = float(np.percentile(body, pct))
    x = np.clip((body - t) / (0.5 * float(body.std()) + 1e-6) + 0.5, 0, 1)
    return (x * x * (3 - 2 * x)).astype(np.float32)


def edge_chips(face: np.ndarray, px: float, amount: float, seed: int) -> np.ndarray:
    """Chips along the rims of faces, 0..1: where a face meets its joint (the ramp of the face mask) and a
    blobby periodic noise is high. `amount` is roughly the share of the rim that is chipped."""
    if amount <= 0:
        return np.zeros_like(face)
    f = gaussian_wrap(face, 0.75 * px)
    rim = np.clip(4 * f * (1 - f), 0, 1) * np.clip(2 * f, 0, 1)        # the rim, biased onto the face side
    nz = 0.7 * periodic_noise(face.shape, 0.6 * px, 2.5 * px, seed) + 0.3 * periodic_noise(face.shape, 0.3 * px, 0.8 * px, seed + 1)
    t = float(np.percentile(nz, 100 * (1 - min(max(amount, 0.0), 1.0))))
    c = np.clip((nz - t) / 0.35, 0, 1) * rim
    return gaussian_wrap(c, 0.35 * px).clip(0, 1).astype(np.float32)


def soft_floor(hgt: np.ndarray, pct: float, keep: float) -> np.ndarray:
    """Depth below the pct percentile is squeezed to `keep` of itself (smoothly): joints become shallow
    beds instead of slots, so parallax and AO never read them as black cracks."""
    lo = float(np.percentile(hgt, pct))
    d = np.minimum(hgt - lo, 0)
    return (hgt - d + keep * d).astype(np.float32)


def hybrid_cc0(mat: dict[str, np.ndarray], W: int, H: int, repeat: int, sc: float) -> dict[str, np.ndarray]:
    """The CC0 material's detail finer than sc output pixels, tiled `repeat` times to W x H: unit-spread
    height and log-luminance bands, normal xy high-pass, roughness band. Missing maps give zeros."""
    out = {}
    z = np.zeros((H, W), np.float32)
    lum = luminance(np.clip(tile_to(mat['diff'], repeat, W, H), 0, 1))
    out['alb'] = unit(band(np.log(lum + 0.02), 0.0, sc))
    out['hgt'] = unit(band(tile_to(mat['disp'], repeat, W, H), 0.0, sc)) if 'disp' in mat else out['alb'] * 0.5
    if 'nor_gl' in mat:
        n = tile_to(mat['nor_gl'], repeat, W, H) * 2 - 1
        out['nxy'] = np.stack([band(n[..., c], 0.0, sc) for c in (0, 1)], -1).astype(np.float32)
    else:
        out['nxy'] = np.stack([z, z], -1)
    out['rough'] = unit(band(tile_to(mat['rough'], repeat, W, H), 0.0, sc)) if 'rough' in mat else z
    return out


def make_hybrid(src: np.ndarray, albedo0: np.ndarray, s: int, entry: dict, mat: dict[str, np.ndarray],
                depth_fn=None, depth_fn_hi=None, seed: int = 0):
    """hybrid2k: the crafted set (the game's layout and painted colour, learned multi-scale height) with
    genuine micro-surface from a CC0 material of the same kind laid into it at the right scale, chipped
    rims, shallow joints and dry-stone roughness. -> (albedo HxWx4, normal HxWx4 with height, rough HxW, info).

    Only detail finer than `detail_texels` source texels comes from the CC0 maps (what the upscale cannot
    invent), so the CC0 layout never shows: no photographic stones, no near-black gaps. Its albedo part is
    luminance only and small; most of it goes into the normal, height and roughness."""
    px = float(s)
    own = entry.get('hybrid') if isinstance(entry.get('hybrid'), dict) else {}
    hy = {**HYBRID_DEFAULTS, **own}
    # Crafted keys under `hybrid:` (flat_tops, grain_dir, normal_strength, relief, ...) override the rule's for
    # this variant only; the crafted luminance grain is off unless asked for (the CC0 grain replaces it).
    entry = {**entry, **{k: v for k, v in own.items() if k in CRAFTED_KEYS}, 'micro': hy['micro']}
    rgb, hgt, info = crafted_parts(src, albedo0, s, entry, depth_fn, depth_fn_hi, seed)
    H, W = hgt.shape
    mat = rotate_maps(mat, int(hy['rotate']))
    sc = float(hy['detail_texels']) * px
    cc = hybrid_cc0(mat, W, H, max(1, int(hy['repeat'])), sc)
    face = face_mask(hgt, px, float(hy['joint_pct']))
    jw = float(hy['joint_detail'])
    m = (jw + (1 - jw) * face).astype(np.float32)
    chips = edge_chips(face, px, float(hy['chips']), seed + 101)
    # Height: the crafted body without its speckle pits + CC0 micro relief (faces full, joints less) - chips,
    # joints squeezed to shallow beds.
    body = gaussian_wrap(hgt, float(hy['fine_texels']) * px) if float(hy['fine_texels']) > 0 else hgt
    fine_sd = float((hgt - body).std()) or 0.05
    h2 = body + float(hy['height_detail']) * fine_sd * cc['hgt'] * m - float(hy['chip_depth']) * chips
    h2 = unit(soft_floor(h2, float(hy['floor_pct']), float(hy['joint_floor'])))
    # Albedo: luminance-only CC0 grain (hue kept), a chip shows a touch of fresher, lighter stone, then a
    # gentle AO bake with a floor.
    g = float(hy['albedo_detail']) * cc['alb'] * m + 0.05 * chips
    rgb = np.clip(rgb * np.exp(g)[..., None], 0, 1).astype(np.float32)
    ao_s = float(hy['ao'])
    if ao_s > 0:
        ao = np.maximum(ao_from_height(h2, px), float(hy['ao_floor']))
        rgb = bake_ao(rgb, ao, ao_s)
    # Roughness: dry, high base; worn tops a little smoother (soft grazing sheen); CC0 variation on faces.
    lo, hi = float(hy['rough_lo']), float(hy['rough_hi'])
    rough = crafted_roughness(h2, rgb, px, lo, hi)
    rough = np.clip(rough + float(hy['rough_detail']) * cc['rough'] * m + 0.04 * chips, 0, 1).astype(np.float32)
    # Normal: the height's own normal plus the CC0 normal map's fine slopes on faces.
    n = pbr.normal_from_height(h2, float(entry.get('normal_strength', 2.0)), px_scale=px)
    nd = float(hy['normal_detail'])
    if nd > 0:
        n = n.copy()
        n[..., :2] += nd * cc['nxy'] * m[..., None] * n[..., 2:3]
        n /= np.linalg.norm(n, axis=-1, keepdims=True)
    normal = finish(n, h2, px, float(entry.get('relief', 1.0)))
    albedo = np.concatenate([rgb, albedo0[..., 3:4]], -1).astype(np.float32)
    info.update({'ao': ao_s, 'hybrid': {k: hy[k] for k in HYBRID_DEFAULTS},
                 'chipped_share': round(float((chips > 0.25).mean()), 4)})
    return albedo, normal, rough, info


def entry_with_rules(entry: dict, rule: dict | None, keys=('normal_strength', 'relief', 'rough_base')) -> dict:
    e = dict(entry)
    for k in keys:
        if k not in e and rule and k in rule:
            e[k] = rule[k]
    return e


def build(dump_dir: Path, recipe: Path, out_root: Path, variant: str, hashes: list[str] | None = None,
          cc0_dir: Path | None = None, rules_path: Path | None = None, profile: str = 'astc', scale: int = 4,
          max_size: int = 4096, upscaler: str = 'auto', device: str = 'auto', learned: bool = True,
          quality: str = 'medium', threads: int = 8, depth_fn=None, depth_fn_hi=None, upscaler_obj=None,
          allow_repo: bool = False) -> dict:
    if variant not in VARIANTS:
        raise ValueError(f'variant {variant!r}; one of {VARIANTS}')
    guard_outside_repo(out_root, 'hero candidates', allow_repo)
    rec = load_recipe(recipe)
    rules = {}
    if rules_path and Path(rules_path).exists():
        from classify_mlx import load_rules
        rules = load_rules(rules_path)
    todo = [h for h in (hashes or rec['hero']) if variant in variants_for(rec['hero'].get(h, {}))]
    out_dir = Path(out_root) / variant
    out_dir.mkdir(parents=True, exist_ok=True)
    dman = read_dump_manifest(dump_dir)
    if upscaler_obj is None:
        from upscale import Upscaler
        upscaler_obj = Upscaler(upscaler, device)
    stage = Stage(out_root, upscaler_obj)
    if variant in ('crafted', 'hybrid2k') and learned and depth_fn is None:
        try:
            base = pbr_learned.DepthAnything(pbr_learned.MODEL_ID, device)
            depth_fn, depth_fn_hi = base, DepthNative(base)
            log(f'crafted: {pbr_learned.MODEL_ID} on {base.device}')
        except Exception as e:
            log(f'crafted: depth model unavailable ({type(e).__name__}); luminance height only')
    mpath = out_dir / MANIFEST
    man = json.loads(mpath.read_text()) if mpath.exists() else {'version': HERO_VERSION, 'variant': variant, 'textures': {}}
    for h in todo:
        t0 = time.time()
        # hybrid2k builds on what ships: the rule's crafted keys (flat_tops, grain_dir, relief, ...).
        entry = entry_with_rules(rec['hero'].get(h, {}), rules.get(h),
                                 CRAFTED_KEYS if variant == 'hybrid2k' else ('normal_strength', 'relief', 'rough_base'))
        src_path = Path(dump_dir) / f'{h}.png'
        if not src_path.exists():
            log(f'{h}: no dump PNG, skipped')
            continue
        src_sha = hashlib.sha256(src_path.read_bytes()).hexdigest()
        src = to_f32(load_rgba(src_path))
        sh, sw = src.shape[:2]
        s = pick_scale(sw, sh, int(entry.get('scale', scale)), max_size)
        row = dman.get(h)
        srgb = row['srgb'] if row else True
        albedo0 = stage.albedo(h, src, s, src_sha)
        if variant == 'crafted':
            albedo, normal, rough, info = make_crafted(src, albedo0, s, entry, depth_fn, depth_fn_hi,
                                                       seed=int(h[:8], 16))
        elif variant == 'hybrid2k':
            key = hybrid_source(entry)
            if not key or cc0_dir is None:
                log(f'{h}: no hybrid cc0 source or --cc0-dir, skipped')
                continue
            src_info = rec['cc0'].get(key, {})
            albedo, normal, rough, info = make_hybrid(src, albedo0, s, entry, load_cc0(cc0_folder(cc0_dir, key)),
                                                      depth_fn, depth_fn_hi, seed=int(h[:8], 16))
            info.update({'cc0': key, 'url': src_info.get('url'), 'licence': src_info.get('licence'),
                         'author': src_info.get('author')})
        else:
            key = entry.get('cc0')
            if not key or cc0_dir is None:
                log(f'{h}: no cc0 source or --cc0-dir, skipped')
                continue
            src_info = rec['cc0'].get(key, {})
            info_mat = load_cc0(cc0_folder(cc0_dir, key))
            albedo, normal, rough, info = make_cc0(src, albedo0, s, entry, info_mat)
            info.update({'cc0': key, 'url': src_info.get('url'), 'licence': src_info.get('licence')})
        kv = {'NXRemix.source': h, 'NXRemix.class': 'ENV_PBR', 'NXRemix.hero': variant}
        files = [f'{h}_{r}.ktx2' for r in ('albedo', 'normal', 'rough')]
        ktx2.pack_texture(out_dir / files[0], albedo, 'albedo', profile, '4x4', quality, threads,
                          {**kv, 'NXRemix.role': 'albedo'}, srgb=srgb)
        ktx2.pack_texture(out_dir / files[1], normal, 'normal', profile, '4x4', quality, threads,
                          {**kv, 'NXRemix.role': 'normal', 'NXRemix.normal': 'tangent,opengl+y',
                           'NXRemix.pbr': f'hero-{variant}', 'NXRemix.height': 'alpha'})
        ktx2.pack_texture(out_dir / files[2], rough, 'rough', profile, '4x4', quality, threads,
                          {**kv, 'NXRemix.role': 'rough', 'NXRemix.pbr': f'hero-{variant}'})
        seams = {'albedo': round(seam_ratio(albedo[..., :3]), 3), 'normal': round(seam_ratio(normal[..., :3]), 3),
                 'height': round(seam_ratio(normal[..., 3]), 3), 'rough': round(seam_ratio(rough), 3)}
        seams['source_albedo'] = round(seam_ratio(src[..., :3]), 3)    # the game's own edge jump, for scale
        man['textures'][h] = {'name': entry.get('name', ''), 'src_sha256': src_sha, 'src_size': [sw, sh],
                              'out_size': [sw * s, sh * s], 'scale': s, 'srgb': srgb, 'profile': profile,
                              'files': files, 'seam_ratio': seams, **info}
        log(f'{h} {variant} {sw}x{sh} -> {sw * s}x{sh * s} seams {seams} {info} ({time.time() - t0:.1f}s)')
    man['textures'] = dict(sorted(man['textures'].items()))
    atomic_write(mpath, (json.dumps(man, indent=1) + '\n').encode())
    return man


# ---------------------------------------------------------------- preview sheets

def _label(img: np.ndarray, text: str, h: int = 18) -> np.ndarray:
    from PIL import Image, ImageDraw
    bar = Image.new('RGB', (img.shape[1], h), (0, 0, 0))
    ImageDraw.Draw(bar).text((4, 3), text, fill=(235, 235, 235))
    return np.concatenate([np.asarray(bar, np.float32) / 255, img[..., :3].astype(np.float32)], 0)


def _pad_to(img: np.ndarray, w: int) -> np.ndarray:
    if img.shape[1] >= w:
        return img[:, :w]
    return np.pad(img, ((0, 0), (0, w - img.shape[1]), (0, 0)))


def preview(dump_dir: Path, out_root: Path, report_dir: Path, cache_dir: Path | None = None,
            hashes: list[str] | None = None, variants=VARIANTS, col_w: int = 480) -> list[Path]:
    """Per hash, a sheet with one column per candidate (game source lit flat, current cache, each
    variant) and rows: slanted 2x2 view, top-down 2x2, a 1:1 crop where four tiles meet, and the
    maps (albedo | normal | height | roughness). Also an overview of every hash's slanted views."""
    import lit_preview as lp
    guard_outside_repo(report_dir, 'hero previews')
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    mans = {v: json.loads((Path(out_root) / v / MANIFEST).read_text()) for v in variants
            if (Path(out_root) / v / MANIFEST).exists()}
    todo = hashes or sorted({h for m in mans.values() for h in m['textures']})
    sheets, overview = [], []
    for h in todo:
        cols = [('game source (flat)', lp.Material.flat(to_f32(load_rgba(Path(dump_dir) / f'{h}.png'))))]
        if cache_dir and (Path(cache_dir) / f'{h}_normal.ktx2').exists():
            cols.append(('current cache', lp.Material.from_ktx2(cache_dir, h)))
        for v in variants:
            if v in mans and h in mans[v]['textures']:
                cols.append((v, lp.Material.from_ktx2(Path(out_root) / v, h)))
        ref_px = max(m.albedo.shape[1] for _, m in cols)
        rendered = []
        for name, mat in cols:
            sc = lp.Scene(mat)
            slant = lp.render_slant(sc, col_w, round(col_w * 0.62))
            top = lp.render_top(sc, col_w)
            crop = lp.render_crop(sc, col_w, ref_px)
            strip = _pad_to(lp.map_strip(mat, col_w // 4), col_w)
            col = np.concatenate([_label(slant, f'{h[:8]} {name}'), _label(top, 'top 2x2'),
                                  _label(crop, '1:1 at the tile corner (seams cross the centre)'),
                                  _label(strip, 'albedo | normal | height | rough')], 0)
            rendered.append(col)
        sheet = np.concatenate([np.pad(c, ((0, 0), (0, 6), (0, 0))) for c in rendered], 1)
        p = report_dir / f'{h}.png'
        save_png(p, sheet)
        sheets.append(p)
        overview.append(np.concatenate([np.pad(c[:round(col_w * 0.62) + 18], ((0, 0), (0, 6), (0, 0)))
                                        for c in rendered], 1))
        log(f'preview {p}')
    if overview:
        w = max(o.shape[1] for o in overview)
        save_png(report_dir / 'overview.png', np.concatenate([_pad_to(o, w) for o in overview], 0))
        sheets.append(report_dir / 'overview.png')
    return sheets


# Views of preview_ab: (row label, sun elevation, sun azimuth, camera pitch, camera distance). Azimuth 135
# is a sun from the upper left (across the view); 90 is behind the patch, facing the camera, where a wet
# or plastic roughness shows as a bright sheet and dry stone as a soft broad sheen.
AB_VIEWS = (('mid: warm sun 22 deg, camera 36 deg', 22.0, 135.0, 36.0, 1.25),
            ('near: warm sun 22 deg, camera 30 deg', 22.0, 135.0, 30.0, 0.45),
            ('grazing: low sun 10 deg against the view', 10.0, 90.0, 18.0, 0.9))


def preview_ab(dump_dir: Path, a_dir: Path, b_dir: Path, report_dir: Path, hashes: list[str],
               labels=('current', 'candidate'), col_w: int = 560, tag: str = '') -> list[Path]:
    """A/B sheets for override sets at the same warm low light: per hash, two columns (a_dir's set and
    b_dir's, both override folders) with rows mid slant, near slant, grazing against the sun, a 1:1 crop
    where four tiles meet, and the maps. Also an overview of the mid and near rows of every hash."""
    import lit_preview as lp
    guard_outside_repo(report_dir, 'hero previews')
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    sheets, overview = [], []
    for h in hashes:
        cols = []
        for name, folder in zip(labels, (a_dir, b_dir)):
            if (Path(folder) / f'{h}_normal.ktx2').exists():
                cols.append((name, lp.Material.from_ktx2(folder, h)))
        if not cols:
            continue
        ref_px = max(m.albedo.shape[1] for _, m in cols)
        rendered = []
        for name, mat in cols:
            parts, scenes = [], {}
            for i, (label, elev, azim, pitch, dist) in enumerate(AB_VIEWS):
                key = (elev, azim)
                if key not in scenes:
                    scenes[key] = lp.Scene(mat, L=lp.sun_dir(elev, azim), sun_rgb=lp.WARM_SUN, sky_rgb=lp.COOL_SKY)
                img = lp.render_slant(scenes[key], col_w, round(col_w * 0.6), pitch=pitch, dist=dist)
                parts.append(_label(img, (f'{h[:8]} {name} | ' if i == 0 else '') + label))
            crop = lp.render_crop(scenes[(22.0, 135.0)], col_w, ref_px)
            parts.append(_label(crop, '1:1 at the tile corner, warm sun 22 deg'))
            parts.append(_label(_pad_to(lp.map_strip(mat, col_w // 4), col_w), 'albedo | normal | height | rough'))
            rendered.append(np.concatenate(parts, 0))
        sheet = np.concatenate([np.pad(c, ((0, 0), (0, 8), (0, 0))) for c in rendered], 1)
        p = report_dir / f'{h}{tag}.png'
        save_png(p, sheet)
        sheets.append(p)
        rows = 2 * (round(col_w * 0.6) + 18)
        overview.append(np.concatenate([np.pad(c[:rows], ((0, 4), (0, 8), (0, 0))) for c in rendered], 1))
        log(f'preview {p}')
    if overview:
        w = max(o.shape[1] for o in overview)
        save_png(report_dir / f'overview{tag}.png', np.concatenate([_pad_to(o, w) for o in overview], 0))
        sheets.append(report_dir / f'overview{tag}.png')
    return sheets


def merge(base_dir: Path, out_dir: Path, sets: dict[str, Path], link: bool = True) -> dict:
    """A new override folder: everything in base_dir (a cache), with the given hashes' three files taken
    from their set folders instead. {hash: set folder}. KTX2 files are hard-linked when link (the factory
    writes atomically, so a later rebuild of either folder replaces a file and never edits the shared
    one); every other file (cache_manifest.json, grass.tsv, which tools rewrite in place) is copied. The
    copied manifest records each replaced hash's set. Never writes into base_dir."""
    import os
    import shutil
    base_dir, out_dir = Path(base_dir), Path(out_dir)
    guard_outside_repo(out_dir, 'merged override folder')
    if out_dir.resolve() == base_dir.resolve():
        raise SystemExit('merge: the output folder must not be the base cache')
    out_dir.mkdir(parents=True, exist_ok=True)
    replaced = {f'{h}_{r}.ktx2': Path(d) / f'{h}_{r}.ktx2' for h, d in sets.items() for r in ('albedo', 'normal', 'rough')}
    for f, p in replaced.items():
        if not p.exists():
            raise SystemExit(f'merge: {p} missing')
    n_link = n_copy = 0
    for p in sorted(base_dir.iterdir()):
        if not p.is_file() or p.name in replaced or p.name.endswith('.tmp'):
            continue
        dst = out_dir / p.name
        if dst.exists() or dst.is_symlink():
            dst.unlink()
        if link and p.suffix == '.ktx2':
            os.link(p, dst)
            n_link += 1
        else:
            shutil.copyfile(p, dst)
            n_copy += 1
    for f, p in replaced.items():
        dst = out_dir / f
        if dst.exists():
            dst.unlink()
        shutil.copyfile(p, dst)
    mpath = out_dir / 'cache_manifest.json'
    if mpath.exists():
        man = json.loads(mpath.read_text())
        for h, d in sets.items():
            t = man.get('textures', {}).get(h)
            hm = Path(d) / MANIFEST
            variant = json.loads(hm.read_text()).get('variant', Path(d).name) if hm.exists() else Path(d).name
            if t is not None:
                t['pbr'] = f'hero-{variant}'
                t['merged_from'] = str(d)
                t['digest'] = 'merged'      # build_pbr_cache would rebuild it as the rule says; that is intended
        man['merged'] = {'base': str(base_dir), 'sets': {h: str(d) for h, d in sets.items()}}
        atomic_write(mpath, (json.dumps(man, indent=1) + '\n').encode())
    log(f'merge: {out_dir}: {n_link} linked, {n_copy} copied, {len(replaced)} replaced from {len(sets)} sets')
    return {'linked': n_link, 'copied': n_copy, 'replaced': sorted(replaced)}


# ---------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    f = sub.add_parser('fetch')
    f.add_argument('recipe', type=Path)
    f.add_argument('cc0_dir', type=Path)
    f.add_argument('--res', default='2k')
    b = sub.add_parser('build')
    b.add_argument('dump_dir', type=Path)
    b.add_argument('recipe', type=Path)
    b.add_argument('out_root', type=Path)
    b.add_argument('--variant', choices=VARIANTS, required=True)
    b.add_argument('--hash', nargs='*')
    b.add_argument('--cc0-dir', type=Path)
    b.add_argument('--rules', type=Path)
    b.add_argument('--profile', choices=ktx2.PROFILES, default='astc')
    b.add_argument('--scale', type=int, default=4)
    b.add_argument('--max-size', type=int, default=4096)
    b.add_argument('--upscaler', choices=('auto', 'esrgan', 'lanczos'), default='auto')
    b.add_argument('--no-learned', action='store_true', help='crafted: luminance height only, no depth model')
    b.add_argument('--device', default='auto')
    b.add_argument('--quality', default='medium')
    p = sub.add_parser('preview')
    p.add_argument('dump_dir', type=Path)
    p.add_argument('out_root', type=Path)
    p.add_argument('report_dir', type=Path)
    p.add_argument('--cache', type=Path)
    p.add_argument('--hash', nargs='*')
    p.add_argument('--width', type=int, default=480)
    c = sub.add_parser('ab', help='A/B sheets of two override folders at the same warm low light')
    c.add_argument('dump_dir', type=Path)
    c.add_argument('a_dir', type=Path)
    c.add_argument('b_dir', type=Path)
    c.add_argument('report_dir', type=Path)
    c.add_argument('--hash', nargs='+', required=True)
    c.add_argument('--labels', nargs=2, default=('current', 'candidate'))
    c.add_argument('--width', type=int, default=560)
    c.add_argument('--tag', default='')
    m = sub.add_parser('merge', help='a copy of a cache (KTX2 hard-linked) with some hashes from set folders')
    m.add_argument('base_dir', type=Path)
    m.add_argument('out_dir', type=Path)
    m.add_argument('--set', nargs=2, action='append', metavar=('HASH', 'FOLDER'), required=True)
    m.add_argument('--copy', action='store_true', help='copy KTX2 files instead of hard-linking them')
    a = ap.parse_args(argv)
    if a.cmd == 'fetch':
        fetch(a.recipe, a.cc0_dir, a.res)
    elif a.cmd == 'build':
        build(a.dump_dir, a.recipe, a.out_root, a.variant, a.hash, a.cc0_dir, a.rules, a.profile, a.scale,
              a.max_size, a.upscaler, a.device, not a.no_learned, a.quality)
    elif a.cmd == 'ab':
        preview_ab(a.dump_dir, a.a_dir, a.b_dir, a.report_dir, a.hash, tuple(a.labels), a.width, a.tag)
    elif a.cmd == 'merge':
        merge(a.base_dir, a.out_dir, {h.lower(): Path(d) for h, d in a.set}, link=not a.copy)
    else:
        preview(a.dump_dir, a.out_root, a.report_dir, a.cache, a.hash, col_w=a.width)


if __name__ == '__main__':
    main()
