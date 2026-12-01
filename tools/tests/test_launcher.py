"""Unit tests for tools/launcher.py (headless model logic and macOS .app shortcut generation)."""
import json
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(REPO / 'tools'), str(REPO)]

import launcher  # noqa: E402
import nxremix   # noqa: E402
from test_nxremix import Case  # noqa: E402


class LauncherTests(Case):
    def test_discover_games_and_ordered_sets(self):
        games = launcher.discover_games(REPO / 'recipes')
        self.assertIn('fire-emblem-three-houses', games)
        g = self.game()
        ordered = launcher.ordered_sets(g.sets)
        self.assertEqual(set(ordered), set(g.sets))
        self.assertEqual(ordered[0], 'phase6_fast_1440p')
        self.assertLess(ordered.index('phase6_fast'), ordered.index('stock'))

    def test_needs_apply_tracks_binary_and_shader_drift(self):
        g = self.game()
        g.apply_binary('1440p', 4096)
        g.apply_shaders('phase6_fast_1440p')
        st = g.status()
        want = {'shaders': 'phase6_fast_1440p', 'res': '1440p', 'shadows': '4096'}
        self.assertEqual(launcher.needs_apply(st, want), {'binary': False, 'shaders': False})
        self.assertEqual(launcher.needs_apply(st, {**want, 'res': '1800p'}), {'binary': True, 'shaders': False})
        self.assertEqual(launcher.needs_apply(st, {**want, 'shadows': '2048'}), {'binary': True, 'shaders': False})
        self.assertEqual(launcher.needs_apply(st, {**want, 'shaders': 'phase6_fast'}), {'binary': False, 'shaders': True})
        st_ext = {**st, 'clouds': 2048, 'grass_dist': 'far'}
        self.assertEqual(launcher.needs_apply(st_ext, {**want, 'clouds': True, 'grass_dist': True}, g), {'binary': False, 'shaders': False})
        self.assertEqual(launcher.needs_apply(st_ext, {**want, 'clouds': False, 'grass_dist': True}, g), {'binary': True, 'shaders': False})
        self.assertEqual(launcher.needs_apply(st_ext, {**want, 'clouds': True, 'grass_dist': False}, g), {'binary': True, 'shaders': False})

    def test_build_run_kwargs_and_plan(self):
        g = self.game()
        g.apply_binary('1440p', 4096)
        g.apply_shaders('phase6_fast_1440p')
        kw = launcher.build_run_kwargs(g, {'shaders': 'phase6_fast_1440p', 'upscale': True, 'fps': True, 'audio': True, 'grass': True})
        self.assertEqual(kw['window'], True)
        self.assertEqual(kw['fps'], True)
        self.assertEqual(kw['mute'], False)
        self.assertEqual(kw['grass'], False)   # phase6_fast_1440p has no grass hook
        self.assertEqual(kw['extra_env'], ['DM_PRESENT_UPSCALE=metalfx'])
        plan = g.run_plan(**kw)
        self.assertEqual(plan['env']['DM_AUDIO'], '1')
        self.assertEqual(plan['env']['MTL_HUD_ENABLED'], '1')
        self.assertEqual(plan['env']['DM_PRESENT_UPSCALE'], 'metalfx')

        kw_off = launcher.build_run_kwargs(g, {'shaders': 'phase6_fast_1440p', 'upscale': False, 'fps': False, 'audio': False, 'grass': False})
        plan_off = g.run_plan(**kw_off)
        self.assertEqual(plan_off['env']['DM_AUDIO'], '0')
        self.assertEqual(plan_off['env']['DM_PRESENT_UPSCALE'], 'off')
        self.assertNotIn('MTL_HUD_ENABLED', plan_off['env'])

    def test_prefs_round_trip_and_running_pid(self):
        g = self.game()
        g.apply_binary('1440p', 4096)
        g.apply_shaders('phase6_fast_1440p')
        prefs = {'shaders': 'phase6_fast', 'res': '1800p', 'shadows': '2048', 'clouds': True, 'grass_dist': False,
                 'upscale': False, 'fps': True, 'audio': False, 'grass': False}
        launcher.save_prefs(g, prefs)
        self.assertEqual(launcher.default_prefs(g), prefs)
        self.assertIsNone(launcher.running_pid(g))

        # Refuses real save dir
        g_bad = self.game()
        g_bad.work = nxremix.REAL_DATA / 'bad_work'
        with self.assertRaises(nxremix.RemixError):
            launcher.save_prefs(g_bad, prefs)

    def test_install_app_bundle_and_refusals(self):
        with self.assertRaises(nxremix.RemixError):
            launcher.install_app_bundle(REPO / 'tools')
        with self.assertRaises(nxremix.RemixError):
            launcher.install_app_bundle(nxremix.REAL_DATA / 'apps')
        with tempfile.TemporaryDirectory() as td:
            bundle = launcher.install_app_bundle(Path(td), python_exe=Path('/usr/bin/python3'), game='fire-emblem-three-houses')
            self.assertEqual(bundle, Path(td).resolve() / launcher.APP_NAME)
            plist = plistlib.loads((bundle / 'Contents' / 'Info.plist').read_bytes())
            self.assertEqual(plist['CFBundleExecutable'], 'NXRemixLauncher')
            exe = bundle / 'Contents' / 'MacOS' / 'NXRemixLauncher'
            self.assertTrue(exe.is_file())
            self.assertTrue(exe.stat().st_mode & 0o111)
            txt = exe.read_text()
            self.assertIn('/usr/bin/python3', txt)
            self.assertIn('tools/launcher.py', txt)
            self.assertIn('--game fire-emblem-three-houses', txt)


if __name__ == '__main__':
    unittest.main()
