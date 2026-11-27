"""Synthetic textures standing in for a texture dump. Nothing here comes from a game: every image is
drawn procedurally, then named the way the dumper names real ones ({xxHash64 of RGBA8 bytes}.png)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common import pixel_hash  # noqa: E402


def ui_glyphs(size=64, text='Ab'):
    im = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    try:
        font = ImageFont.load_default(size=int(size * 0.6))
    except TypeError:
        font = ImageFont.load_default()
    d.text((size * 0.08, size * 0.1), text, fill=(255, 255, 255, 255), font=font)
    a = np.asarray(im).copy()
    a[..., 3] = np.where(a[..., 3] > 127, 255, 0)  # hard cutout, like a font atlas
    a[..., :3] = 255
    return a


def ui_icon(size=48):
    yy, xx = np.mgrid[0:size, 0:size]
    r = np.hypot(xx - size / 2 + 0.5, yy - size / 2 + 0.5)
    a = np.zeros((size, size, 4), np.uint8)
    inside = r < size * 0.4
    a[inside] = (230, 190, 60, 255)
    a[(r >= size * 0.33) & inside] = (90, 60, 20, 255)
    return a


def anime_char(w=96, h=128):
    """Flat cel-shaded shapes with dark outlines: few colors, high saturation, does not tile."""
    im = Image.new('RGBA', (w, h), (245, 220, 200, 255))
    d = ImageDraw.Draw(im)
    d.ellipse([w * .15, h * .1, w * .85, h * .6], fill=(250, 214, 190, 255), outline=(40, 20, 20, 255), width=2)
    d.polygon([(w * .1, h * .25), (w * .5, 0), (w * .9, h * .25), (w * .8, h * .12)], fill=(200, 40, 60, 255))
    d.ellipse([w * .3, h * .3, w * .42, h * .42], fill=(40, 110, 220, 255), outline=(20, 20, 40, 255), width=2)
    d.ellipse([w * .58, h * .3, w * .7, h * .42], fill=(40, 110, 220, 255), outline=(20, 20, 40, 255), width=2)
    d.rectangle([w * .2, h * .65, w * .8, h], fill=(30, 50, 140, 255), outline=(10, 10, 30, 255), width=2)
    d.polygon([(w * .5, h * .7), (w * .58, h * .82), (w * .5, h * .94), (w * .42, h * .82)], fill=(230, 200, 40, 255))
    return np.asarray(im).copy()


def cobble(size=64, seed=0):
    """A tiling stone texture: wrapped Voronoi cells with mortar and grain, muted palette."""
    rng = np.random.default_rng(seed)
    pts = rng.random((14, 2)) * size
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    d = np.full((size, size, 2), 1e9, np.float32)
    shade = np.zeros((size, size), np.float32)
    tones = rng.uniform(0.75, 1.0, len(pts))
    for i, (px, py) in enumerate(pts):
        dx = np.abs(xx - px)
        dx = np.minimum(dx, size - dx)
        dy = np.abs(yy - py)
        dy = np.minimum(dy, size - dy)
        dist = np.hypot(dx, dy)
        closer = dist < d[..., 0]
        d[..., 1] = np.where(closer, d[..., 0], np.minimum(d[..., 1], dist))
        d[..., 0] = np.where(closer, dist, d[..., 0])
        shade = np.where(closer, tones[i], shade)
    edge = np.clip((d[..., 1] - d[..., 0]) / 3.0, 0, 1)
    grain = rng.random((size, size)).astype(np.float32) * 0.08
    v = (0.35 + 0.45 * shade * edge + grain)[..., None]
    base = np.array([0.62, 0.58, 0.52], np.float32)
    rgb = np.clip(v * base / 0.62, 0, 1)
    out = np.concatenate([rgb, np.ones_like(rgb[..., :1])], -1)
    return (out * 255 + 0.5).astype(np.uint8)


def sky(w=128, h=64):
    t = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    top = np.array([0.25, 0.45, 0.85], np.float32)
    hor = np.array([0.80, 0.85, 0.92], np.float32)
    rgb = np.broadcast_to(top * (1 - t) + hor * t, (h, w, 3))
    out = np.concatenate([rgb, np.ones((h, w, 1), np.float32)], -1)
    return (out * 255 + 0.5).astype(np.uint8)


FIXTURES = {
    'UI_FONT': [ui_glyphs(64, 'Ab'), ui_glyphs(32, 'x'), ui_icon(48)],
    'ANIME_CHAR': [anime_char()],
    'ENV_PBR': [cobble(64, 0), cobble(32, 3)],
    'SKYBOX': [sky()],
}


def write_dump(folder: Path, extra: int = 0) -> dict[str, str]:
    """Write every fixture (plus `extra` noise textures) as {hash}.png. Returns hash -> class."""
    folder.mkdir(parents=True, exist_ok=True)
    truth = {}
    for cls, imgs in FIXTURES.items():
        for img in imgs:
            h = pixel_hash(img)
            Image.fromarray(img, 'RGBA').save(folder / f'{h}.png')
            truth[h] = cls
    rng = np.random.default_rng(42)
    for i in range(extra):
        img = cobble(16 + 8 * (i % 3), seed=100 + i)
        img[..., :3] = np.clip(img[..., :3].astype(int) + rng.integers(-5, 5, img[..., :3].shape), 0, 255)
        h = pixel_hash(img)
        Image.fromarray(img, 'RGBA').save(folder / f'{h}.png')
        truth[h] = 'ENV_PBR'
    return truth


@pytest.fixture
def dump(tmp_path):
    d = tmp_path / 'dump'
    return d, write_dump(d)
