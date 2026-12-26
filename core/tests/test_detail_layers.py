"""The `detail_layers` patcher: every read of the chosen kind of texture goes through the helper, others stay, and the result compiles."""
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

struct dm_blend_state { uint flags; };
struct spvDescriptorSetBuffer0
{
    texture2d_array<float> fp_t_tcb_C [[id(1)]];
    sampler fp_t_tcb_CSmplr [[id(2)]];
    texture2d<float> fp_t_tcb_8 [[id(3)]];
    sampler fp_t_tcb_8Smplr [[id(4)]];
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
    float2 _9 = float2(in.m_31.z, in.m_31.w);
    float3 _10 = float3(in.m_31.x, in.m_31.y, 3.0);
    float3 _11 = spvDescriptorSet0.fp_t_tcb_C.sample(spvDescriptorSet0.fp_t_tcb_CSmplr, _10.xy, uint(rint(_10.z))).xyz;
    float3 _12 = spvDescriptorSet0.fp_t_tcb_8.sample(spvDescriptorSet0.fp_t_tcb_8Smplr, select(_9, float2(0.0), isnan(_9))).xyz;
    out.m_40.x = _11.x + _12.x;
    out.m_40.y = _11.y + _12.y;
    out.m_40.z = _11.z + _12.z;
    out.m_40.w = 1.0;
    return out;
}

fragment main0_out main0(main0_in in [[stage_in]], constant spvDescriptorSetBuffer0& spvDescriptorSet0 [[buffer(0)]], constant dm_blend_state& dm_blend [[buffer(28)]])
{
    main0_out out = dm_body_main0(in, spvDescriptorSet0, dm_blend);
    return out;
}
"""


class DetailLayers(unittest.TestCase):
    def test_only_layered_reads_change(self):
        out, rep = patchers.apply(MSL, 'ground', 'detail_layers', layers=83, skip=[13, 41])
        self.assertEqual(rep['hooks'], 1)
        self.assertIn('nxr_detail(spvDescriptorSet0.fp_t_tcb_C, spvDescriptorSet0.fp_t_tcb_CSmplr, _10.xy, uint(rint(_10.z)))', out)
        self.assertIn('spvDescriptorSet0.fp_t_tcb_8.sample(', out)
        self.assertIn('get_array_size() != 83u || l == 13u || l == 41u', out)
        self.compiles(out)

    def test_only_ordinary_reads_change(self):
        out, rep = patchers.apply(MSL, 'rock', 'detail_layers', plain=True, coarsest=3)
        self.assertEqual(rep['hooks'], 1)
        self.assertIn('nxr_detail(spvDescriptorSet0.fp_t_tcb_8, spvDescriptorSet0.fp_t_tcb_8Smplr, select(_9, float2(0.0), isnan(_9)))', out)
        self.assertIn('spvDescriptorSet0.fp_t_tcb_C.sample(', out)
        self.compiles(out)

    def compiles(self, out):
        if shutil.which('xcrun') and subprocess.run(['xcrun', '--find', 'metal'], capture_output=True).returncode == 0:
            with tempfile.TemporaryDirectory() as t:
                p = Path(t) / 'a.metal'; p.write_text(out)
                r = subprocess.run(['xcrun', 'metal', '-c', str(p), '-o', str(Path(t) / 'a.air')], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_refuses_what_it_cannot_do(self):
        with self.assertRaisesRegex(PatchError, 'no sample'): patchers.apply(MSL.replace('_C.sample(', '_C.read('), 'ground', 'detail_layers', layers=83)
        with self.assertRaisesRegex(PatchError, 'above'): patchers.apply(MSL, 'ground', 'detail_layers', layers=83, start=1.0, full=1.0)
        with self.assertRaisesRegex(PatchError, 'either'): patchers.apply(MSL, 'ground', 'detail_layers')


if __name__ == '__main__':
    unittest.main()
