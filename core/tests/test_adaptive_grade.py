"""Offline tests of the scene-adaptive grade: core/shaders/adaptive_grade.metal, its Python reference, its two patchers
(core/shader_patcher/adaptive_grade.py) and the proposed recipe patches.

    python3 -m unittest core.tests.test_adaptive_grade -v

Layers as in test_core.py: the reference and hand-written fixtures always; the Metal compiler and the calibration
harness's probe (the shader's own functions against the reference) when present; FE3H's build when on this Mac.
"""
import itertools, json, math, subprocess, tempfile, unittest
from pathlib import Path

from core.shader_patcher import adaptive_grade as ag_patch, apply as apply_mod, patchers          # noqa: F401 (registers the patchers)
from core.shader_patcher.msl import PatchError
from core.shaders import adaptive_grade_ref as ref, reference
from core.tests import fixtures
from core.tests.test_core import EXTRACT, HAVE_GAME, HAVE_METAL, LIB, REPO, TITLE

SHADERS = REPO / 'core/shaders'
PROPOSED = REPO / 'recipes/fire-emblem-three-houses/adaptive_grade_patches.json'
AGX = dict(exposure=0.78, slope=1.12, power=1.25, saturation=1.15)                               # the recipe's agx_hdr look
KEYS = [-10 + 0.05 * i for i in range(281)]                                                      # -10 .. 4 stops
SKIES = [i / 12 for i in range(13)]                                                              # post_light's sky share comes in twelfths
GREYS = [0.18 * 2.0 ** (-9 + 0.25 * i) for i in range(61)]                                       # -9 .. +6 stops around the pivot


def display(hdr, e):
    """What the patched composite writes for an HDR colour: grade, AgX, guard, 8-bit sRGB codes."""
    return tuple(ref.srgb_code(v) for v in ref.guard_display(reference.agx(ref.tone(hdr, e), **AGX)))


def adapt_fixture():
    """The adaptation pass's shape: last frame's exposure and the measured luminance, one float each, into output 0."""
    b = ['    float2 _163 = float2(0.5);', fixtures.sample('_36', 0, '_163', 'x', 'float'), fixtures.sample('_38', 1, '_163', 'x', 'float'),
         '    float _75 = _38 * (1.0 / _36);', f'    float _115 = {fixtures.C3}.x / (_75 + 9.9999997473787516355514526367188e-06);',
         '    out.m_40.x = _115;', '    out.m_40.y = _115;', '    out.m_40.z = _115;', '    out.m_40.w = 1.0;']
    return fixtures.shader([fixtures.tex(0), fixtures.tex(1)], 1, b)


def composite(post_light=True, agx=True, **kw):
    t = fixtures.composite()
    if agx: t, _ = patchers.apply(t, 'agx_hdr', 'filmic_to_agx')
    t, _ = patchers.apply(t, 'sun_post', 'sun_post', scene='fp_t_tcb_C', adapted='fp_t_tcb_C', shaft='fp_t_tcb_10', bloom='fp_t_tcb_10',
                          post_light=post_light, **({'gbuf_slot': 4} if post_light else {}))
    return patchers.apply(t, 'adaptive_grade', 'adaptive_grade', adapted='fp_t_tcb_C', **kw)


class Environment(unittest.TestCase):
    def test_weights_sum_to_one_and_stay_in_range(self):
        for k, s in itertools.product(KEYS, SKIES):
            e = ref.classify(k, s)
            self.assertAlmostEqual(e['ext'] + e['int'] + e['shd'], 1.0, places=12)
            for n in ('ext', 'int', 'shd', 'dark'): self.assertTrue(-1e-12 <= e[n] <= 1.0 + 1e-12, (k, s, n, e[n]))

    def test_the_calibrated_places(self):
        # keys measured offline on the captured frames (docs/adaptive_grade_handoff.md), no sky on the grid in any of them
        for key, name, least in ((-2.21, 'ext', 0.95), (-1.74, 'ext', 0.99), (-2.71, 'shd', 0.9), (-3.56, 'int', 0.99), (-4.0, 'int', 0.99), (-3.31, 'int', 0.85)):
            self.assertGreaterEqual(ref.classify(key, 0.0)[name], least, (key, name))
        self.assertGreater(ref.classify(-3.56, 0.0)['dark'], 0.8); self.assertEqual(ref.classify(-2.71, 0.0)['dark'], 0.0)
        night = ref.classify(-5.0, 0.8)                                                           # open sky, no light: outdoors, shaded grade, toe protected
        self.assertEqual((night['int'], night['ext'], night['dark']), (0.0, 0.0, 1.0))
        self.assertGreater(ref.classify(-5.0, 0.5)['shd'], 0.6)

    def test_a_doorway_is_a_ramp(self):
        """The key moving 0.02 stops moves no weight by more than 7% and no grey by more than two 8-bit codes; and the relay's low-pass
        turns a full stop's jump of the measurement into steps no larger than that."""
        worst_w, worst_code = 0.0, 0
        prev = None
        for i in range(301):
            e = ref.classify(-5.0 + 0.02 * i, 0.0)
            px = [display((g, g, g), e)[1] for g in GREYS[::3]]
            if prev:
                worst_w = max(worst_w, *(abs(e[n] - prev[0][n]) for n in ('ext', 'int', 'shd', 'dark')))
                worst_code = max(worst_code, *(abs(a - b) for a, b in zip(px, prev[1])))
            prev = (e, px)
        self.assertLess(worst_w, 0.07); self.assertLessEqual(worst_code, 2)
        packed, keys = ref.relay_pack(1.0, 2.0 ** -3.6), []                                       # indoors, then the measurement jumps to daylight
        for _ in range(120): packed = ref.relay_pack(1.0, ref.relay_smooth(packed, 2.0 ** -2.6)); keys.append(ref.relay_key(packed)[0])
        steps = [b - a for a, b in zip([-3.6] + keys, keys)]
        self.assertTrue(all(-0.002 <= s <= 0.085 for s in steps), max(steps)); self.assertAlmostEqual(keys[-1], -2.6, delta=0.03)   # it settles within the packed key's resolution times 1 / rate
        worst = 0
        for a, b in zip([-3.6] + keys, keys):
            ea, eb = ref.classify(a, 0.0), ref.classify(b, 0.0)
            worst = max(worst, *(abs(display((g, g, g), ea)[1] - display((g, g, g), eb)[1]) for g in GREYS[::3]))
        self.assertLessEqual(worst, 6)                                                            # the worst frame of a hard cut, about 2% of the range

    def test_one_sky_step_is_small(self):
        """post_light's sky share moves in twelfths: one step moves a grey by at most 3 codes of 255, at any key."""
        worst = 0
        for k in KEYS[100:200:4]:
            for a, b in zip(SKIES, SKIES[1:]):
                ea, eb = ref.classify(k, a), ref.classify(k, b)
                worst = max(worst, *(abs(display((g, g, g), ea)[1] - display((g, g, g), eb)[1]) for g in GREYS[::3]))
        self.assertLessEqual(worst, 3)


class Relay(unittest.TestCase):
    def test_round_trip(self):
        for ex in (1.0, 0.5, 0.25, 2.0, 7.37, 31.9):
            for lum in (0.001, 0.01, 0.0625, 0.21, 1.0, 9.0):
                p = ref.relay_pack(ex, lum)
                self.assertLess(abs(p - ex) / ex, 0.002 if ex < 0.5 else 0.001)                   # a shader that does not unpack: the exposure, nearly
                self.assertLess(abs(ref.relay_exposure(p) - ex), 0.5 / 1024 + 1e-9)
                key, have = ref.relay_key(p)
                self.assertTrue(have); self.assertAlmostEqual(key, math.log2(lum), delta=0.01 if ex < 8 else 0.12)

    def test_fe3h_exposure_of_one(self):
        p = ref.relay_pack(1.0, 0.2)
        self.assertLess(p - 1.0, 0.0005); self.assertEqual(ref.relay_exposure(p), 1.0)

    def test_nothing_packed(self):
        self.assertEqual(ref.relay_key(1.0), (ref.D['NXR_AG_KEY_DEFAULT'], False))
        e = ref.env(1.0, 0.0)
        self.assertGreater(e['shd'], 0.9)                                                         # no key: the plain daylight grade, no toe
        self.assertEqual(e['dark'], 0.0)
        self.assertEqual(ref.relay_pack(100.0, 0.2), 100.0)                                       # past the packing's reach: as the game wrote it


class Curve(unittest.TestCase):
    ENVS = [dict(ext=a, int=b, shd=1 - a - b, dark=d, key=k) for a in (0, 0.5, 1) for b in (0, 0.5, 1) if a + b <= 1 for d in (0, 1) for k in (-3.0, -1.0, 0.5)]

    def test_monotonic_for_every_mix(self):
        xs = [-12 + 0.02 * i for i in range(1001)]
        for e in self.ENVS:
            ys = [ref.curve(x, e)[0] for x in xs]
            slope = min((b - a) / 0.02 for a, b in zip(ys, ys[1:]))
            self.assertGreater(slope, 0.5, e)
            gains = [g * ref.exp2(ref.curve(math.log2(g / 0.18), e)[0] - math.log2(g / 0.18)) for g in GREYS]
            self.assertTrue(all(b > a for a, b in zip(gains, gains[1:])), e)                      # and so is the luminance that comes out

    def test_each_grade_does_what_it_says(self):
        base = dict(ext=0.0, int=0.0, shd=0.0, dark=0.0, key=-1.0)
        ext, shd, intr, dark = ({**base, 'ext': 1.0}, {**base, 'shd': 1.0}, {**base, 'int': 1.0}, {**base, 'dark': 1.0})
        self.assertLess(ref.curve(-3.2, ext)[0], -3.2 - 0.2)                                      # exterior: shadows down
        self.assertAlmostEqual(ref.curve(-8.0, ext)[0], -8.0, places=9)                           # ... and nothing at black
        self.assertLess(ref.curve(4.0, ext)[0], 4.0 - 0.3)                                        # highlights rolled off
        self.assertAlmostEqual(ref.curve(-1.0, shd)[0], -1.0, places=9)                           # shaded: the key maps to itself
        self.assertAlmostEqual((ref.curve(-0.9, shd)[0] - ref.curve(-1.1, shd)[0]) / 0.2, 1.0 + ref.D['NXR_AG_CLARITY'], delta=0.01)
        self.assertLess(abs(ref.curve(-1.0 + 1.6, shd)[0] - 0.6), 0.1)                            # at most a tenth of a stop anywhere
        self.assertGreater(ref.curve(-7.0, dark)[0], -7.0 + 0.4)                                  # dark: the toe is lifted
        self.assertEqual(ref.curve(0.0, dark)[0], 0.0)                                            # midtones are not
        self.assertLess(ref.curve(3.0, intr)[0], ref.curve(3.0, ext)[0])                          # interior rolls off earlier
        r, g, b = ref.tone((8.0, 8.0, 8.0), intr)
        self.assertTrue(r > g > b)                                                                # and stays warm
        self.assertAlmostEqual(ref.luma((r, g, b)), 8.0 * ref.exp2(ref.curve(math.log2(8 / 0.18), intr)[0] - math.log2(8 / 0.18)), places=6)

    def test_exp2_cubic(self):
        for i in range(-50, 51): self.assertAlmostEqual(ref.exp2(i / 100) / 2.0 ** (i / 100), 1.0, delta=0.0015)


class Guard(unittest.TestCase):
    def test_no_pure_white_no_pure_black_anywhere(self):
        vals = [0.0, 1e-5, 1e-4, 0.001, 0.01, 0.1, 0.5, 0.79, 0.8, 0.85, 0.9, 0.95, 0.99, 0.999, 1.0, 1.5]
        for c in itertools.product(vals, repeat=3):
            codes = [ref.srgb_code(v) for v in ref.guard_display(c)]
            self.assertLessEqual(max(codes), 253, c); self.assertGreaterEqual(max(codes), 1, c)   # clip: every channel 255; crush: every channel 0

    def test_through_the_whole_range(self):
        """HDR from nothing to far past the tonemap's range, in every environment: no channel at 255, never all three at 0."""
        for e in Curve.ENVS:
            for g in [0.0, 1e-9] + GREYS + [50.0, 1e3, 1e6]:
                for tint in ((1, 1, 1), (1, 0.6, 0.2), (0.2, 0.5, 1.0)):
                    codes = display(tuple(g * t for t in tint), e)
                    self.assertTrue(1 <= max(codes) <= 253, (e, g, tint, codes))

    def test_below_the_knee_nothing_moves(self):
        for v in (0.02, 0.2, 0.5, 0.8):
            self.assertEqual(ref.guard_display((v, v * 0.9, v * 0.5)), (v, v * 0.9, v * 0.5))
        m = [ref.guard_display((v / 1000,) * 3)[0] for v in range(1001)]
        self.assertTrue(all(b > a for a, b in zip(m, m[1:])))                                     # monotonic to the ceiling
        self.assertAlmostEqual(m[-1], ref.D['NXR_AG_CEIL'], places=9)


class Patchers(unittest.TestCase):
    def test_after_post_light(self):
        text, rep = composite(own_bloom=True)
        self.assertEqual(rep, {'key': True, 'bloom': True, 'ssr': True, 'guard': 'agx'})
        lines = text.split('\n')
        i = next(n for n, l in enumerate(lines) if 'nxr_sun_hdr = nxr_pl_post(' in l)
        self.assertEqual(lines[i - 1], '    float3 nxr_ag_pre = nxr_sun_hdr;')
        self.assertEqual(lines[i + 1], '    nxr_ag_env_t nxr_ag_e = nxr_ag_env(_64.x, nxr_pl_sky);')
        self.assertTrue(lines[i + 2].startswith('    nxr_sun_hdr = nxr_ag_grade(nxr_ag_pre, nxr_sun_hdr, '))
        self.assertTrue(lines[i + 2].endswith('spvDescriptorSet0.fp_t_tcb_10, 1.0, nxr_scene_depth, nxr_scene_gbuf, nxr_ag_e);'))
        self.assertTrue(lines[i + 3].lstrip().startswith('_139 = nxr_sun_hdr.x;'))               # the game's HDR takes the graded value
        j = next(n for n, l in enumerate(lines) if 'float3 nxr_tm = nxr_agx_for_curve(' in l)
        self.assertEqual(lines[j + 1], f'    nxr_tm = nxr_ag_guard(nxr_tm, {fixtures.C3}.x);')
        self.assertGreater(j, i)

    def test_bloom_stays_with_post_light_unless_asked(self):
        text, rep = composite()
        self.assertFalse(rep['bloom']); self.assertIn('spvDescriptorSet0.fp_t_tcb_10, 0.0, nxr_scene_depth', text)

    def test_after_plain_sun_post_and_on_the_stock_curve(self):
        text, rep = composite(post_light=False, agx=False)
        self.assertEqual(rep, {'key': True, 'bloom': False, 'ssr': False, 'guard': 'stock curve'})
        self.assertIn('    nxr_ag_env_t nxr_ag_e = nxr_ag_env(_64.x, 0.0);', text)
        self.assertIn('nxr_sun_hdr = nxr_ag_grade(nxr_sun_hdr, nxr_sun_hdr, ', text)
        self.assertIn(f'float3 nxr_ag_d = nxr_ag_guard(float3(_179, _175, _177), {fixtures.C3}.x);', text)

    def test_refusals(self):
        with self.assertRaises(PatchError): patchers.apply(fixtures.composite(), 'ag', 'adaptive_grade')           # no sun_post before it
        with self.assertRaises(PatchError): patchers.apply(composite()[0], 'adaptive_grade', 'adaptive_grade')     # twice
        with self.assertRaises(PatchError): patchers.apply(fixtures.composite(), 'gk', 'grade_key', cur='fp_t_tcb_C', tone='fp_t_tcb_10')

    def test_grade_key(self):
        text, rep = patchers.apply(adapt_fixture(), 'grade_key', 'grade_key', cur='fp_t_tcb_8', tone='fp_t_tcb_A')
        self.assertEqual(rep, {'relay': True})
        lines = text.split('\n')
        i = next(n for n, l in enumerate(lines) if l.startswith('    float _36 = '))
        self.assertEqual(lines[i + 1:i + 3], ['    float nxr_ag_last = _36;', '    _36 = nxr_ag_relay_exposure(_36);'])   # last frame's value was packed too
        self.assertIn('    out.m_40.x = nxr_ag_relay_pack(out.m_40.x, nxr_ag_relay_smooth(nxr_ag_last, _38 / max(_36, 1e-6)));\n    dm_blend0(out, dm_blend);', text)

    def test_module_contract(self):
        src = (SHADERS / 'adaptive_grade.metal').read_text()
        for name in ('nxr_ag_grade', 'nxr_ag_guard'):
            body = src[src.index(f'static inline float3 {name}('):]
            self.assertIn('if (NXR_AG_MIX <= 0.0) return', body[:body.index('\n}')])              # MIX 0 is the frame as it was
        d = ref.D
        self.assertLess(ref.srgb_code(d['NXR_AG_CEIL']), 255); self.assertGreaterEqual(ref.srgb_code(d['NXR_AG_FLOOR']), 1)
        self.assertEqual(d['NXR_AG_HAZE'][1], 0.0)                                                # no haze indoors
        self.assertGreaterEqual(d['NXR_AG_HAZE_START'], 4500.0)                                   # and none nearer than 45 m
        self.assertLess(d['NXR_AG_BLOOM'][0], d['NXR_AG_BLOOM'][1])                               # bloom held back outdoors
        proposed = json.loads(PROPOSED.read_text())
        ids = [p['id'] for p in proposed['patches']]
        self.assertEqual(ids, ['sun_post_ag', 'adaptive_grade', 'grade_key'])
        sp = proposed['patches'][0]['defines']
        self.assertEqual((sp['NXR_SUN_HAZE_STRENGTH'], sp['NXR_PL_BLOOM_STRENGTH']), ('0.0', '0.0'))   # the module owns both in that set
        s = proposed['sets']['phase5_ag']
        self.assertGreater(s.index('adaptive_grade'), max(s.index('agx_hdr'), s.index('sun_post_ag')))


@unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
class Compiles(unittest.TestCase):
    def test_fixtures(self):
        for text in (composite(own_bloom=True)[0], composite(post_light=False, agx=False)[0], composite(defines={'NXR_AG_DEBUG': '1'})[0],
                     patchers.apply(adapt_fixture(), 'grade_key', 'grade_key', cur='fp_t_tcb_8', tone='fp_t_tcb_A')[0]):
            self.assertEqual(apply_mod.metal_check(text), '')

    def test_the_shader_agrees_with_the_reference(self):
        """core/shaders/preview/grade_cal.m's probe runs the module's own functions on the GPU; the reference must give the same numbers."""
        rows = []
        for n, (key, sky) in enumerate(itertools.product((-4.5, -3.56, -3.2, -2.71, -2.5, -2.21, -1.5), (0.0, 0.25, 1.0))):
            x = -9.0 + 0.71 * n; g = 0.18 * 2.0 ** x; dsp = (n % 11) / 10.0
            rows.append((key, sky, 1.0, x, g, g * 0.8, g * 0.5, dsp, dsp * 0.7, dsp * 0.4, 0.0, 2.0 ** key))
        with tempfile.TemporaryDirectory() as w:
            exe, probe = Path(w) / 'grade_cal', Path(w) / 'rows.txt'
            probe.write_text('\n'.join(' '.join(repr(float(v)) for v in r) for r in rows) + '\n')
            subprocess.run(['clang', '-O1', '-fobjc-arc', '-o', str(exe), str(SHADERS / 'preview/grade_cal.m'), '-framework', 'Metal', '-framework', 'Foundation',
                            '-framework', 'ImageIO', '-framework', 'CoreGraphics'], check=True)
            r = subprocess.run([str(exe), str(SHADERS / 'adaptive_grade.metal'), str(SHADERS / 'agx_hdr.metal'), str(SHADERS / 'bloom_bright.metal'), '-', '-', f'probe={probe}'],
                               capture_output=True, text=True)
            if r.returncode and 'no Metal device' in r.stderr: self.skipTest('no Metal device')
            self.assertEqual(r.returncode, 0, r.stderr)
        got = [[float(v) for v in l.split()] for l in r.stdout.strip().split('\n')]
        self.assertEqual(len(got), len(rows))
        for row, o in zip(rows, got):
            key, sky, ex, x = row[:4]
            e = ref.classify(key, sky, ex)
            want = [e['ext'], e['int'], e['shd'], e['dark'], e['key'], ref.curve(x, e)[0], *ref.tone(row[4:7], e), *ref.guard_display(row[7:10])]
            for a, b in zip(o[:12], want): self.assertAlmostEqual(a, b, delta=2e-4 * max(1.0, abs(b)), msg=(row, o, want))
            self.assertAlmostEqual(o[12], ref.relay_pack(ex, row[11]), delta=2e-7)
            self.assertAlmostEqual(o[13], key, delta=0.01)                                        # the key back out of the packed exposure
            r2 = ref.env(ref.relay_pack(ex, row[11]), sky)
            self.assertAlmostEqual(o[14], r2['ext'], delta=0.02); self.assertAlmostEqual(o[15], r2['int'], delta=0.02)


@unittest.skipUnless(HAVE_GAME, 'FE3H build not on this Mac')
class Fe3h(unittest.TestCase):
    COMPOSITES = ['1abcf3e67b889673', 'b62363f4324d97db', 'd173c968bf96d599']

    @classmethod
    def setUpClass(cls):
        import os
        os.environ.setdefault('DM_GAME', TITLE)
        roles = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_roles.json').read_text())
        patches = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_patches.json').read_text())
        proposed = json.loads(PROPOSED.read_text())
        have = {p['id'] for p in patches['patches']}                                    # the proposal is in the recipe since the Phase 6 merge
        patches['patches'] += [p for p in proposed['patches'] if p['id'] not in have]
        cls.set = [p for p in proposed['sets']['phase5_ag'] if not p.startswith(('env_pbr', 'env_light', 'char_npr'))]   # the composite side only
        order = {p: n for n, p in enumerate(cls.set)}
        patches['patches'] = sorted((p for p in patches['patches'] if p['id'] in order), key=lambda p: order[p['id']])
        cls.report, cls.texts = apply_mod.run(TITLE, EXTRACT, LIB, roles, patches, only=cls.set)

    def test_coverage(self):
        r = self.report
        for pid in ('sun_post_ag', 'adaptive_grade', 'grade_key'): self.assertEqual(sum(r[pid]['skipped'].values()), 0, (pid, r[pid]['skipped']))
        self.assertEqual(sorted(r['adaptive_grade']['keys']), self.COMPOSITES)
        self.assertEqual(r['adaptive_grade']['hooks']['key'], 3)                                  # every permutation samples the adapted exposure
        self.assertEqual(r['adaptive_grade']['hooks']['bloom'], 2)                                # the sepia permutation has no bloom texture
        self.assertEqual(r['adaptive_grade']['hooks']['ssr'], 3)
        self.assertEqual(r['adaptive_grade']['notes'], {'guard: agx': 3})
        self.assertEqual(r['grade_key']['keys'], ['9d57cbd5a45eb396'])

    def test_hooks_are_top_level_and_in_order(self):
        for k in self.COMPOSITES:
            lines = self.texts[k].split('\n')
            at = {n: next(i for i, l in enumerate(lines) if l.startswith(n)) for n in
                  ('    float3 nxr_ag_pre = ', '    nxr_sun_hdr = nxr_pl_post(', '    nxr_ag_env_t nxr_ag_e = ', '    nxr_sun_hdr = nxr_ag_grade(', '    float3 nxr_tm = ', '    nxr_tm = nxr_ag_guard(')}
            self.assertEqual(list(at.values()), sorted(at.values()), k)

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_compiles(self):
        for k in self.COMPOSITES + ['9d57cbd5a45eb396']: self.assertEqual(apply_mod.metal_check(self.texts[k]), '', k)


if __name__ == '__main__':
    unittest.main()
