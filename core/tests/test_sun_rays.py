"""The `sun_rays` patcher adds its light to what the pass wrote, stands beside `corner_light`, and the result compiles."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.shader_patcher import patchers
from core.shader_patcher.msl import PatchError
from core.tests.test_corner_light import MSL

SUN = MSL.replace('    constant _16* fp_c4 [[id(3)]];', '    constant _16* fp_c4 [[id(3)]];\n    constant _16* fp_c9 [[id(4)]];\n    constant _16* fp_c13 [[id(5)]];')


class SunRays(unittest.TestCase):
    def test_a_pass_that_only_has_the_suns_buffer_bound_is_enough(self):
        out, _ = patchers.apply(patchers.apply(SUN, 'corners', 'corner_light')[0], 'rays', 'sun_rays')
        self.assertIn('out.m_40.xyz = nxr_sr_rays(out.m_40.xyz, spvDescriptorSet0.fp_t_tcb_10, in.m_31.xy, in.m_31.zw,', out)
        self.assertLess(out.index('= nxr_cl_shade('), out.index('= nxr_sr_rays('))          # light in the air lies over the corners, not under them
        if not shutil.which('xcrun'): self.skipTest('no Metal compiler')
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'a.metal'; f.write_text(out)
            r = subprocess.run(['xcrun', 'metal', '-c', str(f), '-o', str(Path(d) / 'a.air')], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_pass_without_the_sun_is_left_alone(self):
        with self.assertRaisesRegex(PatchError, 'sun'): patchers.apply(MSL, 'light', 'sun_rays')


if __name__ == '__main__':
    unittest.main()
