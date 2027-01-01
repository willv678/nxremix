"""tools/ab_shaders.py: two patched versions of a shader become one that shows either."""
import shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
import ab_shaders  # noqa: E402


def shader(gain, extra=''):
    return f'''#include <metal_stdlib>
using namespace metal;
struct spvDescriptorSetBuffer0 {{ float4 k; }};
#define NXR_GAIN {gain}
#ifndef NXR_OTHER
#define NXR_OTHER 1.0
#endif
static inline float nxr_g(float x) {{ return x * NXR_GAIN * NXR_OTHER; }}
struct main0_out
{{
    float4 c [[color(0)]];
}};
static __attribute__((always_inline)) main0_out dm_body_main0(constant spvDescriptorSetBuffer0& s, float4 p{extra})
{{
    main0_out out = {{}};
    out.c = float4(nxr_g(s.k.x));
    return out;
}}
fragment main0_out main0(constant spvDescriptorSetBuffer0& s [[buffer(0)]], float4 p [[position]]{extra})
{{
    main0_out out = dm_body_main0(s, p);
    return out;
}}
'''


class AB(unittest.TestCase):
    def test_both_bodies_and_the_switch(self):
        out = ab_shaders.merge(shader(1), shader(2))
        self.assertIn('if (nxr_ab[7].w > 1.5) return nxr_was::body(s, p);', out); self.assertIn('constant float4* nxr_ab [[buffer(26)]])', out)
        self.assertLess(out.index('#undef NXR_GAIN'), out.index('#define NXR_GAIN 1'))
        if not shutil.which('xcrun'): self.skipTest('no Metal compiler')
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'a.metal').write_text(out)
            r = subprocess.run(['xcrun', '-sdk', 'macosx', 'metal', '-c', f'{d}/a.metal', '-o', f'{d}/a.air'], capture_output=True, text=True)
            if 'missing Metal Toolchain' in r.stderr: self.skipTest('no Metal compiler')
            self.assertEqual(r.returncode, 0, r.stderr[:1500])

    def test_the_new_look_may_take_an_input_more(self):
        out = ab_shaders.merge(shader(1), shader(2, ', float q'))
        self.assertIn('return nxr_was::body(s, p);', out); self.assertIn('return nxr_now_body(s, p, q);', out)

    def test_shaders_that_do_not_match_are_refused(self):
        with self.assertRaises(ValueError): ab_shaders.merge(shader(1, ', float q'), shader(2))        # the old look needs an input the new one lost
        with self.assertRaises(ValueError): ab_shaders.merge('x', shader(2))


if __name__ == '__main__': unittest.main()
