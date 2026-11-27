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
                              f'hero:\n  "{h}": {{name: test stone, cc0: test/stone, cc0_repeat: 2,'
                              f' hybrid: {{cc0: test/stone, repeat: 1}}}}\n')
            from upscale import Upscaler
            out = td / 'hero'
            mans = {}
            for v in hero.VARIANTS:
                man = mans[v] = hero.build(dump, recipe, out, v, cc0_dir=cc0_dir, profile='rgba8', learned=False,
                                           upscaler_obj=Upscaler('lanczos'),
                                           depth_fn=stand_in_depth if v in ('crafted', 'hybrid2k') else None)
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
            self.assertEqual(mans['cc0']['textures'][h]['repeat'], 2)
            self.assertEqual(mans['hybrid2k']['textures'][h]['cc0'], 'test/stone')
            self.assertEqual(mans['hybrid2k']['textures'][h]['licence'], 'CC0-1.0')
            sheets = hero.preview(dump, out, td / 'report', hashes=[h], col_w=96)
            self.assertTrue(all(p.exists() for p in sheets))
            sheet = np.asarray(Image.open(sheets[0]))
            self.assertGreater(sheet.shape[1], 4 * 96)          # source + three variants
            # A/B sheet at the warm low light, and a merged cache made from the crafted folder as the base.
            ab = hero.preview_ab(dump, out / 'crafted', out / 'hybrid2k', td / 'ab', [h], col_w=64)
            self.assertTrue(all(p.exists() for p in ab))
            self.assertEqual(np.asarray(Image.open(ab[0])).shape[1], 2 * (64 + 8))
            merged = td / 'merged'
            hero.merge(out / 'crafted', merged, {h: out / 'hybrid2k'})
            for r in ('albedo', 'normal', 'rough'):
                self.assertEqual((merged / f'{h}_{r}.ktx2').read_bytes(), (out / 'hybrid2k' / f'{h}_{r}.ktx2').read_bytes())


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



class Hybrid(unittest.TestCase):
    """hybrid2k: the crafted set plus a CC0 material's micro-surface, chips, shallow joints, dry roughness."""

    def setUp(self):
        self.src = to_f32(cobble(64, seed=3))
        from upscale import Upscaler
        self.albedo0 = Upscaler('lanczos').run('ENV_PBR', self.src, 4)
        # A stand-in CC0 material: another cobble layout (it must not show) with fine grit and maps.
        rng = np.random.default_rng(4)
        diff = to_f32(cobble(256, seed=21))[..., :3]
        diff = np.clip(diff * (1 + 0.15 * hero.periodic_noise((256, 256), 0.5, 1.5, 5))[..., None], 0, 1)
        disp = hero.unit(diff.mean(-1) + 0.3 * rng.standard_normal((256, 256)).astype(np.float32))
        self.mat = {'diff': diff.astype(np.float32), 'disp': (disp - disp.min()) / (disp.max() - disp.min()),
                    'nor_gl': pbr.normal_from_height(disp, 2.0) * 0.5 + 0.5,
                    'rough': np.clip(0.7 + 0.1 * hero.periodic_noise((256, 256), 0.5, 2.0, 6), 0, 1)}

    def run_hybrid(self, **hy):
        return hero.make_hybrid(self.src, self.albedo0, 4, {'hybrid': {'cc0': 'x', **hy}}, self.mat,
                                stand_in_depth, None, seed=1)

    def test_contract_tiling_and_palette(self):
        alb, nrm, rough, info = self.run_hybrid()
        self.assertEqual(alb.shape, (256, 256, 4))
        self.assertEqual(nrm.shape, (256, 256, 4))
        h = nrm[..., 3]
        self.assertLessEqual(float(h.max()), pbr.HEIGHT_MAX + 1e-6)
        self.assertGreaterEqual(float(h.min()), 0.0)
        n = nrm[..., :3] * 2 - 1
        self.assertLess(float(np.abs(np.linalg.norm(n, axis=-1) - 1).max()), 1e-3)
        for name, x in (('albedo', alb[..., :3]), ('normal', nrm[..., :3]), ('height', h), ('rough', rough)):
            self.assertLess(hero.seam_ratio(x), 1.8, name)
        # The game's palette: mean colour within a few levels of the crafted set's, same hue.
        c_alb, _, _, _ = hero.make_crafted(self.src, self.albedo0, 4, {}, stand_in_depth, None, seed=1)
        m_h, m_c = alb[..., :3].reshape(-1, 3).mean(0), c_alb[..., :3].reshape(-1, 3).mean(0)
        self.assertLess(float(np.abs(m_h - m_c).max()), 0.03)
        self.assertLess(float(np.abs(m_h / m_h.sum() - m_c / m_c.sum()).max()), 0.005)
        self.assertIn('hybrid', info)

    def test_cc0_layout_never_shows_only_its_fine_detail(self):
        alb, nrm, _, _ = self.run_hybrid()
        c_alb, c_nrm, _, _ = hero.make_crafted(self.src, self.albedo0, 4, {}, stand_in_depth, None, seed=1)
        lo = lambda x: pbr.gaussian_wrap(x, 12.0)  # noqa: E731   about 3 source texels and up
        lum = lambda a: a[..., :3].mean(-1)  # noqa: E731
        cc0_lum = hero.tile_to(self.mat['diff'], 1, 256, 256).mean(-1)
        self.assertGreater(np.corrcoef(lo(lum(alb)).ravel(), lo(lum(c_alb)).ravel())[0, 1], 0.98)
        self.assertLess(abs(np.corrcoef(lo(lum(alb)).ravel(), lo(cc0_lum).ravel())[0, 1]), 0.2)
        # Finer than a source texel the normals gain detail.
        fine = lambda x: x - pbr.gaussian_wrap(x, 2.0)  # noqa: E731
        self.assertGreater(float(fine(nrm[..., 0]).std()), 1.2 * float(fine(c_nrm[..., 0]).std()))

    def test_joints_shallow_not_black_and_roughness_dry(self):
        alb, nrm, rough, _ = self.run_hybrid()
        c_alb, _, c_rough, _ = hero.make_crafted(self.src, self.albedo0, 4, {}, stand_in_depth, None, seed=1)
        lum = alb[..., :3].mean(-1)
        c_lum = c_alb[..., :3].mean(-1)
        # Darkest texels: no darker than the crafted set's (the AO floor keeps joints coloured).
        self.assertGreaterEqual(float(np.percentile(lum, 1)), float(np.percentile(c_lum, 1)) - 0.01)
        # Dry roughness: nothing glossier than the hybrid's floor, and the bulk well above the crafted floor.
        self.assertGreater(float(np.percentile(rough, 2)), hero.HYBRID_DEFAULTS['rough_lo'] - 0.05)
        self.assertGreater(float(np.percentile(rough, 2)), float(np.percentile(c_rough, 2)) + 0.05)
        self.assertGreater(float(np.median(rough)), float(np.median(c_rough)))
        hgt = nrm[..., 3]
        top, low = hgt > np.percentile(hgt, 80), hgt < np.percentile(hgt, 20)
        self.assertLess(float(rough[top].mean()), float(rough[low].mean()))

    def test_chips_sit_on_face_rims(self):
        _, hgt, _ = hero.crafted_parts(self.src, self.albedo0, 4, {}, stand_in_depth, None, 1)
        face = hero.face_mask(hgt, 4.0, 30.0)
        chips = hero.edge_chips(face, 4.0, 0.5, 3)
        self.assertGreater(float(chips.max()), 0.5)
        on = chips > 0.5
        ramp = ((face > 0.05) & (face < 0.97)).astype(np.float32)
        near_rim = pbr.gaussian_wrap(ramp, 4.0) > 0.05                     # within about a source texel of a rim
        self.assertGreater(float(near_rim[on].mean()), 0.9)
        self.assertLess(float(on.mean()), 0.5 * float(near_rim.mean()))   # only part of the rim is chipped
        self.assertEqual(float(hero.edge_chips(face, 4.0, 0.0, 3).max()), 0.0)
        self.assertLess(hero.seam_ratio(chips), 1.8)

    def test_soft_floor_squeezes_only_the_deepest(self):
        x = np.linspace(-3, 3, 1001, dtype=np.float32)[None, :]
        y = hero.soft_floor(x, 10.0, 0.4)
        lo = float(np.percentile(x, 10))
        keep = x >= lo
        np.testing.assert_allclose(y[keep], x[keep])
        self.assertAlmostEqual(float(y.min()), lo + 0.4 * (float(x.min()) - lo), places=4)

    def test_wood_rotation_follows_grain(self):
        # Vertical-grain CC0 turned 90 degrees lays its fine relief along horizontal planks.
        yy, xx = np.mgrid[0:256, 0:256].astype(np.float32)
        grain = np.sin(2 * np.pi * xx / 256 * 40).astype(np.float32)          # vertical streaks
        mat = {'diff': np.repeat((0.5 + 0.1 * grain)[..., None], 3, -1), 'disp': 0.5 + 0.5 * grain}
        cc = hero.hybrid_cc0(hero.rotate_maps(mat, 90), 256, 256, 1, 8.0)
        along = float(np.abs(np.diff(cc['hgt'], axis=1)).mean())
        across = float(np.abs(np.diff(cc['hgt'], axis=0)).mean())
        self.assertLess(along, 0.2 * across)

    def test_variants_for_names_hybrid_only_with_a_source(self):
        self.assertEqual(hero.variants_for({}), ['crafted'])
        self.assertIn('hybrid2k', hero.variants_for({'hybrid': {'cc0': 'polyhaven/x'}}))
        self.assertNotIn('hybrid2k', hero.variants_for({'hybrid': {}}))


class Merge(unittest.TestCase):
    def test_links_ktx2_copies_the_rest_and_never_touches_the_base(self):
        import os
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            base, alt, out = td / 'base', td / 'alt', td / 'out'
            base.mkdir()
            alt.mkdir()
            for h in ('a' * 16, 'b' * 16):
                for r in ('albedo', 'normal', 'rough'):
                    (base / f'{h}_{r}.ktx2').write_bytes(f'base {h} {r}'.encode())
                    (alt / f'{h}_{r}.ktx2').write_bytes(f'alt {h} {r}'.encode())
            (base / 'grass.tsv').write_text('g\n')
            (base / 'cache_manifest.json').write_text(json.dumps({'textures': {'a' * 16: {'pbr': 'x'}, 'b' * 16: {'pbr': 'y'}}}))
            (alt / hero.MANIFEST).write_text(json.dumps({'variant': 'hybrid2k', 'textures': {}}))
            before = {p.name: p.read_bytes() for p in base.iterdir()}
            res = hero.merge(base, out, {'a' * 16: alt})
            self.assertEqual(len(res['replaced']), 3)
            self.assertEqual((out / f'{"a" * 16}_albedo.ktx2').read_bytes(), b'alt ' + b'a' * 16 + b' albedo')
            kept = out / f'{"b" * 16}_normal.ktx2'
            self.assertEqual(os.stat(kept).st_ino, os.stat(base / kept.name).st_ino)      # hard link
            for name in ('grass.tsv', 'cache_manifest.json'):
                self.assertNotEqual(os.stat(out / name).st_ino, os.stat(base / name).st_ino)   # copies
            (out / 'grass.tsv').write_text('changed\n')            # a tool rewriting it in place
            man = json.loads((out / 'cache_manifest.json').read_text())
            self.assertEqual(man['textures']['a' * 16]['pbr'], 'hero-hybrid2k')
            self.assertEqual(man['textures']['b' * 16]['pbr'], 'y')
            self.assertEqual({p.name: p.read_bytes() for p in base.iterdir()}, before)
            with self.assertRaises(SystemExit):
                hero.merge(base, base, {'a' * 16: alt})


class WarmLight(unittest.TestCase):
    def test_white_default_unchanged_and_warm_sun_is_warm(self):
        alb = np.full((32, 32, 3), 0.4, np.float32)
        mat = lp.Material.flat(alb)
        plain = lp.render_top(lp.Scene(mat), 16)
        white = lp.render_top(lp.Scene(mat, sun_rgb=np.ones(3), sky_rgb=np.ones(3)), 16)
        np.testing.assert_allclose(plain, white, atol=1e-6)
        warm = lp.render_top(lp.Scene(mat, sun_rgb=lp.WARM_SUN, sky_rgb=lp.COOL_SKY), 16)
        self.assertGreater(float(warm[..., 0].mean()), float(warm[..., 2].mean()) + 0.03)
