"""Offline tests for the resolution patcher. No game files: sites are planted in a blank image.

  python3 -m unittest discover -s core/res_scaler/tests -t .

Two optional extras: with capstone installed the instruction words are also disassembled, and with
NXR_MAIN_PATCHED=<a stock main.patched.bin> the profile is checked against the real file (read only;
the apply and revert happen in memory).
"""
import os, struct, tempfile, unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from core.res_scaler import arm64, patcher
from core.res_scaler.__main__ import main as cli
from core.res_scaler.games import PROFILES
FULL = PROFILES['fe3h']
PROFILE = replace(FULL, sites=tuple(s for s in FULL.sites if s.group != FULL.shape_group), shape_group=None)      # 16:10 is our own code: core/tests/test_shape.py
from core.res_scaler.tiers import MB, NAMED, memory_plan, parse_resolution, validate

TIERS = ['1080p', '1152p', '1440p', '1800p', '2160p']
EXTRA = [(2880, 1620), (3520, 1980)]          # arbitrary 16:9 sizes between the named tiers
TABLES = Path(__file__).resolve().parent.parent / 'tables'

# The 3840x2160 words Track 1 ran live (recipes/fire-emblem-three-houses/res4k_patches.tsv on main).
TRACK1_4K = {
    0x1a2f750: 0xf00, 0x1a2f754: 0x870, 0xcb9f50: 0xf00, 0xcb9f54: 0x870,
    0x4c94e4: 0x5281e010, 0x4c94e8: 0x52810e00, 0x4c8978: 0xb2180fe8, 0x4c897c: 0xf2c10e08,
    0x4c880c: 0x52a46c08, 0x4c882c: 0x52b41008, 0x50d844: 0x52bb9015, 0x1a38fb8: 0xdce00000,
}


def stock_image() -> bytearray:
    data = bytearray(PROFILE.file_size)
    for s in PROFILE.sites: struct.pack_into('<Q' if s.width == 8 else '<I', data, s.offset, s.stock)
    return data


def changed_words(a, b, chunk=1 << 16) -> set:
    """Offsets of the 4-byte words that differ between two images of the same size."""
    out = set()
    for base in range(0, len(a), chunk):
        if a[base:base + chunk] != b[base:base + chunk]:
            out.update((base + i) & ~3 for i in range(min(chunk, len(a) - base)) if a[base + i] != b[base + i])
    return out


def target(name_or_size):
    w, h = NAMED[name_or_size] if isinstance(name_or_size, str) else name_or_size
    return patcher.target_for(PROFILE, w, h)


ALL = tuple(PROFILE.groups)


class Encodings(unittest.TestCase):
    def test_known_words(self):
        self.assertEqual(arm64.movz(0, 0x438), 0x52808700)                    # mov w0,#0x438 (stock)
        self.assertEqual(arm64.movz(16, 0xf00), 0x5281e010)                   # mov w16,#0xf00 (Track 1)
        self.assertEqual(arm64.orr_imm(16, 0x780, 0), 0x32190ff0)             # mov w16,#0x780 (stock, orr form)
        self.assertEqual(arm64.orr_imm(8, 0x78000000780, 1), 0xb2190fe8)      # mov x8,#0x78000000780 (stock)
        self.assertEqual(arm64.pair_lo(8, 1920), 0xb2190fe8)
        self.assertEqual(arm64.pair_lo(8, 3840), 0xb2180fe8)                  # Track 1
        self.assertEqual(arm64.pair_hi(8, 1080), 0xf2c08708)                  # movk x8,#0x438,lsl #32 (stock)
        self.assertEqual(arm64.pair_hi(8, 2160), 0xf2c10e08)
        self.assertEqual(arm64.size_movz(8, 0x13600000), 0x52a26c08)          # pool A (stock)
        self.assertEqual(arm64.size_movz(21, 0x8c800000), 0x52b19015)         # main heap (stock)

    def test_orr_only_takes_runs_of_ones(self):
        for v in (0x780, 0xf00, 0x3c0, 0xff, 0x80000001):
            self.assertIsNotNone(arm64.orr_imm(1, v, 0), hex(v))
        for v in (2560, 3200, 2880, 0, 0xffffffff, 0x505):
            self.assertIsNone(arm64.orr_imm(1, v, 0), hex(v))

    def test_orr_round_trip(self):
        for sf, values in ((0, (0x780, 0xf00, 0x1, 0x7fffffff, 0xaaaaaaaa, 0xff00ff00)),
                           (1, (0x78000000780, 0xf0000000f00, 0x1, 0xffff0000ffff0000, 0x5555555555555555, 1 << 63))):
            for v in values:
                w = arm64.orr_imm(9, v, sf)
                self.assertEqual(arm64.decode_orr_imm(w), (sf, 9, v), hex(v))

    def test_pair_falls_back_to_movz(self):
        # 2560 and 3200 are not logical immediates: movz x8,#W, then the movk supplies the height
        for w in (2560, 3200, 2880):
            word = arm64.pair_lo(8, w)
            self.assertEqual(arm64.decode_mov_wide(word), ('movz', 1, 8, w, 0))
            self.assertEqual(arm64.decode_pair_lo(word), (8, w))
        self.assertEqual(arm64.pair_lo(8, 2560), 0xd2814008)

    def test_pair_value(self):
        # either form of the pair leaves x8 = W | H << 32
        for w, h in [NAMED[t] for t in TIERS] + EXTRA:
            lo, hi = arm64.pair_lo(8, w), arm64.pair_hi(8, h)
            d = arm64.decode_orr_imm(lo)
            x8 = d[2] if d else arm64.decode_mov_wide(lo)[3]
            _, _, _, imm, hw = arm64.decode_mov_wide(hi)
            x8 = (x8 & ~(0xffff << (16 * hw))) | (imm << (16 * hw))
            self.assertEqual(x8, w | (h << 32), f'{w}x{h}')

    def test_compare(self):
        self.assertEqual(arm64.cmp_imm(8, 1920), 0x711e011f)            # cmp w8, #0x780
        self.assertEqual(arm64.cmp_imm(9, 1080), 0x7110e13f)
        for v in (1920, 2560, 3840, 2160): self.assertEqual(arm64.decode_cmp_imm(arm64.cmp_imm(8, v)), (8, v))
        self.assertIsNone(arm64.decode_cmp_imm(0x5280f00a))             # a mov is not a compare
        with self.assertRaises(ValueError): arm64.cmp_imm(8, 5120)

    def test_rejects_out_of_range(self):
        self.assertRaises(ValueError, arm64.movz, 0, 0x10000)
        self.assertRaises(ValueError, arm64.size_movz, 8, 0x13608000)
        self.assertRaises(ValueError, arm64.size_movz, 8, 0x100000000)

    def test_fixed_words_disassemble(self):
        try:
            from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
        except ImportError:
            self.skipTest('capstone not installed')
        md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        def dis(word, addr=0):
            i = next(md.disasm(struct.pack('<I', word), addr))
            return f'{i.mnemonic} {i.op_str}'
        want = {0x4b4aa4: 'ldp s2, s3, [x10, #0x38]', 0x4b4ab8: 'ucvtf s1, s1, #1', 0x4bfa74: 'ldr w10, [x9, #0x3c]',
                0x4bfa7c: 'cset w8, hi', 0x4bfa80: 'lsl w10, w10, w8', 0x4bfa88: 'ldr s2, [x9, #0x38]',
                0x4bfaa8: 'ucvtf s3, w10', 0x389a50: 'bl #0x53b780', 0x389a54: 'b #0x389a70'}
        for s in PROFILE.sites:
            if s.kind == 'fixed': self.assertEqual(dis(s.arg, s.offset), want[s.offset], hex(s.offset))
        self.assertEqual(dis(arm64.pair_lo(8, 2560)), 'mov x8, #0xa00')
        self.assertEqual(dis(arm64.pair_hi(8, 1440)), 'movk x8, #0x5a0, lsl #32')
        self.assertEqual(dis(arm64.movz(16, 3200)), 'mov w16, #0xc80')
        self.assertEqual(dis(arm64.size_movz(8, 0x18600000)), 'mov w8, #0x18600000')


class GameCubeBuffer(unittest.TestCase):
    """Sites sized by the emulator's own buffer: a whole multiple of 640x528."""
    SITES = (patcher.Site('res', 0, 'mov32', 0x5280f002, (2, 'gc_w'), ''), patcher.Site('res', 4, 'mov32', 0x5280c603, (3, 'gc_h'), ''),
             patcher.Site('res', 8, 'mov_f32', 0x52a89e08, (8, 'gc_w'), ''), patcher.Site('res', 12, 'mov_f32', 0x52a898c8, (8, 'gc_h'), ''))

    def words(self, w, h): return [patcher.encode(s, patcher.Target(w, h, None), False) for s in self.SITES]

    def test_stock_size_gives_the_stock_words(self):
        self.assertEqual(self.words(1920, 1080), [s.stock for s in self.SITES])

    def test_4k_words(self):                     # the words that ran live
        self.assertEqual(self.words(3840, 2160), [0x5281e002, 0x52818c03, 0x52a8ae08, 0x52a8a8c8])

    def test_every_size_is_read_back(self):
        for w, h in ((2560, 1440), (3200, 1800), (3840, 2160), (2880, 1620)):
            for s, v in zip(self.SITES, self.words(w, h)): self.assertIsNotNone(patcher.decode(s, v, (1920, 1080)), (w, s.arg))
        self.assertIsNone(patcher.decode(self.SITES[2], 0x52a80008, (1920, 1080)))


class Tiers(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_resolution('1440p'), (2560, 1440))
        self.assertEqual(parse_resolution('4K'), (3840, 2160))
        self.assertEqual(parse_resolution('3200x1800'), (3200, 1800))
        self.assertRaises(ValueError, parse_resolution, 'big')

    def test_the_games_own_size_is_always_valid(self):
        validate(1600, 900, (1600, 900), allow_aspect=True)
        self.assertRaises(ValueError, validate, 1608, 900, (1600, 900), allow_aspect=True)

    def test_validate(self):
        for w, h in [NAMED[t] for t in TIERS] + EXTRA: validate(w, h, (1920, 1080))
        for w, h in ((2560, 1080), (1366, 768), (1280, 720), (2000, 1125), (3440, 1440)):
            self.assertRaises(ValueError, validate, w, h, (1920, 1080))

    def test_4k_memory_is_what_ran_live(self):
        s = target('2160p').memory.sizes
        self.assertEqual((s['pool_a'], s['pool_b'], s['main_heap'], s['region1']), (0x23600000, 0xa0800000, 0xdc800000, 0xdce00000))

    def test_1080p_memory_is_stock(self):
        m = target('1080p').memory
        self.assertEqual(m.sizes, PROFILE.memory.stock)
        self.assertIsNone(m.app_pool_mb)

    def test_tier_sizes(self):
        want = {'1440p': (0x18600000, 0x71800000, 0xa2800000, 0xa2e00000, 352, 4096),
                '1800p': (0x1d600000, 0x86800000, 0xbc800000, 0xbce00000, 768, 6144),   # verified live; the computed 4352 crashed
                '2160p': (0x23600000, 0xa0800000, 0xdc800000, 0xdce00000, 1280, 6144)}
        for name, (a, b, heap, region, grow, pool) in want.items():
            m = target(name).memory
            self.assertEqual((m.sizes['pool_a'], m.sizes['pool_b'], m.sizes['main_heap'], m.sizes['region1'], m.growth_mb, m.app_pool_mb),
                             (a, b, heap, region, grow, pool), name)
        self.assertEqual(target('2160p').memory.app_pool_floor_mb, 4864)
        self.assertTrue(target('2160p').memory.app_pool_verified)
        self.assertTrue(target('1440p').memory.app_pool_verified)
        self.assertTrue(target('1800p').memory.app_pool_verified)

    def test_memory_invariants(self):
        stock = PROFILE.memory.stock
        prev = None
        for w, h in [NAMED[t] for t in TIERS] + EXTRA:
            m = memory_plan(PROFILE.memory, w, h)
            s = m.sizes
            grow = (s['pool_a'] - stock['pool_a']) + (s['pool_b'] - stock['pool_b'])
            self.assertEqual(s['main_heap'] - stock['main_heap'], grow)           # the heap grows by what the pools grow
            self.assertEqual(s['region1'] - s['main_heap'], stock['region1'] - stock['main_heap'])
            self.assertTrue(all(v % 0x10000 == 0 and v <= 0xffff0000 for v in s.values()))
            # each pool gets at least its pixel-proportional share of the growth measured at 4K
            share = (w * h - 1920 * 1080) / (3840 * 2160 - 1920 * 1080)
            self.assertGreaterEqual(s['pool_a'] - stock['pool_a'], 256 * MB * share - 1)
            self.assertGreaterEqual(s['pool_b'] - stock['pool_b'], 1024 * MB * share - 1)
            self.assertLess(grow, 1280 * MB * share + 2 * 16 * MB + 1)             # and no more than one rounding step each
        for name in TIERS:                                                         # more pixels never means less memory
            cur = target(name).memory
            if prev: self.assertGreaterEqual(cur.sizes['main_heap'], prev.sizes['main_heap'])
            prev = cur

    def test_too_large_is_refused(self):
        self.assertRaises(ValueError, patcher.target_for, PROFILE, 5120, 2880)   # the heap size is a 32-bit load


class Patching(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = stock_image()

    def fresh(self): return bytearray(self.stock)

    def apply(self, data, tgt, groups=ALL):
        writes, problems = patcher.plan(PROFILE, data, tgt, groups)
        self.assertEqual(problems, [])
        patcher.apply_to(data, writes)
        return writes

    def test_profile_is_well_formed(self):
        offs = [s.offset for s in PROFILE.sites]
        self.assertEqual(len(offs), len(set(offs)))
        spans = sorted((s.offset, s.offset + s.width) for s in PROFILE.sites)
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), 'sites overlap')
        self.assertTrue(all(s.group in PROFILE.groups and s.offset % 4 == 0 and s.offset + s.width <= PROFILE.file_size for s in PROFILE.sites))
        self.assertEqual({s.group for s in PROFILE.sites if s.kind == 'fixed'}, set(PROFILE.fixed_groups))
        spans = sorted((s.offset, s.offset + s.width) for s in FULL.sites)
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])))                                  # the 16:10 code covers no other site
        self.assertEqual({s for _, _, s in patcher.states(PROFILE, self.stock)}, {'stock'})

    def test_4k_matches_track1(self):
        data = self.fresh()
        self.apply(data, target('2160p'), ('res', 'pools'))
        for off, word in TRACK1_4K.items():
            width = 8 if off == 0x1a38fb8 else 4
            self.assertEqual(int.from_bytes(data[off:off + width], 'little'), word, hex(off))
        self.assertEqual(changed_words(data, self.stock), set(TRACK1_4K))         # and nothing else moved

    def test_every_tier_encodes_applies_and_reverts(self):
        for size in TIERS + EXTRA:
            with self.subTest(size=size):
                tgt = target(size)
                data = self.fresh()
                first = self.apply(data, tgt)
                is_stock = (tgt.w, tgt.h) == (1920, 1080)
                self.assertEqual(len(first), 0 if is_stock else len(PROFILE.sites))
                for site, cur, st in patcher.states(PROFILE, data):               # every word is one the patcher recognizes
                    self.assertIsNotNone(st, f'{site.offset:#x} {cur:#x}')
                self.assertEqual(self.apply(data, tgt), [])                        # idempotent
                snapshot = bytes(data)
                self.apply(data, tgt)
                self.assertEqual(bytes(data), snapshot)
                self.apply(data, None)                                             # revert
                self.assertEqual(data, self.stock)

    def test_only_listed_sites_change(self):
        data = self.fresh()
        self.apply(data, target('1440p'))
        allowed = set()
        for s in PROFILE.sites: allowed.update(range(s.offset, s.offset + s.width, 4))
        self.assertLessEqual(changed_words(data, self.stock), allowed)

    def test_1080p_is_stock(self):
        data = self.fresh()
        self.assertEqual(self.apply(data, target('1080p')), [])
        self.apply(data, target('2160p'))
        self.apply(data, target('1080p'))                                          # 1080p on a patched file = revert
        self.assertEqual(data, self.stock)

    def test_switching_tiers(self):
        data = self.fresh()
        for name in ('2160p', '1440p', '1800p', '1440p'):
            self.apply(data, target(name))
            direct = self.fresh(); self.apply(direct, target(name))
            self.assertEqual(data, direct, name)                                   # same bytes as going there from stock
            self.assertEqual(patcher.summary(PROFILE, data)['res'], '%dx%d' % NAMED[name])
        self.apply(data, None)
        self.assertEqual(data, self.stock)

    def test_groups_are_independent(self):
        data = self.fresh()
        self.apply(data, target('2160p'), ('output', 'ui2d'))
        s = patcher.summary(PROFILE, data)
        self.assertEqual((s['res'], s['pools'], s['output'], s['ui2d'], s['text']), ('stock', 'stock', '3840x2160', 'patched', 'stock'))
        self.apply(data, None, ('ui2d',))
        self.assertEqual(patcher.summary(PROFILE, data)['ui2d'], 'stock')
        self.assertEqual(patcher.summary(PROFILE, data)['output'], '3840x2160')

    def test_fixed_groups_do_not_depend_on_the_tier(self):
        words = []
        for name in ('1440p', '1800p', '2160p'):
            data = self.fresh(); self.apply(data, target(name), tuple(PROFILE.fixed_groups))
            words.append(bytes(data))
        self.assertEqual(len(set(words)), 1)

    def test_unknown_bytes_stop_everything(self):
        data = self.fresh()
        struct.pack_into('<I', data, 0x4c94e4, 0xd503201f)                         # a nop where the mov should be
        before = bytes(data)
        writes, problems = patcher.plan(PROFILE, data, target('1440p'), ALL)
        self.assertEqual(len(problems), 1)
        self.assertIn('0x4c94e4', problems[0])
        self.assertEqual(bytes(data), before)
        _, problems = patcher.plan(PROFILE, data, None, ALL)                       # a revert refuses too
        self.assertEqual(len(problems), 1)
        writes, problems = patcher.plan(PROFILE, data, target('1440p'), ('pools',))  # another group is still fine
        self.assertEqual((len(writes), problems), (4, []))

    def test_implausible_values_are_unknown(self):
        for off, word in ((0x1a2f750, 1921), (0xcb9f54, 100), (0x4c880c, 0x52a00008), (0x1a38fb8, 0x8ce00001), (0x4c8978, 0xd2800009)):
            data = self.fresh()
            data[off:off + 4] = struct.pack('<I', word)
            _, problems = patcher.plan(PROFILE, data, target('1440p'), ALL)
            self.assertEqual(len(problems), 1, hex(off))

    def test_wrong_file_and_group(self):
        _, problems = patcher.plan(PROFILE, bytearray(1024), target('1440p'), ALL)
        self.assertIn('expected', problems[0])
        _, problems = patcher.plan(PROFILE, self.fresh(), target('1440p'), ('nope',))
        self.assertIn('no group', problems[0])

    def test_file_round_trip_and_cli(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(PROFILES, fe3h=PROFILE):
            p = Path(d) / 'main.patched.bin'
            p.write_bytes(self.stock)
            self.assertEqual(cli([str(p), '--res', '1440p', '--dry-run']), 0)
            self.assertEqual(p.read_bytes(), self.stock)                           # a dry run writes nothing
            self.assertEqual(cli([str(p), '--res', '1440p']), 0)
            patched = p.read_bytes()
            self.assertNotEqual(patched, self.stock)
            self.assertEqual(cli([str(p), '--res', '2560x1440']), 0)
            self.assertEqual(p.read_bytes(), patched)
            self.assertEqual(cli([str(p), '--status']), 0)
            self.assertEqual(cli([str(p), '--res', '1440p', '--with', 'text']), 0)
            self.assertEqual(patcher.summary(PROFILE, p.read_bytes())['text'], 'patched')
            self.assertEqual(cli([str(p), '--revert']), 0)                         # reverts every group, text too
            self.assertEqual(p.read_bytes(), self.stock)
            self.assertEqual(cli([str(p), '--res', '2560x1080']), 2)               # not 16:9
            self.assertEqual(p.read_bytes(), self.stock)

    def test_protected_paths(self):
        for path in ('/Applications/Fire Emblem Three Houses.app/Contents/Resources/dm/main.patched.bin', '/x/010055D009F78000_build/dm/main.patched.bin'):
            n, problems = patcher.patch_file(PROFILE, Path(path), target('1440p'), ALL)
            self.assertEqual(n, 0)
            self.assertIn('refusing', problems[0])

    def test_committed_tables_match(self):
        want = {'fe3h_1.2.0_1440p.tsv': ('1440p', PROFILE.default_groups), 'fe3h_1.2.0_1800p.tsv': ('1800p', PROFILE.default_groups),
                'fe3h_1.2.0_2160p.tsv': ('2160p', PROFILE.default_groups), 'fe3h_1.2.0_2160p_2d_only.tsv': ('2160p', ('output', 'ui2d'))}
        for name, (tier, groups) in want.items():
            self.assertEqual((TABLES / name).read_text(), patcher.table(PROFILE, target(tier), groups), name)

    def test_table_rows_apply_like_the_patcher(self):
        # a table is offset / kind / was / now: applying its rows by hand gives the patcher's bytes
        data = self.fresh()
        for line in patcher.table(PROFILE, target('1800p'), ALL).splitlines():
            if line.startswith(('#', 'offset')): continue
            off, kind, was, now, _ = line.split('\t')
            fmt = '<Q' if kind == 'u64' else '<I'
            self.assertEqual(struct.unpack_from(fmt, data, int(off, 16))[0], int(was, 16))
            struct.pack_into(fmt, data, int(off, 16), int(now, 16))
        direct = self.fresh(); self.apply(direct, target('1800p'))
        self.assertEqual(data, direct)


class TwoDScaleMath(unittest.TestCase):
    """What the ui2d words compute, in Python, against what the stock code computes at the stock size."""
    LADDER = {0: (1920, 1080), 5: (1280, 720), 7: (1920, 540), 9: (1280, 360)}

    @staticmethod
    def stock(ladder, idx, two_view):
        sx, sy = ladder[idx][0] / ladder[0][0], ladder[idx][1] / ladder[0][1]
        return sx, (2 * sy if two_view else sy)

    @staticmethod
    def patched_2d_stage(ladder, idx, two_view):          # 0x4b4aa4, 0x4b4ab8: divisor = entry 7, height halved first
        sx, sy = ladder[idx][0] / ladder[7][0], (ladder[idx][1] / 2) / ladder[7][1]
        return sx, (2 * sy if two_view else sy)

    @staticmethod
    def patched_3d_pass(ladder, idx, two_view):           # 0x4bfa74..: divisor height = 540 << (one view)
        return ladder[idx][0] / ladder[7][0], ladder[idx][1] / (ladder[7][1] << (0 if two_view else 1))

    def test_identical_at_stock(self):
        for idx, two in ((0, False), (5, False), (7, True), (9, True)):
            self.assertEqual(self.patched_2d_stage(self.LADDER, idx, two), self.stock(self.LADDER, idx, two))
        for idx, two in ((0, False), (5, False)):
            self.assertEqual(self.patched_3d_pass(self.LADDER, idx, two), self.stock(self.LADDER, idx, two))
        # the 3D pass divides two-view entries by entry 7 in stock as well
        self.assertEqual(self.patched_3d_pass(self.LADDER, 9, True), (1280 / 1920, 360 / 540))

    def test_scale_follows_the_target(self):
        for w, h in [NAMED[t] for t in TIERS] + EXTRA:
            ladder = dict(self.LADDER); ladder[0] = (w, h)
            self.assertEqual(self.stock(ladder, 0, False), (1.0, 1.0))                       # the bug: always 1
            self.assertEqual(self.patched_2d_stage(ladder, 0, False), (w / 1920, h / 1080))
            self.assertEqual(self.patched_3d_pass(ladder, 0, False), (w / 1920, h / 1080))
            self.assertEqual(self.patched_2d_stage(ladder, 5, False), (1280 / 1920, 720 / 1080))  # handheld unchanged


@unittest.skipUnless(os.environ.get('NXR_MAIN_PATCHED'), 'set NXR_MAIN_PATCHED to a stock main.patched.bin to check the real file (read only)')
class RealBinary(unittest.TestCase):
    def test_stock_file(self):
        stock = Path(os.environ['NXR_MAIN_PATCHED']).read_bytes()
        self.assertEqual(len(stock), PROFILE.file_size)
        self.assertEqual({s for _, _, s in patcher.states(PROFILE, stock)}, {'stock'})
        for name in TIERS:
            data = bytearray(stock)
            writes, problems = patcher.plan(PROFILE, data, target(name), ALL)
            self.assertEqual(problems, [])
            patcher.apply_to(data, writes)
            writes, problems = patcher.plan(PROFILE, data, None, ALL)
            patcher.apply_to(data, writes)
            self.assertEqual(bytes(data), stock, name)


class UltrawideAspect(unittest.TestCase):
    def test_parse_and_validate_ultrawide(self):
        self.assertEqual(parse_resolution('uw1440p', allow_aspect=True), (3440, 1440))
        self.assertEqual(parse_resolution('uw1080p', allow_aspect=True), (2560, 1080))
        self.assertEqual(parse_resolution('1920x1200', allow_aspect=True), (1920, 1200))
        for w, h in ((2560, 1080), (3440, 1440), (5120, 2160), (5120, 1440), (1920, 1200)):
            validate(w, h, (1920, 1080), allow_aspect=True)
        for bad in ((1280, 720), (1000, 1000), (2562, 1080)):
            self.assertRaises(ValueError, validate, bad[0], bad[1], (1920, 1080), True)
        mp = memory_plan(PROFILE.memory, 3440, 1440, allow_aspect=True)
        self.assertGreater(mp.growth_mb, 0)

    def test_aspect_site_encode_decode_revert(self):
        f16_9 = struct.unpack('<I', struct.pack('<f', 16.0 / 9.0))[0]
        f9_16 = struct.unpack('<I', struct.pack('<f', 9.0 / 16.0))[0]
        d16_9 = struct.unpack('<Q', struct.pack('<d', 16.0 / 9.0))[0]
        prof = patcher.Profile(
            name='aspect-test',
            file_size=0x40,
            memory=PROFILE.memory,
            sites=(
                patcher.Site('aspect', 0x08, 'f32_aspect', f16_9, 'wh', '16:9 wh'),
                patcher.Site('aspect', 0x0c, 'f32_aspect', f9_16, 'hw', '9:16 hw'),
                patcher.Site('aspect', 0x10, 'f64_aspect', d16_9, 'wh', '16:9 f64'),
            ),
            groups={'aspect': 'aspect ratio'},
            default_groups=('aspect',),
        )
        stock = bytearray(0x40)
        struct.pack_into('<II', stock, 0x08, f16_9, f9_16)
        struct.pack_into('<Q', stock, 0x10, d16_9)
        data = bytearray(stock)
        t = patcher.target_for(prof, 3440, 1440, allow_aspect=True)
        writes, probs = patcher.plan(prof, data, t, ('aspect',))
        self.assertEqual(probs, [])
        patcher.apply_to(data, writes)
        self.assertAlmostEqual(struct.unpack_from('<f', data, 0x08)[0], 3440 / 1440, places=5)
        self.assertAlmostEqual(struct.unpack_from('<f', data, 0x0c)[0], 1440 / 3440, places=5)
        self.assertAlmostEqual(struct.unpack_from('<d', data, 0x10)[0], 3440 / 1440, places=9)
        self.assertEqual(patcher.summary(prof, data)['aspect'], 'patched')
        rw, probs = patcher.plan(prof, data, None, ('aspect',))
        self.assertEqual(probs, [])
        patcher.apply_to(data, rw)
        self.assertEqual(data, stock)



class SizesAboveTheBase(unittest.TestCase):
    def test_a_container_can_need_room_of_its_own(self):
        from core.res_scaler import tiers
        MB = tiers.MB
        mem = tiers.MemoryModel(base=(1600, 900), ref=(3840, 2160), stock={'pool': 100 * MB, 'root': 1000 * MB, 'os': 1100 * MB}, step=MB,
                                ref_growth={'pool': 400 * MB, 'root': 96 * MB, 'os': 96 * MB}, containers={'root': ('pool',), 'os': ('pool',)},
                                app_pool_stock_mb=1200, app_pool_headroom_mb=0, app_pool_step_mb=1, app_pool_verified_mb={})
        plan = tiers.memory_plan(mem, 3840, 2160)
        self.assertEqual({k: v // MB for k, v in plan.sizes.items()}, {'pool': 500, 'root': 1496, 'os': 1596})
        self.assertEqual((plan.growth_mb, plan.app_pool_mb), (496, 1696))          # one holds the other: its own room counts once

    def test_a_stock_word_can_be_the_targets_own(self):
        import struct
        from core.res_scaler import arm64, patcher, tiers
        mem = tiers.MemoryModel(base=(1600, 900), ref=(2560, 1440), stock={}, ref_growth={}, containers={}, step=1, app_pool_stock_mb=1, app_pool_headroom_mb=0,
                                app_pool_step_mb=1, app_pool_verified_mb={})
        S = patcher.Site
        sites = (S('res', 0, 'mov64', arm64.movz(8, 1920, 0, 1), (8, 'w'), ''), S('res', 4, 'pair_hi', arm64.movk(8, 1080, 2, 1), (8, 'h'), ''),
                 S('res', 8, 'movk64_f32', arm64.movk(8, 0x44c8, 3, 1), (8, 'w'), ''), S('res', 12, 'mov64_f32', arm64.movz(8, 0x44f0, 1, 1), (8, 'w'), ''))
        prof = patcher.Profile('t', 16, mem, sites, {'res': ''}, ('res',))
        stock = bytearray(b''.join(struct.pack('<I', s.stock) for s in sites))
        self.assertEqual(patcher.summary(prof, stock)['res'], 'stock')
        for w, h in ((1920, 1080), (2560, 1440)):
            data = bytearray(stock); writes, problems = patcher.plan(prof, data, patcher.target_for(prof, w, h), ('res',))
            self.assertEqual(problems, []); patcher.apply_to(data, writes)
            self.assertEqual(patcher.summary(prof, data)['res'], f'{w}x{h}')
            back, _ = patcher.plan(prof, data, None, ('res',)); patcher.apply_to(data, back); self.assertEqual(data, stock)
        half = bytearray(stock); half[0:4] = struct.pack('<I', arm64.movz(8, 2560, 0, 1))
        self.assertEqual(patcher.summary(prof, half)['res'], 'mixed')


if __name__ == '__main__':
    unittest.main()
