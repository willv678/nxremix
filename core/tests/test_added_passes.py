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

    def test_passes_of_a_large_picture(self):
        doc = copy.deepcopy(DOC); b = copy.deepcopy(doc['passes'][0]); b.update(id='second', from_height=2160, replaces=['air_light'])
        for s in b['steps']: s['in'] = [i.replace('march', 'march2').replace('smooth', 'smooth2') for i in s['in']]; s['name'] += '2'
        b['steps'][1]['jitter'] = True; doc['passes'].append(b); ids = ['air_light', 'second']
        self.assertEqual(ap.heights(doc, ids), [2160]); self.assertEqual(ap.heights(doc, ['air_light']), [])
        self.assertEqual([ap.at_height(doc, ids, h) for h in (0, 1440, 2160, 2400)], [['air_light'], ['air_light'], ['second'], ['second']])
        text = ap.steps_file(doc, ap.at_height(doc, ids, 2160), PATCHES)[0]; self.assertEqual(text.splitlines()[-1], 'jitter smooth2')
        self.assertNotIn('jitter', ap.steps_file(doc, ap.at_height(doc, ids, 0), PATCHES)[0])
        b['steps'][2]['jitter'] = True
        with self.assertRaisesRegex(ap.PassError, 'jitter'): ap.steps_file(doc, ['second'], PATCHES)

    def test_idle(self):
        def words(change=lambda d: None):
            doc = copy.deepcopy(DOC); p = doc['passes'][0]; p['idle'] = True; p['defines'].update(NXR_SUN_WAY=1, NXR_SUN_LIGHT=0); change(doc)
            return ap.steps_file(doc, ['air_light'], PATCHES)[0]
        lines = [l for l in words().splitlines() if l.startswith(('step ', 'draw '))]
        for l in lines: self.assertIn(' idle sun:0,1,2<=0.665*sun:7 in ', l)
        self.assertNotIn(' idle ', ap.steps_file(DOC, ['air_light'], PATCHES)[0])                        # only a pass that asks: an older host refuses the word
        self.assertIn('watch sun ', words(lambda d: d['passes'][0]['steps'][0]['in'].remove('sun')))     # the rule needs it even when no step reads it
        self.assertNotIn(' idle ', words(lambda d: d['passes'][0]['defines'].update(NXR_AL_SHOW=1)))
        for change, what in ((lambda d: d['passes'][0]['defines'].update(NXR_AL_ONE=1), 'always has something to do'), (lambda d: d['watch'].update(sun={'texture': 0, 'keys': [K1]}), 'number block called `sun`'),
                             (lambda d: d['passes'][0]['defines'].update(NXR_SUN_WAY=2), 'ends before NXR_SUN_WAY')):
            with self.assertRaisesRegex(ap.PassError, what): words(change)
        wet = {'id': 'mirror_light', 'module': 'mirror_light.metal', 'before': K2, 'idle': True, 'defines': {'NXR_ML_GLOSS': 0, 'NXR_ML_METAL': 0}, 'steps': [{'name': 'wet', 'fragment': 'ml_add', 'onto': 'scene', 'in': ['distance', 'weather']}]}
        doc = {'watch': {**DOC['watch'], 'weather': {'block': 3, 'offset': 0, 'bytes': 64, 'keys': [K1]}}, 'passes': [wet]}
        self.assertIn(' idle weather:7<=0 idle 1<=weather:4 in ', ap.steps_file(doc, ['mirror_light'])[0])
        wet['defines'] = {'NXR_ML_METAL': 0}                                                             # smooth floors mirror in any weather
        with self.assertRaisesRegex(ap.PassError, 'always has something to do'): ap.steps_file(doc, ['mirror_light'])

    def test_one_thing_in_different_slots(self):
        d = copy.deepcopy(DOC); d['watch']['distance'] = {'any': [{'texture': 1, 'keys': [K1]}, {'texture': 4, 'keys': [K2]}]}
        text = ap.steps_file(d, ['air_light'], PATCHES)[0]
        self.assertIn(f'watch distance tex {K1} 1\nwatch distance tex {K2} 4\n', text)
        for bad in ([], [{'texture': 1, 'keys': [K1]}, {'block': 0, 'bytes': 16, 'keys': [K2]}], [{'any': []}]):
            d['watch']['distance'] = {'any': bad}
            with self.assertRaisesRegex(ap.PassError, 'any'): ap.steps_file(d, ['air_light'], PATCHES)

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

    def test_a_vulkan_game(self):
        doc = copy.deepcopy(DOC); doc['watch']['distance'] = {'depth': True, 'keys': [K1], 'crop': 'draw'}
        doc['watch']['scene'] = {'texture': '0.0', 'keys': [K2], 'crop': 'distance'}
        doc['watch']['camera'] = {'block': 'push', 'stage': 'vertex', 'offset': 48, 'bytes': 64, 'keys': [K1]}
        doc['watch']['sun_shadow']['texture'] = '1.0.2'; doc['watch']['sun']['block'] = '0.1'
        text = ap.steps_file(doc, ['air_light'], PATCHES)[0]
        for line in (f'watch distance depth {K1} crop draw', f'watch scene tex {K2} 0.0 crop distance', f'watch camera cbv {K1} push 48 64', f'watch sun_shadow tex {K1} 1.0.2', f'watch sun cb {K1},{K2} 0.1 64 32'):
            self.assertIn(line + '\n', text)
        doc['watch']['far'] = {'depth': True, 'keys': [K2]}; doc['watch']['scene']['crop'] = 'far'; doc['crop'] = 'draw'     # a watch only `crop` names is written too
        text = ap.steps_file(doc, ['air_light'], PATCHES)[0]; self.assertIn(f'watch far depth {K2}\n', text); self.assertIn('\ncrop draw\n', text)
        for name, change, words in (('scene', {'texture': 'push'}, 'slot number'), ('scene', {'texture': '0'}, 'slot number'), ('sun', {'block': '0.1x'}, 'slot number'),
                                    ('scene', {'crop': 'sun'}, 'crop'), ('sun', {'crop': 'draw'}, 'has no `crop`')):
            with self.subTest(change=change), self.assertRaisesRegex(ap.PassError, words):
                bad = copy.deepcopy(doc); bad['watch'][name].update(change); ap.steps_file(bad, ['air_light'], PATCHES)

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
            for look, ids in (cfg.get('set_passes') or {'player': own or [p['id'] for p in ap.load(f)['passes']]}).items():       # or no look has them yet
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
                game = json.loads((f.parent / 'game.json').read_text()); looks = [*game['shaders'].get('set_passes', {}).values(), *([game['player']['passes']] if 'passes' in game.get('player', {}) else [])]   # every look a player can pick
                for name, text in {n: t for ids in looks for n, t in ap.steps_file(doc, ids, patches)[1].items()}.items():
                    x.write_text(text); r = subprocess.run(['xcrun', '-sdk', 'macosx', 'metal', '-Werror', '-c', str(x), '-o', f'{d}/x.air'], capture_output=True, text=True)
                    if 'missing Metal Toolchain' in r.stderr: self.skipTest('no Metal compiler here')
                    with self.subTest(recipe=f.parent.name, module=name): self.assertEqual(r.returncode, 0, r.stderr[-1500:])

    @unittest.skipUnless(shutil.which('xcrun'), 'needs Xcode')
    def test_modules_compile(self):
        with tempfile.TemporaryDirectory() as d:
            forward = ['-DNXR_CAM_PROJ=4', '-DNXR_NORMALS=2', '-DNXR_SL_GAMMA=1', '-DNXR_SL_PALE=0.25']   # soft_light in a game with only a depth buffer
            keep = ['-DNXR_SL_KEEP=1']   # bounced light held to what a surface has
            lamps = ['-DNXR_SL_LAMPS=8']   # and glowing things that light what stands around them
            across = ['-DNXR_CAM_PROJ=0', '-DNXR_CAM_ACROSS=1', '-DNXR_CAM_GL=1', '-DNXR_AL_ONE=1', '-DNXR_ONE_ACROSS=1']   # air_light with matrices the other way round
            world = ['-DNXR_CAM_PROJ=0', '-DNXR_CAM_WORLD=1', '-DNXR_CAM_ACROSS=1', '-DNXR_CAM_GL=1']   # one matrix from the world to the screen
            for f, more in [(f, []) for f in sorted(ap.MODULES.glob('*.metal'))] + [(ap.MODULES / 'soft_light.metal', m) for m in (forward, keep, lamps, lamps + keep, [*world, '-DNXR_NORMALS=1'], [*world, '-DNXR_NORMALS=4'], [*world, '-DNXR_NORMALS=5'])] + [(ap.MODULES / 'air_light.metal', across)] + [(ap.MODULES / f'{n}.metal', ['-DNXR_SHELTER=1', *m]) for n, m in (('soft_light', []), ('soft_light', lamps + keep), ('clouds', []), ('clouds', ['-DNXR_SUN_OPEN=3']), ('water_light', []), ('water_light', ['-DNXR_WL_CLOUDS=1']))]:
                r = subprocess.run(['xcrun', '-sdk', 'macosx', 'metal', '-Werror', *more, '-c', str(f), '-o', f'{d}/x.air'], capture_output=True, text=True)
                if 'missing Metal Toolchain' in r.stderr: self.skipTest('no Metal compiler here')
                with self.subTest(module=f.name, more=more): self.assertEqual(r.returncode, 0, r.stderr[-1500:])


class OlderHosts(unittest.TestCase):
    STEPS = 'watch sun cb abc fs 3 64\nstep a before 12 m.metal k size 2 most 900 fmt rgba16f idle sun:4,5<=0.6*sun:3 idle 1<=2 in target sun\n'

    def test_words_that_only_save_time_go(self):
        s, lacks = ap.for_host(b'DM_NVN_STEPS', self.STEPS)
        self.assertEqual(lacks, []); self.assertIn('step a before 12 m.metal k size 2 fmt rgba16f in target sun\n', s)

    def test_jitter_goes_as_a_line(self):
        steps = self.STEPS + 'jitter a\n'; self.assertNotIn('jitter', ap.for_host(b'DM_NVN_STEPS', steps)[0])
        self.assertEqual(ap.for_host(b'DM_NVN_STEPS most is a height in pixels idle is <a><=<b> expected jitter <step>', steps), (steps, []))

    def test_a_new_host_gets_it_as_it_is(self):
        self.assertEqual(ap.for_host(b'DM_NVN_STEPS most is a height in pixels idle is <a><=<b>', self.STEPS), (self.STEPS, []))

    def test_what_the_picture_needs_is_named(self):
        self.assertEqual(ap.for_host(b'DM_NVN_STEPS', self.STEPS.replace('before', 'after'))[1], ['after'])


if __name__ == '__main__':
    unittest.main()
