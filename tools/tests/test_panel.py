"""tools/panel.py: what the in-game settings panel is told, and what happens with the player's changes once the game ends."""
import subprocess
import sys
import time
import unittest
from unittest import mock
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(REPO / 'tools'), str(REPO)]

import game_settings  # noqa: E402
import launcher  # noqa: E402
import panel  # noqa: E402
from test_nxremix import Case  # noqa: E402


class Panel(Case):
    def with_panel(self, live=True):
        g = self.game()
        g.cfg['launcher'] = {**(g.cfg.get('launcher') or {}), 'panel': True, 'fps30': True, 'live_res': live, 'fps120': 'free', 'modes': {'quality': {'res': '4k'}}}
        return g

    def now(self, g):
        active, have = launcher.load_profiles(g)
        return game_settings.values(g, have[active], launcher)

    def leave(self, g, text):
        p = panel.out_path(g); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text)
        panel.finish(g, launcher); self.assertFalse(p.exists())

    def env(self, g, **want): return dict(e.split('=', 1) for e in launcher.build_run_kwargs(g, {**launcher.recommended_profile(g), **want})['extra_env'])

    def test_only_a_host_that_has_it_is_told(self):
        g = self.game(); rec = launcher.recommended_profile(g)
        self.assertIn('DM_PANEL=1', launcher.build_run_kwargs(g, rec)['extra_env'])             # every game on the shared engine
        g.cfg['launcher'] = {**(g.cfg.get('launcher') or {}), 'panel': False}
        self.assertNotIn('DM_PANEL', str(launcher.build_run_kwargs(g, rec)['extra_env']))
        with mock.patch.object(launcher, '_memory', return_value=32 << 30):
            g = self.with_panel()
            self.assertFalse(launcher.build_run_kwargs(g, {**rec, 'fps': True})['fps'])      # its own counter, not Metal's
            env = self.env(g, fps=True, res='1440p')
        self.assertEqual((env['DM_PANEL'], env['DM_PANEL_RES'], env['DM_PANEL_RES_NOW'], env['DM_FPS_COUNTER'], env['DM_FPS_TARGET']),
                         ('1', '1080p:0.5000|1440p:0.6667|1800p:0.8333|4K:1.0000', '1440p', '1', '60'))

    def test_the_game_is_made_for_4k_and_draws_a_share_of_it(self):
        with mock.patch.object(launcher, '_memory', return_value=32 << 30):
            g = self.with_panel(); want = {**launcher.recommended_profile(g), 'res': '1080p'}
            self.assertEqual(launcher.room_res(g, '1080p'), '4k')
            g.apply_binary(launcher.room_res(g, '1080p'), int(want['shadows'])); launcher.save_prefs(g, want)
            self.assertEqual(g.status()['res'], (3840, 2160))
            self.assertFalse(launcher.needs_apply(g.status(), {**want, 'res': '1440p'}, g)['binary'], g.status())      # another size needs nothing made again
            self.assertEqual(launcher._own_res(g, g.status()), '1080p')

    def test_a_mac_with_little_memory_keeps_one_size_per_start(self):
        with mock.patch.object(launcher, '_memory', return_value=16 << 30):
            g = self.with_panel()
            self.assertEqual(launcher.room_res(g, '1080p'), '1080p'); self.assertNotIn('DM_PANEL_RES', self.env(g))

    def test_a_game_the_host_draws_larger_changes_size_too(self):
        g = self.with_panel(live=False); g.cfg['target_scale'] = {'900p': 1, '1080p': 1.2, '1440p': 1.6, '4k': 2.4}; g.cfg['launcher']['live_scale'] = True
        with mock.patch.object(launcher, '_memory', return_value=32 << 30):
            env = self.env(g, res='1440p')
            self.assertEqual((env['DM_TARGET_SCALE'], env['DM_PANEL_RES_NOW'], env['DM_RENDER_SCALE_MIN']), ('2.4', '1440p', '0.5'))
            self.assertEqual(self.env(g, res='1440p', auto_res=False)['DM_RENDER_SCALE_MIN'], '1')
            own = self.env(g, res='900p'); self.assertEqual(own['DM_TARGET_SCALE'], '1'); self.assertNotIn('DM_PANEL_RES', own)
            self.leave(g, 'auto_res=0\nfps=2\n'); self.assertEqual((self.now(g)['auto_res'], self.now(g)['fps']), ('off', 'on'))

    def test_changes_are_kept(self):
        with mock.patch.object(launcher, '_memory', return_value=32 << 30):
            g = self.with_panel()
            self.leave(g, 'res=4K\nfps=1\n')
            now = self.now(g); self.assertEqual((now['res'], now['fps'], now['frame_rate']), ('4k', 'on', '60'))
            for rate in ('120', '30', '60'):
                self.leave(g, f'frame_rate={rate}\n'); self.assertEqual((self.now(g)['frame_rate'], self.now(g)['res']), (rate, '4k'))

    def test_nothing_changed_or_nonsense(self):
        g = self.with_panel(); before = self.now(g)
        panel.finish(g, launcher)
        self.leave(g, 'frame_rate=999\nres=9000p\nmode=nope\nrm=-rf\nhalf a line')
        self.assertEqual(self.now(g), before)


class Watch(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'darwin', 'kqueue')
    def test_waits_for_the_game_to_end(self):
        p = subprocess.Popen(['sleep', '0.4']); t = time.monotonic()
        panel.wait_exit(p.pid); self.assertGreater(time.monotonic() - t, 0.2)
        p.wait(); panel.wait_exit(p.pid)                                        # gone already: returns at once


if __name__ == '__main__': unittest.main()
