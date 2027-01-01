"""core/assets/textogo.py on a made-up .txtg file: no game data."""
import struct, sys, unittest
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'core/assets'))
import texpack as T
import textogo as X
try:
    import zstandard
except ImportError:
    zstandard = None


def made(w, h, levels, fmt, kind, pictures):
    z = [zstandard.ZstdCompressor().compress(p) for p in pictures]
    head = struct.pack('<HH4sHHHBB', 80, 17, b'6PK0', w, h, 1, levels, 2).ljust(0x3c, b'\0') + bytes([fmt, fmt])
    head = head.ljust(0x4c, b'\0') + bytes([2, kind, 0, 1])
    return head + b''.join(struct.pack('<HBB', 0, i, 1) for i in range(levels)) + b''.join(struct.pack('<II', len(x), 6) for x in z) + b''.join(z)


class TexToGo(unittest.TestCase):
    @unittest.skipUnless(zstandard, 'needs zstandard')
    def test_reads_the_first_level(self):
        a, b = bytes(range(256)) * 2, b'z' * 512
        f = made(8, 8, 2, 2, 3, [a, b])
        e = X.header(f)
        self.assertEqual((e['w'], e['h'], e['levels'], e['fmt'], e['srgb']), (8, 8, 2, 2, True))
        self.assertEqual(X.level0(f), a)
        self.assertFalse(X.header(made(8, 8, 1, 7, 5, [a]))['srgb'])

    def test_refuses_other_files(self):
        with self.assertRaises(ValueError): X.header(b'x' * 80)

    def test_sizes(self):
        self.assertEqual([X.factor(*x) for x in (('Armor_001_Belt', 256, 128), ('Npc_Zelda_Face', 512, 512), ('Armor_001_Upper', 512, 512), ('Wall', 1024, 512), ('Big', 2048, 2048))], [4, 4, 2, 2, 1])

    def test_shrinks_back_to_the_source(self):   # a soft blush the network wiped off comes back
        src = np.full((64, 64, 3), .5, np.float32); src[20:40, 20:40, 0] += .05
        u = T.same_when_small(np.full((256, 256, 3), .5, np.float32), src)
        self.assertLess(np.abs(u.reshape(64, 4, 64, 4, 3).mean((1, 3)) - src).max(), .004)


if __name__ == '__main__': unittest.main()
