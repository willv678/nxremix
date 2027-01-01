"""`nxremix.py compare`: which patches a look means, that the player's own look stays, and what the numbers may claim."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parents[1]))
import compare  # noqa: E402

SETS = {'stock': [], 'remastered': ['ground', 'corners']}
PATCHES = {'patches': [{'id': 'ground'}, {'id': 'corners', 'defines': {'R': '1'}}, {'id': 'tone'}]}


class Looks(unittest.TestCase):
    def test_a_look_as_patches(self):
        ids = lambda look: compare.patches_of(SETS, {'ground', 'corners', 'tone'}, look)
        self.assertEqual(ids('stock'), [])
        self.assertEqual(ids('remastered+tone'), ['ground', 'corners', 'tone'])
        self.assertEqual(ids('tone + remastered + ground'), ['tone', 'ground', 'corners'])
        with self.assertRaisesRegex(ValueError, 'neither a look'): ids('remastered+nothing')

    def test_defines(self):
        new, _ = compare.with_defines(PATCHES, ['corners', 'tone'], {'X': '2', 'corners:R': '3'})
        self.assertEqual([p.get('defines') for p in new['patches']], [None, {'R': '3', 'X': '2'}, {'X': '2'}])
        self.assertEqual(PATCHES['patches'][1]['defines'], {'R': '1'})
        with self.assertRaises(ValueError): compare.with_defines(PATCHES, ['tone'], {'corners:R': '3'})

    def test_added_passes_by_name(self):
        passes = {'watch': {}, 'passes': [{'id': 'soft_light', 'module': 'soft_light.metal'}, {'id': 'air_light', 'module': 'air_light.metal', 'defines': {'NXR_CAM_GL': 1}}]}
        g = SimpleNamespace(sets=SETS, patches=PATCHES, passes=passes, cfg={'shaders': {'set_passes': {'remastered': ['air_light']}}}, state=lambda: {'shaders': 'stock'}, save_state=None)
        def look(l, d=None): s = compare.side(g, 'b', l, d or {}); return s.sets['compare-b'], s.cfg['shaders']['set_passes'].get('compare-b', []), {p['id']: p.get('defines', {}) for p in s.passes['passes']}
        self.assertEqual(look('remastered+soft_light')[:2], (['ground', 'corners'], ['air_light', 'soft_light']))
        self.assertEqual(look('remastered+-air_light')[:2], (['ground', 'corners'], []))
        self.assertEqual(look('stock+soft_light')[:2], ([], ['soft_light']))
        self.assertEqual(look('stock')[:2], ([], []))
        self.assertEqual(look('remastered+soft_light', {'soft_light:NXR_SL_SHOW': '5'})[2], {'soft_light': {'NXR_SL_SHOW': '5'}, 'air_light': {'NXR_CAM_GL': 1}})
        self.assertEqual(look('remastered+soft_light', {'NXR_CAM_GL': '0'})[2], {'soft_light': {'NXR_CAM_GL': '0'}, 'air_light': {'NXR_CAM_GL': '0'}})
        for bad in ({'soft_light:NXR_NONE': '1'}, {'air_light:NXR_SL_SHOW': '1'}):
            with self.assertRaises(ValueError): look('stock+soft_light', bad)
        with self.assertRaisesRegex(ValueError, 'added pass'): look('remastered+nothing')
        self.assertEqual(passes['passes'][1]['defines'], {'NXR_CAM_GL': 1})

    def test_the_players_look_stays(self):
        saved = []
        g = SimpleNamespace(sets=SETS, patches=PATCHES, cfg={'shaders': {'set_env': {'remastered': {'K': 'V'}}}, 'romfs_edits': [{'file': 'f', 'sets': ['remastered']}]},
                            state=lambda: {'shaders': 'remastered', 'patches_file': None}, save_state=lambda **k: saved.append(k))
        s = compare.side(g, 'b', 'remastered+tone', {})
        s.save_state(shaders='compare-b')
        self.assertEqual((saved, g.state()['shaders'], s.state()['shaders']), ([], 'remastered', 'compare-b'))
        self.assertEqual(s.cfg['shaders']['set_env']['compare-b'], {'K': 'V'})
        self.assertEqual(s.cfg['romfs_edits'][0]['sets'], ['remastered', 'compare-b'])
        self.assertEqual((list(g.sets), g.cfg['romfs_edits'][0]['sets']), (['stock', 'remastered'], ['remastered']))


class Numbers(unittest.TestCase):
    def test_cost(self):
        self.assertIn('No difference that shows', compare.cost([13.0, 13.3], [13.2, 13.4]))
        self.assertIn('0.7 ms more', compare.cost([13.0, 13.1], [13.7, 13.8]))
        self.assertIn('1.0 ms less', compare.cost([13.0, 13.0], [12.0, 12.0]))
        self.assertIn('--rounds 2', compare.cost([13.0], [14.0]))
        self.assertIn('not known', compare.cost([], [14.0]))

    def test_frames_at_a_screenshot_do_not_count(self):
        rows = {'@t_s': {i: i / 10 for i in range(100)}, '@frame_ms': {i: 50.0 if 50 <= i < 60 else 16.0 for i in range(100)}, '@gpu_ms': {i: 10.0 for i in range(100)}}
        frame, gpu = compare.seconds(rows, 2, [5.0], 9)
        self.assertEqual(set(frame), {16.0}); self.assertEqual(len(gpu), len(frame)); self.assertEqual(len(frame), 70 - 18)

    def test_page(self):
        p = compare.page('A & B', 'stock', 'mine', ['cost'], [('41', 'a-41.png', 'b-41.png')])
        self.assertIn('A &amp; B', p); self.assertEqual(p.count('<figure>'), 1); self.assertIn('width:100%', p); self.assertNotIn('%%', p)


if __name__ == '__main__':
    unittest.main()
