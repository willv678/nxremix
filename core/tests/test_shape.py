"""A recipe's 16:10 parts: our own code over the game's, and back."""
import struct, unittest
from dataclasses import replace

from core.res_scaler import patcher as P
from core.res_scaler.asm import digest
from core.res_scaler.tiers import MemoryModel, is_tall, tall


def profile():
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path
    s = spec_from_file_location('fe3h', Path(__file__).resolve().parents[2] / 'recipes/fire-emblem-three-houses/fe3h_120.py'); m = module_from_spec(s); s.loader.exec_module(m)
    game = bytes(range(8))
    sites = (P.Site('shape', 0, 'code', digest(game), (0xd503201f, 0xd65f03c0), 'ours'), P.Site('shape', 8, 'fixed', 7, 9, 'a word'))
    return replace(m.PROFILE, file_size=16, sites=sites), bytearray(game + struct.pack('<II', 7, 0))


class Shape(unittest.TestCase):
    def test_sizes(self):
        self.assertEqual(tall(1920, 1080), (1920, 1200)); self.assertTrue(is_tall(2560, 1600)); self.assertFalse(is_tall(2560, 1440))

    def test_4k_in_16_10_has_more_memory(self):
        m = P.target_for(profile()[0], 3840, 2400).memory
        self.assertEqual((m.app_pool_mb, m.app_pool_verified), (7168, True))                    # 6144 crashed on loading a save

    def test_code_goes_in_and_out(self):
        p, d = profile(); stock = bytes(d); t = P.target_for(p, 1920, 1200)
        w, bad = P.plan(p, d, t, ()); self.assertEqual(bad, []); P.apply_to(d, w)
        self.assertEqual(struct.unpack('<4I', d), (0xd503201f, 0xd65f03c0, 9, 0)); self.assertEqual(P.summary(p, d)['shape'], 'patched')
        self.assertTrue(P.plan(p, d, None, ())[1])                                # without the original there is nothing to put back
        w, bad = P.plan(p, d, P.target_for(p, 1920, 1080), (), stock); self.assertEqual(bad, []); P.apply_to(d, w); self.assertEqual(bytes(d), stock)

    def test_another_build_is_refused(self):
        p, d = profile(); d[0] ^= 1
        self.assertTrue(P.plan(p, d, P.target_for(p, 1920, 1200), ())[1])

    def test_a_recipe_without_the_group_keeps_to_16_9(self):
        p, _ = profile()
        with self.assertRaises(ValueError): P.target_for(replace(p, shape_group=None), 1920, 1200)


if __name__ == '__main__': unittest.main()
