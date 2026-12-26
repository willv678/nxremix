"""core/assets/byml.py on files made here: no game data."""
import struct
import unittest

from core.assets import byml


def table(words):
    o, body = 4 + 4 * (len(words) + 1), b''
    offs = []
    for w in words: offs.append(o + len(body)); body += w.encode() + b'\0'
    offs.append(o + len(body))
    out = bytes([0xc2]) + len(words).to_bytes(3, 'little') + struct.pack(f'<{len(offs)}I', *offs) + body
    return out + b'\0' * (-len(out) % 4)


def sample():
    """{Dist: 50.0, List: [1, true, "far"], Name: "near", Wide: 0.5 (double)}"""
    keys, strs = table(['Dist', 'List', 'Name', 'Wide']), table(['far', 'near'])
    k = 16; s = k + len(keys); root = s + len(strs); arr = root + 4 + 8 * 4; wide = arr + 4 + 4 + 12
    d = bytes([0xc1]) + (4).to_bytes(3, 'little')
    for i, (t, v) in enumerate(((0xd2, struct.pack('<f', 50.0)), (0xc0, struct.pack('<I', arr)), (0xa0, struct.pack('<I', 1)), (0xd6, struct.pack('<I', wide)))):
        d += i.to_bytes(3, 'little') + bytes([t]) + v
    a = bytes([0xc0]) + (3).to_bytes(3, 'little') + bytes([0xd1, 0xd0, 0xa0, 0]) + struct.pack('<III', 1, 1, 0)
    return b'YB' + struct.pack('<HIII', 7, k, s, root) + keys + strs + d + a + struct.pack('<d', 0.5)


def sarc(files):
    names, nodes, data = b'', b'', b''
    for n, d in files.items():
        nodes += struct.pack('<IIII', 1, 0x01000000 | len(names) // 4, len(data), len(data) + len(d))
        names += n.encode() + b'\0'; names += b'\0' * (-len(names) % 4)
        data += d + b'\0' * (-len(d) % 8)
    head = 0x14 + 0xc + len(nodes) + 8 + len(names)
    return (b'SARC' + struct.pack('<HHIII', 0x14, 0xfeff, head + len(data), head, 0x100) + b'SFAT' + struct.pack('<HHI', 0xc, len(files), 0x65)
            + nodes + b'SFNT' + struct.pack('<HH', 8, 0) + names + data)


class Plain:   # stands in for Zstd: these files are not packed
    def open(self, d): return d
    def close(self, d, like): return d


class TestByml(unittest.TestCase):
    def test_reads_every_value(self):
        v = {k: x[1] for k, x in byml.Byml(sample()).values.items()}
        self.assertEqual(v, {'Dist': 50.0, 'List/0': 1, 'List/1': True, 'List/2': 'far', 'Name': 'near', 'Wide': 0.5})

    def test_edits_keep_the_size_and_the_rest(self):
        s = sample(); b = byml.Byml(s)
        for k, v in (('Dist', '90'), ('List/0', '0x10'), ('List/1', 'false'), ('Name', 'far'), ('Wide', 2)): b.set(k, v)
        self.assertEqual(len(b.data), len(s))
        v = {k: x[1] for k, x in byml.Byml(bytes(b.data)).values.items()}
        self.assertEqual(v, {'Dist': 90.0, 'List/0': 16, 'List/1': False, 'List/2': 'far', 'Name': 'far', 'Wide': 2.0})

    def test_refuses_what_it_cannot_keep_in_place(self):
        b = byml.Byml(sample())
        with self.assertRaises(KeyError): b.set('Nope', 1)
        with self.assertRaises(byml.FormatError): b.set('Name', 'a new string')

    def test_pack_member(self):
        p = sarc({'a.txt': b'hello', 'Set/x.bgyml': sample()})
        out = byml.edit(p, {'Dist': 75}, Plain(), 'Set/x.bgyml')
        files = byml.Sarc(out).files()
        self.assertEqual((len(out), files['a.txt'], byml.Byml(files['Set/x.bgyml']).values['Dist'][1]), (len(p), b'hello', 75.0))
        with self.assertRaises(byml.FormatError): byml.Sarc(p).put('a.txt', b'longer than it was')

    def test_zstd_dictionary(self):
        try: import zstandard as zs
        except ImportError: self.skipTest('zstandard is not installed')
        d = zs.train_dictionary(2048, [sample() + bytes([i, i // 3]) * 8 for i in range(256)])
        z = byml.Zstd(zs.ZstdCompressor().compress(sarc({'zs.zsdic': d.as_bytes()})))
        raw = zs.ZstdCompressor(dict_data=d).compress(sample())
        out = byml.edit(raw, {'Dist': 12.5}, z)
        self.assertEqual(zs.get_frame_parameters(out).dict_id, d.dict_id())
        self.assertEqual(byml.Byml(z.open(out)).values['Dist'][1], 12.5)
        with self.assertRaises(byml.FormatError): byml.Zstd().open(raw)


if __name__ == '__main__': unittest.main()
