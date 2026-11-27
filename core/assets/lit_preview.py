"""Lit preview of a PBR set without the game: a directional sun over a 2x2 tiled patch.

Judges a candidate albedo / normal / height / roughness set offline. Game-agnostic: it takes plain
arrays (or the override files of build_pbr_cache.py / hero.py) and renders

  slant   a perspective view of the 2x2 tiled patch from about 40 degrees above the ground
  top     the same patch straight down (orthographic)
  crop    a window around the corner where four tiles meet, at one output texel per pixel, to see
          seams

Shading: Lambert diffuse plus GGX specular (F0 0.04, the roughness map as perceptual roughness),
a sky term with ambient occlusion from the height field, and height-field shadows marched in
texture space along the sun. The sun sits at SUN_ELEV degrees. No parallax offset: relief shows
through normals and shadows. Tone mapping is the ACES fit, the same exposure for every material,
so columns compare fairly.

Conventions match the override contract: normals are tangent space, OpenGL +Y (green up = towards
the top row of the texture); height 1 = top, lower = deeper (the normal map's alpha); alpha 1.0
everywhere = no height.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from common import linear_to_srgb, srgb_to_linear

SUN_ELEV = 35.0          # degrees above the ground
SUN_AZIM = 135.0         # degrees from +x (texture right) towards +y (texture up): from the upper left
DEPTH = 0.035            # height range 0..1 in tile widths, for shadows and occlusion
EXPOSURE = 1.3
SUN = 3.0
SKY = 0.35
BACKGROUND = np.array([0.10, 0.10, 0.11], np.float32)
# A warm low late-afternoon sun and a cool sky, the FE3H Monastery daylight the hero sets must sit in
# (Scene(..., sun_rgb=WARM_SUN, sky_rgb=COOL_SKY)). Both keep about the white sun's brightness.
WARM_SUN = np.array([1.12, 0.96, 0.74], np.float32)
COOL_SKY = np.array([0.82, 0.95, 1.18], np.float32)


@dataclass
class Material:
    """Maps for one tile. albedo HxWx3 stored values (sRGB-encoded), normal HxWx3 unit vectors,
    height HxW in 0..1 (None = flat), rough HxW in 0..1."""
    albedo: np.ndarray
    normal: np.ndarray
    height: np.ndarray | None
    rough: np.ndarray

    @classmethod
    def flat(cls, albedo: np.ndarray, rough: float = 0.8) -> 'Material':
        h, w = albedo.shape[:2]
        n = np.zeros((h, w, 3), np.float32)
        n[..., 2] = 1
        return cls(albedo[..., :3].astype(np.float32), n, None, np.full((h, w), rough, np.float32))

    @classmethod
    def from_maps(cls, albedo: np.ndarray, normal_enc: np.ndarray, rough: np.ndarray) -> 'Material':
        """albedo HxWx3+ in [0, 1]; normal_enc HxWx3 or HxWx4 (n*0.5+0.5, height in alpha); rough HxW."""
        n = normal_enc[..., :3].astype(np.float32) * 2 - 1
        n /= np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-6)
        hgt = None
        if normal_enc.shape[-1] == 4 and float(normal_enc[..., 3].min()) < 0.99:
            hgt = normal_enc[..., 3].astype(np.float32)
        r = rough[..., 0] if rough.ndim == 3 else rough
        return cls(albedo[..., :3].astype(np.float32), n, hgt, r.astype(np.float32))

    @classmethod
    def from_ktx2(cls, folder: Path, h: str) -> 'Material':
        import ktx2
        from common import to_f32
        get = lambda role: to_f32(ktx2.decode_level(ktx2.read_ktx2(Path(folder) / f'{h}_{role}.ktx2'), 0))  # noqa: E731
        return cls.from_maps(get('albedo'), get('normal'), get('rough')[..., 0])


# ---------------------------------------------------------------- sampling

def _down2(x: np.ndarray) -> np.ndarray:
    h, w = x.shape[:2]
    h2, w2 = max(1, h // 2), max(1, w // 2)
    x = x[:h2 * 2, :w2 * 2]
    return 0.25 * (x[0::2, 0::2] + x[1::2, 0::2] + x[0::2, 1::2] + x[1::2, 1::2])


def mip_levels(img: np.ndarray, min_size: int = 8) -> list[np.ndarray]:
    out = [img.astype(np.float32)]
    while min(out[-1].shape[:2]) // 2 >= min_size:
        out.append(_down2(out[-1]))
    return out


def sample_wrap(img: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Bilinear sample with wrap-around. u, v in tile units (any range); v grows down the rows."""
    h, w = img.shape[:2]
    x = u * w - 0.5
    y = v * h - 0.5
    x0 = np.floor(x)
    y0 = np.floor(y)
    fx = (x - x0).astype(np.float32)
    fy = (y - y0).astype(np.float32)
    x0 = x0.astype(np.int64) % w
    y0 = y0.astype(np.int64) % h
    x1 = (x0 + 1) % w
    y1 = (y0 + 1) % h
    if img.ndim == 3:
        fx = fx[..., None]
        fy = fy[..., None]
    a = img[y0, x0] * (1 - fx) + img[y0, x1] * fx
    b = img[y1, x0] * (1 - fx) + img[y1, x1] * fx
    return (a * (1 - fy) + b * fy).astype(np.float32)


def sample_lod(levels: list[np.ndarray], u: np.ndarray, v: np.ndarray, lod: np.ndarray) -> np.ndarray:
    """Trilinear sample: lod 0 = level 0, fractional lods blend the two nearest levels."""
    lod = np.clip(lod, 0, len(levels) - 1)
    lo = np.floor(lod).astype(np.int64)
    f = (lod - lo).astype(np.float32)
    shape = u.shape + levels[0].shape[2:]
    out = np.zeros(shape, np.float32)
    for i in np.unique(lo):
        m = lo == i
        a = sample_wrap(levels[i], u[m], v[m])
        if i + 1 < len(levels):
            b = sample_wrap(levels[i + 1], u[m], v[m])
            ff = f[m][..., None] if a.ndim == 2 else f[m]
            a = a * (1 - ff) + b * ff
        out[m] = a
    return out


# ---------------------------------------------------------------- lighting

def sun_dir(elev: float = SUN_ELEV, azim: float = SUN_AZIM) -> np.ndarray:
    e, a = np.radians(elev), np.radians(azim)
    return np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)], np.float32)


def height_shadow(height: np.ndarray | None, L: np.ndarray, depth: float = DEPTH, steps: int = 40,
                  soft: float = 0.15) -> np.ndarray:
    """Sun visibility per texel (1 lit, 0 shadowed) from a periodic height field in 0..1. Marches
    towards the sun in texture space; the ray climbs tan(elevation) per tile width travelled."""
    if height is None:
        return None
    h, w = height.shape
    lxy = np.hypot(L[0], L[1])
    if lxy < 1e-4:
        return np.ones_like(height)
    tan_e = L[2] / lxy
    reach = depth / tan_e                       # tile widths after which no texel can block
    dx, dy = L[0] / lxy, -L[1] / lxy            # +y (up) is minus rows
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    u0, v0 = (xx + 0.5) / w, (yy + 0.5) / h
    vis = np.ones_like(height)
    hd = height * depth
    for i in range(1, steps + 1):
        t = reach * i / steps
        q = sample_wrap(hd, u0 + dx * t, v0 + dy * t)
        over = (q - (hd + t * tan_e)) / (soft * depth)
        vis = np.minimum(vis, np.clip(1 - over, 0, 1))
    return vis


def height_ao(height: np.ndarray | None, radii_frac=(0.004, 0.012, 0.035)) -> np.ndarray | None:
    """Rough sky visibility from a height field: how far a texel sits below its neighbourhood."""
    if height is None:
        return None
    from pbr import gaussian_wrap
    n = height.shape[0]
    occ = np.zeros_like(height)
    for r in radii_frac:
        occ += np.maximum(gaussian_wrap(height, r * n) - height, 0)
    occ /= len(radii_frac)
    return np.clip(1 - occ * 4.0, 0.35, 1).astype(np.float32)


def ggx_shade(alb_srgb, n, rough, vis, ao, L, V, sun: float = SUN, sky: float = SKY, sun_rgb=None,
              sky_rgb=None) -> np.ndarray:
    alb = srgb_to_linear(np.clip(alb_srgb, 0, 1))
    ndl = np.clip((n * L).sum(-1), 0, 1)
    ndv = np.clip((n * V).sum(-1), 1e-3, 1)
    H = L + V
    H = H / np.maximum(np.linalg.norm(H, axis=-1, keepdims=True), 1e-6)
    ndh = np.clip((n * H).sum(-1), 0, 1)
    vdh = np.clip((V * H).sum(-1), 0, 1)
    a = np.clip(rough, 0.04, 1) ** 2
    a2 = a * a
    D = a2 / (np.pi * (ndh * ndh * (a2 - 1) + 1) ** 2)
    k = a / 2
    G = (ndl / (ndl * (1 - k) + k)) * (ndv / (ndv * (1 - k) + k))
    F = 0.04 + 0.96 * (1 - vdh) ** 5
    spec = D * G * F / np.maximum(4 * ndl * ndv, 1e-4)
    vis = 1.0 if vis is None else vis
    ao = 1.0 if ao is None else ao
    direct = sun * ndl * vis
    sky_term = sky * ao * (0.6 + 0.4 * np.clip(n[..., 2], 0, 1))
    sun_c = np.ones(3, np.float32) if sun_rgb is None else np.asarray(sun_rgb, np.float32)
    sky_c = np.ones(3, np.float32) if sky_rgb is None else np.asarray(sky_rgb, np.float32)
    return (alb * ((direct / np.pi)[..., None] * sun_c + sky_term[..., None] * sky_c)
            + (spec * direct)[..., None] * sun_c)


def tonemap(x: np.ndarray, exposure: float = EXPOSURE) -> np.ndarray:
    x = x * exposure
    y = (x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14)      # ACES fit (Narkowicz)
    return linear_to_srgb(np.clip(y, 0, 1))


class Scene:
    """A material prepared for rendering: mip chains of every map plus sun visibility and AO."""

    def __init__(self, mat: Material, L: np.ndarray | None = None, depth: float = DEPTH, work_px: int = 768,
                 sun_rgb=None, sky_rgb=None):
        self.L = sun_dir() if L is None else L
        self.sun_rgb, self.sky_rgb = sun_rgb, sky_rgb
        self.mat = mat
        hgt = mat.height
        vis = ao = None
        if hgt is not None:
            hs = hgt
            while hs.shape[0] > work_px:
                hs = _down2(hs)
            vis = height_shadow(hs, self.L, depth)
            ao = height_ao(hs)
        self.vis = vis
        self.ao = ao
        self.lv = {k: mip_levels(getattr(mat, k)) for k in ('albedo', 'normal', 'rough')}
        self.tile_px = mat.albedo.shape[1]

    def shade_uv(self, u, v, lod, V):
        alb = sample_lod(self.lv['albedo'], u, v, lod)
        n = sample_lod(self.lv['normal'], u, v, lod)
        n /= np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-6)
        r = sample_lod(self.lv['rough'], u, v, lod)
        vis = None if self.vis is None else sample_wrap(self.vis, u, v)
        ao = None if self.ao is None else sample_wrap(self.ao, u, v)
        return ggx_shade(alb, n, r, vis, ao, self.L, V, sun_rgb=self.sun_rgb, sky_rgb=self.sky_rgb)


def render_top(scene: Scene, size: int = 512, tiles: int = 2) -> np.ndarray:
    """Orthographic, straight down, `tiles` x `tiles` repeats. -> size x size x 3 display sRGB."""
    ss = 2
    n = size * ss
    c = (np.arange(n, dtype=np.float32) + 0.5) / n * tiles
    v, u = np.meshgrid(c, c, indexing='ij')
    lod = np.full(u.shape, np.log2(max(scene.tile_px * tiles / n, 1.0)), np.float32)
    V = np.array([0, 0, 1], np.float32)
    rgb = scene.shade_uv(u, v, lod, V)
    return _down2(tonemap(rgb)) if ss == 2 else tonemap(rgb)


def render_crop(scene: Scene, size: int = 384, ref_px: int | None = None) -> np.ndarray:
    """Straight down at one texel of a ref_px-wide tile per pixel, centred where four tiles meet."""
    ref = ref_px or scene.tile_px
    c = (np.arange(size, dtype=np.float32) + 0.5 - size / 2) / ref
    v, u = np.meshgrid(c, c, indexing='ij')
    lod = np.full(u.shape, np.log2(max(scene.tile_px / ref, 1.0)), np.float32)
    rgb = scene.shade_uv(u, v, lod, np.array([0, 0, 1], np.float32))
    return tonemap(rgb)


def render_slant(scene: Scene, width: int = 640, height: int = 400, tiles: int = 2, pitch: float = 36.0,
                 dist: float = 1.25, fov: float = 52.0) -> np.ndarray:
    """Perspective view of the tiles x tiles patch, camera south of it looking north and down."""
    ss = 2
    W, H = width * ss, height * ss
    half = tiles / 2
    target = np.array([half, -half, 0], np.float32)       # world x = u, world y = -v
    p = np.radians(pitch)
    cam = target + dist * tiles / 2 * np.array([0, -np.cos(p), np.sin(p)], np.float32)
    f = target - cam
    f /= np.linalg.norm(f)
    r = np.cross(f, [0, 0, 1]).astype(np.float32)
    r /= np.linalg.norm(r)
    up = np.cross(r, f)
    t = np.tan(np.radians(fov) / 2)
    xs = ((np.arange(W) + 0.5) / W * 2 - 1) * t * W / H
    ys = (1 - (np.arange(H) + 0.5) / H * 2) * t
    X, Y = np.meshgrid(xs, ys)
    d = f[None, None] + X[..., None] * r[None, None] + Y[..., None] * up[None, None]
    d /= np.linalg.norm(d, axis=-1, keepdims=True)
    hit = d[..., 2] < -1e-4
    tt = np.where(hit, -cam[2] / np.where(hit, d[..., 2], -1), 0)
    P = cam + d * tt[..., None]
    u = P[..., 0]
    v = -P[..., 1]
    inside = hit & (u >= 0) & (u <= tiles) & (v >= 0) & (v <= tiles)
    du = np.maximum(np.abs(np.gradient(u, axis=1)), np.abs(np.gradient(u, axis=0)))
    dv = np.maximum(np.abs(np.gradient(v, axis=1)), np.abs(np.gradient(v, axis=0)))
    lod = np.log2(np.maximum(np.maximum(du, dv) * scene.tile_px, 1.0)).astype(np.float32)
    out = np.empty((H, W, 3), np.float32)
    out[:] = BACKGROUND
    V = -d[inside]
    rgb = scene.shade_uv(u[inside], v[inside], lod[inside], V)
    out[inside] = tonemap(rgb)
    return _down2(out)


def map_strip(mat: Material, size: int = 128) -> np.ndarray:
    """albedo | normal | height | roughness thumbnails side by side (display values)."""
    from ktx2 import box_down
    def fit(x):
        x = x if x.ndim == 3 else np.repeat(x[..., None], 3, -1)
        return box_down(np.ascontiguousarray(x, np.float32), size, size)
    hgt = mat.height if mat.height is not None else np.ones(mat.albedo.shape[:2], np.float32)
    return np.concatenate([fit(mat.albedo), fit(mat.normal * 0.5 + 0.5), fit(hgt), fit(mat.rough)], axis=1)
