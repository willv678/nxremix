"""Learned height for normal / roughness synthesis: Depth Anything V2 Small on PyTorch MPS.

The Sobel path (pbr.py) reads relief from brightness alone, so it sees edges, not shapes: a stone's
painted highlight bends the normal the same way a crack does, and a stone face reads flat. A
monocular depth model has learned what bricks, cobbles and planks look like in 3D, so its depth
gives each stone a rounded body and the mortar real depth. That depth becomes the large and medium
scale height; the Sobel detail still supplies the fine grain on top.

Model: depth-anything/Depth-Anything-V2-Small-hf (24.8M parameters, about 100 MB, Apache-2.0),
through transformers. Downloaded once into the Hugging Face cache, then used offline.

Tiling: the model knows nothing about wrap-around, so it sees the texture padded with its own
opposite edges, and its output is then made exactly periodic (Moisan's periodic plus smooth
decomposition) by blending four half-tile-shifted passes (see learned_height), so tiling textures
still give tiling maps with no ridge at the tile border. The low frequencies of depth (a camera
tilt the model imagines over a flat photo) are removed the same way as in the Sobel path.
"""
from __future__ import annotations

from typing import Callable

import numpy as np
from PIL import Image

import pbr

MODEL_ID = 'depth-anything/Depth-Anything-V2-Small-hf'
# HxWx3 float sRGB in [0, 1] -> HxW relative depth, larger = nearer (any scale or offset).
DepthFn = Callable[[np.ndarray], np.ndarray]


class DepthAnything:
    """Lazy-loaded depth estimator. Raises on construction if transformers / torch or the weights
    (with allow_download False) are missing, so the caller can fall back to Sobel."""

    def __init__(self, model_id: str = MODEL_ID, device: str = 'auto', allow_download: bool = False):
        import torch
        from transformers import AutoImageProcessor, AutoModelForDepthEstimation
        self.torch = torch
        self.device = ('mps' if torch.backends.mps.is_available() else 'cpu') if device == 'auto' else device
        kw = {'local_files_only': not allow_download}
        self.processor = AutoImageProcessor.from_pretrained(model_id, **kw)
        self.model = AutoModelForDepthEstimation.from_pretrained(model_id, **kw).eval().to(self.device)
        self.model_id = model_id

    def __call__(self, rgb: np.ndarray) -> np.ndarray:
        im = Image.fromarray((np.clip(rgb, 0, 1) * 255 + 0.5).astype(np.uint8), 'RGB')
        inputs = self.processor(images=im, return_tensors='pt').to(self.device)
        with self.torch.no_grad():
            d = self.model(**inputs).predicted_depth          # (1, h', w'), relative inverse depth
        return d[0].float().cpu().numpy()


def is_cached(model_id: str = MODEL_ID) -> bool:
    try:
        from huggingface_hub import try_to_load_from_cache
        return isinstance(try_to_load_from_cache(model_id, 'config.json'), str)
    except Exception:
        return False


def periodic_component(u: np.ndarray) -> np.ndarray:
    """The periodic part of an image (Moisan 2011, "Periodic plus smooth image decomposition"):
    removes the smooth field that the jumps across opposite edges imply, so the result tiles
    exactly while the interior detail is unchanged."""
    u = u.astype(np.float64)
    h, w = u.shape
    v = np.zeros_like(u)
    v[0, :] += u[-1, :] - u[0, :]
    v[-1, :] += u[0, :] - u[-1, :]
    v[:, 0] += u[:, -1] - u[:, 0]
    v[:, -1] += u[:, 0] - u[:, -1]
    q = np.arange(h)[:, None]
    r = np.arange(w)[None, :]
    den = 2 * np.cos(2 * np.pi * q / h) + 2 * np.cos(2 * np.pi * r / w) - 4
    den[0, 0] = 1.0
    s_hat = np.fft.fft2(v) / den
    s_hat[0, 0] = 0.0
    return (u - np.real(np.fft.ifft2(s_hat))).astype(np.float32)


def remove_plane(d: np.ndarray) -> np.ndarray:
    """Subtract the least-squares plane a + b*x + c*y."""
    h, w = d.shape
    yy, xx = np.mgrid[0:h, 0:w]
    A = np.stack([np.ones(h * w), xx.ravel() / w, yy.ravel() / h], 1)
    coef, *_ = np.linalg.lstsq(A, d.ravel().astype(np.float64), rcond=None)
    return (d - (A @ coef).reshape(h, w)).astype(np.float32)


def remove_poly(d: np.ndarray, degree: int = 3) -> np.ndarray:
    """Subtract the least-squares 2D polynomial of the given degree (fitted on a subsample)."""
    h, w = d.shape
    yy, xx = np.mgrid[0:h, 0:w]
    x = (xx.ravel() / w - 0.5) * 2
    y = (yy.ravel() / h - 0.5) * 2
    A = np.stack([x ** i * y ** j for i in range(degree + 1) for j in range(degree + 1 - i)], 1)
    step = max(1, (h * w) // 65536)
    coef, *_ = np.linalg.lstsq(A[::step], d.ravel()[::step].astype(np.float64), rcond=None)
    return (d - (A @ coef).reshape(h, w)).astype(np.float32)


def _depth_at(src: np.ndarray, depth_fn: DepthFn, model_px: int) -> np.ndarray:
    """The model's depth for src (any size), back at src's size."""
    ph, pw = src.shape[:2]
    s = model_px / max(ph, pw)
    feed = rgb_resize(src, max(14, round(pw * s)), max(14, round(ph * s)))
    d = depth_fn(feed).astype(np.float32)
    return np.asarray(Image.fromarray(d).resize((pw, ph), Image.BICUBIC), np.float32)


def _unit(x: np.ndarray) -> np.ndarray:
    x = x - float(x.mean())
    sd = float(x.std())
    return (x / sd if sd > 1e-8 else x * 0).astype(np.float32)


def learned_height(rgb: np.ndarray, depth_fn: DepthFn, wrap: bool = True, detail_sigma_frac: float = 1 / 8,
                   model_px: int = 518) -> np.ndarray:
    """Zero-mean, unit-spread height from the depth model, at the image's size.

    A depth model shown a flat texture imagines a bowl or a tilt centred on its view. One pass,
    made periodic, turns that bowl into a ridge along the tile border (measured on FE3H cobbles:
    stored height about 0.82 at the border against 0.34 on average), a visible line at every tile
    edge. With wrap, the model sees the wrap-padded texture four times, shifted by half a tile in
    x, y and both; each pass loses a cubic and is weighted sin^2 / cos^2 per axis around its own
    view centre. The weights sum to 1, so the blend is seamless and no pass is used near the edge
    of what it saw."""
    h, w = rgb.shape[:2]
    if not wrap:
        d = _unit(remove_poly(_depth_at(rgb, depth_fn, model_px)))
    else:
        p = max(4, min(h, w) // 4)
        ax = np.sin(np.pi * (np.arange(w) + 0.5) / w) ** 2
        ay = np.sin(np.pi * (np.arange(h) + 0.5) / h) ** 2
        wgt = (ay[:, None] * ax[None, :]).astype(np.float32)
        d = np.zeros((h, w), np.float32)
        for sy in (0, h // 2):
            for sx in (0, w // 2):
                src = np.pad(np.roll(rgb, (sy, sx), (0, 1)), ((p, p), (p, p), (0, 0)), mode='wrap')
                dp = _depth_at(src, depth_fn, model_px)[p:p + h, p:p + w]
                d += np.roll(wgt * _unit(remove_poly(dp)), (-sy, -sx), (0, 1))
    sigma = max(2.0, detail_sigma_frac * min(h, w))
    d = d - pbr.gaussian_wrap(d, sigma)
    return _unit(d)


def rgb_resize(rgb: np.ndarray, w: int, h: int) -> np.ndarray:
    return np.stack([np.asarray(Image.fromarray(np.ascontiguousarray(rgb[..., c], np.float32)).resize((w, h), Image.LANCZOS))
                     for c in range(3)], -1).astype(np.float32)


def synthesize(albedo_srgb: np.ndarray, depth_fn: DepthFn, strength: float = 2.0, flip_y: bool = False,
               px_scale: float = 1.0, rough_base: float = 0.78, mix: float = 0.7, height: bool = False):
    """Same outputs as pbr.synthesize (height=True adds the 0..HEIGHT_MAX height for the normal map's
    alpha), with height = mix * learned + (1 - mix) * luminance detail."""
    rgb = albedo_srgb[..., :3]
    hl = learned_height(rgb, depth_fn)
    hd = pbr.height_from_albedo(rgb)
    hgt = mix * hl + (1 - mix) * hd
    hgt /= max(float(hgt.std()), 1e-6)
    n = pbr.normal_from_height(hgt, strength, flip_y=flip_y, px_scale=px_scale)
    out = (n * 0.5 + 0.5, pbr.roughness_from(hgt, rgb, base=rough_base, px_scale=px_scale))
    return (*out, pbr.height_unorm(hgt, px_scale)) if height else out
