"""tools/add_sky.py: a recipe without the look gets the one that was seen in the game, and one that lacks an input is told so. No game is started."""
import copy
import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / 'tools'), str(REPO)]
import add_sky  # noqa: E402
import nxremix  # noqa: E402
from core import added_passes as ap  # noqa: E402


def recipe(name): return [json.loads((REPO / 'recipes' / name / f).read_text()) for f in ('passes.json', 'game.json')]


def without(doc, game):
    doc, game = copy.deepcopy(doc), copy.deepcopy(game); doc['passes'] = [p for p in doc['passes'] if p['id'] not in add_sky.IDS]
    s = game['shaders']; s['sets'].pop('showcase'); s['set_passes'].pop('showcase'); s.pop('labels'); return doc, game


class AddSky(unittest.TestCase):
    def setUp(self): self.doc, self.game = recipe('breath-of-the-wild')

    def test_it_makes_the_look_that_was_seen_in_breath_of_the_wild(self):
        doc, game, _ = add_sky.add(*without(self.doc, self.game))
        by = lambda d: {p['id']: p for p in d['passes']}
        self.assertEqual(by(doc), by(self.doc)); self.assertEqual(game['shaders'], self.game['shaders'])

    def test_its_steps_hold_together(self):
        doc, game, _ = add_sky.add(*without(self.doc, self.game)); g = nxremix.Game('breath-of-the-wild')
        text, files = ap.steps_file(doc, game['shaders']['set_passes']['showcase'], g.patches['patches'], g.shader_map)
        self.assertIn('heap_march', text); self.assertIn('show_finish', text); self.assertTrue(files)

    def test_without_the_wind_it_says_that_the_near_end_is_asked(self):
        doc, game = without(self.doc, self.game); del doc['watch']['wind']; new, _, said = add_sky.add(doc, game)
        self.assertTrue(any('wind' in s for s in said)); self.assertFalse(any('wind' in s['in'] for p in new['passes'] if p['id'] in add_sky.IDS for s in p['steps']))

    def test_a_missing_input_is_named_and_twice_is_refused(self):
        doc, game = without(self.doc, self.game); del doc['watch']['sun']
        with self.assertRaisesRegex(add_sky.SkyError, 'sun'): add_sky.add(doc, game)
        with self.assertRaisesRegex(add_sky.SkyError, 'already'): add_sky.add(self.doc, self.game)

    def test_mario_has_no_sun_block_and_still_gets_clouds(self):
        doc, game = recipe('super-mario-odyssey'); made = {p['id']: p for p in doc['passes']}['show_clouds']; doc, game = without(doc, {**game, 'shaders': {**game['shaders'], 'labels': {}}})
        new, game, said = add_sky.add(doc, game, sky=4900, only_clouds=True); got = {p['id']: p for p in new['passes']}
        self.assertEqual(got['show_clouds'], made); self.assertNotIn('show_air', got); self.assertIn('no block for the sun', said[0])
        self.assertEqual([s['in'][-1] for s in made['steps'] if s['name'] == 'heap_march'], ['air']); self.assertEqual(made['defines']['NXR_CAM_FROM_WORLD'], 0)

    def test_what_was_given_stays_as_it_was(self):
        doc, game = without(self.doc, self.game); a, b = json.dumps(doc), json.dumps(game); add_sky.add(doc, game); self.assertEqual((a, b), (json.dumps(doc), json.dumps(game)))


if __name__ == '__main__':
    unittest.main()
