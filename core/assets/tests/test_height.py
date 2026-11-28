"""Height in the normal map's alpha (for parallax occlusion mapping in env_pbr_sample.metal).

The contract the shader relies on: alpha >= 0.99 in the smallest (1x1) level means "no height map"
(a flat texture, a build with height off, and every normal map from before the channel). The gate
reads the smallest level, not the texel under the pixel, because ASTC and BC7 move single texels
of a busy height map by tens of levels (some decode to 255); the 1x1 level is an average and one
flat block, so it decodes cleanly. A real height stays at or below pbr.HEIGHT_MAX."""
import numpy as np
import pytest
from PIL import Image

import build_pbr_cache
import classify_mlx
import ktx2
import pbr
import pbr_learned
from common import pixel_hash, to_f32
from conftest import cobble, write_dump

GATE = 0.99 * 255            # NXR_POM_FLAT in env_pbr_sample.metal, in 8-bit levels
TOL = {'rgba8': 0, 'astc': 12, 'bc7': 20}       # worst texel of a smooth height field
MEAN_TOL = {'rgba8': 0.01, 'astc': 2.0, 'bc7': 3.0}


def smallest_level_alpha(k):
    return int(ktx2.decode_level(k, len(k.levels) - 1)[0, 0, 3])


def bump(n=64):
    yy, xx = np.mgrid[0:n, 0:n]
    return np.exp(-((xx - n / 2) ** 2 + (yy - n / 2) ** 2) / (n * 1.5)).astype(np.float32)


def normal_with_height(n=64):
    hgt = bump(n) - bump(n).mean()
    nm = pbr.normal_from_height(hgt, strength=4) * 0.5 + 0.5
    return pbr.with_height(nm, pbr.height_unorm(hgt))


def test_height_unorm_range_and_direction():
    h = pbr.height_unorm(bump() - bump().mean())
    assert h.dtype == np.float32 and h.shape == (64, 64)
    assert h.min() >= 0 and h.max() <= pbr.HEIGHT_MAX + 1e-6
    assert h.max() > 0.9 * pbr.HEIGHT_MAX and h.min() < 0.05         # the range is used
    assert h[32, 32] > h[32, 8] > h[2, 2] - 1e-6                      # the top of the bump is high
    assert pbr.HEIGHT_MAX < 0.99 < pbr.HEIGHT_FLAT                    # the gate sits between a full-height map and "none"


def test_flat_height_is_marked_no_height():
    assert (pbr.height_unorm(np.zeros((16, 16), np.float32)) == pbr.HEIGHT_FLAT).all()
    bad = np.zeros((8, 8), np.float32)
    bad[0, 0] = np.nan
    assert (pbr.height_unorm(bad) == pbr.HEIGHT_FLAT).all()
    flat = np.full((16, 16, 3), 0.5, np.float32)
    assert pbr.with_height(flat, None)[..., 3].min() == 1.0


def test_height_tiles():
    alb = to_f32(cobble(64))
    _, _, h = pbr.synthesize(alb, height=True)
    inner = np.abs(np.diff(h, axis=1)).mean()
    assert np.abs(h[:, 0] - h[:, -1]).mean() < 2.5 * inner
    assert np.abs(h[0] - h[-1]).mean() < 2.5 * np.abs(np.diff(h, axis=0)).mean()


def test_synthesize_keeps_its_two_value_form():
    alb = to_f32(cobble(32))
    assert len(pbr.synthesize(alb)) == 2 and len(pbr.synthesize(alb, height=True)) == 3
    depth = lambda rgb: rgb.mean(-1).astype(np.float32)               # noqa: E731
    assert len(pbr_learned.synthesize(alb, depth)) == 2
    n, r, h = pbr_learned.synthesize(alb, depth, height=True)
    assert h.shape == r.shape == n.shape[:2] and h.max() <= pbr.HEIGHT_MAX + 1e-6
    # Mortar (dark) sits lower than the stone faces (bright).
    _, _, hs = pbr.synthesize(alb, height=True)
    lum = alb[..., :3].mean(-1)
    assert hs[lum < np.percentile(lum, 20)].mean() < hs[lum > np.percentile(lum, 80)].mean()


@pytest.mark.parametrize('profile', ktx2.PROFILES)
def test_alpha_survives_every_normal_format(profile):
    img = normal_with_height(64)
    k = ktx2.read_ktx2(ktx2.pack_texture(None, img, 'normal', profile))
    assert k.fmt == ktx2.format_for(profile, 'normal') and k.fmt.channels == 4
    ref = (img * 255 + 0.5).astype(int)
    dec = ktx2.decode_level(k, 0).astype(int)
    err = np.abs(dec[..., 3] - ref[..., 3])
    assert err.max() <= TOL[profile], err.max()
    assert err.mean() <= MEAN_TOL[profile], err.mean()
    assert smallest_level_alpha(k) < GATE - 40                        # a real height map never reads as "flat"
    assert abs(smallest_level_alpha(k) - img[..., 3].mean() * 255) <= 3
    nerr = np.abs(dec[..., :3] - ref[..., :3])                        # the normal shares the block with the height
    assert nerr.max() <= {'rgba8': 0, 'astc': 16, 'bc7': 20}[profile], nerr.max()
    assert nerr.mean() <= MEAN_TOL[profile], nerr.mean()
    # Every smaller level holds the average height of the level above it.
    chain = ktx2.mip_chain(img, 'normal')
    for i in range(1, len(k.levels)):
        want = (np.clip(chain[i][..., 3], 0, 1) * 255 + 0.5).astype(int)
        got = ktx2.decode_level(k, i)[..., 3].astype(int)
        # Small levels of a bump are sharp, so single texels move more; the level as a whole must hold.
        assert np.abs(got - want).mean() <= 4 * MEAN_TOL[profile], i
        assert abs(got.mean() - want.mean()) <= 4 * MEAN_TOL[profile] + 1, i
        assert abs(chain[i][..., 3].mean() - img[..., 3].mean()) < 0.02


@pytest.mark.parametrize('profile', ktx2.PROFILES)
@pytest.mark.parametrize('size', [(64, 64), (37, 19), (1, 1)])
def test_three_channel_normal_stays_alpha_255(profile, size):
    """Backwards compatible: a normal map given without height packs exactly as it did, alpha 255 at
    every level, which the shader gates as flat."""
    w, h = size
    img = np.zeros((h, w, 3), np.float32)
    img[..., 0] = np.linspace(0.3, 0.7, w)[None]
    img[..., 1] = np.linspace(0.3, 0.7, h)[:, None]
    img[..., 2] = 0.9
    k = ktx2.read_ktx2(ktx2.pack_texture(None, img, 'normal', profile))
    for i in range(len(k.levels)):
        a = ktx2.decode_level(k, i)[..., 3]
        assert a.min() >= 253 and a.min() > GATE, (i, a.min())
    assert smallest_level_alpha(k) == 255
    four = np.concatenate([img, np.ones_like(img[..., :1])], -1)
    assert ktx2.pack_texture(None, four, 'normal', profile) == ktx2.pack_texture(None, img, 'normal', profile)


def make_rules(tmp_path, truth, **extra):
    rules = tmp_path / 'r.yaml'
    rules.write_text(classify_mlx.dump_rules({h: {'class': c, 'source': 'manual', **extra} for h, c in truth.items()}, {}))
    return rules


@pytest.mark.parametrize('profile', ktx2.PROFILES)
def test_build_packs_height_into_normal_alpha(tmp_path, profile):
    d = tmp_path / 'dump'
    truth = write_dump(d)
    out = tmp_path / 'c'
    res = build_pbr_cache.build(d, make_rules(tmp_path, truth), out, profile=profile, scale=2, upscaler='lanczos',
                                allow_repo=True)
    assert res['settings']['height'] is True and res['settings']['build'] == build_pbr_cache.BUILD_VERSION
    env = [h for h, c in truth.items() if c == 'ENV_PBR']
    assert env
    for h in env:
        k = ktx2.read_ktx2(out / f'{h}_normal.ktx2')
        assert k.kv['NXRemix.height'] == 'alpha' and res['textures'][h]['height'] is True
        a = ktx2.decode_level(k, 0)[..., 3].astype(int)
        assert a.std() > 10 and a.min() < 64
        assert smallest_level_alpha(k) < GATE - 40                    # the gate's level: clearly a height map
        n = ktx2.decode_level(k, 0)[..., :3].astype(np.float32) / 255 * 2 - 1
        assert (n[..., 2] > 0).all()
        rough = ktx2.read_ktx2(out / f'{h}_rough.ktx2')
        assert 'NXRemix.height' not in rough.kv
    assert all(res['textures'][h]['height'] is False for h, c in truth.items() if c != 'ENV_PBR')


def test_build_without_height_and_rule_opt_out(tmp_path):
    d = tmp_path / 'dump'
    truth = write_dump(d)
    env = sorted(h for h, c in truth.items() if c == 'ENV_PBR')
    kw = dict(profile='rgba8', scale=2, upscaler='lanczos', allow_repo=True)
    out = tmp_path / 'c'
    rules = make_rules(tmp_path, truth)
    first = build_pbr_cache.build(d, rules, out, **kw)
    assert first['counts']['built'] == len(truth)
    with_h = (out / f'{env[0]}_normal.ktx2').read_bytes()
    # --no-height is a build setting: everything rebuilds, and the normal's RGB is untouched.
    off = build_pbr_cache.build(d, rules, out, height=False, **kw)
    assert off['counts']['built'] == len(truth) and off['settings']['height'] is False
    for h in env:
        k = ktx2.read_ktx2(out / f'{h}_normal.ktx2')
        assert k.kv['NXRemix.height'] == 'none' and off['textures'][h]['height'] is False
        assert (ktx2.decode_level(k, 0)[..., 3] == 255).all()
    a = ktx2.decode_level(ktx2.read_ktx2(with_h), 0)
    b = ktx2.decode_level(ktx2.read_ktx2(out / f'{env[0]}_normal.ktx2'), 0)
    assert (a[..., :3] == b[..., :3]).all()
    # One texture opts out by rule; only it rebuilds.
    entries = classify_mlx.load_rules(rules)
    entries[env[0]]['height'] = False
    rules.write_text(classify_mlx.dump_rules(entries, {}))
    build_pbr_cache.build(d, rules, out, **kw)
    third = build_pbr_cache.build(d, rules, out, **kw)
    assert third['counts']['built'] == 0
    assert ktx2.read_ktx2(out / f'{env[0]}_normal.ktx2').kv['NXRemix.height'] == 'none'
    assert ktx2.read_ktx2(out / f'{env[1]}_normal.ktx2').kv['NXRemix.height'] == 'alpha'


def test_texture_with_no_relief_gets_no_height(tmp_path):
    d = tmp_path / 'dump'
    d.mkdir()
    img = np.zeros((16, 16, 4), np.uint8)
    img[...] = (120, 110, 100, 255)
    h = pixel_hash(img)
    Image.fromarray(img, 'RGBA').save(d / f'{h}.png')
    out = tmp_path / 'c'
    # one flat colour: the data-map guard would leave it alone (test_pbr_qa_and_import.py); this test is about the height gate
    res = build_pbr_cache.build(d, make_rules(tmp_path, {h: 'ENV_PBR'}), out, profile='astc', scale=2,
                                upscaler='lanczos', allow_repo=True, data_guard=False)
    k = ktx2.read_ktx2(out / f'{h}_normal.ktx2')
    assert k.kv['NXRemix.height'] == 'none' and res['textures'][h]['height'] is False
    assert ktx2.decode_level(k, 0)[..., 3].min() > GATE and smallest_level_alpha(k) == 255
