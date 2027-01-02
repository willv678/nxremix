"""pixel_scale: shaders that count in pixels, when the host draws the picture larger than the game knows (synthetic sources only)."""
import unittest

from core.shader_patcher import patchers
from core.shader_patcher.msl import PatchError

KERNEL = '''#include <metal_stdlib>
using namespace metal;
struct spvDescriptorSetBuffer0
{
    texture2d<float> cp_t_tcb_8 [[id(0)]];
};

[[max_total_threads_per_threadgroup(576)]]
kernel void main0(constant spvDescriptorSetBuffer0& spvDescriptorSet0 [[buffer(0)]], uint3 gl_WorkGroupID [[threadgroup_position_in_grid]])
{
    int _1 = 0; int _2 = 0;
    float _3 = spvDescriptorSet0.cp_t_tcb_8.read(uint2(int2(_1, _2)) + uint2(int2(0)), 0).x;%s
}
'''


class TestKernel(unittest.TestCase):
    def test_reads_by_the_games_pixel(self):
        text, rep = patchers.apply(KERNEL % '', 'px', 'pixel_scale')
        self.assertEqual(rep['hooks'], 1)
        self.assertIn('.read(nxr_at(spvDescriptorSet0.cp_t_tcb_8, int2(_1, _2), nxr_grid), 0).x', text)
        self.assertIn('uint3 nxr_grid [[threads_per_grid]])', text)
        self.assertLess(text.index('nxr_at(T t'), text.index('[[max_total_threads'))   # the attribute stays on the function

    def test_a_shader_that_also_writes_is_refused(self):
        with self.assertRaises(PatchError):
            patchers.apply(KERNEL % '\n    spvDescriptorSet0.cp_i.write(float4(_3), uint2(int2(_1, _2)));', 'px', 'pixel_scale')

    def test_other_patchers_do_not_take_a_compute_shader(self):
        with self.assertRaises(PatchError): patchers.apply(KERNEL % '', 'x', 'pcss')


if __name__ == '__main__': unittest.main()
