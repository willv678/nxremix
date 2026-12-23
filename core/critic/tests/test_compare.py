"""Synthetic tests for compare.py. Every frame is drawn here from numbers; nothing comes from a game.

Run:  <venv>/bin/python -I -m unittest discover -s core/critic/tests -v
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
CRITIC = HERE.parent
REPO = CRITIC.parents[1]
sys.path.insert(0, str(CRITIC))

import compare  # noqa: E402

W, H = 320, 180
# One HUD panel bottom-left and one gauge top-right, in normalized units.
MASK = {'version': 1, 'units': 'norm', 'scenes': {'test': {'boxes': [
    {'name': 'dialogue', 'x': 0.05, 'y': 0.70, 'w': 0.60, 'h': 0.25},
    {'name': 'gauge', 'x': 0.80, 'y': 0.05, 'w': 0.15, 'h': 0.10},
]}}}


def ui_rects(w=W, h=H):
    # same rounding as compare.load_mask: outward, with a tiny epsilon against float noise
    return [(int(np.floor(b['x'] * w + 1e-9)), int(np.floor(b['y'] * h + 1e-9)),
             int(np.ceil((b['x'] + b['w']) * w - 1e-9)), int(np.ceil((b['y'] + b['h']) * h - 1e-9)))
            for b in MASK['scenes']['test']['boxes']]


def in_ui(w=W, h=H):
    m = np.zeros((h, w), dtype=bool)
    for x0, y0, x1, y1 in ui_rects(w, h):
        m[y0:y1, x0:x1] = True
    return m


def scene(w=W, h=H, seed=7) -> np.ndarray:
    """A stand-in frame: sky gradient, a textured 'wall', a lit sphere, deep shadow, a highlight,
    and flat UI panels with black text-like strokes and white fill."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    img = np.zeros((h, w, 3))
    img[...] = np.stack([90 + 60 * yy / h, 110 + 50 * yy / h, 170 - 40 * yy / h], axis=2)
    wall = (yy > h * 0.35)
    tex = 30 * np.sin(xx / 3.0) * np.sin(yy / 5.0) + rng.normal(0, 8, (h, w))
    img[wall] = np.stack([120 + tex, 100 + tex, 80 + tex], axis=2)[wall]
    r = np.hypot(xx - w * 0.6, yy - h * 0.55)
    ball = r < h * 0.2
    shade = np.clip(1 - r / (h * 0.2), 0, 1)
    img[ball] = (np.stack([60 + 150 * shade, 40 + 120 * shade, 30 + 90 * shade], axis=2))[ball]
    img[int(h * 0.40):int(h * 0.50), int(w * 0.10):int(w * 0.20)] = 6   # near-black corner
    img[int(h * 0.36):int(h * 0.40), int(w * 0.70):int(w * 0.75)] = 250  # near-white window
    for x0, y0, x1, y1 in ui_rects(w, h):
        img[y0:y1, x0:x1] = (235, 228, 210)
        img[y0 + 3:y1 - 3:4, x0 + 4:x1 - 4:3] = 0  # "text"
        img[y0, x0:x1] = img[y1 - 1, x0:x1] = 255
    return np.clip(np.rint(img), 0, 255).astype(np.uint8)


def grade_3d(a: np.ndarray, fn) -> np.ndarray:
    """Apply fn to the 3D region only, like a pre-UI tonemap would."""
    out = a.copy()
    m = ~in_ui(a.shape[1], a.shape[0])
    out[m] = np.clip(np.rint(fn(a[m].astype(np.float64))), 0, 255).astype(np.uint8)
    return out


class WashedOut(unittest.TestCase):
    def verdict(self, cand, *flags):
        with tempfile.TemporaryDirectory() as t:
            a, b = Path(t) / 'a.png', Path(t) / 'b.png'
            stock = scene(); stock[20:60, 20:120] = 4                         # enough shadow to fill the 1st percentile
            Image.fromarray(np.uint8(np.clip(stock, 0, 255))).save(a); Image.fromarray(np.uint8(np.clip(cand(stock.astype(float)), 0, 255))).save(b)
            return compare.run(compare.parser().parse_args([str(a), str(b), *flags]))[0]['gate']

    def test_a_pale_veil_fails_without_any_flag(self):
        g = self.verdict(lambda s: s * 0.8 + 45)
        self.assertEqual(g['verdict'], 'FAIL'); self.assertIn('washed out', g['reasons'][0])
        self.assertEqual(self.verdict(lambda s: s * 0.8 + 45, '--max-black-lift', '60')['verdict'], 'PASS')

    def test_a_brighter_picture_that_keeps_its_blacks_passes(self):
        self.assertEqual(self.verdict(lambda s: s * 1.15)['verdict'], 'PASS')


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        self.mask = self.td / 'ui_masks.json'
        self.mask.write_text(json.dumps(MASK))
        self.stock = self.save('stock.png', scene())

    def tearDown(self):
        self._td.cleanup()

    def save(self, name, a):
        p = self.td / name
        Image.fromarray(a).save(p)
        return p

    def run_cmp(self, cand, *extra, sheet=False):
        out = self.td / 'm.json'
        args = [str(self.stock), str(cand), '--mask', str(self.mask), '--scene', 'test', '--json', str(out), *extra]
        if sheet:
            args += ['--sheet', str(self.td / 'sheet.png')]
        rc = compare.main(args)
        return rc, json.loads(out.read_text())


class UiGate(Base):
    def test_one_pixel_one_level_ui_tint_fails(self):
        a = scene()
        x0, y0, x1, y1 = ui_rects()[0]
        a[y0 + 10, x0 + 20, 2] += 1  # +1 in blue on a single UI pixel
        rc, m = self.run_cmp(self.save('cand.png', a), '--strict-ui')
        self.assertEqual(rc, 1)
        self.assertEqual(m['gate']['verdict'], 'FAIL')
        self.assertEqual(m['ui']['max_diff'], 1)
        self.assertEqual(m['ui']['changed_pixels'], 1)
        self.assertEqual(m['ui']['changed_bbox'], [x0 + 20, y0 + 10, x0 + 21, y0 + 11])
        self.assertEqual([b['name'] for b in m['ui']['boxes'] if b['changed_pixels']], ['dialogue'])
        self.assertEqual(m['scene_3d']['changed_pixels'], 0)

    def test_ui_tint_in_gauge_corner_fails(self):
        a = scene()
        x0, y0, x1, y1 = ui_rects()[1]
        a[y1 - 1, x1 - 1, 0] ^= 1  # last pixel of the box, edge case for rounding
        rc, m = self.run_cmp(self.save('cand.png', a), '--strict-ui')
        self.assertEqual(rc, 1)
        self.assertEqual(m['ui']['changed_pixels'], 1)

    def test_whole_ui_tint_fails(self):
        a = scene()
        for x0, y0, x1, y1 in ui_rects():
            a[y0:y1, x0:x1, 0] = np.clip(a[y0:y1, x0:x1, 0].astype(int) - 12, 0, 255)
        rc, m = self.run_cmp(self.save('cand.png', a), '--strict-ui')
        self.assertEqual(rc, 1)
        self.assertEqual(len([b for b in m['ui']['boxes'] if b['changed_pixels']]), 2)

    def test_3d_contrast_change_passes(self):
        cand = grade_3d(scene(), lambda v: (v - 128) * 1.35 + 128)
        rc, m = self.run_cmp(self.save('cand.png', cand), '--strict-ui')
        self.assertEqual(rc, 0, m['gate'])
        self.assertEqual(m['ui']['max_diff'], 0)
        self.assertGreater(m['scene_3d']['mean_diff'], 5)
        self.assertGreater(m['tone']['candidate']['p95'] - m['tone']['candidate']['p05'],
                           m['tone']['stock']['p95'] - m['tone']['stock']['p05'])

    def test_3d_lighting_change_passes(self):
        warm = lambda v: v * np.array([1.12, 1.04, 0.92]) + 6  # noqa: E731
        rc, m = self.run_cmp(self.save('cand.png', grade_3d(scene(), warm)), '--strict-ui')
        self.assertEqual(rc, 0, m['gate'])
        self.assertGreater(m['scene_3d']['mean_luma_delta'], 0)
        self.assertGreater(m['tone']['hist_emd_levels'], 0)

    def test_ui_tolerance(self):
        a = scene()
        x0, y0, _, _ = ui_rects()[0]
        a[y0 + 5, x0 + 5, 1] += 2
        rc, _ = self.run_cmp(self.save('cand.png', a), '--strict-ui', '--ui-tol', '2')
        self.assertEqual(rc, 0)
        rc, _ = self.run_cmp(self.save('cand.png', a), '--strict-ui', '--ui-tol', '1')
        self.assertEqual(rc, 1)

    def test_without_strict_ui_reports_but_passes(self):
        a = scene()
        x0, y0, _, _ = ui_rects()[0]
        a[y0 + 1, x0 + 1] = 0
        rc, m = self.run_cmp(self.save('cand.png', a))
        self.assertEqual(rc, 0)
        self.assertGreater(m['ui']['max_diff'], 0)

    def test_strict_ui_without_mask_fails(self):
        cand = self.save('cand.png', scene())
        out = self.td / 'm.json'
        rc = compare.main([str(self.stock), str(cand), '--strict-ui', '--json', str(out)])
        self.assertEqual(rc, 1)
        self.assertIn('no UI boxes', json.loads(out.read_text())['gate']['reasons'][0])


class Metrics(Base):
    def test_identical(self):
        rc, m = self.run_cmp(self.save('cand.png', scene()), '--strict-ui')
        self.assertEqual(rc, 0)
        self.assertTrue(m['identical'])
        self.assertEqual(m['scene_3d']['max_diff'], 0)
        self.assertIsNone(m['scene_3d']['psnr_db'])
        self.assertEqual(m['detail']['hf_ratio'], 1.0)
        self.assertEqual(m['tone']['hist_emd_levels'], 0.0)

    def test_crush_and_clip(self):
        cand = grade_3d(scene(), lambda v: (v - 128) * 3.0 + 128)
        rc, m = self.run_cmp(self.save('cand.png', cand))
        t = m['tone']
        self.assertEqual(t['stock']['crush_pct'], 0.0)
        self.assertGreater(t['candidate']['crush_pct'], 1.0)
        self.assertGreater(t['candidate']['clip_pct'], t['stock']['clip_pct'])
        self.assertGreater(t['candidate']['channel_clip_pct'], t['candidate']['clip_pct'])
        # UI black text and white borders must not count: stock has them, yet crush is 0.
        self.assertEqual(rc, 0)
        rc, m = self.run_cmp(self.save('cand.png', cand), '--max-crush-increase', '0.5')
        self.assertEqual(rc, 1)
        self.assertIn('shadow crush', m['gate']['reasons'][0])

    def test_crush_counts_exact_pixels(self):
        a = scene()
        a[0:10, 0:10] = 0  # 100 pure-black pixels in the 3D region
        rc, m = self.run_cmp(self.save('cand.png', a))
        n3 = m['scene_3d']['pixels']
        self.assertAlmostEqual(m['tone']['candidate']['crush_pct'], round(100 * 100 / n3, 6))

    def test_histogram_shift_sign(self):
        _, m = self.run_cmp(self.save('cand.png', grade_3d(scene(), lambda v: v * 0.8)))
        self.assertLess(m['scene_3d']['mean_luma_delta'], 0)
        self.assertLess(m['tone']['delta']['p50'], 0)
        self.assertEqual(sum(m['tone']['hist16_pct']['stock']), sum(m['tone']['hist16_pct']['candidate']))

    def test_blur_lowers_detail_ratio(self):
        a = scene()
        blur = np.asarray(Image.fromarray(a).resize((W // 2, H // 2), Image.BOX).resize((W, H), Image.BILINEAR))
        cand = a.copy()
        cand[~in_ui()] = blur[~in_ui()]
        rc, m = self.run_cmp(self.save('cand.png', cand), '--strict-ui', '--min-hf-ratio', '0.8')
        self.assertLess(m['detail']['hf_ratio'], 0.8)
        self.assertEqual(rc, 1)
        self.assertEqual(m['ui']['max_diff'], 0)

    def test_sharpen_raises_detail_ratio(self):
        a = scene().astype(np.float64)
        lap = np.zeros_like(a)
        lap[1:-1, 1:-1] = 4 * a[1:-1, 1:-1] - a[:-2, 1:-1] - a[2:, 1:-1] - a[1:-1, :-2] - a[1:-1, 2:]
        cand = grade_3d(scene(), lambda v: v)
        sharp = np.clip(np.rint(a + 0.5 * lap), 0, 255).astype(np.uint8)
        cand[~in_ui()] = sharp[~in_ui()]
        _, m = self.run_cmp(self.save('cand.png', cand))
        self.assertGreater(m['detail']['hf_ratio'], 1.2)


class Determinism(Base):
    def test_json_and_sheet_bytes_repeat(self):
        cand = self.save('cand.png', grade_3d(scene(), lambda v: (v - 128) * 1.2 + 130))
        outs = []
        for i in range(2):
            j, s = self.td / f'm{i}.json', self.td / f's{i}.png'
            compare.main([str(self.stock), str(cand), '--mask', str(self.mask), '--scene', 'test',
                          '--json', str(j), '--sheet', str(s)])
            outs.append((j.read_bytes(), s.read_bytes()))
        self.assertEqual(outs[0], outs[1])

    def test_json_has_no_paths(self):
        cand = self.save('cand.png', scene())
        _, m = self.run_cmp(cand)
        text = json.dumps(m)
        self.assertNotIn(str(self.td), text)
        self.assertEqual(m['inputs']['stock']['name'], 'stock.png')
        self.assertEqual(len(m['inputs']['stock']['sha256']), 64)


class Sheet(Base):
    def test_sheet_and_crops(self):
        a = grade_3d(scene(), lambda v: v)
        a[20:40, 30:50] = (255, 0, 255)  # a "shader glitch" patch in the 3D region
        x0, y0, _, _ = ui_rects()[0]
        a[y0 + 7, x0 + 9, 0] += 1
        rc, m = self.run_cmp(self.save('cand.png', a), '--strict-ui', '--crop-size', '48', sheet=True)
        self.assertEqual(rc, 1)
        crops = m['crops']
        self.assertEqual(len(crops), 3)
        self.assertEqual(crops[0]['why'], 'ui change')
        cx0, cy0, cx1, cy1 = crops[0]['rect']
        self.assertTrue(cx0 <= x0 + 9 < cx1 and cy0 <= y0 + 7 < cy1)
        gx0, gy0, gx1, gy1 = crops[1]['rect']
        self.assertTrue(gx0 <= 40 < gx1 and gy0 <= 30 < gy1, crops[1])  # glitch is the top 3D crop
        for p, q in zip(crops, crops[1:]):
            self.assertIsNotNone(p['rect'])
        im = Image.open(self.td / 'sheet.png')
        self.assertEqual(im.mode, 'RGB')
        self.assertGreater(im.width, 2 * W)

    def test_configured_crop(self):
        _, m = self.run_cmp(self.save('cand.png', scene()), '--crop', '0.5,0.5', '--crops', '1',
                            '--crop-size', '40', sheet=True)
        self.assertEqual(m['crops'][0]['why'], 'configured')
        self.assertEqual(m['crops'][0]['rect'], [140, 70, 180, 110])

    def test_identical_frames_still_draw_crops(self):
        _, m = self.run_cmp(self.save('cand.png', scene()), '--crop-size', '40', sheet=True)
        self.assertEqual(len(m['crops']), 3)
        self.assertTrue(all(c['why'] == 'detail' for c in m['crops']))


class Sizes(Base):
    def test_4k_style_candidate_is_compared_at_stock_size(self):
        big = scene(W * 2, H * 2)
        rc, m = self.run_cmp(self.save('cand.png', big), '--strict-ui', '--ui-tol', '255', sheet=True)
        self.assertEqual(m['compared_at'], [W, H])
        self.assertEqual(m['resampled'], 'candidate')
        self.assertEqual(m['inputs']['candidate']['size'], [W * 2, H * 2])
        self.assertEqual(rc, 0)

    def test_strict_zero_tolerance_warns_on_resample(self):
        _, m = self.run_cmp(self.save('cand.png', scene(W * 2, H * 2)), '--strict-ui')
        self.assertIn('notes', m)

    def test_aspect_mismatch_is_input_error(self):
        rc = compare.main([str(self.stock), str(self.save('c.png', scene(W, W)))])
        self.assertEqual(rc, 2)


class Mask(unittest.TestCase):
    def test_px_units_scale_with_ref_size(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'm.json'
            p.write_text(json.dumps({'units': 'px', 'ref_size': [1920, 1080],
                                     'boxes': [{'name': 'b', 'x': 960, 'y': 540, 'w': 960, 'h': 540}]}))
            self.assertEqual(compare.load_mask(p, None, (3840, 2160))['boxes'][0]['rect'], [1920, 1080, 3840, 2160])
            self.assertEqual(compare.load_mask(p, None, (1920, 1080))['boxes'][0]['rect'], [960, 540, 1920, 1080])

    def test_norm_rounds_outward(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'm.json'
            p.write_text(json.dumps({'boxes': [{'x': 0.1001, 'y': 0.1, 'w': 0.1, 'h': 0.1}]}))
            self.assertEqual(compare.load_mask(p, None, (1000, 1000))['boxes'][0]['rect'], [100, 100, 201, 200])

    def test_scene_selection_errors(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'm.json'
            p.write_text(json.dumps({'scenes': {'a': {'boxes': []}, 'b': {'boxes': []}}}))
            with self.assertRaises(compare.InputError):
                compare.load_mask(p, None, (10, 10))
            with self.assertRaises(compare.InputError):
                compare.load_mask(p, 'c', (10, 10))

    def test_fe3h_recipe_mask_loads(self):
        p = REPO / 'recipes/fire-emblem-three-houses/ui_masks.json'
        for size in ((1920, 1080), (3840, 2160)):
            m = compare.load_mask(p, None, size)
            self.assertEqual(m['scene'], 'classroom_dialogue')
            self.assertGreaterEqual(len(m['boxes']), 5)
            for b in m['boxes']:
                x0, y0, x1, y1 = b['rect']
                self.assertTrue(0 <= x0 < x1 <= size[0] and 0 <= y0 < y1 <= size[1])
        self.assertEqual(compare.load_mask(p, 'no_ui', (1920, 1080))['boxes'], [])


class Cli(Base):
    def test_cli_exit_codes_and_stdout(self):
        a = scene()
        x0, y0, _, _ = ui_rects()[0]
        a[y0 + 2, x0 + 2, 1] += 1
        cand = self.save('cand.png', a)
        cmd = [sys.executable, '-I', str(CRITIC / 'compare.py'), str(self.stock), str(cand),
               '--mask', str(self.mask), '--scene', 'test']
        r = subprocess.run(cmd + ['--strict-ui'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(json.loads(r.stdout)['gate']['verdict'], 'FAIL')
        self.assertIn('FAIL', r.stderr)
        r = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run(cmd[:3] + [str(self.td / 'missing.png'), str(cand)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


if __name__ == '__main__':
    unittest.main()


class OpaqueMask(unittest.TestCase):
    """--ui-opaque: box pixels that are not opaque HUD art (a fringe, the 3D picture in a round element's corner) leave the UI."""

    def test_fringe_pixel_leaves_the_ui(self):
        stock = np.full((40, 60, 3), 100, np.uint8)
        cand = stock.copy()
        cand[5, 5] = 101                       # in the box's corner: the 3D picture behind a round element
        boxes = [{'name': 'disc', 'rect': [0, 0, 20, 20]}]
        m, _, _ = compare.compute(stock, cand, boxes)
        self.assertEqual(m['ui']['changed_pixels'], 1)
        opaque = np.zeros((40, 60), bool)
        opaque[8:20, 8:20] = True              # the art itself
        m, _, ui = compare.compute(stock, cand, boxes, opaque)
        self.assertEqual(m['ui']['changed_pixels'], 0)
        self.assertEqual(m['ui']['boxes'][0]['changed_pixels'], 0)
        self.assertFalse(ui[5, 5])
        cand[10, 10] = 0                       # a change on the art is still caught
        m, _, _ = compare.compute(stock, cand, boxes, opaque)
        self.assertEqual(m['ui']['changed_pixels'], 1)
