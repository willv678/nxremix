"""pbr_qa.py (data-map guard, seam and repetition scores, palette drift) and tools/import_hero.py.
Every image is drawn here or in conftest.py; nothing comes from a game or a generator."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'tools'))

import hero  # noqa: E402
import import_hero as ih  # noqa: E402
import ktx2  # noqa: E402
import pbr  # noqa: E402
import pbr_qa as qa  # noqa: E402
from common import pixel_hash  # noqa: E402
from conftest import anime_char, cobble, sky, ui_glyphs, ui_icon  # noqa: E402
from upscale import wrap_resize  # noqa: E402


def f32(u8):
    return u8.astype(np.float32) / 255


def u8(x):
    return (np.clip(x, 0, 1) * 255 + 0.5).astype(np.uint8)


def normal_map(size=64):
    n, _ = pbr.synthesize(f32(cobble(size, 1))[..., :3], strength=1.0)
    return u8(np.concatenate([n, np.ones_like(n[..., :1])], -1))


def packed_mask(size=64):
    """Red = one mask, green = another, blue unused: what a channel-packed data map looks like."""
    yy, xx = np.mgrid[0:size, 0:size]
    a = np.zeros((size, size, 4), np.uint8)
    a[..., 0] = np.where((xx // 8 + yy // 8) % 2, 255, 40)
    a[..., 1] = np.where(xx > size // 2, 255, 0)
    a[..., 3] = 255
    return a


def grey_mask(size=64):
    v = cobble(size, 2)[..., 1]
    return np.stack([v, v, v, np.full_like(v, 255)], -1)


def big_cobble(size=256, seed=7):
    """A tiling stone texture with enough texels to resize and watermark (conftest's is tiny)."""
    return np.clip(wrap_resize(f32(cobble(64, seed)[..., :3]), size, size, Image.BICUBIC), 0, 1).astype(np.float32)


def bleach(rgb, k=0.7):
    return np.clip(rgb * k + (1 - k) * 0.82, 0, 1).astype(np.float32)


def blur(rgb, sigma):
    return np.stack([pbr.gaussian_wrap(rgb[..., c], sigma) for c in range(3)], -1)


def add_sparkle(rgb, size_frac=0.047, margin_frac=0.031, alpha=0.6):
    """A white four-point sparkle in the bottom-right corner, drawn as an astroid polygon (not with
    the importer's own template). -> (image, box)."""
    h, w = rgb.shape[:2]
    d, m, ss = int(min(h, w) * size_frac), int(min(h, w) * margin_frac), 4
    im = Image.new('L', (d * ss, d * ss), 0)
    r = d * ss / 2
    ImageDraw.Draw(im).polygon([(r + r * np.cos(t) ** 3, r + r * np.sin(t) ** 3) for t in np.linspace(0, 2 * np.pi, 400)],
                               fill=255)
    a = np.asarray(im.resize((d, d), Image.LANCZOS), np.float32) / 255 * alpha
    out = rgb.copy()
    y0, x0 = h - m - d, w - m - d
    out[y0:y0 + d, x0:x0 + d] = out[y0:y0 + d, x0:x0 + d] * (1 - a[..., None]) + a[..., None]
    return out, (x0, y0, x0 + d, y0 + d)


# ---------------------------------------------------------------- colour

def test_lab_known_values_and_round_trip():
    lab = qa.srgb_to_lab(np.array([[[1, 1, 1], [0, 0, 0], [1, 0, 0]]], np.float32))
    assert np.allclose(lab[0, 0], [100, 0, 0], atol=0.05)
    assert np.allclose(lab[0, 1], [0, 0, 0], atol=0.05)
    assert np.allclose(lab[0, 2], [53.24, 80.09, 67.20], atol=0.1)          # sRGB red, D65
    rgb = f32(cobble(32, 0))[..., :3]
    assert np.abs(qa.lab_to_srgb(qa.srgb_to_lab(rgb)) - rgb).max() < 2e-3


def test_area_resize_averages_when_shrinking():
    x = np.zeros((8, 8), np.float32)
    x[::2] = 1.0
    assert np.allclose(qa.area_resize(x, 4, 4), 0.5)
    assert qa.area_resize(np.zeros((4, 4, 3), np.uint8), 8, 8).shape == (8, 8, 3)


# ---------------------------------------------------------------- data-map guard

@pytest.mark.parametrize('make, kind, verdict', [
    (normal_map, 'normal_map', 'block'),
    (packed_mask, 'packed_mask', 'block'),
    (grey_mask, 'grey_mask', 'block'),
    (lambda: np.full((32, 32, 4), (0, 255, 0, 255), np.uint8), 'flat', 'block'),
    (lambda: ui_glyphs(64, 'Ab'), 'font_atlas', 'block'),
    (lambda: ui_icon(48), 'alpha_cutout', 'review'),
    (lambda: cobble(64, 0), 'color', 'pass'),
    (anime_char, 'color', 'pass'),
    (sky, 'color', 'pass'),                       # blue dominant, but not unit vectors
])
def test_guard_kinds(make, kind, verdict):
    r = qa.data_map_guard(make())
    assert (r['kind'], r['verdict']) == (kind, verdict), r


def test_guard_soft_alpha_is_an_atlas_and_format_wins():
    a = cobble(64, 0).copy()
    yy, xx = np.mgrid[0:64, 0:64]
    a[..., 3] = np.clip((np.hypot(xx - 32, yy - 32) - 10) * 12, 0, 255).astype(np.uint8)   # soft-edged hole
    assert qa.data_map_guard(a)['kind'] == 'alpha_atlas'
    r = qa.data_map_guard(cobble(64, 0), {'metal_format': 142})          # BC5: the PNG is not the texture
    assert r['kind'] == 'data_format' and r['verdict'] == 'block'


def test_guard_neon_colour_is_packed_even_without_a_constant_channel():
    yy, xx = np.mgrid[0:64, 0:64]
    a = np.zeros((64, 64, 4), np.uint8)
    a[..., 0] = np.where(xx < 40, 255, 0)
    a[..., 1] = np.where(yy < 30, 255, 0)
    a[..., 2] = np.where((xx > 50) & (yy > 50), 200, 0)
    a[..., 3] = 255
    assert qa.data_map_guard(a)['kind'] == 'packed_mask'


def test_guard_dump_and_score(tmp_path):
    imgs = {'color': cobble(64, 0), 'normal': normal_map(), 'mask': packed_mask(), 'grey': grey_mask(),
            'char': anime_char(), 'font': ui_glyphs(64, 'Qr')}
    hs = {}
    for name, img in imgs.items():
        hs[name] = pixel_hash(img)
        Image.fromarray(img, 'RGBA').save(tmp_path / f'{hs[name]}.png')
    res = qa.guard_dump([tmp_path])
    assert len(res) == 6
    rules = {hs['color']: {'class': 'ENV_PBR'}, hs['normal']: {'class': 'ENV_PBR', 'skip': True},
             hs['mask']: {'class': 'ENV_PBR', 'skip': True}, hs['grey']: {'class': 'ENV_PBR', 'skip': True},
             hs['char']: {'class': 'ANIME_CHAR'}, hs['font']: {'class': 'UI_FONT'}}
    sc = qa.score_guard(res, rules)
    assert sc['all']['n'] == 6 and sc['all']['positives'] == 4
    assert sc['all']['block'] == {'tp': 4, 'fp': 0, 'fn': 0, 'tn': 2, 'precision': 1.0, 'recall': 1.0}
    assert sc['env_pbr']['n'] == 4 and sc['env_pbr']['block']['recall'] == 1.0
    # A wrong label shows up as a miss, by hash.
    rules[hs['color']]['skip'] = True
    assert qa.score_guard(res, rules)['env_pbr']['missed'] == [hs['color']]
    assert qa.main(['guard', str(tmp_path)]) == 0


# ---------------------------------------------------------------- seam and repetition

def test_seam_passes_a_tiling_texture_wherever_the_edge_falls():
    c = big_cobble(128)
    for shift in ((0, 0), (17, 31), (64, 5), (100, 90)):
        s = qa.seam_score(np.roll(c, shift, (0, 1)))
        assert s['pass'] and s['ratio'] < qa.GATES['seam_ratio'], (shift, s)


def test_seam_names_the_axis_that_breaks():
    c = big_cobble(128)
    ramp = np.linspace(-0.2, 0.2, 128, dtype=np.float32)[None, :, None]
    s = qa.seam_score(np.clip(c + ramp, 0, 1))
    assert not s['pass'] and s['seam_axes'] == ['lr']
    assert s['lr_ratio'] > 2 * s['tb_ratio'] and s['lr_dE'] > qa.GATES['seam_dE']
    t = qa.seam_score(np.clip(c + ramp.transpose(1, 0, 2), 0, 1))
    assert t['seam_axes'] == ['tb']


def test_seam_limit_follows_the_stock():
    c = big_cobble(128)
    ramp = np.linspace(-0.2, 0.2, 128, dtype=np.float32)[None, :, None]
    broken = np.clip(c + ramp, 0, 1)
    stock_seam = qa.seam_score(broken)
    assert stock_seam['lr_ratio'] > qa.GATES['seam_stock_open']
    s = qa.seam_score(broken, stock_seam)             # a strip that never tiled sideways: not judged there
    assert s['lr_limit'] is None and s['pass']
    assert qa.seam_score(broken, qa.seam_score(c))['seam_axes'] == ['lr']


def test_repetition_finds_a_tile_made_of_copies():
    one = big_cobble(128, 7)
    rep = qa.repetition_score(np.tile(one[::2, ::2], (2, 2, 1)))
    assert rep['ac_peak'] > 0.9 and rep['ac_period'] in ([0.5, 0.0], [0.0, 0.5], [0.5, 0.5])
    rng = np.random.default_rng(3)
    noise = np.clip(0.5 + 0.1 * rng.standard_normal((128, 128, 3)), 0, 1).astype(np.float32)
    assert qa.repetition_score(noise)['ac_peak'] < 0.2


def test_repetition_is_resolution_independent_and_sees_a_blotch():
    c = big_cobble(256)
    a, b = qa.repetition_score(c), qa.repetition_score(np.kron(c, np.ones((2, 2, 1), np.float32)))
    assert abs(a['macro_dE'] - b['macro_dE']) < 0.05
    yy, xx = np.mgrid[0:256, 0:256]
    blotch = np.exp(-((xx - 70) ** 2 + (yy - 180) ** 2) / (2 * 40.0 ** 2)).astype(np.float32)[..., None]
    stained = np.clip(c * (1 - 0.85 * blotch), 0, 1)
    assert qa.repetition_score(stained)['macro_dE'] > a['macro_dE'] + 2
    g = qa.tiling_gate(stained, c)
    assert not g['pass'] and any('mid-distance repeat' in f for f in g['fails'])
    assert qa.tiling_gate(c, c)['pass']


def test_tiling_gate_notes_a_self_repeating_stock():
    one = big_cobble(128, 7)
    tiled = np.tile(one[::2, ::2], (2, 2, 1))
    g = qa.tiling_gate(tiled, tiled)
    assert g['pass'] and any('repeats inside itself' in n for n in g['notes'])
    assert not qa.tiling_gate(tiled)['pass'] or qa.GATES['ac_peak'] >= g['repetition']['ac_peak']
    assert not qa.tiling_gate(tiled, one)['pass']         # more periodic than the stock it replaces


# ---------------------------------------------------------------- palette drift

def test_drift_identity_passes():
    c = big_cobble(128)
    d = qa.palette_drift(c, c)
    assert d['pass'] and d['dE'] == 0 and d['contrast_ratio'] == 1 and d['sharpness_ratio'] == 1
    up = np.asarray(Image.fromarray(u8(c)).resize((512, 512), Image.BICUBIC))     # an honest 4x upscale
    assert qa.palette_drift(up, u8(c))['pass']


@pytest.mark.parametrize('change, word', [
    (lambda c: bleach(c, 0.5), 'bleached'),
    (lambda c: np.clip(c * 0.6, 0, 1), 'darkened'),
    (lambda c: np.clip(c * np.array([1.25, 1.0, 0.75], np.float32), 0, 1), 'colour cast'),
    (lambda c: blur(c, 2.5), 'over-smoothed'),
    (lambda c: np.clip((c - c.mean()) * 0.5 + c.mean(), 0, 1), 'flat'),
    (lambda c: np.clip((c - c.mean()) * 2.2 + c.mean(), 0, 1), 'harsh'),
])
def test_drift_names_the_failure(change, word):
    c = big_cobble(128)
    d = qa.palette_drift(change(c), c)
    assert not d['pass'] and any(f.startswith(word) for f in d['fails']), d['fails']


def test_drift_lifted_shadows_with_the_mean_in_range():
    c = big_cobble(128)
    lum = c.mean(-1, keepdims=True)
    lifted = np.clip(c + 0.2 * np.clip(0.6 - lum, 0, 1) / 0.6, 0, 1)       # only the dark joints move
    d = qa.palette_drift(lifted, c)
    assert abs(d['dL']) < qa.GATES['dL'] and d['shadow_shift'] > qa.GATES['tone_shift']
    assert any(f.startswith('lifted shadows') for f in d['fails'])


def test_drift_ignores_texels_the_stock_hides():
    stock = np.concatenate([big_cobble(128), np.ones((128, 128, 1), np.float32)], -1)
    stock[:, :40, 3] = 0
    stock[:, :40, :3] = 0                      # black under transparent texels, as cutouts ship
    cand = stock[..., :3].copy()
    cand[:, :40] = 1                           # the candidate may put anything there
    assert qa.palette_drift(cand, stock)['pass']


def test_check_modes_and_guard():
    c = big_cobble(128)
    ramp = np.linspace(-0.2, 0.2, 128, dtype=np.float32)[None, :, None]
    seamed = np.clip(c + ramp, 0, 1)
    assert not qa.check(seamed, c, 'tiling')['pass']
    r = qa.check(seamed, c, 'prop')
    assert 'tiling' not in r and all('seam' not in f for f in r['fails'])
    assert qa.check(c, c, 'tiling')['pass']
    bad = qa.check(f32(normal_map(128))[..., :3], c, 'prop')
    assert not bad['pass'] and any('data map (normal_map)' in f for f in bad['fails'])
    stock_is_data = qa.check(c, normal_map(128), 'prop')
    assert any('stock texture is a data map' in f for f in stock_is_data['fails'])
    with pytest.raises(ValueError):
        qa.check(c, c, 'sprite')


def test_audit_reads_a_cache(tmp_path):
    dump, cache = tmp_path / 'dump', tmp_path / 'cache'
    dump.mkdir()
    good, pale = cobble(64, 0), cobble(64, 4)
    hg, hp = pixel_hash(good), pixel_hash(pale)
    for h, img in ((hg, good), (hp, pale)):
        Image.fromarray(img, 'RGBA').save(dump / f'{h}.png')
    ktx2.pack_texture(cache / f'{hg}_albedo.ktx2', f32(good), 'albedo', 'rgba8')
    faded = np.concatenate([bleach(f32(pale)[..., :3], 0.5), np.ones((64, 64, 1), np.float32)], -1)
    ktx2.pack_texture(cache / f'{hp}_albedo.ktx2', faded, 'albedo', 'rgba8')
    res = qa.audit(cache, [dump])
    assert res[hg]['pass'] and not res[hp]['pass']
    assert any(f.startswith('bleached') for f in res[hp]['fails'])
    assert list(qa.audit(cache, [dump], rules={hp: {'class': 'ENV_PBR', 'skip': True}})) == [hg]
    out = tmp_path / 'audit.json'
    assert qa.main(['audit', str(cache), str(dump), '--json', str(out)]) == 0
    assert set(json.loads(out.read_text())['textures']) == {hg, hp}


def test_json_output_refused_inside_the_repo(tmp_path):
    Image.fromarray(cobble(32, 0), 'RGBA').save(tmp_path / f'{pixel_hash(cobble(32, 0))}.png')
    with pytest.raises(SystemExit):
        qa.main(['guard', str(tmp_path), '--json', str(Path(qa.__file__).parent / 'guard.json')])


# ---------------------------------------------------------------- importer: pieces

def test_target_size_is_power_of_two_and_keeps_the_aspect():
    assert ih.target_size(512, 512, 2048, 2048) == (2048, 2048, 4)
    assert ih.target_size(512, 512, 1024, 1024) == (1024, 1024, 2)        # never above the input's resolution
    assert ih.target_size(1024, 512, 2816, 1536) == (2048, 1024, 2)       # wide stock stays 2:1
    assert ih.target_size(1024, 1024, 4096, 4096, 4, 2048) == (2048, 2048, 2)
    assert ih.target_size(512, 512, 300, 300) == (512, 512, 1)            # never below the stock
    w, h, _ = ih.target_size(500, 250, 4000, 2000)                        # an odd stock is rounded up
    assert (w & (w - 1), h & (h - 1)) == (0, 0) and w == 2 * h


def test_fit_crops_or_stretches():
    img = np.zeros((100, 200, 3), np.float32)
    img[:, 50:150] = 1.0
    cropped, info = ih.fit(img, 64, 64, 'crop')
    assert cropped.shape == (64, 64, 3) and cropped.mean() > 0.99 and info['aspect_mismatch'] == 1.0
    stretched, _ = ih.fit(img, 64, 64, 'stretch')
    assert 0.45 < stretched.mean() < 0.55


def test_trim_border_cuts_white_frames_only():
    c = big_cobble(128)
    framed = np.pad(c, ((6, 6), (6, 6), (0, 0)), constant_values=1.0)
    out, info = ih.trim_border(framed)
    assert out.shape == c.shape and info['trimmed'] == {'top': 6, 'bottom': 6, 'left': 6, 'right': 6}
    brown = np.pad(c, ((6, 6), (6, 6), (0, 0)), constant_values=0.4)      # a flat coloured frame may be the picture
    assert ih.trim_border(brown)[0].shape == brown.shape
    assert ih.trim_border(c)[1]['found'] is False


def test_watermark_found_located_and_removed():
    c = big_cobble(512)
    clean = ih.detect_watermark(c)
    assert not clean['found'] and clean['box'] is None
    marked, box = add_sparkle(c)
    d = ih.detect_watermark(marked)
    assert d['found'] and d['score'] > d['control'] + 0.15
    b = d['box']
    assert b[0] <= box[0] and b[1] <= box[1] and b[2] >= box[2] and b[3] >= box[3]
    assert (b[2] - b[0]) < 0.2 * 512                                       # a corner patch, not the picture
    fixed = ih.inpaint_patch(marked, b)
    assert not ih.detect_watermark(fixed)['found']
    ring = max(4, max(b[2] - b[0], b[3] - b[1]) // 3)
    keep = np.ones((512, 512), bool)
    keep[max(0, b[1] - ring):b[3] + ring, max(0, b[0] - ring):b[2] + ring] = False
    assert np.array_equal(fixed[keep], marked[keep])                       # nothing else was touched
    sl = (slice(box[1], box[3]), slice(box[0], box[2]))
    assert abs(float(fixed[sl].mean() - c[sl].mean())) < 0.25 * abs(float(marked[sl].mean() - c[sl].mean()))
    # A sparkle anywhere else is not the mark.
    assert not ih.detect_watermark(marked[::-1, ::-1])['found']


def test_watermark_crop_keeps_the_aspect():
    c = big_cobble(512)
    marked, box = add_sparkle(c)
    out = ih.crop_watermark(marked, ih.detect_watermark(marked)['box'])
    assert out.shape[0] == out.shape[1] and out.shape[0] <= box[1] and out.shape[0] > 0.8 * 512


def test_palette_lock_fixes_a_bleached_albedo_and_keeps_detail():
    stock = big_cobble(128)
    big = f32(np.asarray(Image.fromarray(u8(stock)).resize((512, 512), Image.BICUBIC)))
    pale = bleach(big, 0.8)
    assert not qa.palette_drift(pale, stock)['pass']
    locked = ih.palette_lock(pale, stock, 0.75)
    d = qa.palette_drift(locked, stock)
    assert d['pass'], d['fails']
    assert abs(d['dL']) < 2.5 and 0.85 < d['contrast_ratio'] < 1.15
    # A soft lock leaves a quarter of the drift: a heavily bleached image needs the full strength.
    heavy = bleach(big, 0.45)
    assert not qa.palette_drift(ih.palette_lock(heavy, stock, 0.75), stock)['pass']
    assert qa.palette_drift(ih.palette_lock(heavy, stock, 1.0), stock)['pass']

    def lap(x):
        L = x.mean(-1)
        return (np.roll(L, 1, 0) + np.roll(L, -1, 0) + np.roll(L, 1, 1) + np.roll(L, -1, 1) - 4 * L).ravel()
    assert np.corrcoef(lap(locked), lap(pale))[0, 1] > 0.98                # same edges, same signs
    half = qa.palette_drift(ih.palette_lock(pale, stock, 0.4), stock)
    assert abs(d['dL']) < abs(half['dL']) < abs(qa.palette_drift(pale, stock)['dL'])
    assert np.abs(ih.palette_lock(pale, stock, 0.0) - pale).max() < 0.01


def test_palette_lock_moves_a_colour_cast_back():
    stock = big_cobble(128)
    warm = np.clip(stock * np.array([1.08, 1.0, 0.86], np.float32), 0, 1)
    before, after = qa.palette_drift(warm, stock), qa.palette_drift(ih.palette_lock(warm, stock, 0.75), stock)
    assert before['dab'] > qa.GATES['dab'] and after['dab'] < 0.4 * before['dab'] and after['pass'], after['fails']


def test_make_seamless_and_single_axis():
    c = big_cobble(128)
    ramp = np.linspace(-0.2, 0.2, 128, dtype=np.float32)
    both = np.clip(c + ramp[None, :, None] + ramp[:, None, None], 0, 1)
    assert qa.seam_score(both)['seam_axes'] == ['lr', 'tb']
    fixed = ih.make_seamless(both)
    assert qa.seam_score(fixed)['pass']
    assert np.abs(fixed - both)[32:96, 32:96].mean() < 0.12                # the middle is the same picture
    side = ih.make_seamless(both, ['lr'])
    s = qa.seam_score(side)
    assert s['seam_axes'] == ['tb']                                        # top/bottom left as they were
    assert ih.make_seamless(both, []) is both


def test_prop_maps_do_not_wrap_and_carry_no_height():
    ramp = np.linspace(0.15, 0.85, 128, dtype=np.float32)
    rng = np.random.default_rng(0)
    board = np.clip(np.repeat(ramp[None, :, None], 128, 0).repeat(3, 2) + 0.02 * rng.standard_normal((128, 128, 3)), 0, 1)
    board = board.astype(np.float32)
    stock = np.concatenate([board[::4, ::4], np.ones((32, 32, 1), np.float32)], -1)
    albedo, normal, rough, info = ih.prop_maps(board, stock, 4, {})
    assert albedo.shape == (128, 128, 4) and normal.shape == (128, 128, 4) and rough.shape == (128, 128)
    assert float(normal[..., 3].min()) == pbr.HEIGHT_FLAT and info['height'] is False     # no parallax at all
    assert np.array_equal(albedo[..., :3], board)                                           # picture untouched
    # pbr.py alone wraps: the dark left edge and the bright right edge meet and make a ridge there.
    wrapped, _ = pbr.synthesize(board, strength=1.0, px_scale=4.0)
    edge = lambda n: float(np.abs(n[:, [0, 1, -2, -1], 0] - 0.5).mean())                    # noqa: E731
    mid = lambda n: float(np.abs(n[:, 40:88, 0] - 0.5).mean())                              # noqa: E731
    assert edge(wrapped) > 3 * mid(wrapped)
    assert edge(normal) < 1.5 * mid(normal) + 0.01
    n = normal[..., :3] * 2 - 1
    assert np.allclose(np.linalg.norm(n, axis=-1), 1, atol=1e-3)


def test_prop_maps_keep_the_stock_alpha():
    board = big_cobble(128)
    stock = np.concatenate([board[::4, ::4], np.ones((32, 32, 1), np.float32)], -1)
    stock[:8, :, 3] = 0
    albedo = ih.prop_maps(board, stock, 4, {})[0]
    assert float(albedo[:24, :, 3].max()) == 0 and float(albedo[40:, :, 3].min()) == 1


def test_tiling_maps_go_through_hero_and_tile():
    stock4 = f32(cobble(64, 0))
    big = np.clip(wrap_resize(stock4[..., :3], 256, 256, Image.BICUBIC), 0, 1).astype(np.float32)
    albedo, normal, rough, info = ih.tiling_maps(big, stock4, 4, {'relief': 0.5}, seed=1)
    assert info['route'] == 'hero.make_crafted' and info['micro'] > 0 and info['ao'] > 0
    assert albedo.shape == (256, 256, 4) and rough.shape == (256, 256)
    h = normal[..., 3]
    assert float(h.max()) <= pbr.HEIGHT_MAX + 1e-6 and float(h.min()) >= 0.45       # relief 0.5 halves the range
    for m in (albedo[..., :3], normal[..., :3], h, rough):
        assert hero.seam_ratio(m) < 2.0
    assert 0.3 < float(rough.min()) and float(rough.max()) < 1.0
    assert np.abs(albedo[..., :3] - big).mean() < 0.05                                # grain and AO are light
    flat = ih.tiling_maps(big, stock4, 4, {'height': False}, seed=1)[1]
    assert float(flat[..., 3].min()) == pbr.HEIGHT_FLAT


# ---------------------------------------------------------------- importer: end to end

@pytest.fixture
def scene(tmp_path):
    """A dump with one tiling stock texture (128 px) and one data map, and a raw 'generated' image for
    the first: 4x the size, bleached, white frame, sparkle in the corner."""
    dump = tmp_path / 'dump'
    dump.mkdir()
    stock = np.concatenate([u8(big_cobble(128)), np.full((128, 128, 1), 255, np.uint8)], -1)
    h = pixel_hash(stock)
    Image.fromarray(stock, 'RGBA').save(dump / f'{h}.png')
    nm = normal_map(64)
    hn = pixel_hash(nm)
    Image.fromarray(nm, 'RGBA').save(dump / f'{hn}.png')
    (dump / 'manifest.tsv').write_text('hash\twidth\theight\tlevels\tnvn_format\tmetal_format\tsrgb\n'
                                       f'{h}\t128\t128\t8\t0x42\t130\t0\n')
    gen = np.clip(wrap_resize(f32(stock[..., :3]), 512, 512, Image.BICUBIC), 0, 1).astype(np.float32)
    marked, _ = add_sparkle(bleach(gen))
    raw = np.pad(marked, ((5, 5), (5, 5), (0, 0)), constant_values=1.0)
    inbox = tmp_path / 'inbox'
    inbox.mkdir()
    Image.fromarray(u8(raw)).save(inbox / f'{h}_cobbles.png')
    Image.fromarray(u8(gen)).save(inbox / 'notes.png')                    # no hash in the name: ignored
    return {'dump': dump, 'inbox': inbox, 'hash': h, 'normal_hash': hn, 'gen': gen, 'tmp': tmp_path}


def run(scene, *extra, out='out'):
    out_dir = scene['tmp'] / out
    code = ih.main(['--input', str(scene['inbox']), '--hash', scene['hash'], '--dump-dir', str(scene['dump']),
                    '--out', str(out_dir), '--profile', 'rgba8', *extra])
    man = json.loads((out_dir / ih.MANIFEST).read_text()) if (out_dir / ih.MANIFEST).exists() else None
    return code, out_dir, man


def test_import_tiling_end_to_end(scene):
    code, out, man = run(scene, '--mode', 'tiling', '--match-palette')
    h = scene['hash']
    e = man['textures'][h]
    assert code == 0 and e['qa']['pass'], e['qa']['fails']
    assert e['out_size'] == [512, 512] and e['scale'] == 4 and e['srgb'] is False
    assert e['border']['trimmed'] == {'top': 5, 'bottom': 5, 'left': 5, 'right': 5}
    assert e['watermark']['found'] and e['watermark']['action'] == 'inpaint' and e['watermark']['still_found'] is False
    assert e['match_palette'] in ih.AUTO_LOCK[1:] and e['maps']['route'] == 'hero.make_crafted'   # 0.75 was too soft
    assert any('softest that passes' in s for s in e['steps'])
    assert e['qa']['drift']['pass'] and e['qa']['tiling']['seam']['pass']
    for role in ('albedo', 'normal', 'rough'):
        k = ktx2.read_ktx2(out / f'{h}_{role}.ktx2')
        assert (k.width, k.height) == (512, 512) and len(k.levels) == 10
        assert k.kv['NXRemix.source'] == h and k.kv['NXRemix.hero'] == 'import-tiling'
        assert Image.open(out / 'png' / f'{h}_{role}.png').size == (512, 512)
    kn = ktx2.read_ktx2(out / f'{h}_normal.ktx2')
    assert kn.kv['NXRemix.height'] == 'alpha' and ktx2.decode_level(kn, 0)[..., 3].min() < 250
    assert ktx2.read_ktx2(out / f'{h}_albedo.ktx2').fmt.vk == ktx2.format_for('rgba8', 'albedo', srgb=False).vk
    sheet = Image.open(out / 'qa' / f'{h}.png')
    assert sheet.size[0] == 5 * 360
    page = (out / 'qa' / 'index.html').read_text()
    assert h in page and 'PASS' in page and f'{h}.png' in page and 'watermark found' in page


def test_import_gate_fails_without_the_palette_lock(scene):
    code, out, man = run(scene, '--mode', 'tiling', '--no-ktx2')
    e = man['textures'][scene['hash']]
    assert code == 1 and not e['qa']['pass']
    assert any(f.startswith(('bleached', 'lifted shadows', 'flat')) for f in e['qa']['fails'])
    assert e['files'] == [] and not list(out.glob('*.ktx2'))
    assert (out / 'png' / f"{scene['hash']}_albedo.png").exists()          # written anyway, for the report
    assert 'FAIL' in (out / 'qa' / 'index.html').read_text()
    assert run(scene, '--mode', 'tiling', '--no-ktx2', '--no-gate', out='out2')[0] == 0


def test_import_prop_end_to_end(scene):
    code, out, man = run(scene, '--mode', 'prop', '--match-palette', '1.0', '--watermark', 'crop')
    h = scene['hash']
    e = man['textures'][h]
    assert code == 1                                                      # crop is refused for a prop: flagged
    assert e['watermark']['action'] == 'flag' and any('watermark' in f for f in e['qa']['fails'])
    code, out, man = run(scene, '--mode', 'prop', '--match-palette', '1.0', out='prop')
    e = man['textures'][h]
    assert code == 0 and e['mode'] == 'prop' and 'tiling' not in e['qa'] and e['match_palette'] == 1.0
    assert e['maps'] == {'route': 'pbr.py, mirror-padded', 'height': False, 'pad': 64}
    kn = ktx2.read_ktx2(out / f'{h}_normal.ktx2')
    assert kn.kv['NXRemix.height'] == 'none' and ktx2.decode_level(kn, 0)[..., 3].min() == 255


def test_import_single_file_and_refusals(scene, capsys):
    h, hn = scene['hash'], scene['normal_hash']
    one = scene['tmp'] / 'board.png'
    Image.fromarray(u8(scene['gen'])).save(one)
    args = ['--dump-dir', str(scene['dump']), '--profile', 'rgba8', '--no-ktx2', '--mode', 'tiling']
    with pytest.raises(SystemExit):                                        # no hash in the name, none given
        ih.main(['--input', str(one), '--out', str(scene['tmp'] / 'o1'), *args])
    assert ih.main(['--input', str(one), '--hash', h.upper(), '--out', str(scene['tmp'] / 'o1'), *args]) == 0
    # The stock texture is a normal map: refused before anything is written.
    assert ih.main(['--input', str(one), '--hash', hn, '--out', str(scene['tmp'] / 'o2'), *args]) == 1
    assert not (scene['tmp'] / 'o2').exists()
    assert 'data map (normal_map' in capsys.readouterr().err
    # A normal map handed in as the image: the gate says so.
    nm = scene['tmp'] / f'{h}_oops.png'
    Image.fromarray(normal_map(256)[..., :3]).save(nm)
    assert ih.main(['--input', str(nm), '--out', str(scene['tmp'] / 'o3'), *args]) == 1
    man = json.loads((scene['tmp'] / 'o3' / ih.MANIFEST).read_text())
    assert any('data map' in f for f in man['textures'][h]['qa']['fails'])
    with pytest.raises(SystemExit):                                        # output inside the repo
        ih.main(['--input', str(one), '--hash', h, '--out', str(Path(ih.__file__).parent / 'import_out'), *args])
    for bad in (['--hash', 'xyz'], ['--hash', h, '--match-palette', '1.5'], ['--hash', h, '--match-palette', 'lots']):
        with pytest.raises(SystemExit):
            ih.main(['--input', str(one), '--out', str(scene['tmp'] / 'o4'), *args, *bad])


def test_find_inputs_picks_hash_named_images(scene):
    got = ih.find_inputs(scene['inbox'], None)
    assert [h for h, _ in got] == [scene['hash']] and got[0][1].name.endswith('_cobbles.png')
    with pytest.raises(SystemExit):
        ih.find_inputs(scene['inbox'], '0' * 16)


# ---- the guard inside build_pbr_cache.build ------------------------------------------------------
def _guard_build(tmp_path, img, data_guard=True, **rule):
    import build_pbr_cache
    import classify_mlx
    d = tmp_path / 'dump'
    d.mkdir(parents=True, exist_ok=True)
    h = pixel_hash(img)
    Image.fromarray(img, 'RGBA').save(d / f'{h}.png')
    rules = tmp_path / 'r.yaml'
    rules.write_text(classify_mlx.dump_rules({h: {'class': 'ENV_PBR', 'source': 'manual', **rule}}, {}))
    out = tmp_path / 'c'
    res = build_pbr_cache.build(d, rules, out, profile='rgba8', scale=2, upscaler='lanczos', allow_repo=True,
                                data_guard=data_guard)
    return h, out, res


def test_build_leaves_a_data_map_ruled_env_pbr_alone(tmp_path):
    h, out, res = _guard_build(tmp_path, grey_mask())
    assert res['counts']['data_map'] == 1 and res['counts']['built'] == 0
    assert h not in res['textures'] and not list(out.glob(f'{h}_*.ktx2'))


def test_build_force_and_no_data_guard_build_it_anyway(tmp_path):
    h, out, res = _guard_build(tmp_path / 'a', grey_mask(), force=True)
    assert res['counts']['data_map'] == 0 and res['counts']['built'] == 1 and (out / f'{h}_normal.ktx2').is_file()
    h, out, res = _guard_build(tmp_path / 'b', grey_mask(), data_guard=False)
    assert res['counts']['data_map'] == 0 and res['counts']['built'] == 1 and (out / f'{h}_albedo.ktx2').is_file()


def test_build_guard_passes_a_colour_texture(tmp_path):
    h, out, res = _guard_build(tmp_path, cobble(64, 3))
    assert res['counts'] == {**res['counts'], 'data_map': 0, 'built': 1} and (out / f'{h}_rough.ktx2').is_file()


def test_the_three_fe3h_data_maps_are_skipped_in_the_recipe():
    """docs/assets_v2_handoff.md, section 1: ENV_PBR by rule, data by their pixels, built into pbr-cache-p5."""
    import classify_mlx
    rules = classify_mlx.load_rules(Path(__file__).resolve().parents[3] / 'recipes/fire-emblem-three-houses/texture_rules.yaml')
    for h in ('2809214b87e1a2b4', '89f89d1a0ec8334f', 'd19aacc8911c12b8'):
        assert rules[h]['class'] == 'ENV_PBR' and rules[h]['skip'] is True and rules[h]['source'] == 'manual', h
