"""core/assets/monolith.py on a made-up character file: no game data."""
import struct, sys, unittest, zlib
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'core/assets'))
import monolith as m


def xbc1(d):
    z = zlib.compress(d)
    return (b'xbc1' + struct.pack('<4I', 1, len(d), len(z), 0)).ljust(0x30, b'\0') + z


def wismt(low, large, name=b'BODY\0'):
    """One RGBA8 texture of 16x8 (one GOB) with a 32x16 copy."""
    foot = struct.pack('<9I4s', len(low), 0, 16, 8, 1, 1, 37, 1, 0, b'LBIM')
    mid = low + bytes(512 - len(low) if len(low) < 512 else 0) + foot
    head = [0] * 30
    entries, streams, order, names = 200, 240, 280, 300
    head[2:6] = [1, entries, 2, streams]
    head[10], head[11], head[12], head[14], head[15] = 0, 0, 1, order, names
    a, b = xbc1(mid), xbc1(large)
    at = 16 + 400
    body = bytearray(at)
    body[:4] = b'DRSM'
    head[0] = 0x1001
    struct.pack_into('<30I', body, 16, *head)
    struct.pack_into('<IIHHII', body, 16 + entries, 0, len(mid), 2, 3, 0, 0)
    struct.pack_into('<3I3I', body, 16 + streams, len(a), len(mid), at, len(b), len(large), at + len(a))
    struct.pack_into('<4I', body, 16 + names, 1, 16, 0, 0)
    struct.pack_into('<HHIII', body, 16 + names + 16, 0, 0, 0, 0, 40)
    body[16 + names + 40:16 + names + 40 + len(name)] = name
    return bytes(body) + a + b


class Monolith(unittest.TestCase):
    def test_reads_both_copies(self):
        low, large = bytes(range(256)) * 2, bytes(2048)
        t, = m.textures(wismt(low, large))
        self.assertEqual((t['name'], t['w'], t['h'], t['fmt'], t['levels']), ('BODY', 16, 8, 37, 1))
        self.assertEqual((t['small'], t['large']), (low, large))
        self.assertEqual(m.picture(t['small'], 16, 8, 37).shape, (8, 16, 4))

    def test_another_file_is_skipped(self):
        self.assertEqual(m.textures(bytes(64)), [])

    def test_level0_size(self):   # sizes nxnative's texture dump of the running game has
        self.assertEqual([m.level0_size(*x) for x in ((496, 1008, 77), (1024, 1024, 77), (256, 256, 66))], [507904, 1048576, 32768])

    def test_names(self):
        for n in ('PC010105_FOOT_MTL', 'PC_BODY_NRM', 'temp0000', 'PC1_HAIR_ALP', 'PC020701_MET_GLO'):
            self.assertTrue(m.DATA.search(n), n)
        for n in ('PC040000_FACE', 'PC040000_HAIR', 'DANBAN_BODYA', 'PC025503_UDE'):
            self.assertFalse(m.DATA.search(n), n)

    def test_factor(self):
        self.assertEqual([m.factor(*x) for x in ((256, 512), (1024, 256), (2048, 2048))], [4, 2, 1])


if __name__ == '__main__': unittest.main()
