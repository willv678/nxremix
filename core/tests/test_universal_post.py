"""Unit tests & Metal compile checks for universal shader patchers (CAS, universal_post, god_rays_fx, ssr_fx)."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.shader_patcher import patchers

SAMPLE_MSL = """
#include <metal_stdlib>
using namespace metal;

struct dm_blend_state { uint flags; };
struct spvDescriptorSetBuffer0
{
    texture2d<float> fp_t_tcb_10 [[id(1)]];
    sampler fp_t_tcb_10Smplr [[id(2)]];
    texture2d<float> fp_t_tcb_8 [[id(3)]];
    sampler fp_t_tcb_8Smplr [[id(4)]];
};

struct main0_out
{
    float4 m_44 [[color(0)]];
};

struct main0_in
{
    float2 m_uv [[user(locn0)]];
};

static inline void dm_blend0(thread main0_out& dm_o, constant dm_blend_state& dm_s)
{
    (void)dm_o; (void)dm_s;
}

static __attribute__((always_inline)) main0_out dm_body_main0(main0_in in, constant spvDescriptorSetBuffer0& spvDescriptorSet0, constant dm_blend_state& dm_blend)
{
    main0_out out = {};
    float3 _60 = spvDescriptorSet0.fp_t_tcb_10.sample(spvDescriptorSet0.fp_t_tcb_10Smplr, in.m_uv).xyz;
    float _10 = spvDescriptorSet0.fp_t_tcb_8.sample(spvDescriptorSet0.fp_t_tcb_8Smplr, in.m_uv).x;
    out.m_44 = float4(_60 + float3(_10 * 0.01), 1.0);
    dm_blend0(out, dm_blend);
    return out;
}

fragment main0_out main0(main0_in in [[stage_in]], constant spvDescriptorSetBuffer0& spvDescriptorSet0 [[buffer(0)]], constant dm_blend_state& dm_blend [[buffer(1)]])
{
    return dm_body_main0(in, spvDescriptorSet0, dm_blend);
}
"""

XCDE_ORDER_MSL = SAMPLE_MSL.replace(
    "float3 _60 = spvDescriptorSet0.fp_t_tcb_10.sample(spvDescriptorSet0.fp_t_tcb_10Smplr, in.m_uv).xyz;\n"
    "    float _10 = spvDescriptorSet0.fp_t_tcb_8.sample(spvDescriptorSet0.fp_t_tcb_8Smplr, in.m_uv).x;",
    "float _10 = spvDescriptorSet0.fp_t_tcb_10.sample(spvDescriptorSet0.fp_t_tcb_10Smplr, in.m_uv).x;\n"
    "    float3 _60 = spvDescriptorSet0.fp_t_tcb_8.sample(spvDescriptorSet0.fp_t_tcb_8Smplr, in.m_uv).xyz;",
)


def _metal_compile(tc: unittest.TestCase, source: str):
    if not shutil.which('xcrun'):
        tc.skipTest('xcrun unavailable')
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / 'test.metal'
        air = Path(td) / 'test.air'
        src.write_text(source)
        res = subprocess.run(
            ['xcrun', '-sdk', 'macosx', 'metal', '-std=metal3.0', '-c', str(src), '-o', str(air)],
            capture_output=True, text=True,
        )
        tc.assertEqual(res.returncode, 0, res.stderr)


class TestUniversalPost(unittest.TestCase):
    def test_cas_auto_picks_rgb_member_smo_and_xcde(self):
        out_smo, rep_smo = patchers.apply(SAMPLE_MSL, 'cas_t', 'cas_sharpen', defines={'NXR_CAS_SHARPNESS': '0.5'})
        self.assertEqual(rep_smo['member'], 'fp_t_tcb_10')
        self.assertEqual(rep_smo['hooks'], 1)
        self.assertIn('nxr_cas_filter', out_smo)
        _metal_compile(self, out_smo)

        out_xcde, rep_xcde = patchers.apply(XCDE_ORDER_MSL, 'cas_t', 'cas_sharpen')
        self.assertEqual(rep_xcde['member'], 'fp_t_tcb_8')
        self.assertEqual(rep_xcde['hooks'], 1)
        _metal_compile(self, out_xcde)

    def test_universal_post_and_cas_compose_and_compile(self):
        out, rep1 = patchers.apply(SAMPLE_MSL, 'cas_t', 'cas_sharpen')
        self.assertEqual(rep1['hooks'], 1)
        out2, rep2 = patchers.apply(
            out, 'upost_t', 'universal_post',
            defines={'NXR_POST_VIGNETTE': '0.14', 'NXR_POST_DITHER': '0.004'},
        )
        self.assertEqual(rep2['color0'], 'm_44')
        self.assertEqual(rep2['site'], 'dm_blend0')
        self.assertIn('nxr_universal_post', out2)
        _metal_compile(self, out2)

    def test_universal_post_without_dm_blend0(self):
        no_blend = SAMPLE_MSL.replace('    dm_blend0(out, dm_blend);\n', '')
        out, rep = patchers.apply(no_blend, 'upost_t', 'universal_post')
        self.assertEqual(rep['site'], 'return')
        _metal_compile(self, out)

    def test_god_rays_and_ssr_fx_compile(self):
        out_gr, rep_gr = patchers.apply(SAMPLE_MSL, 'gr_t', 'god_rays_fx', depth_slot=1, sun_uv=[0.6, 0.2], intensity=0.5)
        self.assertEqual(rep_gr, {'member': 'fp_t_tcb_10', 'depth_slot': 1})
        self.assertIn('nxr_god_rays(', out_gr)
        _metal_compile(self, out_gr)

        out_ssr, rep_ssr = patchers.apply(SAMPLE_MSL, 'ssr_t', 'ssr_fx', depth_slot=1, roughness=0.2, intensity=0.5)
        self.assertEqual(rep_ssr, {'member': 'fp_t_tcb_10', 'depth_slot': 1})
        self.assertIn('nxr_ssr(', out_ssr)
        _metal_compile(self, out_ssr)

    def test_edge_aa_and_aa_cas_compile(self):
        out_aa, rep_aa = patchers.apply(SAMPLE_MSL, 'aa_t', 'edge_aa', defines={'NXR_AA_SUBPIX': '0.5'})
        self.assertEqual(rep_aa['member'], 'fp_t_tcb_10')
        self.assertIn('nxr_edge_aa(', out_aa)
        _metal_compile(self, out_aa)

        out_ac, rep_ac = patchers.apply(XCDE_ORDER_MSL, 'ac_t', 'aa_cas', defines={'NXR_CAS_SHARPNESS': '0.30'})
        self.assertEqual(rep_ac['member'], 'fp_t_tcb_8')
        self.assertEqual(rep_ac['order'], 'cas->edge_aa')
        self.assertLess(out_ac.index('nxr_cas_filter('), out_ac.index('nxr_edge_aa('))
        _metal_compile(self, out_ac)

        # a game that reads its scene with a nearest-pixel sampler: the filters bring their own, the game's read stays
        out_own, _ = patchers.apply(XCDE_ORDER_MSL, 'own_t', 'aa_cas', own_sampler=True)
        self.assertEqual(out_own.count('constexpr sampler nxr_linear('), 1)
        for call in ('nxr_cas_filter(', 'nxr_edge_aa('):
            self.assertIn(f'= {call}spvDescriptorSet0.fp_t_tcb_8, nxr_linear, ', out_own)
        self.assertIn('fp_t_tcb_8Smplr', out_own)
        _metal_compile(self, out_own)

        # a pass that is the game's own edge filter: its samples stay, its output colour is replaced
        out_rep, rep = patchers.apply(XCDE_ORDER_MSL, 'rep_t', 'aa_cas', own_sampler=True, replace_at='in.m_uv')
        self.assertEqual((rep['hooks'], rep['site']), (1, 'output'))
        self.assertEqual(out_rep.count('= nxr_edge_aa(spv'), 1)
        self.assertRegex(out_rep, r'out\.m_\w+\.xyz = nxr_edge_aa\(spvDescriptorSet0\.fp_t_tcb_8, nxr_linear, in\.m_uv, nxr_cas_filter\(')
        _metal_compile(self, out_rep)

    def test_cas_and_universal_post_reject_missing_hooks(self):
        no_rgb = SAMPLE_MSL.replace(
            'float3 _60 = spvDescriptorSet0.fp_t_tcb_10.sample(spvDescriptorSet0.fp_t_tcb_10Smplr, in.m_uv).xyz;',
            'float3 _60 = float3(0.5);',
        ).replace(
            'float _10 = spvDescriptorSet0.fp_t_tcb_8.sample(spvDescriptorSet0.fp_t_tcb_8Smplr, in.m_uv).x;',
            'float _10 = 0.0;',
        )
        with self.assertRaises(patchers.PatchError):
            patchers.apply(no_rgb, 'cas_t', 'cas_sharpen')
        with self.assertRaises(patchers.PatchError):
            patchers.apply('fragment float4 main0() { return float4(1.0); }', 'upost_t', 'universal_post')


if __name__ == '__main__':
    unittest.main()
