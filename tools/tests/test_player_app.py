"""tools/player_app.py and the launcher's path for a game that is one finished app. No app is started, no preference written."""
import sys, unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / 'tools'), str(REPO)]
import launcher, nxremix, player_app   # noqa: E402


class PlayerApp(unittest.TestCase):
    def setUp(self):
        import tempfile
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.g = nxremix.Game('xenoblade-chronicles-de', work=Path(t.name) / 'work')
        self.saved = {}
        for name, f in (('read_choices', lambda g: player_app.normalize(g, self.saved)), ('write_choices', self._write), ('start', lambda g: 42), ('running', lambda g, procs=None: None)):
            p = mock.patch.object(player_app, name, f); p.start(); self.addCleanup(p.stop)

    def _write(self, g, want): self.saved = player_app.normalize(g, want); return self.saved

    def test_unknown_values_fall_back(self):
        n = player_app.normalize(self.g, {'NXR_RES': '9999', 'DM_PRESENT_SHAPE': '16x10', 'OTHER': '1'})
        self.assertEqual((n['NXR_RES'], n['DM_PRESENT_SHAPE'], 'OTHER' in n), ('1440', '16x10', False))

    def test_play_saves_the_choices_and_starts(self):
        with mock.patch.object(nxremix.Game, 'run', side_effect=AssertionError('a sandbox run')):
            r = launcher._apply_and_maybe_launch(self.g, {'options': {'DM_PRESENT_SHAPE': '16x9'}}, None, True)
        self.assertEqual((r['pid'], self.saved['DM_PRESENT_SHAPE']), (42, '16x9'))

    def test_choices_made_in_the_games_own_window_show_up(self):
        self.assertEqual(launcher._player_state(self.g)['active_profile'], 'Recommended')
        self.saved = {'NXR_RES': '1080'}
        st = launcher._player_state(self.g)
        self.assertEqual((st['active_profile'], st['profiles']['Current']['options']['NXR_RES']), ('Current', '1080'))
        launcher.save_profile(self.g, 'Quiet', {'options': self.saved})
        self.assertEqual(launcher._player_state(self.g)['active_profile'], 'Quiet')

    def test_the_original_app_blocks_a_start(self):
        exe = f'{self.g.app}/Contents/MacOS/dmhost /x'
        self.assertTrue(player_app.original_running(self.g, [(7, exe)]))
        self.assertFalse(player_app.original_running(self.g, [(7, '/bin/zsh -c ' + exe)]))


if __name__ == '__main__': unittest.main()
