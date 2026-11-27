"""Offline tests of the sun bloom / shafts / haze patchers (core/shader_patcher/sun_post.py, core/shaders/sun_post.metal).

    python3 -m unittest discover -s core/tests -v

Layers as in test_core.py: hand-written fixtures always; the Metal compiler when present; FE3H's build when on this Mac;
the numpy reference (core/shaders/preview/sun_post_preview.py) when numpy is importable (the work folder's venv).
"""
import importlib.util, json, re, unittest

from core.shader_patcher import apply as apply_mod, patchers
from core.shader_patcher.msl import Msl, PatchError
from core.tests import fixtures
from core.tests.test_core import EXTRACT, HAVE_GAME, HAVE_METAL, LIB, REPO, TITLE

HAVE_NUMPY = importlib.util.find_spec('numpy') is not None and importlib.util.find_spec('PIL') is not None
SUN = REPO / 'core/shaders/sun_post.metal'


def relay_fixture():
    """A light-shaft pass: reads uniform row 0 (the sun position) and writes one float4 target."""
    b = ['    float _37 = in.m_39.y;', f'    float _45 = -{fixtures.C3}.y;', f'    float _53 = fma(0.5, {fixtures.C3}.x, _37);',
         '    float2 _303 = float2(_53, _45);', fixtures.sample('_72', 0, '_303', 'xyzw', 'float4'),
         '    out.m_40.x = _72.x;', '    out.m_40.y = _72.y;', '    out.m_40.z = _72.z;', '    out.m_40.w = _72.w;']
    return fixtures.shader([fixtures.tex(0)], 1, b)


RELAY_UNIFORMS = {'vLightShaftLightPos': (0, 0, 39, 1)}


class SunPostPatcher(unittest.TestCase):
    def test_hooks_the_hdr_value_ahead_of_the_curve(self):
        text, rep = patchers.apply(fixtures.composite(), 'sun', 'sun_post', scene='fp_t_tcb_C')
        self.assertEqual(rep, {'exposure': False, 'shafts': False})
        call = 'float3 nxr_sun_hdr = nxr_sun_post(float3(_139, _141, _143), select(_1322, float2(0.0), isnan(_1322)), 1.0, ' \
               'spvDescriptorSet0.fp_t_tcb_C, spvDescriptorSet0.fp_t_tcb_C, float4(0.0), nxr_scene_depth);'
        self.assertIn(call, text)
        lines = text.split('\n')
        at = next(i for i, l in enumerate(lines) if 'nxr_sun_hdr = nxr_sun_post(' in l)
        self.assertTrue(lines[at - 1].strip().startswith('float _143 = '))                   # right after the last HDR component
        self.assertEqual([l.strip() for l in lines[at + 1:at + 4]], ['_139 = nxr_sun_hdr.x;', '_141 = nxr_sun_hdr.y;', '_143 = nxr_sun_hdr.z;'])
        self.assertLess(at, next(i for i, l in enumerate(lines) if l.strip().startswith('float _145 = ')))   # before the curve reads it
        self.assertIn(', depth2d<float> nxr_scene_depth [[texture(1)]])\n{', text)

    def test_shafts_and_exposure_when_the_composite_has_them(self):
        text, rep = patchers.apply(fixtures.composite(), 'sun', 'sun_post', scene='fp_t_tcb_C', adapted='fp_t_tcb_C', shaft='fp_t_tcb_10')
        self.assertEqual(rep, {'exposure': True, 'shafts': True})
        self.assertIn('_64.x, spvDescriptorSet0.fp_t_tcb_C, spvDescriptorSet0.fp_t_tcb_10, nxr_sun_relay_read(spvDescriptorSet0.fp_t_tcb_10), nxr_scene_depth);', text)

    def test_chains_after_agx_gtao_and_bloom_and_agx_sees_it(self):
        t, _ = patchers.apply(fixtures.composite(), 'agx_hdr', 'filmic_to_agx')
        t, _ = patchers.apply(t, 'gtao', 'scene_ao', scene='fp_t_tcb_C')
        t, _ = patchers.apply(t, 'bloom_warm', 'bloom_warm', bloom='fp_t_tcb_10')
        t, _ = patchers.apply(t, 'sun_post', 'sun_post', scene='fp_t_tcb_C', shaft='fp_t_tcb_10')
        self.assertEqual(Msl(t).patched, ['agx_hdr', 'bloom_warm', 'gtao', 'sun_post'])
        self.assertEqual(t.count(', depth2d<float> nxr_scene_depth [[texture(1)]])'), 1)       # one slot, shared with GTAO
        self.assertEqual(t.count(', depth2d<float> nxr_scene_depth)'), 1)
        self.assertLess(t.index('nxr_sun_hdr = nxr_sun_post('), t.index('nxr_tm = nxr_agx_for_curve(float3(_139, _141, _143)'))
        with self.assertRaises(PatchError): patchers.apply(t, 'sun_post', 'sun_post', scene='fp_t_tcb_C')

    def test_refusals(self):
        with self.assertRaises(PatchError): patchers.apply(fixtures.char_light(), 'sun', 'sun_post', scene='fp_t_tcb_A')   # no filmic curve
        with self.assertRaises(PatchError): patchers.apply(fixtures.composite(), 'sun', 'sun_post', scene='fp_t_tcb_99')

    def test_relay_writes_alpha_of_four_texels(self):
        text, rep = patchers.apply(relay_fixture(), 'relay', 'sun_relay', uniforms=RELAY_UNIFORMS)
        self.assertEqual(rep, {'relay': True})
        self.assertIn('    out.m_40.w = nxr_sun_relay_write(out.m_40.w, gl_FragCoord.xy, (*spvDescriptorSet0.fp_c3)._m0[0]);\n    dm_blend0(out, dm_blend);', text)
        self.assertIn('float4 gl_FragCoord [[position]])', text)
        for line in relay_fixture().split('\n'):
            if line.startswith('    out.m_40.'): self.assertIn(line + '\n', text)                  # rgb and the stock alpha write stay

    def test_relay_refusals(self):
        with self.assertRaises(PatchError): patchers.apply(relay_fixture(), 'relay', 'sun_relay', uniforms={})
        with self.assertRaises(PatchError):    # a row the shader does not read: the reflection's block is not proven to be fp_c3
            patchers.apply(relay_fixture(), 'relay', 'sun_relay', uniforms={'vLightShaftLightPos': (0, 32, 39, 1)})

    def test_module_contract(self):
        src = SUN.read_text()
        self.assertIn('depth.get_width() <= 1u) return float3(0.0);', src)     # shafts off on the stand-in
        self.assertIn('depth.get_width() <= 1u) return hdr;', src)             # haze off on the stand-in
        self.assertNotIn('get_width() <= 1u', src[src.index('static inline float3 nxr_sun_bloom'):src.index('// ---- shafts')])   # bloom needs no depth
        mark = float(re.search(r'#define NXR_SUN_RELAY_MARK ([\d.]+)', src)[1])
        self.assertTrue(mark.is_integer() and mark <= 2048)                     # exact in the buffer's half precision


@unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
class SunPostCompiles(unittest.TestCase):
    def check(self, text): self.assertEqual(apply_mod.metal_check(text), '')

    def test_patched_fixtures(self):
        t, _ = patchers.apply(fixtures.composite(), 'agx_hdr', 'filmic_to_agx')
        t, _ = patchers.apply(t, 'gtao', 'scene_ao', scene='fp_t_tcb_C')
        self.check(patchers.apply(t, 'sun', 'sun_post', scene='fp_t_tcb_C', shaft='fp_t_tcb_10')[0])
        self.check(patchers.apply(fixtures.composite(), 'sun', 'sun_post', scene='fp_t_tcb_C')[0])
        self.check(patchers.apply(relay_fixture(), 'relay', 'sun_relay', uniforms=RELAY_UNIFORMS)[0])

    def test_switched_off_and_retuned(self):
        off = {'NXR_SUN_BLOOM_STRENGTH': '0.0', 'NXR_SUN_SHAFT_STRENGTH': '0.0', 'NXR_SUN_HAZE_STRENGTH': '0.0'}
        cheap = {'NXR_SUN_BLOOM_TAPS': '6', 'NXR_SUN_BLOOM_CORE_TAPS': '3', 'NXR_SUN_SHAFT_TAPS': '4', 'NXR_SUN_BLOOM_NOISE': '0.0',
                 'NXR_SUN_BLOOM_TINT': 'float3(1.0, 0.9, 0.7)'}
        for d in (off, cheap):
            self.check(patchers.apply(fixtures.composite(), 'sun', 'sun_post', scene='fp_t_tcb_C', shaft='fp_t_tcb_10', defines=d)[0])


@unittest.skipUnless(HAVE_NUMPY, 'numpy / Pillow not importable (use the work folder venv)')
class SunPostReference(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import numpy as np
        spec = importlib.util.spec_from_file_location('sun_post_preview', REPO / 'core/shaders/preview/sun_post_preview.py')
        cls.p = importlib.util.module_from_spec(spec); spec.loader.exec_module(cls.p)
        cls.np, cls.D = np, cls.p.module_defaults()

    def test_reference_reads_every_define(self):
        names = set(re.findall(r'^#define (NXR_SUN_\w+)', SUN.read_text(), re.M))
        self.assertEqual(names, set(self.D))

    def test_bright_pass(self):
        np, b = self.np, self.p.bright
        t, k, cap = 1.0, 0.5, 6.0
        lum = lambda c: float(b(np.array([c], np.float32), t, k, cap)[0] @ self.p.LUMA)
        self.assertEqual(lum([0.4, 0.4, 0.4]), 0.0)                                   # under the knee: nothing
        self.assertAlmostEqual(lum([1.6, 1.6, 1.6]), 0.6, places=4)                   # over the knee: luminance minus threshold
        xs = [lum([x, x, x]) for x in np.linspace(0, 3, 61)]
        self.assertTrue(all(b2 >= a2 - 1e-7 for a2, b2 in zip(xs, xs[1:])))          # monotonic through the knee
        self.assertAlmostEqual(lum([100.0, 100.0, 100.0]), cap, places=3)            # capped

    def test_sun_on_screen_fades_and_gates(self):
        s = self.p.sun_screen
        self.assertIsNone(s(None, self.D))
        self.assertIsNone(s((0.0, 0.0, -0.003), self.D))                              # the game's own mask is off (behind the camera)
        self.assertIsNone(s((-18.97, 30.53, 0.0413), self.D))                         # the Stable's stock frame: far off screen
        u, v, on = s((0.5, 0.5, 0.0413), self.D)
        self.assertEqual((u, v, on), (0.75, 0.25, 1.0))                               # ndc y up, uv y down
        self.assertTrue(0.0 < s((1.2, 0.0, 0.04), self.D)[2] < 1.0)

    def test_haze_leaves_near_pixels_and_lifts_far_ones(self):
        np, D = self.np, self.D
        hdr = np.full((1, 3, 3), 0.1, np.float32)
        near_raw = D['NXR_SUN_DEPTH_NEAR'] / 500.0 - D['NXR_SUN_DEPTH_OFFSET']       # 5 m
        far_raw = D['NXR_SUN_DEPTH_NEAR'] / 40000.0 - D['NXR_SUN_DEPTH_OFFSET']      # 400 m
        out = self.p.haze(hdr, np.array([[near_raw, far_raw, 0.0]], np.float32), None, D)
        self.assertTrue(np.array_equal(out[0, 0], hdr[0, 0]))
        self.assertGreater(out[0, 1].mean(), 0.1)
        self.assertLess(out[0, 1, 2] - 0.1, out[0, 1, 0] - 0.1)                       # warm: more red than blue
        self.assertLess(abs(out[0, 2] - 0.1).max(), abs(out[0, 1] - 0.1).max())       # sky gets a smaller share

    def test_shafts_only_from_sky(self):
        np, D = self.np, self.D
        h, w = 36, 64
        buf = np.full((h // 4, w // 4, 3), 3.0, np.float32)
        ground = np.full((h, w), 0.5, np.float32)
        sun = self.p.sun_screen((0.0, 0.5, 0.04), D)
        self.assertEqual(float(self.p.shafts(buf, ground, sun, D).max()), 0.0)        # bright but not sky: no shafts
        sky = ground.copy(); sky[: h // 3] = 0.0
        out = self.p.shafts(buf, sky, sun, D)
        self.assertGreater(float(out.max()), 0.0)
        self.assertEqual(float(self.p.shafts(buf, sky, None, D).max()), 0.0)          # no relayed sun: none


@unittest.skipUnless(HAVE_GAME, 'FE3H build not on this Mac')
class SunPostFe3h(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os
        os.environ.setdefault('DM_GAME', TITLE)
        roles = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_roles.json').read_text())
        recipe = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_patches.json').read_text())
        sel = {'role': 'POST_PRE_UI', 'sub': 'post', 'stage': 'ps', 'has_samplers': ['smplScene', 'smplAdaptedLumLast'], 'has_filmic_curve': True}
        mine = [{'id': 'sun_post', 'patcher': 'sun_post', 'select': sel, 'params': {'depth_slot': 1},
                 'members': {'scene': 'smplScene', 'adapted': 'smplAdaptedLumLast', 'shaft': 'smplLightShaftLinWork2'}},
                {'id': 'sun_relay', 'patcher': 'sun_relay', 'params': {'light_pos': 'vLightShaftLightPos'},
                 'select': {'keys': ['774575fd75877dca'], 'role': 'POST_PRE_UI', 'stage': 'ps', 'has_samplers': ['smplLightShaftLinWork1']}}]
        patches = {'patches': [p for p in recipe['patches'] if p['id'] in ('agx_hdr', 'gtao', 'bloom_warm')] + mine}
        cls.report, cls.texts = apply_mod.run(TITLE, EXTRACT, LIB, roles, patches)

    def test_coverage(self):
        r = self.report
        self.assertEqual(sorted(r['sun_post']['keys']), ['1abcf3e67b889673', 'b62363f4324d97db', 'd173c968bf96d599'])
        self.assertEqual(r['sun_post']['hooks']['exposure'], 3)
        self.assertEqual(r['sun_post']['hooks']['shafts'], 2)                         # the plain permutation has no shaft buffer
        self.assertEqual(r['sun_relay']['keys'], ['774575fd75877dca'])

    def test_the_composite_reads_only_rgb_of_the_shaft_buffer(self):
        """The relay's premise: the stock composite never reads the alpha of smplLightShaftLinWork2 (fp_t_tcb_12)."""
        for k in ('1abcf3e67b889673', 'd173c968bf96d599'):
            stock = Msl(apply_mod.nxn.Library(LIB).msl(k))
            self.assertTrue(stock.samples('fp_t_tcb_12'))
            self.assertTrue(all(set(s.swizzle) <= set('xyz') for s in stock.samples('fp_t_tcb_12')), k)
            self.assertFalse(stock.reads('fp_t_tcb_12'), k)

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_all_compile(self):
        for k in ('1abcf3e67b889673', 'b62363f4324d97db', 'd173c968bf96d599', '774575fd75877dca'):
            self.assertEqual(apply_mod.metal_check(self.texts[k]), '', k)


if __name__ == '__main__':
    unittest.main()
