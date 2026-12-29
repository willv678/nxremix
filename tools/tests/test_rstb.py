"""core/assets/rstb.py and a pack whose member grows, on data made here: no game data."""
import struct
import unittest
import zlib

from core.assets import byml, rstb


def table(): return b'RSTB' + struct.pack('<2I', 2, 1) + b''.join(struct.pack('<2I', zlib.crc32(n), v) for n, v in ((b'a.bin', 100), (b'b.bin', 7))) + b'twin.bin'.ljust(128, b'\0') + struct.pack('<I', 50)


def pack(members):
    names, nodes, body = b'', b'', b''
    for n, d in members:
        nodes += struct.pack('<4I', 0, 0x1000000 | len(names) // 4, len(body), len(body) + len(d)); names += (n + b'\0').ljust(len(n) + 4 & ~3, b'\0'); body += d
    head = 0x14 + 12 + len(nodes) + 8 + len(names)
    return (b'SARC' + struct.pack('<2H3I', 0x14, 0xfeff, head + len(body), head, 0x100) + b'SFAT' + struct.pack('<2HI', 12, len(members), 0x65) + nodes + b'SFNT' + struct.pack('<2H', 8, 0) + names + body)


class RstbTest(unittest.TestCase):
    def test_grows_and_keeps_the_rest(self):
        for raw in (table(), rstb.pack(table())):
            d = rstb.unpack(rstb.grow(raw, {'a.bin': 33, 'twin.bin': 1, 'loose.pack': 9}, ('loose.pack',)))
            self.assertEqual((struct.unpack_from('<I', d, 16)[0], struct.unpack_from('<I', d, 24)[0], struct.unpack_from('<I', d, len(d) - 4)[0]), (164, 7, 82))
        with self.assertRaises(ValueError): rstb.grow(table(), {'none.bin': 1})

    def test_a_packed_table_reads_back(self): self.assertEqual(rstb.unpack(rstb.pack(b'12345678901')), b'12345678901')

    def test_a_member_that_grows_goes_to_the_end(self):
        s = byml.Sarc(pack([(b'one', b'1111'), (b'two', b'2222')])); s.put('one', b'longer', grow=True)
        self.assertEqual(byml.Sarc(bytes(s.data)).files(), {'one': b'longer', 'two': b'2222'})
        self.assertEqual(struct.unpack_from('<I', s.data, 8)[0], len(s.data))
        with self.assertRaises(byml.FormatError): byml.Sarc(pack([(b'one', b'1111')])).put('one', b'22222')


if __name__ == '__main__': unittest.main()
