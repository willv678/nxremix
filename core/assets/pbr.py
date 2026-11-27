"""Normal and roughness maps from an albedo, for ENV_PBR textures. Local, deterministic, no network.

FE3H's world textures are painted albedo with lighting partly baked in, and ship no normal or
roughness maps. These are derived from the upscaled albedo:

  height     luminance with its low frequencies removed (baked shading over large areas is not
             relief), normalized to unit spread
  normal     multi-scale gradients of that height (fine cracks plus broad stone shapes), tangent
             space, OpenGL convention: +X right, +Y up (green), +Z out of the surface. Encoded as
             n * 0.5 + 0.5 in RGB. Set flip_y for DirectX-style maps.
  roughness  rough base with crevices (low height) rougher and raised, bright, locally smooth
             areas a little glossier; clamped to a range that suits stone, wood and plaster.

  height     the same height field, smoothed and scaled into 0..HEIGHT_MAX, for the alpha of the
             normal map: 1 is the top of the surface, lower is deeper. env_pbr_sample.metal reads
             it for parallax occlusion mapping. Alpha 1.0 (255) is kept for "no height": a flat
             field, and every normal map written before this channel existed.

All filtering wraps around the edges (FFT convolution), so tiling textures give tiling maps.
"""
from __future__ import annotations

import numpy as np

from common import luminance, srgb_to_linear

# The largest stored height. The shader takes alpha >= 0.99 as "no height map", so real heights
# stay clear of it with room for block-compression error (ASTC / BC7 move a value a few levels).
HEIGHT_MAX = 0.97
HEIGHT_FLAT = 1.0


def gaussian_wrap(x: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian blur of a 2D array with wrap-around edges, through the FFT (exact for tiling)."""
    if sigma <= 0:
        return x.astype(np.float32)
    h, w = x.shape
    fy = np.fft.fftfreq(h)[:, None]
    fx = np.fft.rfftfreq(w)[None, :]
    g = np.exp(-2 * (np.pi * sigma) ** 2 * (fx ** 2 + fy ** 2))
    return np.fft.irfft2(np.fft.rfft2(x) * g, s=(h, w)).astype(np.float32)


def height_from_albedo(rgb_srgb: np.ndarray, detail_sigma_frac: float = 1 / 16) -> np.ndarray:
    lum = luminance(srgb_to_linear(rgb_srgb)) ** (1 / 2.2)   # perceptual, so dark mortar still has relief
    h, w = lum.shape
    sigma = max(2.0, detail_sigma_frac * min(h, w))
    detail = lum - gaussian_wrap(lum, sigma)
    sd = float(detail.std())
    return (detail / sd if sd > 1e-6 else detail * 0).astype(np.float32)


def normal_from_height(height: np.ndarray, strength: float = 2.0, scales=(0.0, 1.0, 2.0, 4.0),
                       flip_y: bool = False, px_scale: float = 1.0) -> np.ndarray:
    """HxWx3 unit normals (not encoded). px_scale: output pixels per source pixel, so the filter
    footprint follows the original texel size rather than the upscaled one."""
    gx = np.zeros_like(height)
    gy = np.zeros_like(height)
    wsum = 0.0
    for i, s in enumerate(scales):
        hs = gaussian_wrap(height, s * px_scale)
        wgt = 1.0 / (1 + i)
        # Central differences with wrap; rows grow downward, so "up" is minus the row gradient.
        gx += wgt * (np.roll(hs, -1, 1) - np.roll(hs, 1, 1)) * 0.5
        gy += wgt * (np.roll(hs, -1, 0) - np.roll(hs, 1, 0)) * 0.5
        wsum += wgt
    k = strength * px_scale / wsum
    nx = -gx * k
    ny = gy * k            # dh/d(up) = -dh/d(row), and n_y = -dh/d(up)
    if flip_y:
        ny = -ny
    n = np.stack([nx, ny, np.ones_like(nx)], axis=-1)
    return (n / np.linalg.norm(n, axis=-1, keepdims=True)).astype(np.float32)


def roughness_from(height: np.ndarray, rgb_srgb: np.ndarray, base: float = 0.78, lo: float = 0.35,
                   hi: float = 0.97, px_scale: float = 1.0) -> np.ndarray:
    lum = luminance(rgb_srgb)
    local_mean = gaussian_wrap(lum, 2 * px_scale)
    local_var = np.maximum(gaussian_wrap(lum * lum, 2 * px_scale) - local_mean ** 2, 0)
    local_sd = np.sqrt(local_var)
    sd_norm = local_sd / (float(local_sd.mean()) + 1e-4)
    h_c = np.clip(height, -3, 3) / 3
    r = base - 0.12 * h_c + 0.06 * (sd_norm - 1) - 0.10 * (lum - float(lum.mean()))
    return np.clip(r, lo, hi).astype(np.float32)


def height_unorm(height: np.ndarray, px_scale: float = 1.0, lo_pct: float = 1.0, hi_pct: float = 99.0) -> np.ndarray:
    """A zero-mean height field -> HxW in [0, HEIGHT_MAX] for the normal map's alpha, 1 = top.

    The field is smoothed by about one source texel first (a ray march over per-pixel noise
    sparkles), then its 1st..99th percentile range is stretched to 0..HEIGHT_MAX, so a few outlier
    texels do not flatten everything else. A field with no relief comes back as HEIGHT_FLAT
    everywhere, which the shader reads as "no height map"."""
    h = gaussian_wrap(np.asarray(height, np.float32), 0.75 * px_scale)
    if not np.isfinite(h).all():
        return np.full(h.shape, HEIGHT_FLAT, np.float32)
    lo, hi = (float(v) for v in np.percentile(h, (lo_pct, hi_pct)))
    if hi - lo < 1e-4:
        return np.full(h.shape, HEIGHT_FLAT, np.float32)
    return (np.clip((h - lo) / (hi - lo), 0, 1) * HEIGHT_MAX).astype(np.float32)


def with_height(normal_enc: np.ndarray, height01: np.ndarray | None) -> np.ndarray:
    """Encoded normal HxWx3 + height HxW -> HxWx4 (height in alpha). None = flat: alpha 1.0."""
    a = np.full(normal_enc.shape[:2], HEIGHT_FLAT, np.float32) if height01 is None else height01.astype(np.float32)
    return np.concatenate([normal_enc[..., :3], a[..., None]], axis=-1).astype(np.float32)


def synthesize(albedo_srgb: np.ndarray, strength: float = 2.0, flip_y: bool = False,
               px_scale: float = 1.0, rough_base: float = 0.78, height: bool = False):
    """(encoded normal HxWx3 in [0, 1], roughness HxW in [0, 1]) for an HxWx3+ sRGB albedo.
    height=True adds a third value: the height HxW in [0, HEIGHT_MAX] (or all HEIGHT_FLAT)."""
    rgb = albedo_srgb[..., :3]
    hgt = height_from_albedo(rgb)
    n = normal_from_height(hgt, strength, flip_y=flip_y, px_scale=px_scale)
    out = (n * 0.5 + 0.5, roughness_from(hgt, rgb, base=rough_base, px_scale=px_scale))
    return (*out, height_unorm(hgt, px_scale)) if height else out
