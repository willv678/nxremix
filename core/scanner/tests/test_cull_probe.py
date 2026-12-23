"""Tests for core/scanner/cull_probe.py: every word is assembled here, nothing comes from a game."""
import struct, unittest
from core.scanner import cull_probe as C

TABLE = 0x3000


def f32(v): return struct.unpack('<I', struct.pack('<f', v))[0]


def image(values, bound=None, indexed=True, at=TABLE):
    ws = [0xd503201f] * (0x4000 // 4)
    code = [0x7100001f | bound << 10 | 8 << 5] if bound else []                 # cmp w8, #bound
    page = at >> 12
    code += [0x90000009 | (page & 3) << 29 | (page >> 2) << 5, 0x91000129 | (at & 0xfff) << 10]     # adrp x9 / add x9, x9
    code += [0xbc685920 if indexed else 0xd503201f, 0xd65f03c0]                 # ldr s0, [x9, w8, uxtw #2] / ret
    ws[4:4 + len(code)] = code
    ws[at // 4 - 1] = 0xff760000                                                # what surrounds FE3H's tables
    ws[at // 4:at // 4 + len(values)] = [f32(v) for v in values]
    return ws


def tables(ws): return C.find_tables(ws, C.address_refs(ws))


class Tables(unittest.TestCase):
    DIST = (0, 500, 1000, 2000, 3000, 5000, 6000, 7000, 300000)

    def test_indexed_and_bounded_table_scores_high(self):
        got, = tables(image(self.DIST, bound=9))
        self.assertEqual((got['offset'], tuple(got['values'])), (TABLE, self.DIST)); self.assertGreaterEqual(got['score'], 0.85)

    def test_each_signal_counts(self):
        plain, = tables(image(self.DIST, indexed=False)); indexed, = tables(image(self.DIST)); full, = tables(image(self.DIST, bound=9))
        self.assertLess(plain['score'], indexed['score']); self.assertLess(indexed['score'], full['score'])

    def test_a_table_no_code_points_at_is_left_out(self):
        ws = image(self.DIST); ws[4:8] = [0xd503201f] * 4
        self.assertEqual(tables(ws), [])

    def test_neighbouring_tables_split_at_the_zero(self):
        self.assertEqual([len(v) for _, v in C.find_runs([f32(v) for v in self.DIST + self.DIST])], [9, 9])

    def test_counters_and_odd_numbers_are_not_distances(self):
        got, = tables(image((1, 2, 3, 4, 5, 6))); self.assertLess(got['score'], 0.6)
        self.assertEqual(C.find_runs([f32(v) for v in (100.123, 200.456, 300.789, 400.123)]), [])


class Names(unittest.TestCase):
    def test_plain_name(self):
        self.assertEqual(C.plain_name('_ZN2al13ClippingJudge6updateEv'), 'al::ClippingJudge::update')
        self.assertEqual(C.plain_name('_ZNK2al12ModelLodCtrl13getModelLevelEv'), 'al::ModelLodCtrl::getModelLevel')
        self.assertEqual(C.plain_name('_ZN2al13ClippingJudgeC2Ev'), 'al::ClippingJudge::ClippingJudge')

    def test_named_functions_with_a_distance_rank_first(self):
        ws = [0xd503201f] * 64; ws[8] = 0x52a8b568                              # mov w8, #0x45ab0000 (5472.0)
        data = struct.pack('<64I', *ws)
        got = C.find_named(data, ws, [(0x20, 8, '_ZN2al10setFarClipEv'), (0x40, 8, '_ZN2al11setNearClipEv'), (0x60, 8, '_ZN2al4moveEv')])
        self.assertEqual([g['offset'] for g in got], [0x20])

    def test_no_symbols_or_no_data(self):
        self.assertEqual(C.symbols(b''), []); self.assertEqual(C.find_cull(b'', []), [])


if __name__ == '__main__': unittest.main()
