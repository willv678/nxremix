"""core/assets/aamp.py on a file made here: no game data."""
import struct
import unittest

from core.assets import aamp


def sample():
    """root > list "env" > object "bloom" {enable: true, level: 0.5, color: 1,0.5,0,1, count: 3, name: "sun"}"""
    vals = [('enable', 0, struct.pack('<I', 1)), ('level', 1, struct.pack('<f', 0.5)), ('color', 6, struct.pack('<4f', 1, 0.5, 0, 1)),
            ('count', 2, struct.pack('<i', 3)), ('name', 7, b'sun\0')]
    root, child, obj = 0x34, 0x40, 0x4c; par = obj + 8; data = par + 8 * len(vals)
    d = struct.pack('<I4H', aamp.crc('param_root'), 3, 1, 0, 0) + struct.pack('<I4H', aamp.crc('env'), 0, 0, 3, 1) + struct.pack('<I2H', aamp.crc('bloom'), 2, len(vals))
    blob, at = b'', data
    for i, (n, k, v) in enumerate(vals): d += struct.pack('<2I', aamp.crc(n), k << 24 | (at - (par + 8 * i)) // 4); blob += v; at += len(v)
    size = root + len(d) + len(blob)
    return b'AAMP' + struct.pack('<11I', 2, 3, size, 0, 4, 2, 1, len(vals), len(blob), 0, 0) + b'xml\0' + d + blob


NAMES = aamp.names_from(b'\0env\0bloom\0enable\0level\0color\0count\0name\0light_%d\0')


class AampTest(unittest.TestCase):
    def test_reads(self):
        f = aamp.Aamp(sample(), NAMES)
        self.assertEqual({k: v[1] for k, v in f.values.items()},
                         {'env/bloom/enable': True, 'env/bloom/level': 0.5, 'env/bloom/color': (1, 0.5, 0, 1), 'env/bloom/count': 3, 'env/bloom/name': 'sun'})

    def test_unknown_names_stay_hashes(self):
        self.assertIn(f'{aamp.crc("env"):08x}/{aamp.crc("bloom"):08x}/{aamp.crc("level"):08x}', aamp.Aamp(sample()).values)

    def test_numbered_names(self): self.assertEqual(NAMES[aamp.crc('light_12')], 'light_12')

    def test_edits_in_place(self):
        f = aamp.Aamp(sample(), NAMES)
        for p, v in (('enable', 'false'), ('level', '2'), ('color', '0,1,0.25,1'), ('count', '-4'), ('name', 'fog')): f.set(f'env/bloom/{p}', v)
        g = aamp.Aamp(bytes(f.data), NAMES)
        self.assertEqual([g.values[f'env/bloom/{k}'][1] for k in ('enable', 'level', 'color', 'count', 'name')], [False, 2.0, (0, 1, 0.25, 1), -4, 'fog'])
        self.assertEqual(len(f.data), len(sample()))

    def test_refuses(self):
        f = aamp.Aamp(sample(), NAMES)
        with self.assertRaises(aamp.FormatError): f.set('env/bloom/color', '1,2')
        with self.assertRaises(aamp.FormatError): f.set('env/bloom/name', 'longer')
        with self.assertRaises(KeyError): f.set('env/none', 1)
        with self.assertRaises(aamp.FormatError): aamp.Aamp(b'YB' + b'\0' * 80)
        with self.assertRaises(aamp.FormatError): aamp.Aamp(sample()[:0x60])


if __name__ == '__main__': unittest.main()
