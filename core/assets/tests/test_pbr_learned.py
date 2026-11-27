"""Learned PBR mode: the plumbing with a stand-in depth function (no model, no network), the
fallback to sobel, and the real model only if it is already cached."""
import numpy as np
import pytest

import build_pbr_cache
import classify_mlx
import ktx2
import pbr_learned
from common import to_f32
from conftest import cobble, write_dump


def bumps_depth(rgb):
    """A stand-in depth model: brighter is nearer, plus a tilt like a real model imagines over a photo."""
    lum = rgb.mean(-1)
    h, w = lum.shape
    return (lum + np.linspace(0, 10, h)[:, None]).astype(np.float32)


def test_periodic_component_tiles_and_keeps_detail():
    rng = np.random.default_rng(0)
    yy, xx = np.mgrid[0:64, 0:80]
    u = (xx / 80.0 + yy / 64.0 + 0.1 * rng.random((64, 80))).astype(np.float32)   # a ramp: does not tile
    p = pbr_learned.periodic_component(u)
    inner = np.abs(np.diff(p, axis=1)).mean()
    assert np.abs(p[:, 0] - p[:, -1]).mean() < 2 * inner
    assert np.abs(p[0, :] - p[-1, :]).mean() < 2 * np.abs(np.diff(p, axis=0)).mean()
    # The fine detail survives: high-pass of input and output agree.
    hp = lambda a: a - np.roll(a, 1, 1)  # noqa: E731
    assert np.corrcoef(hp(u)[:, 1:-1].ravel(), hp(p)[:, 1:-1].ravel())[0, 1] > 0.95


def test_learned_height_shape_tiling_and_tilt_removed():
    alb = to_f32(cobble(64))[..., :3]
    seen = {}

    def spy(rgb):
        seen['shape'] = rgb.shape
        return bumps_depth(rgb)
    hgt = pbr_learned.learned_height(alb, spy)
    assert hgt.shape == (64, 64) and abs(hgt.std() - 1) < 1e-3
    assert max(seen['shape'][:2]) == 518                      # fed at the model's working size
    # The imagined tilt (a strong top-to-bottom ramp) is gone: the result matches the same depth
    # without the ramp.
    flat = pbr_learned.learned_height(alb, lambda rgb: rgb.mean(-1).astype(np.float32))
    assert np.abs(hgt - flat).max() < 0.05
    inner = np.abs(np.diff(hgt, axis=1)).mean()
    assert np.abs(hgt[:, 0] - hgt[:, -1]).mean() < 2.5 * inner


def test_learned_height_has_no_border_ridge():
    """A model that imagines a bowl over whatever it sees must not leave a ridge at the tile edge."""
    def bowl(rgb):
        h, w = rgb.shape[:2]
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        return (rgb.mean(-1) * 0.2 + ((xx / w - 0.5) ** 2 + (yy / h - 0.5) ** 2) * 4).astype(np.float32)
    alb = to_f32(cobble(96, seed=2))[..., :3]
    hgt = pbr_learned.learned_height(alb, bowl)
    border = np.concatenate([hgt[:3].ravel(), hgt[-3:].ravel(), hgt[:, :3].ravel(), hgt[:, -3:].ravel()])
    assert abs(float(border.mean())) < 0.35          # was 1.86 with the single-pass version
    inner = np.abs(np.diff(hgt, axis=1)).mean()
    assert np.abs(hgt[:, 0] - hgt[:, -1]).mean() < 2.5 * inner


def test_learned_synthesize_outputs():
    alb = to_f32(cobble(64))
    n, r = pbr_learned.synthesize(alb, bumps_depth, px_scale=1)
    assert n.shape == (64, 64, 3) and r.shape == (64, 64)
    v = n * 2 - 1
    assert np.allclose(np.linalg.norm(v, axis=-1), 1, atol=1e-4) and (v[..., 2] > 0).all()
    assert 0.35 <= r.min() and r.max() <= 0.97


def test_build_learned_with_injected_model(tmp_path):
    d = tmp_path / 'dump'
    truth = write_dump(d)
    rules = tmp_path / 'r.yaml'
    rules.write_text(classify_mlx.dump_rules({h: {'class': c, 'source': 'vlm'} for h, c in truth.items()}, {}))
    out = tmp_path / 'c'
    res = build_pbr_cache.build(d, rules, out, profile='rgba8', scale=2, upscaler='lanczos', allow_repo=True,
                                pbr_mode='learned', depth_fn=bumps_depth)
    env = [h for h, c in truth.items() if c == 'ENV_PBR']
    assert all(res['textures'][h]['pbr'] == 'learned' for h in env)
    for h in env:
        assert ktx2.read_ktx2(out / f'{h}_normal.ktx2').kv['NXRemix.pbr'] == 'learned'


def test_learned_falls_back_to_sobel(tmp_path, monkeypatch):
    monkeypatch.setenv('HF_HUB_OFFLINE', '1')
    monkeypatch.setattr(pbr_learned, 'MODEL_ID', 'nxremix-test/definitely-not-a-model')
    d = tmp_path / 'dump'
    truth = write_dump(d)
    rules = tmp_path / 'r.yaml'
    rules.write_text(classify_mlx.dump_rules({h: {'class': c, 'source': 'vlm'} for h, c in truth.items()}, {}))
    res = build_pbr_cache.build(d, rules, tmp_path / 'c', profile='rgba8', scale=2, upscaler='lanczos',
                                allow_repo=True, pbr_mode='learned')
    env = [h for h, c in truth.items() if c == 'ENV_PBR']
    assert env and all(res['textures'][h]['pbr'] == 'sobel' for h in env)


@pytest.mark.skipif(not pbr_learned.is_cached(), reason='Depth Anything V2 Small not cached')
def test_real_model_on_cpu():
    est = pbr_learned.DepthAnything(device='cpu')
    alb = to_f32(cobble(64))
    n, r = pbr_learned.synthesize(alb, est)
    assert n.shape == (64, 64, 3) and np.isfinite(n).all() and r.std() > 0.005
