import numpy as np
import pytest

import pbr
import upscale
from common import to_f32
from conftest import anime_char, cobble, sky, ui_glyphs, ui_icon
from ktx2 import box_down


def lock_error(up, src):
    h, w = src.shape[:2]
    return np.abs(box_down(up, w, h) - src).max()


@pytest.mark.parametrize('cls,img', [('ANIME_CHAR', anime_char()), ('ENV_PBR', cobble(64)), ('SKYBOX', sky())])
def test_locked_to_source(cls, img):
    src = to_f32(img)
    up = upscale.Upscaler('lanczos').run(cls, src, 4)
    assert up.shape == (src.shape[0] * 4, src.shape[1] * 4, 4)
    assert lock_error(up[..., :3], src[..., :3]) < 3 / 255


def test_ui_alpha_stays_hard_and_exact():
    src = to_f32(ui_glyphs(64))
    up = upscale.upscale_ui(src, 4)
    a, sa = up[..., 3], src[..., 3]
    # Mostly binary in, mostly binary out: few in-between alpha values appear.
    assert ((a > 0.02) & (a < 0.98)).mean() < 0.06
    # Far from any edge, clear stays exactly clear and solid exactly solid.
    assert a[:8, :8].max() == 0.0
    assert abs(box_down(a[..., None], 64, 64)[..., 0] - sa).mean() < 0.02
    # Glyph color is white everywhere it is visible: no dark fringe from transparent black.
    assert up[..., :3][a > 0.1].min() > 0.95


def test_ui_soft_alpha_kept_soft():
    src = to_f32(ui_icon(48))
    yy, xx = np.mgrid[0:48, 0:48]
    src[..., 3] = np.clip(1 - np.hypot(xx - 24, yy - 24) / 24, 0, 1)   # a soft glow
    up = upscale.upscale_ui(src, 4)
    a = up[..., 3]
    assert ((a > 0.05) & (a < 0.95)).mean() > 0.3


def test_env_tiles_after_upscale():
    src = to_f32(cobble(64))
    up = upscale.Upscaler('lanczos').run('ENV_PBR', src, 4)[..., :3]
    inner = np.abs(np.diff(up, axis=1)).mean()
    seam = np.abs(up[:, 0] - up[:, -1]).mean()
    assert seam < 2.5 * inner


def test_hist_match_moves_palette_to_reference():
    rng = np.random.default_rng(0)
    ref = rng.uniform(0.2, 0.5, (32, 32, 3)).astype(np.float32)
    img = rng.uniform(0.0, 1.0, (64, 64, 3)).astype(np.float32)
    out = upscale.hist_match(img, ref)
    for c in range(3):
        assert abs(np.percentile(out[..., c], 10) - np.percentile(ref[..., c], 10)) < 0.01
        assert abs(np.percentile(out[..., c], 90) - np.percentile(ref[..., c], 90)) < 0.01
    # Order preserved: brighter in stays brighter out.
    assert np.corrcoef(img[..., 0].ravel(), out[..., 0].ravel())[0, 1] > 0.99


def test_normal_points_away_from_a_bump():
    n = 64
    yy, xx = np.mgrid[0:n, 0:n]
    hgt = np.exp(-((xx - 32) ** 2 + (yy - 32) ** 2) / 50.0).astype(np.float32)
    nm = pbr.normal_from_height(hgt, strength=4, scales=(0.0,))
    assert nm[32, 38, 0] > 0.05      # right of the peak faces right
    assert nm[32, 26, 0] < -0.05     # left faces left
    assert nm[26, 32, 1] > 0.05      # above the peak (smaller row) faces up: OpenGL +Y
    assert nm[38, 32, 1] < -0.05
    assert np.allclose(np.linalg.norm(nm, axis=-1), 1, atol=1e-5)
    flipped = pbr.normal_from_height(hgt, strength=4, scales=(0.0,), flip_y=True)
    assert np.allclose(flipped[..., 1], -nm[..., 1])


def test_synthesize_ranges_and_tiling():
    alb = to_f32(cobble(64))
    up = upscale.Upscaler('lanczos').run('ENV_PBR', alb, 2)
    nrm, rough = pbr.synthesize(up, px_scale=2)
    assert nrm.shape == up.shape[:2] + (3,) and rough.shape == up.shape[:2]
    assert 0 <= nrm.min() and nrm.max() <= 1 and (nrm[..., 2] > 0.5).all()   # all face outward
    assert 0.35 <= rough.min() and rough.max() <= 0.97 and rough.std() > 0.01
    # Wrap filtering: the seam column pair is no worse than an ordinary neighbour pair.
    inner = np.abs(np.diff(nrm, axis=1)).mean()
    assert np.abs(nrm[:, 0] - nrm[:, -1]).mean() < 2.5 * inner
    # Mortar (dark) is rougher than stone faces (bright).
    lum = up[..., :3].mean(-1)
    assert rough[lum < np.percentile(lum, 20)].mean() > rough[lum > np.percentile(lum, 80)].mean()
