"""env_light patcher on a hand-written deferred lighting pass (no game data)."""
import unittest

from core.shader_patcher import patchers, apply as apply_mod
from core.shader_patcher.msl import PatchError
from core.tests import fixtures

C3 = '(*spvDescriptorSet0.fp_c3)._m0'
N = 'spvDescriptorSet0.fp_t_tcb_'


def light_pass(shadow=True, view=True):
    """G-buffer 0/1/2 fetches (registers 3/4/5), a shadow buffer sample (7), an irradiance cube sample (9); the sun's N.L
    chain and half-vector terms in the translator's form, the sun colour read inline."""
    b = ['    float _93 = gl_FragCoord.x;', '    float _95 = gl_FragCoord.y;',
         f'    float4 _132 = {N}10.read(uint2(int2(int(_93), int(_95))), 0).xyzw;',
         f'    float2 _160 = {N}12.read(uint2(int2(int(_93), int(_95))), 0).xy;',
         f'    float4 _182 = {N}E.read(uint2(int2(int(_93), int(_95))), 0).xyzw;',
         '    float _474 = fma(_132.x, 2.0, -1.0);', '    float _476 = fma(_132.y, 2.0, -1.0);', '    float _486 = sqrt(saturate(1.0 - _474 * _474 - _476 * _476));',
         '    float2 _4102 = float2(_93, _95) * 0.001;']
    if shadow: b.append(fixtures.sample('_782', 7, '_4102', 'x', 'float'))
    else: b.append('    float _782 = 1.0;')
    b += ['    float _594 = 0.0;', '    float _596 = 0.6;', '    float _924 = 0.8;',
          f'    float _906 = -{C3}[0].x;', f'    float _916 = -{C3}[0].y;', f'    float _926 = -{C3}[0].z;']
    if view: b += ['    float _908 = _594 + _906;', '    float _918 = _596 + _916;', '    float _928 = _924 + _926;']
    b += [f'    float _1174 = -{C3}[0].x;', '    float _1176 = _474 * _1174;', f'    float _1198 = -{C3}[0].y;', '    float _1200 = fma(_476, _1198, _1176);',
          f'    float _1220 = -{C3}[0].z;', '    float _1222 = fma(_486, _1220, _1200);', '    float _1224 = precise::clamp(_1222, 0.0, 1.0);',
          f'    float _1246 = _1224 * {C3}[3].x;', f'    float _1248 = _1224 * {C3}[3].y;', f'    float _1252 = _1224 * {C3}[3].z;',
          f'    float _1236 = _1224 * {C3}[4].x;',
          '    float3 _7061 = float3(_474, _476, _486);',
          f'    float3 _2636 = {N}1A.sample({N}1ASmplr, _7061).xyz;',
          '    out.m_40.x = fma(_1246, _182.x * _782, _2636.x * _182.x) + _1236;', '    out.m_40.y = fma(_1248, _182.y * _782, _2636.y * _182.y);',
          '    out.m_40.z = fma(_1252, _182.z * _782, _2636.z * _182.z);', '    out.m_40.w = 1.0;']
    members = [fixtures.tex(3), fixtures.tex(4), fixtures.tex(5), fixtures.tex(7), fixtures.tex(9, 'texturecube<float>')]
    return fixtures.shader(members, 1, b, fragcoord=True)


ARGS = dict(amb_dif='fp_t_tcb_1A', gbuf0='fp_t_tcb_E', gbuf1='fp_t_tcb_10', gbuf2='fp_t_tcb_12', shadow='fp_t_tcb_16')


class EnvLight(unittest.TestCase):
    def test_fixture_compiles_stock(self):
        self.assertEqual(apply_mod.metal_check(light_pass()), '')

    def test_hooks(self):
        t, r = patchers.apply(light_pass(), 'light', 'env_light', **ARGS)
        self.assertEqual(r['sun_reads'], 3)
        self.assertEqual(r['fill_reads'], 1)
        self.assertEqual(r['amb_hooks'], 1)
        self.assertTrue(r['ggx'])
        self.assertIn(f'({C3}[3].x * NXR_SUN_K.x)', t)
        self.assertIn('_2636 *= NXR_AMB_K;', t)
        self.assertIn('nxr_ggx_sun(float3(_474, _476, _486), float3(_594, _596, _924)', t)
        self.assertIn('precise::max(_782, 0.0)', t)
        self.assertEqual(apply_mod.metal_check(t), '')
        with self.assertRaises(PatchError): patchers.apply(t, 'light', 'env_light', **ARGS)

    def test_no_view_vector_keeps_the_rebalance(self):
        t, r = patchers.apply(light_pass(view=False), 'light', 'env_light', **ARGS)
        self.assertFalse(r['ggx'])
        self.assertIn('view vector', r['ggx_off'])
        self.assertIn('NXR_SUN_K', t)
        self.assertEqual(apply_mod.metal_check(t), '')

    def test_shadow_map_shader_gets_no_ggx(self):
        t, r = patchers.apply(light_pass(shadow=False), 'light', 'env_light', **{**ARGS, 'shadow': None, 'shadow_map': 'fp_t_tcb_16'})
        self.assertFalse(r['ggx'])
        self.assertEqual(apply_mod.metal_check(t), '')

    def test_switches_compile(self):
        for d in ({'NXR_GGX_STRENGTH': '0.0'}, {'NXR_SHADOW_POW': '1.5', 'NXR_SUN_TINT': 'float3(1.0)'}):
            t, _ = patchers.apply(light_pass(), 'light', 'env_light', defines=d, **ARGS)
            self.assertEqual(apply_mod.metal_check(t), '')

    def test_uniform_rows_from_reflection(self):
        u = {'litDir': [0, 0, 39, 3], 'litCol': [0, 48, 39, 3], 'vOccRate': [0, 848, 37, 1]}
        t, r = patchers.apply(light_pass(), 'light', 'env_light', uniforms=u, **ARGS)
        self.assertIn('[53].x', t)


if __name__ == '__main__':
    unittest.main()
