"""The `corner_light` patcher finds the distance, the place and the view ray by their form, and the result compiles."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.shader_patcher import patchers
from core.shader_patcher.msl import PatchError

MSL = """
#include <metal_stdlib>
using namespace metal;

struct _16 { float4 _m0[4096]; };
struct dm_blend_state { uint flags; };
struct spvDescriptorSetBuffer0
{
    texture2d<float> fp_t_tcb_10 [[id(1)]];
    sampler fp_t_tcb_10Smplr [[id(2)]];
    constant _16* fp_c4 [[id(3)]];
};

struct main0_out
{
    float4 m_40 [[color(0)]];
};

struct main0_in
{
    float4 m_31 [[user(locn0)]];
};

static __attribute__((always_inline)) main0_out dm_body_main0(main0_in in, constant spvDescriptorSetBuffer0& spvDescriptorSet0, constant dm_blend_state& dm_blend)
{
    main0_out out = {};
    float _75 = in.m_31.x;
    float _77 = in.m_31.y;
    float2 _879 = float2(_75, _77);
    float2 _881 = select(_879, float2(0.0), isnan(_879));
    float _90 = spvDescriptorSet0.fp_t_tcb_10.gather(spvDescriptorSet0.fp_t_tcb_10Smplr, _881, int2(0), component::x).w;
    float _183 = in.m_31.z;
    float _187 = fma(_90, (*spvDescriptorSet0.fp_c4)._m0[16].x, (*spvDescriptorSet0.fp_c4)._m0[14].x);
    float _225 = -_187;
    float _227 = _183 * _225;
    out.m_40.x = _227;
    out.m_40.y = _187;
    out.m_40.z = 1.0;
    out.m_40.w = 1.0;
    return out;
}

fragment main0_out main0(main0_in in [[stage_in]], constant spvDescriptorSetBuffer0& spvDescriptorSet0 [[buffer(0)]], constant dm_blend_state& dm_blend [[buffer(28)]])
{
    main0_out out = dm_body_main0(in, spvDescriptorSet0, dm_blend);
    return out;
}
"""


class CornerLight(unittest.TestCase):
    def test_finds_its_inputs_and_shades_the_output(self):
        out, _ = patchers.apply(MSL, 'light', 'corner_light')
        self.assertIn('{ in.m_31.xy, in.m_31.zw,', out)
        self.assertIn('float2((*spvDescriptorSet0.fp_c4)._m0[16].x, (*spvDescriptorSet0.fp_c4)._m0[14].x)', out)
        self.assertIn('out.m_40.xyz = nxr_cl_shade(out.m_40.xyz, nxr_cl_corner(spvDescriptorSet0.fp_t_tcb_10,', out)
        if not shutil.which('xcrun'): self.skipTest('no Metal compiler')
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'a.metal'; f.write_text(out)
            r = subprocess.run(['xcrun', 'metal', '-c', str(f), '-o', str(Path(d) / 'a.air')], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_leaves_other_shaders_alone(self):
        for a, b, why in (('fma(_90,', 'fma(_77,', 'gather'), ('_183 * _225', '_77 * _225', 'view ray'), ('_m0[16].x', '_m0[15].x', 'distance'),
                          ('float _75 = in.m_31.x', 'float _75 = in.m_31.w', 'not an input')):
            with self.assertRaisesRegex(PatchError, why): patchers.apply(MSL.replace(a, b), 'light', 'corner_light')


if __name__ == '__main__':
    unittest.main()
