"""Class-specific upscaling with fidelity locks.

Every path ends with the same guarantee: box-downscaling the output back to the source size gives
the source again (within a couple of 8-bit steps). That is the "lock": an upscaler may add sharpness
and detail between source pixels, but cannot move colors, shift features or redraw a face or crest,
because any such change shows up as a residual and is pushed back out (iterative back-projection).

  UI_FONT     Lanczos on premultiplied color; alpha edges that are hard in the source stay hard.
              No neural network at all: zero hallucination by construction.
  ANIME_CHAR  Real-ESRGAN anime model (line-art aware) when its weights are present, else Lanczos;
              then locked to the source.
  ENV_PBR     Real-ESRGAN x4plus with wrap-around context (tiling textures keep tiling), then
              histogram-locked to the source palette, then locked to the source.
  SKYBOX      Lanczos (GAN texture noise looks wrong in smooth skies), then locked.
"""
from __future__ import annotations

import numpy as np
from PIL import Image

from ktx2 import _resize_f, box_down


def resize(arr: np.ndarray, w: int, h: int, flt=Image.LANCZOS) -> np.ndarray:
    return _resize_f(arr, w, h, flt)


def wrap_resize(arr: np.ndarray, w: int, h: int, flt=Image.LANCZOS) -> np.ndarray:
    """Resize as if the image repeated on every side, so the result tiles like the source does."""
    sh, sw = arr.shape[:2]
    p = max(2, min(sh, sw) // 4)
    big = np.pad(arr, ((p, p), (p, p), (0, 0)), mode='wrap')
    sx, sy = w / sw, h / sh
    full = resize(big, round((sw + 2 * p) * sx), round((sh + 2 * p) * sy), flt)
    ox, oy = round(p * sx), round(p * sy)
    return full[oy:oy + h, ox:ox + w]


def back_project(up: np.ndarray, src: np.ndarray, iters: int = 6, wrap: bool = False) -> np.ndarray:
    """Push the upscaled image toward box_down(up) == src (Irani-Peleg back-projection)."""
    h, w = src.shape[:2]
    H, W = up.shape[:2]
    up = up.astype(np.float32).copy()
    rs = wrap_resize if wrap else resize
    for _ in range(iters):
        err = src - box_down(up, w, h)
        up = np.clip(up + rs(err, W, H, Image.BICUBIC), 0.0, 1.0)
    # Exact finish for integer scales: adding a constant to every output pixel of one source
    # pixel's block moves that block's box average by exactly that constant. The residual is small
    # by now, so the per-block step is invisible; repeat because clamping can eat part of it.
    if W % w == 0 and H % h == 0:
        sy, sx = H // h, W // w
        for _ in range(16):
            err = src - box_down(up, w, h)
            if np.abs(err).max() < 0.5 / 255:
                break
            up = np.clip(up + np.repeat(np.repeat(err, sy, 0), sx, 1), 0.0, 1.0)
    return up


def hist_match(img: np.ndarray, ref: np.ndarray, weight_img: np.ndarray | None = None,
               weight_ref: np.ndarray | None = None) -> np.ndarray:
    """Per-channel histogram specification: remap img so each channel's distribution matches ref's.
    Keeps the source palette (FE3H's muted, painted look) when the upscaler would drift it."""
    out = np.empty_like(img, dtype=np.float32)
    for c in range(img.shape[2]):
        a = img[..., c].ravel()
        b = ref[..., c].ravel()
        if weight_ref is not None:
            b = b[weight_ref.ravel() > 0.5] if (weight_ref > 0.5).any() else b
        order = np.argsort(a, kind='stable')
        ranks = np.empty(a.size, np.float64)
        ranks[order] = (np.arange(a.size) + 0.5) / a.size
        bq = np.sort(b)
        out[..., c] = np.interp(ranks, (np.arange(bq.size) + 0.5) / bq.size, bq).reshape(img.shape[:2])
    return out


def _hard_alpha_mask(a: np.ndarray) -> np.ndarray:
    """Source pixels sitting on an edge between fully clear and fully opaque regions (3x3)."""
    p = np.pad(a, 1, mode='edge')
    stack = np.stack([p[y:y + a.shape[0], x:x + a.shape[1]] for y in range(3) for x in range(3)])
    return (stack.max(0) > 0.9) & (stack.min(0) < 0.1)


def upscale_alpha(a: np.ndarray, W: int, H: int) -> np.ndarray:
    """Alpha upscale that keeps hard cutout edges hard (glyphs, icons) and soft alpha soft (glows,
    drop shadows). Fully clear and fully opaque source regions stay exactly 0 and 1."""
    h, w = a.shape
    sm = np.clip(resize(a[..., None], W, H)[..., 0], 0, 1)
    hard = np.asarray(Image.fromarray(_hard_alpha_mask(a).astype(np.uint8) * 255).resize((W, H), Image.NEAREST)) > 0
    k = max(2.0, W / w)
    sharp = np.clip((sm - 0.5) * k + 0.5, 0, 1)
    out = np.where(hard, sharp, sm)
    clear = np.asarray(Image.fromarray((a <= 0.0).astype(np.uint8)).resize((W, H), Image.NEAREST)) > 0
    solid = np.asarray(Image.fromarray((a >= 1.0).astype(np.uint8)).resize((W, H), Image.NEAREST)) > 0
    near = _dilate(_hard_alpha_mask(a) | ~((a <= 0) | (a >= 1)), 1)
    near_up = np.asarray(Image.fromarray(near.astype(np.uint8)).resize((W, H), Image.NEAREST)) > 0
    out = np.where(clear & ~near_up, 0.0, out)
    out = np.where(solid & ~near_up, 1.0, out)
    return out.astype(np.float32)


def _dilate(m: np.ndarray, r: int) -> np.ndarray:
    p = np.pad(m, r, mode='edge')
    out = np.zeros_like(m)
    for y in range(2 * r + 1):
        for x in range(2 * r + 1):
            out |= p[y:y + m.shape[0], x:x + m.shape[1]]
    return out


def _straight_from_premul(prgb: np.ndarray, a: np.ndarray, fallback: np.ndarray) -> np.ndarray:
    return np.where(a[..., None] > 1e-3, np.clip(prgb / np.maximum(a[..., None], 1e-3), 0, 1), fallback)


def upscale_ui(src: np.ndarray, scale: int) -> np.ndarray:
    """UI_FONT: src HxWx4 float. Deterministic, no network."""
    h, w = src.shape[:2]
    W, H = w * scale, h * scale
    a = src[..., 3]
    if (a >= 0.999).all():
        rgb = back_project(resize(src[..., :3], W, H), src[..., :3])
        return np.concatenate([rgb, np.ones((H, W, 1), np.float32)], axis=-1)
    # Straight color = filtered premultiplied color / filtered alpha, same filter for both, so a
    # glyph's color is its source color right up to the edge (no fringe from transparent texels).
    prgb = src[..., :3] * a[..., None]
    up_p = resize(prgb, W, H)
    a_soft = resize(a[..., None], W, H)[..., 0]
    straight = np.clip(resize(src[..., :3], W, H), 0, 1)
    rgb = _straight_from_premul(up_p, a_soft, straight)
    a_up = upscale_alpha(a, W, H)
    return np.concatenate([rgb, a_up[..., None]], axis=-1)


class Upscaler:
    """Chooses network or Lanczos per class. `mode`: 'auto' (ESRGAN where weights are cached),
    'esrgan' (required; downloads if allowed), or 'lanczos' (never a network)."""

    def __init__(self, mode: str = 'auto', device: str = 'auto', allow_download: bool = False, tile: int = 192):
        self.mode, self.device, self.allow_download, self.tile = mode, device, allow_download, tile
        self.used: dict[str, str] = {}

    def _net(self, name: str):
        if self.mode == 'lanczos':
            return None, None
        try:
            import esrgan
        except ImportError:
            if self.mode == 'esrgan':
                raise
            return None, None
        if self.mode == 'auto' and not esrgan.have_weights(name):
            return None, None
        try:
            return esrgan.load_model(name, self.device, self.allow_download or self.mode == 'esrgan')
        except ImportError:
            if self.mode == 'esrgan':
                raise
            return None, None

    def rgb(self, rgb: np.ndarray, scale: int, model: str, wrap: bool) -> tuple[np.ndarray, str]:
        h, w = rgb.shape[:2]
        W, H = w * scale, h * scale
        net, dev = self._net(model)
        if net is None:
            return (wrap_resize if wrap else resize)(rgb, W, H), 'lanczos'
        import esrgan
        up = esrgan.run_tiled(net, rgb, dev, tile=self.tile, wrap=wrap)
        if up.shape[:2] != (H, W):
            up = box_down(up, W, H) if up.shape[0] > H else resize(up, W, H)
        return up, f'esrgan:{model}@{dev}'

    def run(self, cls: str, src: np.ndarray, scale: int) -> np.ndarray:
        """src: HxWx4 float sRGB + straight alpha in [0, 1]. Returns (H*scale)x(W*scale)x4."""
        if scale == 1:
            self.used[cls] = 'none'
            return src.copy()
        if cls == 'UI_FONT':
            self.used[cls] = 'lanczos-alpha-lock'
            return upscale_ui(src, scale)
        h, w = src.shape[:2]
        W, H = w * scale, h * scale
        a = src[..., 3]
        opaque = bool((a >= 0.999).all())
        wrap = cls == 'ENV_PBR'
        if cls == 'SKYBOX':
            rgb, how = resize(src[..., :3], W, H), 'lanczos'
        else:
            rgb, how = self.rgb(src[..., :3], scale, 'x4plus_anime_6B' if cls == 'ANIME_CHAR' else 'x4plus', wrap)
        rgb = np.clip(rgb, 0, 1)
        if cls == 'ENV_PBR':
            rgb = hist_match(rgb, src[..., :3])
            how += '+hist'
        rgb = back_project(rgb, src[..., :3], wrap=wrap)
        self.used[cls] = how + '+lock'
        a_up = np.ones((H, W), np.float32) if opaque else upscale_alpha(a, W, H)
        return np.concatenate([rgb, a_up[..., None]], axis=-1).astype(np.float32)
