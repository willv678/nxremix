"""Tests for the Pikmin texture tool. All data is made here; nothing comes from a game."""
import struct, sys, tempfile, unittest
from pathlib import Path
import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO)); sys.path.insert(0, str(REPO / 'tools'))
import pikmin_textures as P  # noqa: E402
from core.assets import hagi_hash as H, hagi_textures as T  # noqa: E402


def model(*tex):
    body = struct.pack('>I', len(tex)) + bytes(20)
    for w, h, fmt, data in tex: body += struct.pack('>HHII', w, h, fmt, 1) + bytes(16) + struct.pack('>I', len(data)) + data
    return struct.pack('>II', 0, 24) + bytes(24) + struct.pack('>II', 0x20, len(body) - 0) + body + struct.pack('>II', 0xffff, 0)


class Hash(unittest.TestCase):
    def test_known_value(self):             # computed by running the game's own function on bytes 0..99
        self.assertEqual(H.texture_id([bytes(range(100))]), 0xb2cfb8020881e16e)

    def test_mips_are_chained(self):
        a, b = bytes(range(64)), bytes(32)
        self.assertNotEqual(H.texture_id([a, b]), H.texture_id([a + b]))


class Textures(unittest.TestCase):
    def test_cmpr_block(self):              # red and blue ends, first pixel red, second blue, then the two mixes
        blk = struct.pack('>HH', 0xf800, 0x001f) + bytes([0b00011011] * 4)
        px = T.decode(blk * 4, 14, 8, 8)
        self.assertEqual(px[0, :4].tolist(), [[255, 0, 0, 255], [0, 0, 255, 255], [170, 0, 85, 255], [85, 0, 170, 255]])

    def test_cmpr_cutout(self):
        blk = struct.pack('>HH', 0x001f, 0xf800) + b'\xff' * 4
        self.assertEqual(T.decode(blk * 4, 14, 8, 8)[..., 3].max(), 0)

    def test_two_textures_in_a_model(self):
        a, b = bytes(range(32)), bytes(64)
        m = T.mods(model((8, 8, 1, a), (8, 8, 4, b)))
        self.assertEqual([(t[0], t[1], t[2], t[3], t[5]) for t in m], [(0, 8, 8, 14, a), (1, 8, 8, 1, b)])


class Pack(unittest.TestCase):
    def test_pair_round_trip_and_merge(self):
        old = [(5, 0, b'hud'), (9, 0, b'text')]
        got = T.read_pair(*T.write_pair(T.merge(old, {9: b'new!', 7: b'grass'})))
        self.assertEqual(got, [(5, 0, b'hud'), (9, 0, b'new!'), (7, 0, b'grass')])

    def test_a_png_too_big_for_the_game_is_made_to_fit(self):
        from PIL import Image
        self.assertLess(T.MAX_PNG + 2 ** 19, 8 * 2 ** 19 + 1)       # at any offset it stays within 8 blocks
        self.addCleanup(setattr, T, 'MAX_PNG', T.MAX_PNG); T.MAX_PNG = 6000
        rng = np.random.default_rng(0)
        im = Image.fromarray(rng.integers(0, 256, (64, 64, 3), dtype=np.uint8))
        d = T.fit_png(im)
        self.assertLessEqual(len(d), T.MAX_PNG)
        import io
        self.assertEqual(Image.open(io.BytesIO(d)).size, im.size)
        self.assertIsNone(T.fit_png(Image.fromarray(rng.integers(0, 256, (64, 64, 4), dtype=np.uint8))))

    def test_names_and_places_are_checked(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / 'practice_02_00000000000000ff.png').write_bytes(b'')
            self.assertEqual(list(P.ids_in(Path(t))), [255])
            (Path(t) / 'grass.png').write_bytes(b'')
            with self.assertRaises(SystemExit): P.ids_in(Path(t))
        with self.assertRaises(SystemExit): P.outside(str(REPO / 'x'))


if __name__ == '__main__':
    unittest.main()
