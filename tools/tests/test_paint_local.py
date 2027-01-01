import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'core/assets'))
try:
    import numpy as np
    import paint_local as P
except ImportError:
    np = None


@unittest.skipIf(np is None, 'needs numpy and Pillow')
class PaintLocal(unittest.TestCase):
    def test_repeating_edges_are_found(self):
        y, x = np.mgrid[:64, :64]
        a = np.stack([128 + 60 * np.sin(x / 64 * 2 * np.pi * 3) + y * 1.5] * 3, -1)      # goes on across, not down
        self.assertEqual(P.repeats(a), (False, True))

    def test_wide_blur_keeps_a_flat_picture_and_the_mean(self):
        self.assertTrue(np.allclose(P.low(np.full((20, 30, 3), 7.), 4), 7))
        a = np.random.default_rng(1).random((32, 32, 1))
        self.assertAlmostEqual(float(P.low(a, 5, (True, True)).mean()), float(a.mean()), places=5)

    def test_holes_take_the_colour_beside_them(self):
        rgb, alpha = np.zeros((32, 32, 3), np.uint8), np.zeros((32, 32), np.uint8)
        rgb[:, :8], alpha[:, :8] = (200, 100, 50), 255
        self.assertTrue(np.allclose(P.fill(rgb, alpha), (200, 100, 50), atol=1))

    def test_odd_sizes(self):
        self.assertEqual(P.places(128, 64), [0, 64])
        self.assertEqual(P.places(40, 64), [0])
        for n in range(8, 300, 8):
            p = P.places(n, 64)
            self.assertEqual({i for s in p for i in range(s, min(s + 64, n))}, set(range(n)))
            self.assertTrue(n < 64 or all(s + 64 <= n for s in p))
        self.assertEqual(P.round_up(np.zeros((400, 406, 3)), True).shape, (448, 448, 3))

    def test_a_speck_keeps_its_light_and_loses_its_colour(self):
        old, new = np.full((4, 4, 3), 150, np.float32), np.full((4, 4, 3), 150, np.float32)
        new[1, 1] = (60, 60, 200)
        r = P.same_colours(new, old)[1, 1]
        self.assertLess(float(np.ptp(r)), .01)
        self.assertLess(float(r[0]), 100)

    def test_colours_in_the_large_stay_the_originals(self):
        src = np.full((32, 32, 3), 90.)
        new = np.random.default_rng(2).normal(150, 10, (64, 64, 3)).astype(np.float32)
        self.assertLess(abs(float(P.finish(new, src, 2, (True, True)).mean()) - 90), 1)


if __name__ == '__main__':
    unittest.main()
