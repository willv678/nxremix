"""Real-ESRGAN (RRDBNet) on PyTorch MPS, with tiled inference and wrap-aware padding.

The network is defined here (the published RRDBNet layout, so the official BSD-3 weights load by key)
to avoid the basicsr / realesrgan packages and their pinned dependencies. Weights download once into
~/.cache/nxremix/models (or $NXREMIX_MODELS) and are then used offline.

ESRGAN is a GAN upscaler, not a diffusion model: it sharpens and restores detail but does not invent
new content, which is why it is the upscaler for character art. Every result is still locked back to
the source afterwards (upscale.back_project).
"""
from __future__ import annotations

import os
import urllib.request
from pathlib import Path

import numpy as np

MODELS = {
    # name: (file, url, num_block)
    'x4plus': ('RealESRGAN_x4plus.pth',
               'https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth', 23),
    'x4plus_anime_6B': ('RealESRGAN_x4plus_anime_6B.pth',
                        'https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth', 6),
}
NET_SCALE = 4


def models_dir() -> Path:
    return Path(os.environ.get('NXREMIX_MODELS', Path.home() / '.cache/nxremix/models'))


def weights_path(name: str) -> Path:
    return models_dir() / MODELS[name][0]


def have_weights(name: str) -> bool:
    return weights_path(name).is_file()


def download(name: str) -> Path:
    file, url, _ = MODELS[name]
    dst = weights_path(name)
    if dst.is_file():
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix('.part')
    print(f'downloading {file} from {url}', flush=True)
    with urllib.request.urlopen(url) as r, open(tmp, 'wb') as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    os.replace(tmp, dst)
    return dst


def _torch():
    import torch
    return torch


def build_rrdbnet(num_block: int = 23, num_feat: int = 64, num_grow: int = 32):
    torch = _torch()
    nn, F = torch.nn, torch.nn.functional

    class RDB(nn.Module):
        def __init__(self):
            super().__init__()
            self.conv1 = nn.Conv2d(num_feat, num_grow, 3, 1, 1)
            self.conv2 = nn.Conv2d(num_feat + num_grow, num_grow, 3, 1, 1)
            self.conv3 = nn.Conv2d(num_feat + 2 * num_grow, num_grow, 3, 1, 1)
            self.conv4 = nn.Conv2d(num_feat + 3 * num_grow, num_grow, 3, 1, 1)
            self.conv5 = nn.Conv2d(num_feat + 4 * num_grow, num_feat, 3, 1, 1)

        def forward(self, x):
            lr = lambda t: F.leaky_relu(t, 0.2)  # noqa: E731
            x1 = lr(self.conv1(x))
            x2 = lr(self.conv2(torch.cat((x, x1), 1)))
            x3 = lr(self.conv3(torch.cat((x, x1, x2), 1)))
            x4 = lr(self.conv4(torch.cat((x, x1, x2, x3), 1)))
            x5 = self.conv5(torch.cat((x, x1, x2, x3, x4), 1))
            return x5 * 0.2 + x

    class RRDB(nn.Module):
        def __init__(self):
            super().__init__()
            self.rdb1, self.rdb2, self.rdb3 = RDB(), RDB(), RDB()

        def forward(self, x):
            return self.rdb3(self.rdb2(self.rdb1(x))) * 0.2 + x

    class RRDBNet(nn.Module):
        def __init__(self):
            super().__init__()
            self.conv_first = nn.Conv2d(3, num_feat, 3, 1, 1)
            self.body = nn.Sequential(*[RRDB() for _ in range(num_block)])
            self.conv_body = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
            self.conv_up1 = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
            self.conv_up2 = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
            self.conv_hr = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
            self.conv_last = nn.Conv2d(num_feat, 3, 3, 1, 1)

        def forward(self, x):
            lr = lambda t: F.leaky_relu(t, 0.2)  # noqa: E731
            feat = self.conv_first(x)
            feat = feat + self.conv_body(self.body(feat))
            feat = lr(self.conv_up1(F.interpolate(feat, scale_factor=2, mode='nearest')))
            feat = lr(self.conv_up2(F.interpolate(feat, scale_factor=2, mode='nearest')))
            return self.conv_last(lr(self.conv_hr(feat)))

    return RRDBNet()


def pick_device(want: str = 'auto') -> str:
    torch = _torch()
    if want == 'auto':
        return 'mps' if torch.backends.mps.is_available() else 'cpu'
    return want


def load_state(net, state: dict):
    for k in ('params_ema', 'params'):
        if k in state and isinstance(state[k], dict):
            state = state[k]
            break
    net.load_state_dict(state, strict=True)
    return net


_LOADED: dict = {}


def load_model(name: str, device: str = 'auto', allow_download: bool = False):
    torch = _torch()
    device = pick_device(device)
    key = (name, device)
    if key not in _LOADED:
        path = download(name) if allow_download else weights_path(name)
        if not path.is_file():
            raise FileNotFoundError(f'{path} missing; run with --download once to fetch {MODELS[name][0]}')
        net = build_rrdbnet(MODELS[name][2])
        load_state(net, torch.load(path, map_location='cpu', weights_only=True))
        _LOADED[key] = net.eval().to(device)
    return _LOADED[key], device


def run_tiled(net, rgb: np.ndarray, device: str = 'cpu', tile: int = 192, overlap: int = 16,
              wrap: bool = False) -> np.ndarray:
    """4x upscale of an HxWx3 float image in [0, 1], in tiles so big textures fit in memory.

    Each tile carries `overlap` source pixels of context on every side, and only its centre is kept,
    so seams do not show. With wrap=True the context at the image border comes from the opposite
    edge, so a tiling texture still tiles after upscaling.
    """
    torch = _torch()
    h, w = rgb.shape[:2]
    p = overlap
    padded = np.pad(rgb, ((p, p), (p, p), (0, 0)), mode='wrap' if wrap else 'reflect' if min(h, w) > p else 'edge')
    out = np.zeros((h * NET_SCALE, w * NET_SCALE, 3), np.float32)
    s = NET_SCALE
    with torch.no_grad():
        for y0 in range(0, h, tile):
            for x0 in range(0, w, tile):
                y1, x1 = min(y0 + tile, h), min(x0 + tile, w)
                patch = padded[y0:y1 + 2 * p, x0:x1 + 2 * p]
                t = torch.from_numpy(np.ascontiguousarray(patch.transpose(2, 0, 1)))[None].to(device)
                r = net(t)[0].clamp(0, 1).float().cpu().numpy().transpose(1, 2, 0)
                out[y0 * s:y1 * s, x0 * s:x1 * s] = r[p * s:p * s + (y1 - y0) * s, p * s:p * s + (x1 - x0) * s]
    return out
