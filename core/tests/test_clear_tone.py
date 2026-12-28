"""The `clear_tone` patcher grades what a tone curve pass writes, and leaves black, white and dark scenes alone."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.shader_patcher import patchers
from core.shader_patcher.msl import PatchError
from core.tests.test_corner_light import MSL

SHADER = Path(__file__).parents[1] / 'shaders/clear_tone.metal'


def curve(y, day=1.0):
    """The brightness part of nxr_clear_tone, with the numbers of the file."""
    text = SHADER.read_text()
    black, contrast = (float(re.search(rf'#define {n} ([\d.]+)', text)[1]) for n in ('NXR_CT_BLACK', 'NXR_CT_CONTRAST'))
    x = y - day * black * (1 - y) ** 2 * y * y / (y * y + 0.03)
    t = min(max(x / 0.3, 0), 1)
    return x + (x * x * (3 - 2 * x) - x) * day * contrast * t * t * (3 - 2 * t)


class ClearTone(unittest.TestCase):
    def test_graded_and_compiles(self):
        out, report = patchers.apply(MSL, 't', 'clear_tone', scene='fp_t_tcb_10')
        self.assertEqual(report['hooks'], 1)
        self.assertIn('out.m_40.xyz = nxr_clear_tone(out.m_40.xyz, nxr_ct_meter(spvDescriptorSet0.fp_t_tcb_10));', out)
        if not shutil.which('xcrun'): self.skipTest('no Metal compiler')
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / 'a.metal'; src.write_text(out)
            r = subprocess.run(['xcrun', '-sdk', 'macosx', 'metal', '-c', str(src), '-o', str(src) + '.air'], capture_output=True, text=True)
            if 'missing Metal Toolchain' in r.stderr: self.skipTest('no Metal compiler')
            self.assertEqual(r.returncode, 0, r.stderr[:2000])

    def test_without_a_scene_picture(self):
        out, _ = patchers.apply(MSL, 't', 'clear_tone')
        self.assertIn('nxr_clear_tone(out.m_40.xyz, 1.0);', out)

    def test_unknown_picture(self):
        with self.assertRaises(PatchError): patchers.apply(MSL, 't', 'clear_tone', scene='fp_t_tcb_99')

    def test_curve(self):
        ys = [i / 200 for i in range(201)]; out = [curve(y) for y in ys]
        self.assertEqual(out[0], 0); self.assertAlmostEqual(out[-1], 1)
        self.assertTrue(all(b > a for a, b in zip(out, out[1:])), 'a brighter pixel stays brighter')
        self.assertGreater(curve(0.05), 0.04)                 # nearly black keeps its detail
        self.assertLess(curve(0.25), 0.21)                    # the grey veil goes
        self.assertTrue(all(abs(curve(y, 0.0) - y) < 1e-9 for y in ys), 'a dark place is not graded')


    def test_bright_parts_keep_their_drawing(self):
        """The limit of the shader's last lines: the brightest channel keeps most of the distance to white the game gave it."""
        text = SHADER.read_text(); room = float(re.search(r'#define NXR_CT_ROOM ([\d.]+)', text)[1])
        self.assertIn('most = 1.0 - NXR_CT_ROOM * (1.0 - game)', text)
        sky = [min(curve(y) * 1.12, 1 - room * (1 - y)) for y in (0.90, 0.93, 0.96)]      # 1.12: what the colour adds to a warm sky's red
        self.assertTrue(sky[0] < sky[1] < sky[2] < 0.97, sky)


if __name__ == '__main__':
    unittest.main()
