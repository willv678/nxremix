"""hero.py and lit_preview.py on synthetic textures: no game files, no network, no depth model.
Plain unittest (pytest collects it too)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import hero  # noqa: E402
import ktx2  # noqa: E402
import lit_preview as lp  # noqa: E402
import pbr  # noqa: E402
from common import pixel_hash, to_f32  # noqa: E402
from conftest import cobble  # noqa: E402
from test_contract import c_reader_accepts  # noqa: E402


def stand_in_depth(rgb):
    """A stand-in depth model: brighter is nearer, plus an imagined camera tilt."""
    lum = rgb.mean(-1)
    return (lum + np.linspace(0, 5, lum.shape[0])[:, None]).astype(np.float32)


def stripes(size, cycles, axis=1):
    """A tiling grey-brown texture of `cycles` soft stripes per tile."""
    t = np.arange(size, dtype=np.float32) / size
    s = 0.5 + 0.3 * np.sin(2 * np.pi * cycles * t)
    s = s[None, :] if axis == 1 else s[:, None]
    s = np.broadcast_to(s, (size, size))
    return np.stack([s * 0.9, s * 0.8, s * 0.6], -1).astype(np.float32)


class Helpers(unittest.TestCase):
    def test_seam_ratio_sees_seams(self):
        n = hero.periodic_noise((64, 64), 1.0, 4.0, 0)
        self.assertLess(hero.seam_ratio(n), 1.6)
        ramp = np.tile(np.linspace(0, 1, 64, dtype=np.float32), (64, 1))
        self.assertGreater(hero.seam_ratio(ramp), 20)

    def test_periodic_noise_is_band_limited_and_unit(self):
        n = hero.periodic_noise((128, 96), 1.0, 3.0, 7)
        self.assertAlmostEqual(float(n.std()), 1.0, places=3)
        self.assertAlmostEqual(float(n.mean()), 0.0, places=3)
        self.assertLess(hero.seam_ratio(n), 1.6)

    def test_tile_to_repeats_and_tiles(self):
        src = to_f32(cobble(32))[..., :3]
        out = hero.tile_to(src, 3, 48, 48)
        self.assertEqual(out.shape, (48, 48, 3))
        self.assertLess(hero.seam_ratio(out), 1.6)
        # Three repeats: shifting by a third of the tile gives the same image.
        self.assertLess(float(np.abs(out - np.roll(out, 16, 1)).mean()), 0.02)

    def test_feature_size_orders_scales(self):
        fine = hero.feature_size(stripes(256, 24).mean(-1))
        coarse = hero.feature_size(stripes(256, 6).mean(-1))
        self.assertAlmostEqual(coarse / fine, 4.0, delta=0.6)

    def test_learned_band_has_no_border_ridge(self):
        # A depth model that imagines a bowl over whatever it sees, plus the texture's brightness.
        def bowl(rgb):
            h, w = rgb.shape[:2]
            yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
            r2 = ((xx / w - 0.5) ** 2 + (yy / h - 0.5) ** 2) * 4
            return (rgb.mean(-1) * 0.2 + r2).astype(np.float32)
        rgb = to_f32(cobble(96, seed=2))[..., :3]
        hb = hero.learned_band(rgb, bowl)
        border = np.concatenate([hb[:3].ravel(), hb[-3:].ravel(), hb[:, :3].ravel(), hb[:, -3:].ravel()])
        self.assertLess(abs(float(border.mean())), 0.35)
        self.assertLess(hero.seam_ratio(hb), 1.8)

    def test_rotate_maps_turns_normals_with_the_image(self):
        yy, xx = np.mgrid[0:32, 0:32].astype(np.float32)
        hgt = np.sin(2 * np.pi * xx / 32) + 0.5 * np.cos(2 * np.pi * 2 * yy / 32)
        n = pbr.normal_from_height(hgt, 2.0)
        m = {'disp': hgt, 'nor_gl': n * 0.5 + 0.5, 'diff': np.zeros((32, 32, 3), np.float32)}
        for deg in (90, 180, 270):
            r = hero.rotate_maps(m, deg)
            want = pbr.normal_from_height(r['disp'], 2.0)
            got = r['nor_gl'] * 2 - 1
            self.assertLess(float(np.abs(got - want).max()), 1e-4, deg)


class Crafted(unittest.TestCase):
    def setUp(self):
        self.src = to_f32(cobble(64, seed=3))
        from upscale import Upscaler
        self.albedo0 = Upscaler('lanczos').run('ENV_PBR', self.src, 4)

    def test_outputs_tile_keep_palette_and_obey_contract(self):
        entry = {'micro': 1.0, 'ao': 0.3}
        alb, nrm, rough, info = hero.make_crafted(self.src, self.albedo0, 4, entry, stand_in_depth, None, seed=1)
        self.assertEqual(alb.shape, (256, 256, 4))
        self.assertEqual(nrm.shape, (256, 256, 4))
        self.assertEqual(rough.shape, (256, 256))
        self.assertTrue(info['learned'])
        h = nrm[..., 3]
        self.assertLessEqual(float(h.max()), pbr.HEIGHT_MAX + 1e-6)
        self.assertGreaterEqual(float(h.min()), 0.0)
        n = nrm[..., :3] * 2 - 1
        self.assertLess(float(np.abs(np.linalg.norm(n, axis=-1) - 1).max()), 1e-3)
        for name, x in (('albedo', alb[..., :3]), ('normal', nrm[..., :3]), ('height', h), ('rough', rough)):
            self.assertLess(hero.seam_ratio(x), 1.8, name)
        # Palette: AO and grain move the mean colour only a little, never the hue.
        d = alb[..., :3].reshape(-1, 3).mean(0) - self.albedo0[..., :3].reshape(-1, 3).mean(0)
        self.assertLess(float(np.abs(d).max()), 0.04)
        self.assertTrue((d <= 1e-3).all())       # AO only darkens on average

    def test_roughness_has_contrast_and_tops_are_smoother(self):
        rgb = self.albedo0[..., :3]
        hgt = hero.crafted_height(rgb, 4.0)
        r = hero.crafted_roughness(hgt, rgb, 4.0, lo=0.4, hi=0.95)
        p2, p98 = np.percentile(r, (2, 98))
        self.assertLess(p2, 0.45)
        self.assertGreater(p98, 0.9)
        top = hgt > np.percentile(hgt, 80)
        low = hgt < np.percentile(hgt, 20)
        self.assertLess(float(r[top].mean()) + 0.1, float(r[low].mean()))

    def test_ao_darkens_crevices_not_tops(self):
        rgb = self.albedo0[..., :3]
        hgt = hero.crafted_height(rgb, 4.0)
        ao = hero.ao_from_height(hgt, 4.0)
        self.assertGreater(float(ao[hgt > np.percentile(hgt, 80)].mean()), float(ao[hgt < np.percentile(hgt, 20)].mean()))

    def test_smooth_chroma_keeps_luminance(self):
        rng = np.random.default_rng(1)
        rgb = np.clip(self.albedo0[..., :3] * (1 + 0.1 * rng.standard_normal(self.albedo0[..., :3].shape)), 0, 1)
        rgb = rgb.astype(np.float32)
        out = hero.smooth_chroma(rgb, 4.0)
        from common import luminance
        self.assertLess(float(np.abs(luminance(out) - luminance(rgb)).mean()), 0.01)
        hp = lambda x: x - pbr.gaussian_wrap(x, 2.0)  # noqa: E731
        chroma = lambda x: x[..., 0] - x[..., 2]  # noqa: E731
        self.assertLess(float(hp(chroma(out)).std()), 0.5 * float(hp(chroma(rgb)).std()) + 1e-4)

    def test_grain_dir_streaks_relief_along_the_planks(self):
        e = {'micro': 0.0, 'grain_dir': 'h', 'grain_len': 6.0}
        _, nrm, _, _ = hero.make_crafted(self.src, self.albedo0, 4, e, None, None)
        h = nrm[..., 3]
        along = float(np.abs(np.diff(h, axis=1)).mean())
        across = float(np.abs(np.diff(h, axis=0)).mean())
        self.assertLess(along, 0.7 * across)

    def test_flat_tops_removes_pits_on_tops_only(self):
        rgb = self.albedo0[..., :3]
        hgt = hero.crafted_height(rgb, 4.0)
        flat = hero.flatten_tops(hgt, 4.0, 1.0)
        body = pbr.gaussian_wrap(hgt, 10.0)
        top = body > np.percentile(body, 70)
        low = body < np.percentile(body, 15)
        fine = lambda x: x - pbr.gaussian_wrap(x, 10.0)  # noqa: E731
        self.assertLess(float(fine(flat)[top].std()), 0.5 * float(fine(hgt)[top].std()))
        self.assertGreater(float(fine(flat)[low].std()), 0.5 * float(fine(hgt)[low].std()))
        self.assertLess(hero.seam_ratio(flat), 1.8)
        self.assertIs(hero.flatten_tops(hgt, 4.0, 0.0), hgt)

    def test_micro_grain_is_luminance_only(self):
        rgb = self.albedo0[..., :3]
        out, g = hero.micro_grain(rgb, 4.0, 1.0, 0)
        ratio = out / np.maximum(rgb, 1e-3)
        # Same factor on every channel where nothing clipped.
        self.assertLess(float(np.abs(ratio[..., 0] - ratio[..., 2]).max()), 1e-3)
        self.assertGreater(float(np.abs(out - rgb).max()), 0.0)


class Cc0(unittest.TestCase):
    def test_repeat_estimate_palette_and_low_frequencies_from_game(self):
        size = 256
        game = stripes(size // 4, 8)                       # 8 stripes per tile at source size
        ref = stripes(size, 8)                             # its "upscale"
        yy = np.linspace(0, 1, size, endpoint=False)[:, None]
        ref = np.clip(ref * (0.8 + 0.2 * np.sin(2 * np.pi * yy)[..., None]), 0, 1)   # a big light/dark patch
        cc0 = {'diff': stripes(512, 4)[..., ::-1].copy()}   # other colours, 4 stripes per tile
        alb, n, hgt, rough, info = hero.cc0_maps(cc0, ref, game, 4.0)
        self.assertEqual(info['repeat'], 2)
        self.assertEqual(alb.shape, (size, size, 3))
        self.assertLess(hero.seam_ratio(alb), 1.8)
        # The game's colours, not the CC0's.
        self.assertLess(float(np.abs(alb.reshape(-1, 3).mean(0) - ref.reshape(-1, 3).mean(0)).max()), 0.03)
        # The game's low-frequency patch layout survives.
        lo = lambda x: pbr.gaussian_wrap(x.mean(-1), size / 8)  # noqa: E731
        self.assertGreater(np.corrcoef(lo(alb).ravel(), lo(ref).ravel())[0, 1], 0.95)

    def test_detail_is_never_grittier_than_the_game(self):
        rng = np.random.default_rng(0)
        ref = np.clip(0.5 + 0.02 * rng.standard_normal((128, 128, 3)), 0, 1).astype(np.float32)
        loud = np.clip(0.5 + 0.2 * rng.standard_normal((128, 128, 3)), 0, 1).astype(np.float32)
        out = hero.match_detail(loud, ref, 8.0)
        fine = lambda x: x.mean(-1) - pbr.gaussian_wrap(x.mean(-1), 1.0)  # noqa: E731
        self.assertLess(float(fine(out).std()), 1.7 * float(fine(ref).std()))


class BuildAndPreview(unittest.TestCase):
    def test_build_both_variants_and_preview(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            dump = td / 'dump'
            dump.mkdir()
            img = cobble(32, seed=5)
            h = pixel_hash(img)
            Image.fromarray(img, 'RGBA').save(dump / f'{h}.png')
            cc0_dir = td / 'cc0'
            mat = hero.cc0_folder(cc0_dir, 'test/stone')
            mat.mkdir(parents=True)
            Image.fromarray(cobble(64, seed=9)[..., :3], 'RGB').save(mat / 'stone_diff_1k.png')
            disp = (to_f32(cobble(64, seed=9))[..., 0] * 65535).astype(np.uint16)
            Image.fromarray(disp).save(mat / 'stone_disp_1k.png')
            recipe = td / 'hero.yaml'
            recipe.write_text(f'cc0:\n  test/stone: {{source: local, licence: CC0-1.0}}\n'
                              f'hero:\n  "{h}": {{name: test stone, cc0: test/stone, cc0_repeat: 2}}\n')
            from upscale import Upscaler
            out = td / 'hero'
            for v in hero.VARIANTS:
                man = hero.build(dump, recipe, out, v, cc0_dir=cc0_dir, profile='rgba8', learned=False,
                                 upscaler_obj=Upscaler('lanczos'), depth_fn=stand_in_depth if v == 'crafted' else None)
                t = man['textures'][h]
                self.assertEqual(t['out_size'], [128, 128])
                for f in t['files']:
                    b = (out / v / f).read_bytes()
                    ok, why = c_reader_accepts(b)
                    self.assertTrue(ok, f'{v} {f}: {why}')
                    k = ktx2.read_ktx2(b)
                    self.assertEqual((k.width, k.height), (128, 128))
                    self.assertEqual(len(k.levels), 8)
                nrm = ktx2.decode_level(ktx2.read_ktx2(out / v / f'{h}_normal.ktx2'))
                self.assertLess(int(nrm[..., 3].max()), 255)           # height present
                self.assertEqual(json.loads((out / v / hero.MANIFEST).read_text())['variant'], v)
                # A variant folder holds its hashes' override files and the manifest, nothing else.
                self.assertEqual(sorted(p.name for p in (out / v).iterdir()),
                                 sorted([*t['files'], hero.MANIFEST]))
            self.assertEqual(man['textures'][h]['repeat'], 2)
            sheets = hero.preview(dump, out, td / 'report', hashes=[h], col_w=96)
            self.assertTrue(all(p.exists() for p in sheets))
            sheet = np.asarray(Image.open(sheets[0]))
            self.assertGreater(sheet.shape[1], 3 * 96)          # source + two variants


class CacheBuilder(unittest.TestCase):
    def test_hero_rule_builds_crafted_in_the_cache(self):
        import build_pbr_cache
        import classify_mlx
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            dump = td / 'dump'
            dump.mkdir()
            hs = []
            for seed in (11, 12):
                img = cobble(32, seed=seed)
                hs.append(pixel_hash(img))
                Image.fromarray(img, 'RGBA').save(dump / f'{hs[-1]}.png')
            hero_h, plain_h = hs
            rules = td / 'rules.yaml'
            rules.write_text(classify_mlx.dump_rules({
                hero_h: {'class': 'ENV_PBR', 'source': 'manual', 'hero': 'crafted', 'grain_dir': 'h', 'relief': 0.5},
                plain_h: {'class': 'ENV_PBR', 'source': 'manual'}}, {}))
            out = td / 'cache'
            kw = dict(profile='rgba8', scale=2, upscaler='lanczos', pbr_mode='learned', depth_fn=stand_in_depth)
            man = build_pbr_cache.build(dump, rules, out, **kw)
            self.assertEqual(man['textures'][hero_h]['pbr'], 'hero-crafted+learned')
            self.assertEqual(man['textures'][plain_h]['pbr'], 'learned')
            self.assertTrue(man['textures'][hero_h]['height'])
            for role in ('albedo', 'normal', 'rough'):
                b = (out / f'{hero_h}_{role}.ktx2').read_bytes()
                self.assertTrue(c_reader_accepts(b)[0], role)
            k = ktx2.read_ktx2(out / f'{hero_h}_normal.ktx2')
            self.assertEqual(k.kv['NXRemix.pbr'], 'hero-crafted+learned')
            a = ktx2.decode_level(k)[..., 3].astype(np.float32) / 255
            # relief 0.5 is applied once: stored heights stay in the upper half of 0..0.97
            self.assertGreater(float(a.min()), 0.45)
            self.assertLess(float(a.max()), 0.99)
            # Incremental: a second build is a no-op; changing a hero key rebuilds that texture only.
            man = build_pbr_cache.build(dump, rules, out, **kw)
            self.assertEqual(man['counts']['built'], 0)
            rules.write_text(rules.read_text().replace('grain_dir: h', 'grain_dir: v'))
            man = build_pbr_cache.build(dump, rules, out, **kw)
            self.assertEqual(man['counts']['built'], 1)


class LitPreview(unittest.TestCase):
    def bump(self, n=64):
        yy, xx = np.mgrid[0:n, 0:n].astype(np.float32)
        r = np.hypot(xx - n / 2 + 0.5, yy - n / 2 + 0.5)
        hgt = np.clip(1 - r / (n * 0.3), 0, 1).astype(np.float32)      # a cone in the middle
        n_unit = pbr.normal_from_height(hgt * 8, 1.0)
        alb = np.full((n, n, 3), 0.5, np.float32)
        return lp.Material(alb, n_unit, hgt * 0.97, np.full((n, n), 0.7, np.float32)), hgt

    def test_sun_side_brighter_and_far_side_shadowed(self):
        mat, hgt = self.bump()
        sc = lp.Scene(mat, depth=1.0)
        img = lp.render_top(sc, 64, tiles=1)
        lum = img.mean(-1)
        L = lp.sun_dir()
        # The sun is up-left (+x is right, +y is up): the upper-left flank faces it.
        self.assertGreater(L[1], 0)
        self.assertLess(L[0], 0)
        self.assertGreater(float(lum[22, 22]), float(lum[42, 42]))
        # Shadow falls down-right of the cone, on flat ground that is otherwise fully lit.
        self.assertLess(float(sc.vis[52:56, 52:56].max()), 0.5)
        self.assertGreater(float(sc.vis[23:26, 23:26].min()), 0.99)

    def test_flat_material_renders_evenly(self):
        alb = np.full((32, 32, 3), 0.4, np.float32)
        sc = lp.Scene(lp.Material.flat(alb))
        top = lp.render_top(sc, 32)
        self.assertLess(float(top.std()), 1e-4)
        slant = lp.render_slant(sc, 80, 50)
        self.assertEqual(slant.shape, (50, 80, 3))
        crop = lp.render_crop(sc, 40)
        self.assertEqual(crop.shape, (40, 40, 3))

    def test_from_maps_reads_height_alpha(self):
        nrm = np.zeros((8, 8, 4), np.float32)
        nrm[..., 2] = 1
        nrm[..., :3] = nrm[..., :3] * 0.5 + 0.5
        nrm[..., 3] = 1.0
        m = lp.Material.from_maps(np.zeros((8, 8, 4)), nrm, np.zeros((8, 8)))
        self.assertIsNone(m.height)
        nrm[..., 3] = 0.5
        self.assertIsNotNone(lp.Material.from_maps(np.zeros((8, 8, 4)), nrm, np.zeros((8, 8))).height)


if __name__ == '__main__':
    unittest.main()


class SourceChroma(unittest.TestCase):
    def test_colour_comes_from_the_source(self):
        import hero
        rng = np.random.default_rng(1)
        src = np.full((16, 16, 3), 0.3, np.float32)                  # a grey source
        up = np.repeat(np.repeat(src, 4, 0), 4, 1).copy()
        up[rng.random(up.shape[:2]) < 0.05] = (0.6, 0.1, 0.1)       # red speckle invented by an upscaler
        out = hero.source_chroma(up, src, 2.0)
        sat = out.max(-1) - out.min(-1)
        self.assertLess(float(sat.max()), 0.02)                      # no colour left, only brightness
        self.assertGreater(float(np.abs(hero.luminance(out) - hero.luminance(up)).max()), -1)
        np.testing.assert_allclose(hero.luminance(out), hero.luminance(up), atol=0.02)

