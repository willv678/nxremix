"""Added passes: a recipe's passes.json becomes the host's step file, and mistakes are named before a game starts."""
import copy
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from core import added_passes as ap

REPO = Path(__file__).resolve().parents[2]
K1, K2 = '1' * 16, '2' * 16
DOC = {'watch': {'scene': {'texture': 0, 'keys': [K2]}, 'distance': {'texture': 1, 'keys': [K1]}, 'sun_shadow': {'texture': 0, 'keys': [K1]},
                 'camera': {'block': 1, 'offset': 0, 'bytes': 944, 'keys_of': 'light'}, 'sun': {'block': 6, 'offset': 64, 'bytes': 32, 'keys': [K1, K2]},
                 'unused': {'texture': 9, 'keys': [K1]}},
       'passes': [{'id': 'air_light', 'module': 'air_light.metal', 'before': K2, 'defines': {'NXR_AL_STRENGTH': 0.3}, 'steps': [
           {'name': 'march', 'kernel': 'al_march', 'size': 2, 'in': ['distance', 'sun_shadow', 'camera', 'sun']},
           {'name': 'smooth', 'kernel': 'al_smooth', 'in': ['march', 'prev:smooth']},
           {'name': 'beams', 'fragment': 'al_add', 'onto': 'scene', 'in': ['smooth', 'distance']}]}]}
PATCHES = [{'id': 'light', 'select': {'keys': [K1, K2]}}]


class AddedPasses(unittest.TestCase):
    def test_step_file(self):
        text, files = ap.steps_file(DOC, ['air_light'], PATCHES)
        lines = [l for l in text.splitlines() if not l.startswith('#')]
        self.assertIn(f'watch camera cb {K1},{K2} 1 0 944', lines)
        self.assertIn(f'watch distance tex {K1} 1', lines)
        self.assertNotIn('unused', text)
        self.assertEqual(lines[-3:], [f'step march before {K2} air_light.metal al_march size 2 fmt rgba16f in distance sun_shadow camera sun',
                                      f'step smooth before {K2} air_light.metal al_smooth size 1 fmt rgba16f in march prev:smooth',
                                      f'draw beams before {K2} air_light.metal al_add onto scene in smooth distance'])
        self.assertTrue(files['air_light.metal'].startswith('#define NXR_AL_STRENGTH 0.3\n'))

    def test_early_and_most(self):
        doc = copy.deepcopy(DOC); b = copy.deepcopy(doc['passes'][0]); b['id'] = 'second'; b['early'] = True; b['steps'][0]['most'] = 900
        for s in b['steps']:
            s['in'] = [i.replace('march', 'march2').replace('smooth', 'smooth2') for i in s['in']]; s['name'] += '2'
        doc['passes'].append(b); text, _ = ap.steps_file(doc, ['air_light', 'second'], PATCHES)
        self.assertEqual([l.split()[1] for l in text.splitlines() if l.startswith(('step ', 'draw '))], ['march', 'smooth', 'march2', 'smooth2', 'beams', 'beams2'])
        self.assertIn(' size 2 most 900 fmt ', text)

    def test_a_whole_program(self):
        m = {K1: {'stage': 'pixel', 'source': '/a/light.szs/light.sharcb#x'}, K2: {'stage': 'pixel', 'source': '/a/haze.szs/haze.sharcb#x'},
             '3' * 16: {'stage': 'vertex', 'source': '/a/light.szs/light.sharcb#x'}}
        def lines(program, shader_map):
            doc = copy.deepcopy(DOC); doc['watch']['distance'] = {'texture': 1, 'program': program}; doc['passes'][0]['before'] = [K1, K2]
            return ap.steps_file(doc, ['air_light'], PATCHES, shader_map)[0]
        self.assertIn(f'watch distance tex {K1} 1\n', lines('light.sharcb', m))
        both = lines(['light.sharcb', 'haze.sharcb'], lambda: m)
        self.assertIn(f'watch distance tex {K1},{K2} 1\n', both); self.assertIn(f'step march before {K1},{K2} ', both)
        with self.assertRaisesRegex(ap.PassError, 'no shader program nothing.sharcb'): lines(['light.sharcb', 'nothing.sharcb'], m)
        lines('light.sharcb', None)                                                 # checked without the game

    def test_after_and_view(self):
        doc = copy.deepcopy(DOC); p = doc['passes'][0]; del p['before']; p['after'] = {'program': 'light.sharcb'}; doc['view'] = 1000
        text = ap.steps_file(doc, ['air_light'], PATCHES, {K1: {'stage': 'pixel', 'source': '/a/light.szs/light.sharcb#x'}})[0]
        self.assertIn('\nview 1000\n', text); self.assertIn(f'step march after {K1} air_light.metal', text)
        p['before'] = K2
        with self.assertRaisesRegex(ap.PassError, 'not both'): ap.steps_file(doc, ['air_light'], PATCHES, {})

    def test_a_game_with_only_a_depth_buffer(self):
        doc = copy.deepcopy(DOC); doc['watch']['distance'] = {'depth': True, 'keys': [K1]}
        doc['watch']['camera'] = {'block': 0, 'stage': 'vertex', 'offset': 0, 'bytes': 128, 'keys': [K1]}
        text = ap.steps_file(doc, ['air_light'], PATCHES)[0]
        self.assertIn(f'watch distance depth {K1}\n', text); self.assertIn(f'watch camera cbv {K1} 0 0 128\n', text)
        doc['watch']['camera']['stage'] = 'compute'
        with self.assertRaisesRegex(ap.PassError, 'pixel or vertex'): ap.steps_file(doc, ['air_light'], PATCHES)

    def test_mistakes_are_named(self):
        def bad(change, words):
            doc = copy.deepcopy(DOC); change(doc)
            with self.assertRaisesRegex(ap.PassError, words): ap.steps_file(doc, ['air_light'], PATCHES)
        p = lambda d: d['passes'][0]
        bad(lambda d: p(d)['steps'][0]['in'].append('beams'), 'neither a watch nor an earlier step')
        bad(lambda d: p(d)['steps'][0].update(kernel='nothing'), 'no kernel function')
        bad(lambda d: p(d)['steps'][2].update(onto='camera'), 'no texture watch')
        bad(lambda d: p(d)['steps'][2]['in'].append('scene'), 'reads the texture it draws onto')
        bad(lambda d: p(d)['defines'].update(NXR_TYPO=1), 'no setting NXR_TYPO')
        bad(lambda d: d['watch']['sun'].update(bytes=20), 'steps of 16')
        bad(lambda d: d['watch']['camera'].update(keys_of='gone'), 'no patch')
        bad(lambda d: p(d).update(before='x'), '16 hex digits')
        with self.assertRaisesRegex(ap.PassError, 'has no pass'): ap.steps_file(DOC, ['other'], PATCHES)

    def test_recipes(self):
        for f in REPO.glob('recipes/*/passes.json'):
            cfg = json.loads((f.parent / 'game.json').read_text())['shaders']; patches = json.loads((f.parent / cfg['patches']).read_text())['patches']
            own = json.loads((f.parent / 'game.json').read_text()).get('player', {}).get('passes')          # a game that is one finished app names its passes there
            for look, ids in (cfg.get('set_passes') or {'player': own}).items():
                with self.subTest(recipe=f.parent.name, look=look): self.assertTrue(ap.steps_file(ap.load(f), ids, patches)[0])

    def test_what_a_host_cannot_read(self):
        doc = copy.deepcopy(DOC); doc['passes'][0]['steps'][0]['most'] = 900; doc['watch']['distance'] = {'depth': True, 'keys': [K1]}
        text, host = ap.steps_file(doc, ['air_light'], PATCHES)[0], b'DM_NVN_STEPS\0'
        self.assertEqual(ap.host_lacks(b'', text), ['added passes'])
        self.assertEqual(ap.host_lacks(host, text), ['depth', 'most'])
        self.assertEqual(ap.host_lacks(host + b'watch <name> depth\0most is a height in pixels\0', text), [])
        doc['passes'][0]['steps'][0]['name'] = 'most'; doc['passes'][0]['steps'][1]['in'][0] = 'most'; del doc['passes'][0]['steps'][0]['most']   # a step's name is not a word
        self.assertEqual(ap.host_lacks(host, ap.steps_file(doc, ['air_light'], PATCHES)[0]), ['depth'])

    @unittest.skipUnless(shutil.which('xcrun'), 'needs Xcode')
    def test_recipes_compile(self):
        with tempfile.TemporaryDirectory() as d:
            for f in sorted(REPO.glob('recipes/*/passes.json')):
                doc, x = ap.load(f), Path(d) / 'x.metal'; patches = json.loads((f.parent / 'shader_patches.json').read_text())['patches']
                for name, text in ap.steps_file(doc, [p['id'] for p in doc['passes']], patches)[1].items():
                    x.write_text(text); r = subprocess.run(['xcrun', '-sdk', 'macosx', 'metal', '-Werror', '-c', str(x), '-o', f'{d}/x.air'], capture_output=True, text=True)
                    if 'missing Metal Toolchain' in r.stderr: self.skipTest('no Metal compiler here')
                    with self.subTest(recipe=f.parent.name, module=name): self.assertEqual(r.returncode, 0, r.stderr[-1500:])

    @unittest.skipUnless(shutil.which('xcrun'), 'needs Xcode')
    def test_modules_compile(self):
        with tempfile.TemporaryDirectory() as d:
            forward = ['-DNXR_CAM_PROJ=4', '-DNXR_NORMALS=2', '-DNXR_SL_GAMMA=1']   # soft_light in a game with only a depth buffer
            across = ['-DNXR_CAM_PROJ=0', '-DNXR_CAM_ACROSS=1', '-DNXR_CAM_GL=1', '-DNXR_AL_ONE=1', '-DNXR_ONE_ACROSS=1']   # air_light with matrices the other way round
            for f, more in [(f, []) for f in sorted(ap.MODULES.glob('*.metal'))] + [(ap.MODULES / 'soft_light.metal', forward), (ap.MODULES / 'air_light.metal', across)]:
                r = subprocess.run(['xcrun', '-sdk', 'macosx', 'metal', '-Werror', *more, '-c', str(f), '-o', f'{d}/x.air'], capture_output=True, text=True)
                if 'missing Metal Toolchain' in r.stderr: self.skipTest('no Metal compiler here')
                with self.subTest(module=f.name, more=more): self.assertEqual(r.returncode, 0, r.stderr[-1500:])


if __name__ == '__main__':
    unittest.main()
