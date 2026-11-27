"""Offline tests of Phase 5's patches: post_light (core/shaders/post_light.metal through sun_post's post_light mode),
bloom_bright, quad GTAO, env_light's shadow power on the game's own shadow sample, and char_npr's key rim.

    python3 -m unittest discover -s core/tests -v

Layers as in test_core.py: hand-written fixtures always; the Metal compiler when present; FE3H's build when on this Mac.
"""
import json, re, unittest

from core.shader_patcher import apply as apply_mod, patchers
from core.shader_patcher.msl import Msl, PatchError
from core.tests import fixtures
from core.tests.test_core import EXTRACT, HAVE_GAME, HAVE_METAL, LIB, REPO, TITLE

PL = REPO / 'core/shaders/post_light.metal'


def bright_fixture():
    """A bright pass: one rgba sample of its source, written out scaled."""
    b = ['    float _37 = in.m_39.x;', '    float _39 = in.m_39.y;', '    float2 _303 = float2(_37, _39);',
         fixtures.sample('_72', 0, '_303', 'xyzw', 'float4'),
         '    out.m_40.x = _72.x;', '    out.m_40.y = _72.y;', '    out.m_40.z = _72.z;', '    out.m_40.w = _72.w;']
    return fixtures.shader([fixtures.tex(0)], 1, b)


def p5_composite(**kw):
    t, _ = patchers.apply(fixtures.composite(), 'agx_hdr', 'filmic_to_agx')
    t, _ = patchers.apply(t, 'gtao', 'scene_ao', scene='fp_t_tcb_C', defines={'NXR_GTAO_QUAD': '1'})
    return patchers.apply(t, 'sun_post_p5', 'sun_post', scene='fp_t_tcb_C', adapted='fp_t_tcb_C', shaft='fp_t_tcb_10',
                          bloom='fp_t_tcb_10', post_light=True, **kw)


class PostLightPatcher(unittest.TestCase):
    def test_post_light_follows_sun_post_and_shares_the_sky(self):
        text, rep = p5_composite(gbuf_slot=4)
        self.assertEqual(rep, {'exposure': True, 'shafts': True, 'bloom': True, 'ssr': True})
        lines = text.split('\n')
        i = next(n for n, l in enumerate(lines) if 'float nxr_pl_sky = nxr_pl_sky_frac(nxr_scene_depth, ' in l)
        self.assertIn('nxr_sun_post(', lines[i + 1]); self.assertTrue(lines[i + 1].rstrip().endswith('nxr_scene_depth, nxr_pl_sky);'))
        self.assertIn('nxr_sun_hdr = nxr_pl_post(nxr_sun_hdr, ', lines[i + 2])
        self.assertIn('spvDescriptorSet0.fp_t_tcb_10, 1.0, nxr_pl_sun, nxr_scene_depth, nxr_scene_gbuf, nxr_pl_sky);', lines[i + 2])
        self.assertIn(', texture2d<float> nxr_scene_gbuf [[texture(4)]])', text)
        self.assertEqual(text.count(', depth2d<float> nxr_scene_depth [[texture(1)]]'), 1)     # one depth slot on the entry point, shared with GTAO

    def test_without_the_gbuffer_slot_nothing_is_declared_in_slot_4(self):
        text, rep = p5_composite(defines={'NXR_PL_SSR_STRENGTH': '2.0'})
        self.assertFalse(rep['ssr'])
        self.assertNotIn('[[texture(4)]]', text)
        self.assertIn('nxr_scene_depth, spvDescriptorSet0.fp_t_tcb_C, nxr_pl_sky);', text)      # the scene texture stands in for the G-buffer
        self.assertIn('#define NXR_PL_SSR_STRENGTH 0.0\n', text)                                 # so the SSR is forced off

    def test_post_light_off_is_phase4(self):
        a, _ = patchers.apply(fixtures.composite(), 'sun', 'sun_post', scene='fp_t_tcb_C', shaft='fp_t_tcb_10')
        self.assertNotIn('nxr_pl_post(', a); self.assertNotIn('// nxr:module post_light', a)

    def test_bloom_bright(self):
        text, rep = patchers.apply(bright_fixture(), 'bloom_bright', 'bloom_bright', src='fp_t_tcb_8')
        self.assertEqual(rep, {'bright': True})
        self.assertIn('    out.m_40.xyz = nxr_bb_bright(_72.xyz);\n    dm_blend0(out, dm_blend);', text)
        with self.assertRaises(PatchError): patchers.apply(bright_fixture(), 'bb', 'bloom_bright', src='fp_t_tcb_99')

    def test_quad_gtao_refuses_a_hook_in_a_branch(self):
        lines = fixtures.composite().split('\n')
        at = next(i for i, l in enumerate(lines) if '.fp_t_tcb_C.sample(' in l)
        lines[at] = '    ' + lines[at]                                                        # as if inside an if
        with self.assertRaises(PatchError):
            patchers.apply('\n'.join(lines), 'gtao', 'scene_ao', scene='fp_t_tcb_C', defines={'NXR_GTAO_QUAD': '1'})

    def test_module_contract(self):
        src = PL.read_text()
        for name in ('NXR_PL_BLOOM_STRENGTH', 'NXR_PL_SHAFT_STRENGTH', 'NXR_PL_SSR_STRENGTH', 'NXR_PL_CS_STRENGTH'):
            self.assertRegex(src, rf'#define {name} 0\.0\b')                                    # every effect off unless the recipe asks
        self.assertIn('gbuf.get_width() <= 1u', src)                                            # SSR off on the stand-in
        g = (REPO / 'core/shaders/gtao.metal').read_text()
        self.assertIn('#define NXR_GTAO_QUAD 0', g)


@unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
class PostLightCompiles(unittest.TestCase):
    def check(self, text): self.assertEqual(apply_mod.metal_check(text), '')

    def test_fixtures(self):
        on = {'NXR_PL_BLOOM_STRENGTH': '0.5', 'NXR_PL_SHAFT_STRENGTH': '0.2', 'NXR_PL_SSR_STRENGTH': '2.0', 'NXR_PL_CS_STRENGTH': '0.5'}
        self.check(p5_composite(gbuf_slot=4, defines=on)[0])
        self.check(p5_composite(defines={**on, 'NXR_PL_DEBUG': '3'})[0])
        self.check(patchers.apply(bright_fixture(), 'bloom_bright', 'bloom_bright', src='fp_t_tcb_8')[0])
        self.check(patchers.apply(fixtures.char_light(), 'char_npr_p5', 'char_npr', ramp='fp_t_tcb_A', depth='fp_t_tcb_E',
                                  defines={'NXR_NPR_KEY_STRENGTH': '0.2', 'NXR_NPR_BOUNCE_STRENGTH': '0.06'})[0])


@unittest.skipUnless(HAVE_GAME, 'FE3H build not on this Mac')
class PostLightFe3h(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os
        os.environ.setdefault('DM_GAME', TITLE)
        cls.roles = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_roles.json').read_text())
        cls.patches = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_patches.json').read_text())
        game = json.loads((REPO / 'recipes/fire-emblem-three-houses/game.json').read_text())
        cls.set = game['shaders']['sets'].get('phase5') or ['agx_hdr', 'gtao_p5', 'char_npr_p5', 'env_pbr', 'bloom_warm', 'env_light_p5',
                                                           'sun_post_p5', 'sun_relay', 'bloom_bright']
        cls.report, cls.texts = apply_mod.run(TITLE, EXTRACT, LIB, cls.roles, cls.patches, only=cls.set)

    def test_coverage(self):
        r = self.report
        for pid in self.set: self.assertEqual(sum(r[pid]['skipped'].values()), 0, (pid, r[pid]['skipped']))
        self.assertEqual(r['bloom_bright']['keys'], ['0a3918e02f132184'])
        self.assertEqual(sorted(r['sun_post_p5']['keys']), ['1abcf3e67b889673', 'b62363f4324d97db', 'd173c968bf96d599'])
        self.assertEqual(r['sun_post_p5']['hooks']['bloom'], 2)                                # the sepia permutation has no bloom texture
        self.assertEqual(r['sun_post_p5']['hooks']['ssr'], 3)
        self.assertEqual(r['env_light_p5']['hooks']['shadow_pow'], 2)                          # the daylight permutations with GGX that read the shadow buffer

    def test_quad_calls_are_top_level(self):
        for k in self.report['sun_post_p5']['keys']:
            for l in self.texts[k].split('\n'):
                if 'nxr_pl_sky_frac(nxr_scene_depth' in l or 'nxr_gtao_once(nxr_vis' in l: self.assertTrue(l.startswith('    ') and not l.startswith('     '), (k, l))

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_compiles(self):
        picks = ['1abcf3e67b889673', 'b62363f4324d97db', 'd173c968bf96d599', '0a3918e02f132184']
        picks += [self.report['env_light_p5']['keys'][0], self.report['char_npr_p5']['keys'][0]]
        for k in picks: self.assertEqual(apply_mod.metal_check(self.texts[k]), '', k)


if __name__ == '__main__':
    unittest.main()
