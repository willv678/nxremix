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

    def test_original_look_is_built_in(self):
        self._write(self.g, player_app.original_look(self.g))
        st = launcher._player_state(self.g)
        self.assertEqual((st['active_profile'], self.saved['NXR_SHADOWS'], self.saved['DM_FULLSCREEN']), ('Original Look', 'stock', '1'))
        for f in (lambda: launcher.save_profile(self.g, 'Original Look', {}), lambda: launcher.delete_profile(self.g, 'Original Look')):
            with self.assertRaises(nxremix.RemixError): f()
        launcher._apply_and_maybe_launch(self.g, {'options': {'NXR_RES': '1080'}}, 'Original Look', True)   # changed on the way: not saved over it
        self.assertEqual(launcher._player_state(self.g)['active_profile'], 'Current')
        launcher._apply_and_maybe_launch(self.g, {'options': {'NXR_RES': '1080', 'NXR_GRASS': 'stock'}}, 'Current', True)
        self.assertNotIn('Current', launcher.load_profiles(self.g)[1])

    def test_a_build_without_a_new_setting_says_so(self):
        import json, tempfile
        with tempfile.TemporaryDirectory() as t, mock.patch.object(player_app, 'bundle', lambda g: Path(t)):
            dm = Path(t) / 'Contents/Resources/dm'; dm.mkdir(parents=True)
            (Path(t) / 'Contents/Info.plist').write_text(''); (dm / 'main.words.tsv').write_bytes((self.g.dir / 'patches.tsv').read_bytes())
            have = [{'env': o['env']} for o in player_app.options(self.g)]
            (dm / 'launcher.json').write_text(json.dumps({'settings': have})); self.assertEqual(player_app.problems(self.g), [])
            (dm / 'launcher.json').write_text(json.dumps({'settings': have[1:]})); self.assertIn('Screen Shape', player_app.problems(self.g)[0])

    def test_comparisons_need_both_pictures(self):
        import json
        c = self.g.work / 'compare'; c.mkdir(parents=True)
        for n in 'abc': (c / n).write_text('')
        (c / 'compare.json').write_text(json.dumps([{'title': 'T', 'before': 'a', 'after': 'b'}, {'title': 'U', 'before': 'c', 'after': 'gone'}]))
        self.assertEqual([r['title'] for r in launcher.comparisons(self.g)], ['T'])

    def test_the_original_app_blocks_a_start(self):
        exe = f'{self.g.app}/Contents/MacOS/dmhost /x'
        self.assertTrue(player_app.original_running(self.g, [(7, exe)]))
        self.assertFalse(player_app.original_running(self.g, [(7, '/bin/zsh -c ' + exe)]))


if __name__ == '__main__': unittest.main()
