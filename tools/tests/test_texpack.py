"""core/assets/texpack.py on made-up pictures: no game data."""
import struct, sys, tempfile, unittest
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'core/assets'))
import texpack as t
try:
    import astc_encoder as _
    HAVE_ASTC = True
except ImportError:
    HAVE_ASTC = False

try:
    import texture2ddecoder as _
    HAVE_T2D = True
except ImportError:
    HAVE_T2D = False


class TexPack(unittest.TestCase):
    def test_key_is_the_hosts(self):   # the same two values are in nxnative's dm/gfx/tests/t_texpack.c
        s = bytes((i * 7 + 3) & 255 for i in range(100))
        self.assertEqual((t.key(s), t.key(s[:64])), (0x4c9ea811f9464953, 0xfe97db2792969175))

    def test_deswizzle(self):   # 64x64 blocks of 8 bytes: 8 GOBs wide, 8 high; every block keeps its number
        w = h = 64
        for tile in (0, 1, 3):
            n = (512 << tile) * 8 * -(-h // (8 << tile))
            out = np.frombuffer(t.deswizzle(np.arange(n // 8, dtype='<u8').tobytes(), w, h, 8, tile), '<u8')
            self.assertEqual(len(set(out.tolist())), w * h)
            self.assertEqual(out[:4].tolist(), [0, 1, 4, 5])          # 16 bytes, then the next column of the GOB
            self.assertEqual(out[w], 2)                               # second row
            self.assertEqual(out[8], (512 << tile) // 8)              # next GOB column

    @unittest.skipUnless(HAVE_T2D, 'needs texture2ddecoder')
    def test_see_through_bc1_stays_see_through(self):
        clear = struct.pack('<HHI', 1, 2, 0b11)                       # first texel: code 3 in a block with a smaller first colour
        solid = struct.pack('<HHI', 2, 1, 0b11)
        a = t.decode_bc('bc1', clear + solid, 8, 4)
        self.assertEqual((a[0, 0, 3], a[0, 1, 3], a[0, 4, 3]), (0, 255, 255))

    def test_shared_picture_is_stored_once(self):
        with tempfile.TemporaryDirectory() as d:
            p, q = Path(d) / 'a.nxtp', Path(d) / 'x.bin'
            q.write_bytes(b''.join(t.encode(np.zeros((16, 8, 4), np.uint8), 0, 'fast', 6)) if HAVE_ASTC else b'z' * 16 * (6 + 2 + 1 + 1 + 1))
            src = dict(w=4, h=8, fmt=0x42, levels=1)
            t.write_pack(p, [(1, src, 208, 8, 16, q), (2, src, 208, 8, 16, q)])
            b = p.read_bytes()
            a, c = (t.ENT.unpack_from(b, t.HEAD.size + i * t.ENT.size) for i in (0, 1))
            self.assertEqual((a[1:], a[8], a[10], len(b)), (c[1:], 5, 176, a[9] + 176))

    def test_four_times(self):
        a = np.random.default_rng(1).random((64, 32, 4)).astype(np.float32)
        u = t.upscale2(lambda x: np.repeat(np.repeat(x, 4, 0), 4, 1), a, False, 4)
        self.assertEqual(u.shape, (256, 128, 4))
        self.assertLess(abs(u[..., :3].mean() - a[..., :3].mean()), .01)

    def test_pack_layout(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'a.nxtp'
            src = dict(w=4, h=4, fmt=0x42, levels=1)
            t.write_pack(p, [(9, src, 204, 8, 8, [b'b' * 64, b'b' * 16]), (3, src, 204, 4, 4, [b'a' * 16])])
            b = p.read_bytes()
            self.assertEqual(t.HEAD.unpack_from(b), (t.MAGIC, t.VERSION, 2, 0))
            e = [t.ENT.unpack_from(b, t.HEAD.size + i * t.ENT.size) for i in range(2)]
            self.assertEqual([x[0] for x in e], [3, 9])
            self.assertEqual(b[e[1][9]:e[1][9] + e[1][10]], b'b' * 80)
            self.assertEqual((e[0][9] % 16, len(b)), (0, e[1][9] + 80))

    def test_soft_pictures_are_told_from_crisp_ones(self):
        from PIL import Image
        r = np.random.default_rng(1).random((256, 256, 1)).astype(np.float32).repeat(4, 2)
        soft = t._rs(t._rs(r, 128, 128, Image.BOX), 256, 256, Image.BICUBIC)
        self.assertLess(t.softness(soft), t.SOFT)
        self.assertGreater(t.softness(r), t.SOFT)

    def test_upscale_keeps_size_and_colour(self):
        a = np.random.default_rng(2).random((64, 128, 4)).astype(np.float32) * .2 + .4
        u = t.upscale2(lambda x: np.repeat(np.repeat(x, 4, 0), 4, 1), a)
        self.assertEqual(u.shape, (128, 256, 4))
        self.assertLess(np.abs(u.mean((0, 1)) - a.mean((0, 1))).max(), .01)

    def test_grain_comes_back_and_edges_stay(self):
        r = np.random.default_rng(4).normal(0, .03, (128, 128, 1)).astype(np.float32).repeat(3, 2) + .5
        got = t.keep_grain(np.full_like(r, .5), r)
        self.assertGreater(got.std(), .02)
        edge = np.zeros((128, 128, 3), np.float32); edge[:, 64:] = 1
        soft = t._rs(t._rs(edge, 32, 128, 4), 128, 128, 3)
        self.assertLess(np.abs(t.keep_grain(edge, soft) - edge).max(), .02)

    def test_small_copies_find_their_large_one(self):
        from PIL import Image
        g = np.random.default_rng(3)
        big = (t._rs(g.random((16, 16, 4)).astype(np.float32), 128, 128, Image.BICUBIC).clip(0, 1) * 255).astype(np.uint8)
        small = np.asarray(Image.fromarray(big).resize((64, 64), Image.BOX))
        other = (g.random((64, 64, 4)) * 255).astype(np.uint8)
        self.assertEqual(t.find_pairs({'s': small, 'b': big, 'o': other}), {'s': 'b'})


if __name__ == '__main__':
    unittest.main()
