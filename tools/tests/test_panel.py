"""tools/panel.py: what the in-game settings panel is told, and what happens with the player's changes once the game ends."""
import subprocess
import sys
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(REPO / 'tools'), str(REPO)]

import game_settings  # noqa: E402
import launcher  # noqa: E402
import panel  # noqa: E402
from test_nxremix import Case  # noqa: E402


class Panel(Case):
    def with_panel(self):
        g = self.game()
        g.cfg['launcher'] = {**(g.cfg.get('launcher') or {}), 'panel': True, 'fps30': True, 'hdr': True, 'modes': {'quality': {'res': '4k', 'frame_rate': '30'}}}
        return g

    def now(self, g):
        active, have = launcher.load_profiles(g)
        return game_settings.values(g, have[active], launcher)

    def leave(self, g, text):
        p = panel.out_path(g); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text)
        restart = panel.finish(g, launcher); self.assertFalse(p.exists())
        return restart

    def test_only_a_host_that_has_it_is_told(self):
        g = self.game(); rec = launcher.recommended_profile(g)
        self.assertNotIn('DM_PANEL', str(launcher.build_run_kwargs(g, rec)['extra_env']))
        g = self.with_panel(); rec = {**launcher.recommended_profile(g), 'fps': True}
        kw = launcher.build_run_kwargs(g, rec); env = dict(e.split('=', 1) for e in kw['extra_env'])
        self.assertFalse(kw['fps'])                                             # its own counter, not Metal's
        self.assertEqual((env['DM_PANEL'], env['DM_PANEL_MODE'], env['DM_FPS_COUNTER']), ('1', 'normal', '1'))
        self.assertRegex(env['DM_PANEL_MODES'], r'^quality:Quality:4K@30\|normal:Normal:\w+@60$')

    def test_changes_are_kept(self):
        g = self.with_panel()
        self.assertFalse(self.leave(g, 'hdr=1\nfps=1\n'))
        now = self.now(g); self.assertEqual((now['hdr'], now['fps'], now['frame_rate']), ('on', 'on', '60'))
        self.assertFalse(self.leave(g, 'frame_rate=30\n'))
        self.assertEqual(self.now(g)['frame_rate'], '30')
        self.assertEqual(game_settings.with_custom(g, game_settings.modes(g, launcher), self.now(g))[-1]['id'], 'custom')

    def test_a_mode_is_all_of_its_settings_and_restarts(self):
        g = self.with_panel()
        self.assertTrue(self.leave(g, 'mode=quality\nhdr=0\nrestart=1\n'))
        now = self.now(g); self.assertEqual((now['res'], now['frame_rate'], now['hdr']), ('4k', '30', 'off'))

    def test_nothing_changed_or_nonsense(self):
        g = self.with_panel(); before = self.now(g)
        self.assertFalse(panel.finish(g, launcher))
        self.assertFalse(self.leave(g, 'frame_rate=999\nmode=nope\nrestart=yes\nrm=-rf\nhalf a line'))
        self.assertEqual(self.now(g), before)


class Watch(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'darwin', 'kqueue')
    def test_waits_for_the_game_to_end(self):
        p = subprocess.Popen(['sleep', '0.4']); t = time.monotonic()
        panel.wait_exit(p.pid); self.assertGreater(time.monotonic() - t, 0.2)
        p.wait(); panel.wait_exit(p.pid)                                        # gone already: returns at once


if __name__ == '__main__': unittest.main()
