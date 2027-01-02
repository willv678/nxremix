"""Unit tests for tools/launcher.py (headless model logic and macOS .app shortcut generation)."""
import json
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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

    def test_a_look_built_for_another_size_is_built_again(self):
        g = self.game()
        g.apply_binary('1440p', 4096); g.apply_shaders('phase6_fast_1440p')
        want = {'shaders': 'phase6_fast_1440p', 'res': '1440p', 'shadows': '4096'}
        f = g.set_dir('phase6_fast_1440p') / 'viewport.json'
        f.write_text('[2560, 1440]'); self.assertFalse(launcher.needs_apply(g.status(), want, g)['shaders'])
        f.write_text('[2048, 1152]'); self.assertTrue(launcher.needs_apply(g.status(), want, g)['shaders'])

    def test_build_run_kwargs_and_plan(self):
        g = self.game(); g.cfg['launcher'] = {**(g.cfg.get('launcher') or {}), 'panel': False}      # the panel's part: test_panel.py
        g.apply_binary('1440p', 4096)
        g.apply_shaders('phase6_fast_1440p')
        kw = launcher.build_run_kwargs(g, {'shaders': 'phase6_fast_1440p', 'upscale': True, 'fps': True, 'audio': True, 'grass': True})
        self.assertEqual(kw['window'], True)
        self.assertEqual(kw['fps'], True)
        self.assertEqual(kw['mute'], False)
        self.assertEqual(kw['grass'], False)   # phase6_fast_1440p has no grass hook
        self.assertEqual(kw['extra_env'], ['DM_PRESENT_UPSCALE=metalfx', 'DM_HDR=0', 'DM_HDR_GLOW=3'])
        plan = g.run_plan(**kw)
        self.assertEqual(plan['env']['DM_AUDIO'], '1')
        self.assertEqual(plan['env']['MTL_HUD_ENABLED'], '1')
        self.assertEqual(plan['env']['DM_PRESENT_UPSCALE'], 'metalfx')

        kw_off = launcher.build_run_kwargs(g, {'shaders': 'phase6_fast_1440p', 'upscale': False, 'fps': False, 'audio': False, 'grass': False})
        plan_off = g.run_plan(**kw_off)
        self.assertEqual(plan_off['env']['DM_AUDIO'], '0')
        self.assertEqual(plan_off['env']['DM_PRESENT_UPSCALE'], 'off')
        self.assertNotIn('MTL_HUD_ENABLED', plan_off['env'])

        # 120 fps only where the recipe lists fps_unlock: raw 120 Hz runs a fixed-step game at 2x speed
        want = {'shaders': 'phase6_fast_1440p', 'frame_gen': 'native120'}
        self.assertNotIn('fps_unlock', g.cfg['features'])
        self.assertNotIn('DM_PRESENT_HZ=120', launcher.build_run_kwargs(g, want)['extra_env'])
        self.assertEqual(launcher.normalize_prefs(g, want, {})['shaders'], 'phase6_fast_1440p')
        self.assertNotIn('frame_gen', launcher.normalize_prefs(g, want, {}))
        g.cfg['features'] = [*g.cfg['features'], 'fps_unlock']
        kw_n120 = launcher.build_run_kwargs(g, want)
        self.assertIn('DM_PRESENT_HZ=120', kw_n120['extra_env'])
        self.assertIn('DM_PRESENT_INTERVAL=display', kw_n120['extra_env'])
        self.assertIn('DM_PRESENT_LINK=2', kw_n120['extra_env'])

    def test_prefs_round_trip_and_running_pid(self):
        g = self.game()
        g.apply_binary('1440p', 4096)
        g.apply_shaders('phase6_fast_1440p')
        prefs = {'shaders': 'phase6_fast', 'res': '1800p', 'shadows': '2048', 'frame_gen': 'off', 'clouds': True, 'grass_dist': False,
                 'upscale': False, 'fps': True, 'audio': False, 'grass': False}
        launcher.save_prefs(g, prefs)
        self.assertEqual(launcher.default_prefs(g), prefs)
        self.assertIsNone(launcher.running_pid(g))

        # Refuses real save dir
        g_bad = self.game()
        g_bad.work = nxremix.REAL_DATA / 'bad_work'
        with self.assertRaises(nxremix.RemixError):
            launcher.save_prefs(g_bad, prefs)

    def test_curated_profiles_and_dev_toggle(self):
        g = self.game()
        # Simulate a pre-built cache for phase6_fast_1440p only
        sdir = g.set_dir('phase6_fast_1440p')
        msl_dir = sdir / 'msl' / f'b-{g.chain}'
        msl_dir.mkdir(parents=True, exist_ok=True)
        (sdir / 'built.json').write_text('{}')
        (msl_dir / 'dummy.metallib').write_bytes(b'MTLB')

        self.assertTrue(launcher.is_set_built(g, 'phase6_fast_1440p'))
        self.assertTrue(launcher.is_set_built(g, 'stock'))
        self.assertFalse(launcher.is_set_built(g, 'phase6g_fast'))

        curated = launcher.visible_shader_choices(g)
        curated_ids = [sid for sid, _ in curated]
        self.assertEqual(curated_ids, ['phase6_fast_1440p', 'phase6g_fast', 'stock', 'phase7_showcase'])
        self.assertNotIn('phase6_live', curated_ids)
        labels = dict(curated)
        self.assertEqual(labels['phase6_fast_1440p'], 'Remastered (Recommended)')
        self.assertEqual(labels['stock'], 'Original (Stock)')
        self.assertEqual(labels['phase6g_fast'], 'Remastered + Shell Grass [unbuilt — needs Metal Toolchain]')

        # Active custom preset outside curated list is surfaced when selected
        with_custom = launcher.visible_shader_choices(g, include_dev=False, current='phase6_live')
        custom_map = dict(with_custom)
        self.assertEqual(
            custom_map['phase6_live'],
            'phase6_live (Active custom preset) [unbuilt — needs Metal Toolchain]',
        )

        # include_dev=True exposes all 34 FE3H sets with curated entries first
        all_choices = launcher.visible_shader_choices(g, include_dev=True)
        self.assertEqual(len(g.sets), 34)
        self.assertEqual(len(all_choices), 34)
        self.assertEqual([sid for sid, _ in all_choices[:len(curated_ids)]], curated_ids)
        self.assertEqual({sid for sid, _ in all_choices}, set(g.sets))

        # Non-FE3H recipe without curated set names falls back to ordered_sets
        g.sets = {'custom_a': ['patch_a'], 'custom_b': []}
        fallback = launcher.visible_shader_choices(g)
        self.assertEqual(
            fallback,
            [('custom_a', 'custom_a [unbuilt — needs Metal Toolchain]'), ('custom_b', 'custom_b')],
        )

    def test_saved_profiles_round_trip_and_refusals(self):
        g = self.game()
        active, profiles = launcher.load_profiles(g)
        self.assertEqual(active, 'Recommended')
        self.assertIn('Recommended', profiles)
        self.assertEqual(profiles['Recommended'], launcher.recommended_profile(g))
        self.assertEqual(profiles['Recommended']['shaders'], 'phase6_fast_1440p')
        self.assertEqual(profiles['Recommended']['res'], '1152p')              # game.json `launcher.recommended`
        self.assertTrue(profiles['Recommended']['upscale'])

        custom = {
            'shaders': 'phase5',
            'res': '1152p',
            'shadows': '2048',
            'frame_gen': 'off',
            'clouds': False,
            'grass_dist': True,
            'upscale': False,
            'fps': True,
            'audio': False,
            'grass': False,
            'tall': True,
            'hdr': True,
        }
        doc = launcher.save_profile(g, '  Handheld Test  ', custom, active=True)
        self.assertEqual(doc['active'], 'Handheld Test')
        self.assertTrue(launcher.profiles_path(g).is_file())

        active2, profiles2 = launcher.load_profiles(g)
        self.assertEqual(active2, 'Handheld Test')
        self.assertEqual(profiles2['Handheld Test'], custom)
        self.assertIn('Recommended', profiles2)

        doc_sw = launcher.set_active_profile(g, 'Recommended')
        self.assertEqual(doc_sw['active'], 'Recommended')
        launcher.set_active_profile(g, 'Handheld Test')

        doc_del = launcher.delete_profile(g, 'Handheld Test')
        self.assertEqual(doc_del['active'], 'Recommended')
        self.assertNotIn('Handheld Test', doc_del['profiles'])

        # Refusals: cannot delete Recommended or save empty profile name
        with self.assertRaises(nxremix.RemixError):
            launcher.delete_profile(g, 'Recommended')
        with self.assertRaises(nxremix.RemixError):
            launcher.save_profile(g, '   ', custom)

        # Refuses real save dir
        g_bad = self.game()
        g_bad.work = nxremix.REAL_DATA / 'bad_work'
        with self.assertRaises(nxremix.RemixError):
            launcher.save_profile(g_bad, 'Bad', custom)
        with self.assertRaises(nxremix.RemixError):
            launcher.delete_profile(g_bad, 'Bad')
        with self.assertRaises(nxremix.RemixError):
            launcher.set_active_profile(g_bad, 'Recommended')

    def test_display_title_and_app_icon(self):
        with tempfile.TemporaryDirectory() as td:
            app_dir = Path(td) / 'FE3H.app'
            res_dir = app_dir / 'Contents' / 'Resources'
            res_dir.mkdir(parents=True)
            icon_file = res_dir / 'CustomIcon.icns'
            icon_file.write_bytes(b'icns')
            with open(app_dir / 'Contents' / 'Info.plist', 'wb') as f:
                plistlib.dump({
                    'CFBundleDisplayName': 'Plist Game Name',
                    'CFBundleShortVersionString': '1.2.0',
                    'CFBundleIconFile': 'CustomIcon',
                }, f)

            g = self.game()
            g.app = app_dir
            g.cfg = {**g.cfg, 'name': 'Fire Emblem: Three Houses 1.2.0', 'app': str(app_dir)}
            self.assertEqual(launcher.display_title(g), 'Fire Emblem: Three Houses')
            self.assertEqual(launcher.app_icon_path(g), str(icon_file.resolve()))

            # Fallback to Info.plist display name when recipe lacks 'name', and AppIcon.icns fallback
            g.cfg = {**g.cfg, 'name': ''}
            icon_file.unlink()
            fallback_icon = res_dir / 'AppIcon.icns'
            fallback_icon.write_bytes(b'icns')
            self.assertEqual(launcher.display_title(g), 'Plist Game Name')
            self.assertEqual(launcher.app_icon_path(g), str(fallback_icon.resolve()))

            # Preserves single numeric installment number while stripping dotted versions without plist
            g.app = Path(td) / 'Missing.app'
            g.cfg = {**g.cfg, 'name': 'Xenoblade Chronicles 3', 'app': ''}
            self.assertEqual(launcher.display_title(g), 'Xenoblade Chronicles 3')
            self.assertIsNone(launcher.app_icon_path(g))
            g.cfg['name'] = 'Some Title 2.0.1'
            self.assertEqual(launcher.display_title(g), 'Some Title')

    def test_dump_state_json_and_cli_action(self):
        state = launcher.dump_state_json('fire-emblem-three-houses')
        self.assertEqual(state['repo'], str(launcher.REPO))
        self.assertEqual(len(state['games']), 1)
        entry = state['games'][0]
        self.assertEqual(entry['slug'], 'fire-emblem-three-houses')
        self.assertEqual([c['id'] for c in entry['curated_choices']], ['phase6_fast_1440p', 'phase6g_fast', 'stock', 'phase7_showcase'])
        self.assertTrue(all('unbuilt' not in c['label'] for c in entry['curated_choices']))
        self.assertEqual(len(entry['dev_choices']), 34)
        self.assertIn('has_grass', entry['curated_choices'][0])
        self.assertIn('built', entry['curated_choices'][0])
        self.assertIn('res_choices', entry)
        self.assertIn('shadow_choices', entry)
        self.assertIn('status', entry)

        g = self.game()
        want = {
            'shaders': 'phase6_fast_1440p',
            'res': '1440p',
            'shadows': '2048',
            'frame_gen': 'off',
            'clouds': True,
            'grass_dist': True,
            'upscale': True,
            'fps': False,
            'audio': True,
            'grass': False,
        }
        with mock.patch('nxremix.Game', return_value=g):
            saved = launcher.run_cli_action({'op': 'save_profile', 'game': g.name, 'name': 'Custom', 'want': want})
            self.assertTrue(saved['ok'])
            self.assertEqual(saved['active'], 'Custom')
            self.assertEqual(saved['profiles']['Custom']['shadows'], '2048')

            switched = launcher.run_cli_action({'op': 'set_profile', 'game': g.name, 'name': 'Recommended'})
            self.assertTrue(switched['ok'])
            self.assertEqual(switched['active'], 'Recommended')

            deleted = launcher.run_cli_action({'op': 'delete_profile', 'game': g.name, 'name': 'Custom'})
            self.assertTrue(deleted['ok'])
            self.assertNotIn('Custom', deleted['profiles'])

            with self.assertRaises(nxremix.RemixError):
                launcher.run_cli_action({'op': 'bogus_op', 'game': g.name})
            with self.assertRaises(nxremix.RemixError):
                launcher.run_cli_action({'op': 'save_profile', 'game': g.name, 'name': '   ', 'want': want})

    def test_a_game_that_is_not_installed_is_listed_with_the_reason(self):
        # the app loads every recipe at once: one missing game must not take the list down
        g = self.game(app=self.tmp / 'Missing.app')
        with mock.patch('launcher.discover_games', return_value=[g.name]), mock.patch('nxremix.Game', return_value=g):
            entry = launcher.dump_state_json()['games'][0]
        self.assertFalse(entry['app_found'])
        self.assertIn('is the app installed', ' '.join(entry['status']['problems']))
        with self.assertRaises(nxremix.RemixError): g.run()

    def test_open_studio_cli_action(self):
        g = self.game()
        expected_url = 'http://127.0.0.1:8765/#game=fire-emblem-three-houses'
        with mock.patch('nxremix.Game', return_value=g), \
             mock.patch('launcher._studio_listening', side_effect=[False, True]), \
             mock.patch('subprocess.Popen') as popen_mock:
            res = launcher.run_cli_action({
                'op': 'open_studio',
                'game': 'fire-emblem-three-houses',
                'open_browser': False,
            })
            self.assertEqual(res, {
                'ok': True,
                'url': expected_url,
                'message': 'Opened NXRemaster Studio for fire-emblem-three-houses',
            })
            popen_mock.assert_called_once()
            cmd = popen_mock.call_args[0][0]
            self.assertIn('--game', cmd)
            self.assertNotIn('--open', cmd)

        with mock.patch('nxremix.Game', return_value=g), \
             mock.patch('launcher._studio_listening', return_value=True), \
             mock.patch('subprocess.Popen') as popen_mock:
            res2 = launcher.run_cli_action({
                'op': 'open_studio',
                'game': 'fire-emblem-three-houses',
                'open_browser': True,
            })
            self.assertTrue(res2['ok'])
            self.assertEqual(res2['url'], expected_url)
            popen_mock.assert_called_once_with(['open', expected_url])

    def test_recommended_comes_from_the_recipe_not_from_what_is_applied(self):
        g = nxremix.Game('super-mario-odyssey')
        with mock.patch.object(nxremix.Game, 'status', side_effect=AssertionError('read what is applied')): want = launcher.recommended_profile(g)
        self.assertEqual((want['shaders'], want['res'], want['shadows']), ('remastered', '1440p', '4096'))

    def test_cli_action_streams_progress_to_stderr_and_keeps_stdout_json(self):
        import contextlib, io
        g = self.game()
        g.apply_binary('1080p', 4096)
        orig_apply_shaders = g.apply_shaders
        def noisy_apply_shaders(name, dry_run=False, progress_cb=None):
            print('noisy shader log that must not reach stdout')
            if progress_cb:
                progress_cb('Compiling Metal shader 1/2…', 0.5)
            return orig_apply_shaders(name, dry_run=dry_run)
        g.apply_shaders = noisy_apply_shaders
        want = {
            'shaders': 'phase1',
            'res': '1080p',
            'shadows': '4096',
            'clouds': True,
            'grass_dist': True,
            'upscale': True,
            'fps': False,
            'audio': True,
            'grass': False,
        }
        out, err = io.StringIO(), io.StringIO()
        with mock.patch('nxremix.Game', return_value=g), \
             contextlib.redirect_stdout(out), \
             contextlib.redirect_stderr(err):
            rc = launcher.main(['--cli-action', json.dumps({'op': 'apply', 'game': g.name, 'want': want})])
        self.assertEqual(rc, 0)
        parsed = json.loads(out.getvalue())
        self.assertTrue(parsed['ok'])
        err_lines = err.getvalue().splitlines()
        self.assertIn('noisy shader log that must not reach stdout', err_lines)
        status_events = [json.loads(l[len('NXR_STATUS: '):]) for l in err_lines if l.startswith('NXR_STATUS: ')]
        self.assertTrue(any(e.get('fraction') == 0.5 and '1/2' in e.get('message', '') for e in status_events))

    def test_dump_state_reports_per_game_capability_flags(self):
        g = self.game()
        g.cfg['backend'] = 'vulkan'
        g.set_has_grass = lambda _s: False
        with mock.patch('launcher.discover_games', return_value=[g.name]), \
             mock.patch('nxremix.Game', return_value=g):
            d = launcher.dump_state_json(g.name)
            entry = d['games'][0]
            self.assertFalse(entry['has_grass'])
            self.assertFalse(entry['has_upscale'])
            g.cfg['launcher'] = {k: v for k, v in g.cfg['launcher'].items() if k != 'recommended'}   # the default, without the recipe's own
        self.assertFalse(launcher.recommended_profile(g)['upscale'])
        g.cfg.pop('backend')
        g.set_has_grass = lambda s: s == 'phase1'
        with mock.patch('launcher.discover_games', return_value=[g.name]), \
             mock.patch('nxremix.Game', return_value=g):
            entry = launcher.dump_state_json(g.name)['games'][0]
            self.assertTrue(entry['has_grass'])
            self.assertTrue(entry['has_upscale'])
            self.assertTrue(launcher.recommended_profile(g)['upscale'])

    def test_cli_action_import_game_and_build_host_dry_run(self):
        with tempfile.TemporaryDirectory() as td:
            nsp = Path(td) / 'Demo.nsp'
            nsp.write_bytes(b'fake')
            with mock.patch('subprocess.Popen', return_value=mock.Mock(stdout=[], wait=lambda: 0)) as run_mock:
                res = launcher.run_cli_action({'op': 'import_game', 'source': str(nsp), 'name': 'Demo', 'dry_run': True})
            self.assertTrue(res['ok'])
            cmd = run_mock.call_args[0][0]
            self.assertIn('import-nsp', cmd)
            self.assertIn('--dry-run', cmd)
        g = self.game()
        with mock.patch('nxremix.Game', return_value=g), \
             mock.patch('subprocess.run', return_value=mock.Mock(returncode=0)) as run_mock:
            res = launcher.run_cli_action({'op': 'build_host', 'game': g.name, 'app_pool_mb': 6144, 'dry_run': True})
        self.assertTrue(res['ok'])
        cmd = run_mock.call_args[0][0]
        self.assertIn('build-host', cmd)
        self.assertIn('--app-pool-mb', cmd)
        self.assertIn('6144', cmd)

    def test_a_pid_of_another_program_is_not_the_game(self):
        import os, time
        g = self.game(); d = g.run_dir('nxremix'); d.mkdir(parents=True, exist_ok=True); f = d / 'pid'
        f.write_text(str(os.getpid()))
        ps = mock.Mock(stdout=time.strftime('%a %b %d %H:%M:%S %Y') + '\n')
        with mock.patch.object(nxremix.subprocess, 'run', return_value=ps), mock.patch('os.killpg') as kill:
            self.assertEqual(launcher.running_pid(g), os.getpid())
            os.utime(f, (time.time() - 1e6,) * 2)                            # written before that process began: the Mac was restarted since
            self.assertIsNone(launcher.running_pid(g)); self.assertFalse(g.stop())
        kill.assert_not_called()

    def test_start_changes_nothing_while_the_game_runs(self):
        g = self.game()
        with mock.patch('nxremix.Game', return_value=g), mock.patch('launcher.running_pid', return_value=7), mock.patch.object(g, 'apply_binary') as binary, \
             self.assertRaisesRegex(nxremix.RemixError, '^The game is already running.$'):
            launcher.run_cli_action({'op': 'start', 'game': g.name})
        binary.assert_not_called()

    def test_a_copy_that_cannot_be_read_is_made_again_from_the_original(self):
        g = self.game(); g.apply_binary('1440p', 4096)
        good, words = g.backup.read_bytes(), ('make_app', '.py', '/', 'group', 'binary')
        def state():
            with mock.patch('launcher.discover_games', return_value=[g.name]), mock.patch('nxremix.Game', return_value=g): return launcher.dump_state_json(g.name)['games'][0]['status']
        g.binary.write_bytes(b'x' * 100)
        self.assertEqual(state()['problems'], [])                             # Play puts it right
        self.assertTrue(g.repair()); self.assertEqual(g.binary.read_bytes(), good); self.assertFalse(g.repair())
        g.binary.write_bytes(b'x' * 100); g.backup.write_bytes(b'y')         # the kept original is no use either: the app's own is
        self.assertTrue(g.repair()); self.assertEqual((g.binary.read_bytes(), g.backup.read_bytes()), (good, good))
        g.binary.write_bytes(b'x'); p = mock.patch.object(g, 'good_source', return_value=None); p.start(); self.addCleanup(p.stop)
        st = state(); self.assertFalse(g.repair())
        self.assertTrue(st['problems']); self.assertIn('Add the game again', st['why']); self.assertEqual(st['fix'], 'add')
        self.assertFalse([w for w in words if w in st['why']]); self.assertIn(st['problems'][0], st['details'])
        with mock.patch.object(nxremix.nxremix_init, 'main_build_id', return_value='ab' * 16): self.assertIn('Add version ' + g.cfg['game_version'], state()['why'])

    def test_a_missing_host_says_what_to_do(self):
        g = self.game(); st = launcher.why_not(g, [], '/x/dmhost')
        self.assertEqual(st['why'], 'The part that runs this game is missing. ' + launcher.ADD_AGAIN); self.assertIn('/x/dmhost', st['details'])
        self.assertEqual(launcher.why_not(g, []), {'why': '', 'fix': '', 'details': ''})

    def test_a_game_that_is_open_is_not_added_again(self):
        g = self.game()
        with tempfile.TemporaryDirectory() as td, mock.patch('nxremix.Game', return_value=g), mock.patch('launcher.running_pid', return_value=7), \
             mock.patch('subprocess.Popen', side_effect=AssertionError('started')), self.assertRaisesRegex(nxremix.RemixError, 'Close it first'):
            f = Path(td) / f'Game [{g.title}].nsp'; f.write_bytes(b'x'); launcher.run_cli_action({'op': 'import_game', 'source': str(f)})

    def test_a_failed_start_says_so_first(self):
        self.assertTrue(launcher.start_problem('Demo', nxremix.RemixError('not started:\n  x')).startswith('Demo could not start.\n\n'))
        self.assertIn('Set Up This Mac', launcher.start_problem('Demo', nxremix.RemixError("cannot execute tool 'metal' due to missing Metal Toolchain")))

    def test_import_shows_steps_and_says_what_is_wrong(self):
        text, done = launcher.import_progress('[02:56:49] [6/8] Mac shaders · compiling: 76%, 14,796/19,592 shaders, 4:06 · ETA 1:44')
        self.assertEqual(text, 'Step 6 of 8: rebuilding the graphics…')
        self.assertAlmostEqual(done, 5.76 / 8)
        self.assertIsNone(launcher.import_progress('some other line'))
        self.assertIn('prod.keys', launcher.import_problem(['BuildError: no prod.keys found']))
        self.assertIn('last words', launcher.import_problem(['x', 'last words']))
        for line, said in (('[RED] less than 25 GB free on the volume of /x', 'needs 25 GB'), ('[RED] no game package with a readable content meta in /x', 'not a game file'),
                           ('[RED] not a folder or a NUP file: /x', 'not a game file'), ('nxremix import-nsp: no game file in /x', 'no game in that folder'),
                           ('[RED] no base game NSP found in /x (title ID 0)', 'only an update or DLC'), ('[RED] more than one game in the folder: 1, 2', 'more than one game'),
                           ('[RED] prod.keys has no titlekek_12', 'does not open')):
            self.assertIn(said, launcher.import_problem(['x', line]))
        self.assertIn('does not open', launcher.import_problem(['skipping: Unable to decrypt NCA header. The file is not an NCA file or the header key is incorrect.', '[RED] no game package with a readable content meta in /x']))

    def test_an_update_the_remaster_cannot_use_is_said_before_the_build(self):
        with tempfile.TemporaryDirectory() as td, mock.patch('launcher.running_pid', return_value=None), mock.patch('launcher._import_with_progress', return_value=None) as build:
            (Path(td) / 'Mario [0100000000010000].nsp').write_bytes(b'x'); add = lambda: launcher.run_cli_action({'op': 'import_game', 'source': td})
            self.assertTrue(add()['ok']); build.reset_mock()
            (Path(td) / 'Mario [0100000000010800].nsp').write_bytes(b'x')
            with self.assertRaisesRegex(nxremix.RemixError, 'without its update'): add()
            build.assert_not_called()

    def test_an_update_the_remaster_needs_is_asked_for_before_the_build(self):
        with tempfile.TemporaryDirectory() as td, mock.patch('launcher.running_pid', return_value=None), mock.patch('launcher._import_with_progress', return_value=None) as build, \
             mock.patch('launcher._make_ready'):
            game = Path(td) / 'Chain [01007300020FA000][v0].nsp'; game.write_bytes(b'x'); add = lambda f: launcher.run_cli_action({'op': 'import_game', 'source': str(f)})
            for f in (game, td):
                with self.assertRaisesRegex(nxremix.RemixError, '1.0.1 update'): add(f)
            build.assert_not_called()
            (Path(td) / 'Mario [0100000000010800].nsp').write_bytes(b'x')                     # another game's update is none
            with self.assertRaisesRegex(nxremix.RemixError, '1.0.1 update'): add(game)
            up = Path(td) / 'Chain [01007300020FA800][v65536].nsp'; up.write_bytes(b'x')
            for f in (game, td): self.assertTrue(add(f)['ok'])
            self.assertEqual(launcher.setup_mac.updates_beside(game, '01007300020FA000'), [up])
            self.assertFalse(launcher.setup_mac.lacks_update(Path(td) / 'x.xci', {'title_id': '01007300020FA000', 'game_version': '1.0.1'}))   # a cartridge may hold it


if __name__ == '__main__':
    unittest.main()
