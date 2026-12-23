"""binary_probe tests on small synthetic AArch64 images built with core/res_scaler/arm64.py. No game data.

  python3 -m unittest discover -s core/scanner/tests -t .
"""
import io, json, struct, tempfile, unittest
from contextlib import redirect_stdout
from pathlib import Path

from core.res_scaler import arm64
from core.scanner import binary_probe as P

NOP = 0xd503201f
MB = 1 << 20


class Image:
    """A file of nops that words can be placed in."""
    def __init__(self, size=0x4000): self.ws = [NOP] * (size // 4)
    def put(self, off, *words):
        for i, w in enumerate(words): self.ws[off // 4 + i] = w
        return self
    def put64(self, off, v): return self.put(off, v & 0xffffffff, v >> 32)
    def data(self): return struct.pack(f'<{len(self.ws)}I', *self.ws)


def offsets(rows, min_score=0.0): return {c['offset'] for c in rows if c['score'] >= min_score}
def by(rows, off): return next(c for c in rows if c['offset'] == off)


class Res(unittest.TestCase):
    def test_data_pair(self):
        g = P.probe(Image().put(0x100, 1920, 1080).put(0x200, 1280, 720).data())['res']
        self.assertEqual(offsets(g), {0x100, 0x104, 0x200, 0x204})
        c = by(g, 0x100)
        self.assertEqual((c['kind'], c['value'], c['stock'], c['partner'], c['form']), ('u32', 1920, 1920, 0x104, 'data pair'))
        self.assertEqual(by(g, 0x104)['value'], 1080)

    def test_lone_width_or_wrong_height_is_not_a_candidate(self):
        img = Image().put(0x100, 1920).put(0x300, 1920, 720).put(0x500, 1080, 1920)
        self.assertEqual(P.probe(img.data())['res'], [])

    def test_parallel_arrays_pick_the_gap_neighbours_share(self):
        # widths [1920, 1280, 1280, 1920, 1920, 1280, 0, 0] then heights: entry 4 must pair with height 4, not height 0
        w = [1920, 1280, 1280, 1920, 1920, 1280, 0, 0]
        h = [1080, 720, 720, 1080, 1080, 720, 0, 0]
        g = P.probe(Image().put(0x800, *w, *h).data())['res']
        self.assertEqual(by(g, 0x810)['partner'], 0x830)
        self.assertEqual(by(g, 0x830)['partner'], 0x810)
        self.assertEqual(by(g, 0x800)['form'], 'parallel arrays')
        self.assertGreaterEqual(by(g, 0x810)['score'], 0.7)
        self.assertEqual(offsets(g), {0x800 + 4 * i for i in range(6)} | {0x820 + 4 * i for i in range(6)})

    def test_float_pair(self):
        f = lambda v: struct.unpack('<I', struct.pack('<f', v))[0]
        g = P.probe(Image().put(0x100, f(1920.0), f(1080.0)).data())['res']
        self.assertEqual({(c['offset'], c['kind']) for c in g}, {(0x100, 'f32'), (0x104, 'f32')})

    def test_mov_pair_in_both_encodings(self):
        # 1920 is a logical immediate (orr form), 1080 is not (movz); 2560x1440 has neither as orr
        img = Image().put(0x100, arm64.orr_imm(16, 1920), arm64.movz(0, 1080)).put(0x200, arm64.movz(3, 1440), NOP, arm64.movz(4, 2560))
        g = P.probe(img.data())['res']
        self.assertEqual(offsets(g), {0x100, 0x104, 0x200, 0x208})
        self.assertEqual((by(g, 0x100)['kind'], by(g, 0x100)['form']), ('mov32', 'orr w16'))
        self.assertEqual(by(g, 0x104)['value'], 1080)
        self.assertGreater(by(g, 0x100)['score'], 0.8)

    def test_mov_pair_needs_two_registers_close_together(self):
        far = Image().put(0x100, arm64.movz(1, 1920)).put(0x100 + 4 * 20, arm64.movz(2, 1080))
        same = Image().put(0x100, arm64.movz(1, 1920), arm64.movz(1, 1080))
        self.assertEqual(P.probe(far.data())['res'], []); self.assertEqual(P.probe(same.data())['res'], [])

    def test_packed_pair(self):
        img = Image().put(0x100, arm64.pair_lo(8, 1920), arm64.pair_hi(8, 1080)).put(0x200, arm64.pair_lo(9, 2560), arm64.pair_hi(9, 1440))
        g = P.probe(img.data())['res']
        self.assertEqual([(c['offset'], c['kind'], c['value']) for c in sorted(g, key=lambda c: c['offset'])],
                         [(0x100, 'pair_lo', 1920), (0x104, 'pair_hi', 1080), (0x200, 'pair_lo', 2560), (0x204, 'pair_hi', 1440)])
        self.assertEqual(by(g, 0x100)['score'], 0.95)
        wrong = Image().put(0x100, arm64.pair_lo(8, 1920), arm64.pair_hi(9, 1080))       # the movk is for another register
        self.assertEqual(P.probe(wrong.data())['res'], [])

    def test_patched_binary_reads_at_the_new_size(self):
        """A 4K-patched clone shows the same sites at 3840x2160: the probe tells what a file holds now."""
        g = P.probe(Image().put(0x100, 3840, 2160).put(0x200, arm64.pair_lo(8, 3840), arm64.pair_hi(8, 2160)).data())['res']
        self.assertEqual(offsets(g), {0x100, 0x104, 0x200, 0x204})

    def test_extra_base_size(self):
        img = Image().put(0x100, 1366, 768).data()
        self.assertEqual(P.probe(img)['res'], [])
        self.assertEqual(offsets(P.probe(img, P.RESOLUTIONS + ((1366, 768),))['res']), {0x100, 0x104})


class Shadow(unittest.TestCase):
    def test_high_half_size_and_scissor_rect(self):
        img = Image().put(0x100, arm64.orr_imm(8, 1024 << 32, 1), NOP, arm64.orr_imm(8, 2048 << 32, 1)).put(0x900, 1, 1, 1022, 1022)
        g = P.probe(img.data())['shadow']
        self.assertEqual(offsets(g), {0x100, 0x108, 0x900})
        c = by(g, 0x100)
        self.assertEqual((c['kind'], c['value']), ('shift32', 1024)); self.assertIn('[2048]', c['note'])
        r = by(g, 0x900)
        self.assertEqual((r['kind'], r['value'], r['partner']), ('rect', 1024, 0x908))

    def test_plain_mov_only_counts_inside_a_size_table(self):
        lone = Image().put(0x100, arm64.movz(1, 1024))
        self.assertEqual(P.probe(lone.data())['shadow'], [])
        table = Image().put(0x100, arm64.movz(1, 1024), arm64.movz(2, 2048), arm64.movz(3, 256), arm64.movz(4, 32))
        g = P.probe(table.data())['shadow']
        self.assertEqual(offsets(g), {0x100, 0x104})                                    # 256 and 32 are context, not shadow sizes
        self.assertLess(by(g, 0x100)['score'], 0.6)

    def test_square_extent_pair(self):
        img = Image(0x8000).put(0x100, arm64.pair_lo(8, 1920), arm64.pair_hi(8, 1080)) \
                           .put(0x300, arm64.orr_imm(1, 1024), arm64.orr_imm(2, 1024)).put(0x6000, arm64.movz(1, 2048), arm64.movz(2, 2048)) \
                           .put(0x7000, arm64.movz(1, 1024), arm64.movz(1, 1024))
        g = P.probe(img.data())['shadow']
        self.assertEqual(offsets(g), {0x300, 0x304, 0x6000, 0x6004})                    # the same register twice is not an extent
        self.assertEqual(offsets(g, 0.6), {0x300, 0x304})                               # only the pair beside the render-size code
        self.assertIn('1024x1024', by(g, 0x300)['note'])

    def test_near_a_render_size_site_ranks_first(self):
        img = Image(0x8000).put(0x100, arm64.pair_lo(8, 1920), arm64.pair_hi(8, 1080)).put(0x180, arm64.orr_imm(8, 1024 << 32, 1)) \
                           .put(0x6000, arm64.orr_imm(8, 1024 << 32, 1))
        g = P.probe(img.data())['shadow']
        self.assertEqual(g[0]['offset'], 0x180); self.assertIn('render-size site', g[0]['note'])
        self.assertGreater(g[0]['score'], by(g, 0x6000)['score'])


class Pools(unittest.TestCase):
    def test_size_literals(self):
        img = Image().put(0x100, arm64.size_movz(8, 310 * MB), NOP, arm64.size_movz(8, 1544 * MB)).put(0x2000, arm64.size_movz(1, 32 * MB))
        g = P.probe(img.data())['pools']
        self.assertEqual(offsets(g), {0x100, 0x108})                                    # 32 MB is under the floor
        self.assertEqual((by(g, 0x100)['kind'], by(g, 0x100)['value']), ('size32', 310 * MB))
        self.assertGreater(by(g, 0x108)['score'], P.probe(Image().put(0x108, arm64.size_movz(8, 1544 * MB)).data())['pools'][0]['score'])

    def test_float_constants_are_not_pools(self):
        one = 0x3f800000                                                                # 1.0f, and 1016 MB
        self.assertTrue(P._float_like(one)); self.assertFalse(P._float_like(0x13600000)); self.assertFalse(P._float_like(0x8c800000))
        img = Image().put(0x100, arm64.size_movz(8, one), NOP, arm64.size_movz(9, one))
        self.assertTrue(all(c['score'] < 0.3 for c in P.probe(img.data())['pools']))
        fmov = 0x1e270000 | (8 << 5) | 0                                                # fmov s0, w8
        self.assertEqual(P.probe(Image().put(0x100, arm64.size_movz(8, 0x13600000), fmov).data())['pools'], [])

    def test_heap_and_region_are_linked_to_the_pools(self):
        img = Image(0x10000).put(0x100, arm64.pair_lo(8, 1920), arm64.pair_hi(8, 1080)) \
            .put(0x200, arm64.size_movz(8, 310 * MB), NOP, arm64.size_movz(8, 1544 * MB)) \
            .put(0x8000, arm64.size_movz(21, 2248 * MB)).put(0x9000, arm64.size_movz(21, 400 * MB)) \
            .put64(0xa000, 2254 * MB).put64(0xa100, 3000 * MB).put64(0xa200, 4096 * MB)
        g = P.probe(img.data())['pools']
        self.assertEqual([c['offset'] for c in g[:2]], [0x200, 0x208])
        self.assertEqual(offsets(g, 0.6), {0x200, 0x208, 0x8000, 0xa000})
        self.assertIn('310 + 1544 MB', by(g, 0x8000)['note'])
        self.assertEqual((by(g, 0xa000)['kind'], by(g, 0xa000)['value']), ('u64', 2254 * MB))
        self.assertLess(by(g, 0xa100)['score'], 0.6)                                    # a size with no heap under it
        self.assertNotIn(0xa200, offsets(g))                                            # a power of two is not reported


class Report(unittest.TestCase):
    def image(self):
        return Image(0x10000).put(0x100, arm64.pair_lo(8, 1920), arm64.pair_hi(8, 1080)).put(0x180, arm64.orr_imm(8, 1024 << 32, 1)) \
            .put(0x200, arm64.size_movz(8, 310 * MB), NOP, arm64.size_movz(8, 1544 * MB)).put(0x4000, 1920, 1080)

    def test_probe_is_sorted_and_unique(self):
        g = P.probe(self.image().data())
        for rows in g.values():
            self.assertEqual(rows, sorted(rows, key=lambda c: (-c['score'], c['offset'])))
            self.assertEqual(len({c['offset'] for c in rows}), len(rows))
        self.assertEqual(json.loads(json.dumps(g))['res'][0]['offset'], 0x100)

    def test_draft_table(self):
        t = P.draft_table(P.probe(self.image().data()))
        rows = [l.split('\t') for l in t.splitlines() if not l.startswith('#')]
        self.assertEqual(rows[0], ['offset', 'kind', 'was', 'group', 'score', 'note'])
        self.assertEqual([r[3] for r in rows[1:]], ['res'] * 4 + ['pools'] * 2 + ['shadow'])
        self.assertEqual(rows[1][:3], ['0x100', 'pair_lo', hex(arm64.pair_lo(8, 1920))])
        self.assertIn('DRAFT', t.splitlines()[0])
        self.assertEqual(len(P.draft_table(P.probe(self.image().data()), limit=2).splitlines()), 4)

    def test_compare_with_known_sites(self):
        g = P.probe(self.image().data())
        c = P.compare(g, {0x100: 'swap chain', 0x4004: 'display height', 0x7000: 'a logic patch'})
        self.assertEqual((sorted(c['found']), c['missed'], c['recall']), ([0x100, 0x4004], {0x7000: 'a logic patch'}, 0.667))
        self.assertEqual(P.compare(g, {})['recall'], None)

    def test_known_from_table_and_cli(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / 'main.bin').write_bytes(self.image().data())
            (d / 't.tsv').write_text('# c\noffset\tkind\twas\tnow\tnote\n0x100\tu32\t0x1\t0x2\tswap chain\n0x7000\tu32\t0x1\t0x2\tlogic\n')
            self.assertEqual(P.known_from_table(d / 't.tsv'), {0x100: 'swap chain', 0x7000: 'logic'})
            before = (d / 'main.bin').read_bytes()
            out = io.StringIO()
            with redirect_stdout(out):
                rc = P.main([str(d / 'main.bin'), '--known', str(d / 't.tsv'), '--json', str(d / 'r.json'), '--tsv', str(d / 'r.tsv')])
            self.assertEqual(rc, 0)
            self.assertIn('confirmed sites: 1 of 2', out.getvalue()); self.assertIn('missed 0x7000', out.getvalue())
            self.assertEqual((d / 'main.bin').read_bytes(), before)                     # the binary is only read
            r = json.loads((d / 'r.json').read_text())
            self.assertEqual((r['known']['recall'], r['known']['found']), (0.5, [0x100]))
            self.assertTrue((d / 'r.tsv').read_text().startswith('# DRAFT'))

    def test_fe3h_profile_constants_are_the_kinds_the_probe_reports(self):
        """Every constant site of the FE3H profile is of a kind the probe emits; its logic patches (`fixed`) are out of scope."""
        prof = Path(__file__).resolve().parents[3] / 'recipes/fire-emblem-three-houses/fe3h_120.py'
        if not prof.is_file(): self.skipTest('no FE3H recipe in this checkout')
        known = P.known_from_profile(prof)
        self.assertEqual(len(known), 27)
        self.assertEqual(sum(1 for n in known.values() if n.startswith(('ui2d', 'text'))), 9)

    def test_odd_sizes(self):
        self.assertEqual(P.probe(b''), {'res': [], 'shadow': [], 'pools': [], 'cull': []})
        self.assertEqual(P.probe(b'\x00' * 7), {'res': [], 'shadow': [], 'pools': [], 'cull': []})

    def test_ascii_tag_literals_are_not_pools(self):
        # 0x33300000 ("03") and 0x4e500000 ("PN") are packed 2-byte ASCII tags, not heap sizes.
        self.assertTrue(P._ascii_tag_like(0x33300000))
        self.assertTrue(P._ascii_tag_like(0x4e500000))
        self.assertFalse(P._ascii_tag_like(0x12c00000))  # 300 MB
        self.assertFalse(P._ascii_tag_like(0x40000000))  # 1024 MB

    def test_find_aspect_constants_and_draft_table(self):
        f16_9 = struct.unpack('<I', struct.pack('<f', 16.0 / 9.0))[0]
        f9_16 = struct.unpack('<I', struct.pack('<f', 9.0 / 16.0))[0]
        d16_9 = struct.unpack('<Q', struct.pack('<d', 16.0 / 9.0))[0]
        img = Image().put(0x100, f16_9).put(0x104, f9_16).put64(0x200, d16_9)
        g = P.probe(img.data(), include_aspect=True)
        self.assertEqual(offsets(g['aspect']), {0x100, 0x104, 0x200})
        self.assertEqual(by(g['aspect'], 0x100)['kind'], 'f32_aspect')
        self.assertEqual(by(g['aspect'], 0x200)['kind'], 'f64_aspect')
        tsv = P.draft_table(g, min_score=0.6)
        self.assertIn('\taspect\t', tsv)


if __name__ == '__main__':
    unittest.main()
