"""tools/game_settings.py: one plain list of settings for a sandbox game, and back to launcher preferences."""
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(REPO / 'tools'), str(REPO)]

import game_settings  # noqa: E402
import launcher  # noqa: E402
from test_nxremix import Case  # noqa: E402


class GameSettings(Case):
    def test_choices_survive_a_round_trip(self):
        g = self.game()
        rec = launcher.recommended_profile(g)
        have = game_settings.values(g, rec, launcher)
        self.assertEqual(game_settings.prefs(g, have, rec, launcher), rec)
        new = game_settings.prefs(g, {**have, 'res': '1440p', 'shadows': '4096', 'audio': 'off'}, rec, launcher)
        self.assertEqual((new['res'], new['shadows'], new['audio']), ('1440p', '4096', False))

    def test_what_is_not_offered_is_ignored(self):
        g = self.game()
        rec = launcher.recommended_profile(g)
        self.assertEqual(game_settings.prefs(g, {'res': '9000p', 'frame_rate': '120', 'nonsense': 'on'}, rec, launcher), rec)

    def test_words_are_for_players(self):
        text = str([(o['label'], o['note'], [c['label'] for c in o['choices']]) for o in game_settings.options(self.game(), launcher)]).lower()
        for word in ('shader', 'metalfx', 'preset', 'stock', 'binary', 'nvn', 'vulkan', 'phase', 'agx'): self.assertNotIn(word, text)

    def test_saving_and_going_back_to_recommended(self):
        g = self.game()
        launcher.set_options(g, {'res': '1440p'})
        active, have = launcher.load_profiles(g)
        self.assertEqual((active, have[active]['res']), ('Current', '1440p'))
        launcher.set_options(g, game_settings.values(g, launcher.recommended_profile(g), launcher))
        self.assertEqual(launcher.load_profiles(g)[0], 'Recommended')


if __name__ == '__main__':
    unittest.main()
