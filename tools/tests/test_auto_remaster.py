"""Unit tests for tools/auto_remaster.py."""
import tempfile
import unittest
from pathlib import Path

from tools import auto_remaster

LUT_SHADER = """
struct spvDescriptorSetBuffer0
{
    texture2d<float> fp_t_tcb_10 [[id(1)]];
    sampler fp_t_tcb_10Smplr [[id(2)]];
    texture2d<float> fp_t_tcb_8 [[id(3)]];
    sampler fp_t_tcb_8Smplr [[id(4)]];
    texture3d<float> fp_t_tcb_C [[id(5)]];
    sampler fp_t_tcb_CSmplr [[id(6)]];
};
struct main0_out
{
    float4 m_44 [[color(0)]];
};
struct main0_in
{
    float2 m_uv [[user(locn0)]];
};
static __attribute__((always_inline)) main0_out dm_body_main0(main0_in in, constant spvDescriptorSetBuffer0& spvDescriptorSet0, constant dm_blend_state& dm_blend)
{
    main0_out out = {};
    float _10 = spvDescriptorSet0.fp_t_tcb_10.sample(spvDescriptorSet0.fp_t_tcb_10Smplr, in.m_uv).x;
    float3 _60 = spvDescriptorSet0.fp_t_tcb_8.sample(spvDescriptorSet0.fp_t_tcb_8Smplr, in.m_uv).xyz;
    out.m_44 = float4(_60 + float3(_10), 1.0);
    dm_blend0(out, dm_blend);
    return out;
}
"""

EXP_SHADER = LUT_SHADER.replace('texture3d<float> fp_t_tcb_C [[id(5)]];\n    sampler fp_t_tcb_CSmplr [[id(6)]];', '// exp -1.442695') \
    .replace('float _10 = spvDescriptorSet0.fp_t_tcb_10.sample(spvDescriptorSet0.fp_t_tcb_10Smplr, in.m_uv).x;',
             'float3 _10 = spvDescriptorSet0.fp_t_tcb_10.sample(spvDescriptorSet0.fp_t_tcb_10Smplr, in.m_uv).xyz;')


class TestAutoRemaster(unittest.TestCase):
    def test_detects_scene_member_across_engines(self):
        c_lut = auto_remaster.inspect_composite(LUT_SHADER, 'aaaa1111bbbb2222')
        self.assertIsNotNone(c_lut)
        self.assertEqual(c_lut['scene'], 'fp_t_tcb_8')
        self.assertTrue(c_lut['has_lut3d'])

        c_exp = auto_remaster.inspect_composite(EXP_SHADER, 'cccc3333dddd4444')
        self.assertIsNotNone(c_exp)
        self.assertEqual(c_exp['scene'], 'fp_t_tcb_10')
        self.assertTrue(c_exp['has_exp_tm'])

    def test_builds_grouped_universal_patches(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / 'aaaa1111bbbb2222_b.metal').write_text(LUT_SHADER)
            (d / 'cccc3333dddd4444_b.metal').write_text(EXP_SHADER)
            (d / 'eeee5555ffff6666_b.metal').write_text('// unrelated shader')
            found = auto_remaster.scan_dir(d)
            self.assertEqual(len(found), 2)
            patches = auto_remaster.build_universal_patches(found, prefix='u')
            ids = [p['id'] for p in patches]
            self.assertIn('u_aa_cas_0', ids)
            self.assertIn('u_aa_cas_1', ids)
            self.assertIn('u_grade', ids)
            self.assertIn('u_deband_vig', ids)

    def test_only_drawn_composites_are_taken(self):
        from core.shader_classify import passdump
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / 'log.txt'
            log.write_text('[pass] F1 j 7 draw-entry vs=1111111111111111_b fs=aaaa1111bbbb2222_b n\n'
                           '[pass] F1 j 7 draw-entry vs=1111111111111111_b fs=9999999999999999_b n\n')
            src = {'aaaa1111bbbb2222': LUT_SHADER, 'cccc3333dddd4444': EXP_SHADER, '9999999999999999': LUT_SHADER}
            roles = {k: {'role': 'COMPOSITE_TONEMAP'} for k in src}
            roles['9999999999999999'] = {'role': 'GBUF_WORLD'}          # a material with a colour LUT is not the composite
            found = auto_remaster.live_composites(src.get, roles, [passdump.parse(log)])
            self.assertEqual([c['key'] for c in found], ['aaaa1111bbbb2222'])


if __name__ == '__main__':
    unittest.main()
