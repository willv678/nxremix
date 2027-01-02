"""The `showcase` look: its passes fit the host's step file, stand beside `remastered` without changing it, and compile."""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from core import added_passes as ap

REPO = Path(__file__).resolve().parents[2]
RECIPE = REPO / 'recipes/tears-of-the-kingdom'


class Showcase(unittest.TestCase):
    def setUp(self):
        self.doc = ap.load(RECIPE / 'passes.json'); self.game = json.loads((RECIPE / 'game.json').read_text())
        self.patches = json.loads((RECIPE / 'shader_patches.json').read_text())['patches']; self.looks = self.game['shaders']['set_passes']

    def test_the_light_comes_before_the_haze_then_the_curve_then_the_edges(self):
        joined = ap.steps_file(self.doc, ap.at_height(self.doc, self.looks['showcase'], 2160), self.patches)[0]                          # 4K joins frames in place of it
        self.assertEqual([l.split()[1] for l in joined.splitlines() if l.startswith(('step ', 'draw '))][-6:], ['show_finish', 'join_keep', 'join_camera', 'join_put', 'menu_make', 'menu_put'])
        text, files = ap.steps_file(self.doc, ap.at_height(self.doc, self.looks['showcase'], 1440), self.patches)
        names = [l.split()[1] for l in text.splitlines() if l.startswith(('step ', 'draw '))]
        self.assertLess(names.index('contact_add'), names.index('soft_add')); self.assertLess(names.index('soft_add'), names.index('show_light'))
        self.assertLess(names.index('beam_beams'), names.index('show_small')); self.assertEqual(names[-5:], ['show_finish', 'edges_make', 'edges_put', 'menu_make', 'menu_put'])      # edges are smoothed on the finished picture
        self.assertLessEqual(len(names), ap.LIMITS['steps']); self.assertIn('show_key.metal', files)

    def test_the_portrait_blurs_before_the_curve(self):
        text = ap.steps_file(self.doc, self.looks['showcase_portrait'], self.patches)[0]; self.assertLess(text.index('draw show_focus'), text.index('step show_small'))

    def test_remastered_knows_nothing_of_it(self):
        self.assertFalse([i for i in self.looks['remastered'] if i.startswith('show_')])
        self.assertEqual(self.game['launcher']['recommended']['shaders'], 'stock')         # since 2 Jan 2027, by Will's eye: the original looks better. Showcase (30 Dec) stays a choice
        self.assertNotIn('show', ap.steps_file(self.doc, self.looks['remastered'], self.patches)[0])
        self.assertNotIn('totk_tone', self.game['shaders']['sets']['showcase'])      # it has a curve of its own: two make shade black

    def test_clouds_survive_a_changing_resolution_and_a_clock_that_starts_again(self):
        text = (ap.MODULES / 'clouds.metal').read_text(); code = re.sub(r'//.*', '', text)
        self.assertRegex(code, r'h\.z == cl_mark\.x && h\.w == cl_mark\.y'); self.assertEqual(code.count('cl_mark), px)'), 2)      # every finished dot has the mark
        for name in ('NXR_CL_WIND', 'NXR_CL_HEAD'): self.assertRegex(text, rf'#define {name} \d+\s')      # whole numbers, or the sky jumps once an hour
        self.assertNotRegex(text, r'//.*;\s*k\.cover')      # a comment once swallowed the cover: no clouds and no error

    @unittest.skipUnless(shutil.which('xcrun'), 'no Metal compiler')
    def test_it_compiles_with_every_setting_off_and_on(self):
        text = (ap.MODULES / 'showcase.metal').read_text(); knobs = [k for k in sorted(ap.module_defines(text)) if k.startswith('NXR_SH_') and k not in ('NXR_SH_SHOW', 'NXR_SH_PIVOT', 'NXR_SH_CLOUD_SIZE', 'NXR_SH_AIR_FAR', 'NXR_SH_HAZE_FROM')]
        with tempfile.TemporaryDirectory() as d:
            for defines in ({}, {k: 0 for k in knobs}, {'NXR_SH_LENS': 0.008}, *({'NXR_SH_SHOW': n} for n in (1, 2, 3, 4, 5)), {'NXR_NORMALS': 3}, {'NXR_SUN_OPEN': 3, 'NXR_SH_NEAR_PIC': 1, 'NXR_SH_CLOUD_PIC': 1}, {'NXR_SHELTER': 1}, {'NXR_SHELTER': 1, 'NXR_SUN_OPEN': 3, 'NXR_SH_NEAR_PIC': 1, 'NXR_SH_CLOUD_PIC': 1}, {'NXR_SH_NEAR_PIC': 1}, {'NXR_SH_NEAR_PIC': 1, 'NXR_SH_CLOUD_PIC': 1, 'NXR_SH_AIR_PIC': 0}, {'NXR_CAM_WORLD': 1, 'NXR_CAM_ACROSS': 1, 'NXR_CAM_GL': 1, 'NXR_CAM_ROOM': 0, 'NXR_SUN_WORLD': 1, 'NXR_SUN_HAZE': -1}):
                f = Path(d) / 'a.metal'; f.write_text(''.join(f'#define {k} {v}\n' for k, v in defines.items()) + text)
                r = subprocess.run(['xcrun', 'metal', '-c', str(f), '-o', str(Path(d) / 'a.air')], capture_output=True, text=True)
                if re.search('unable to find utility|missing Metal Toolchain', r.stderr): self.skipTest('no Metal compiler')
                self.assertEqual(r.returncode, 0, f'{defines}\n{r.stderr[-1500:]}')


if __name__ == '__main__':
    unittest.main()
