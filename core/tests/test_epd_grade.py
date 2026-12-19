"""Unit tests for core/shader_patcher/epd_grade.py (Nintendo EPD alHdrCompose & bloom)."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.shader_patcher import patchers

EXP_MSL = """
#include <metal_stdlib>
using namespace metal;
struct main0_out
{
    float4 m_34 [[color(0)]];
    float4 m_36 [[color(1)]];
};
struct dm_blend_state { uint zero; uint round; };
static inline void dm_blend0(thread main0_out& dm_o, constant dm_blend_state& dm_s) {}
static main0_out dm_body_main0(constant dm_blend_state& dm_blend)
{
    main0_out out = {};
    float3 hdr = float3(1.5, 0.8, 0.2);
    float3 _c = float3(1.0) - exp2(hdr * (-1.44269502162933349609375));
    out.m_34.x = _c.x; out.m_34.y = _c.y; out.m_34.z = _c.z; out.m_34.w = 1.0;
    out.m_36.x = 0.5;
    dm_blend0(out, dm_blend);
    return out;
}
fragment main0_out main0(constant dm_blend_state& dm_blend [[buffer(28)]]) { return dm_body_main0(dm_blend); }
"""

LUT_MSL = """
#include <metal_stdlib>
using namespace metal;
struct main0_out
{
    float4 m_41 [[color(0)]];
    float4 m_43 [[color(1)]];
};
struct dm_blend_state { uint zero; uint round; };
static inline void dm_blend0(thread main0_out& dm_o, constant dm_blend_state& dm_s) {}
static main0_out dm_body_main0(constant dm_blend_state& dm_blend)
{
    main0_out out = {};
    out.m_41 = float4(0.4, 0.5, 0.6, 1.0);
    out.m_43 = float4(0.5, 0.0, 0.0, 0.0);
    dm_blend0(out, dm_blend);
    return out;
}
fragment main0_out main0(constant dm_blend_state& dm_blend [[buffer(28)]]) { return dm_body_main0(dm_blend); }
"""

BLOOM_MSL = """
#include <metal_stdlib>
using namespace metal;
struct main0_out
{
    float4 m_32 [[color(0)]];
};
struct dm_blend_state { uint zero; uint round; };
static inline void dm_blend0(thread main0_out& dm_o, constant dm_blend_state& dm_s) {}
static main0_out dm_body_main0(constant dm_blend_state& dm_blend)
{
    main0_out out = {};
    out.m_32 = float4(1.2, 0.8, 0.4, 1.0);
    dm_blend0(out, dm_blend);
    return out;
}
fragment main0_out main0(constant dm_blend_state& dm_blend [[buffer(28)]]) { return dm_body_main0(dm_blend); }
"""


class EpdGradeTests(unittest.TestCase):
    def test_epd_agx_exp_and_lut_modes(self):
        out_exp, rep_exp = patchers.apply(EXP_MSL, 'p_exp', 'epd_agx', defines={'NXR_AGX_EXPOSURE': '0.6'})
        self.assertEqual(rep_exp, {'mode': 'agx_exp', 'color0': 'm_34'})
        self.assertIn('nxr_epd_exp_to_agx(out.m_34.xyz)', out_exp)
        self.assertIn('nxr_agx(', out_exp)

        out_lut, rep_lut = patchers.apply(LUT_MSL, 'p_lut', 'epd_agx', defines={'NXR_EPD_CONTRAST': '1.2'})
        self.assertEqual(rep_lut, {'mode': 'grade_lut', 'color0': 'm_41'})
        self.assertIn('nxr_epd_grade(out.m_41.xyz)', out_lut)

    def test_epd_bloom(self):
        out_b, rep_b = patchers.apply(BLOOM_MSL, 'p_bloom', 'epd_bloom', defines={'NXR_EPD_BLOOM_GAIN': '1.5'})
        self.assertEqual(rep_b, {'mode': 'bloom', 'color0': 'm_32'})
        self.assertIn('nxr_epd_bloom(out.m_32.xyz)', out_b)

    def test_metal_compiles_all_variants(self):
        if subprocess.run(['xcrun', '-sdk', 'macosx', '-f', 'metal'], capture_output=True).returncode != 0:
            self.skipTest('Metal compiler unavailable')
        cases = [
            patchers.apply(EXP_MSL, 'p_exp', 'epd_agx')[0],
            patchers.apply(LUT_MSL, 'p_lut', 'epd_agx')[0],
            patchers.apply(BLOOM_MSL, 'p_bloom', 'epd_bloom')[0],
        ]
        for idx, text in enumerate(cases):
            with tempfile.TemporaryDirectory() as td:
                f = Path(td) / f'c{idx}.metal'
                f.write_text(text)
                r = subprocess.run(['xcrun', '-sdk', 'macosx', 'metal', '-std=metal3.0', '-c', str(f), '-o', str(Path(td) / f'c{idx}.air')],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
