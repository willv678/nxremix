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
decomposition), so tiling textures still give tiling maps. The low frequencies of depth (a camera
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


def learned_height(rgb: np.ndarray, depth_fn: DepthFn, wrap: bool = True, detail_sigma_frac: float = 1 / 8,
                   model_px: int = 518) -> np.ndarray:
    """Zero-mean, unit-spread height from the depth model, at the image's size."""
    h, w = rgb.shape[:2]
    p = max(4, min(h, w) // 4) if wrap else 0
    src = np.pad(rgb, ((p, p), (p, p), (0, 0)), mode='wrap') if p else rgb
    ph, pw = src.shape[:2]
    # Feed the model at about its training size: big textures down, small ones up.
    s = model_px / max(ph, pw)
    feed = rgb_resize(src, max(14, round(pw * s)), max(14, round(ph * s)))
    d = depth_fn(feed).astype(np.float32)
    d = np.asarray(Image.fromarray(d).resize((pw, ph), Image.BICUBIC), np.float32)
    if p:
        d = d[p:p + h, p:p + w]
    d = remove_plane(d)                    # the tilted ground plane a depth model sees in any photo
    if p:
        d = periodic_component(d)
    sigma = max(2.0, detail_sigma_frac * min(h, w))
    d = d - pbr.gaussian_wrap(d, sigma)
    sd = float(d.std())
    return (d / sd if sd > 1e-6 else d * 0).astype(np.float32)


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
