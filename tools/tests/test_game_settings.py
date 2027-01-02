"""tools/game_settings.py: one plain list of settings for a sandbox game, and back to launcher preferences."""
import dataclasses, contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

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

    def test_up_to_120_lifts_the_hosts_cap(self):
        """The host holds a game at 60 until its profile says more, and an installed game may carry an older profile."""
        import json
        for f in sorted((launcher.nxremix.REPO / 'recipes').glob('*/game.json')):
            cfg = json.loads(f.read_text())
            if (cfg.get('launcher') or {}).get('fps120') == 'free':
                self.assertEqual((cfg.get('profile_set') or {}).get('fps_max'), '120', f.parent.name)

    def test_up_to_120_reaches_the_game_without_a_30_choice(self):
        """Astral Chain offers 60 and 120 but not 30: 120 was saved and shown, and the game ran at 60."""
        g = self.game(); g.cfg['launcher'] = {'fps120': 'free'}; rec = launcher.recommended_profile(g)
        with mock.patch.object(launcher, 'fps120_ready', return_value='yes'):
            want = launcher.normalize_prefs(g, game_settings.prefs(g, {'frame_rate': '120'}, rec, launcher), rec)
            self.assertIn('DM_FPS_TARGET=120', launcher.build_run_kwargs(g, want)['extra_env'])
            self.assertIn('DM_FPS_TARGET=60', launcher.build_run_kwargs(g, rec)['extra_env'])

    def test_what_is_not_offered_is_ignored(self):
        g = self.game()
        rec = launcher.recommended_profile(g)
        self.assertEqual(game_settings.prefs(g, {'res': '9000p', 'frame_rate': '120', 'nonsense': 'on'}, rec, launcher), rec)

    def test_screen_shape_only_where_the_game_can(self):
        g = self.game(); g.profile = dataclasses.replace(g.profile, shape_group=None); g.cfg['launcher'] = {}
        self.assertNotIn('tall', [o['id'] for o in game_settings.options(g, launcher)])
        g.cfg['launcher'] = {'tall': True}; rec = launcher.recommended_profile(g)
        want = game_settings.prefs(g, {'tall': 'on', 'res': '1440p'}, rec, launcher)
        env = launcher.build_run_kwargs(g, want)['extra_env']
        self.assertIn('DM_SCREEN_ASPECT=1.6', env); self.assertIn('DM_SCREEN_WIDTH=2560', env)
        self.assertFalse([e for e in launcher.build_run_kwargs(g, rec)['extra_env'] if 'SCREEN' in e])

    def test_a_screen_shape_the_recipe_patches_is_applied_not_only_asked_for(self):
        g = self.game(); rec = launcher.recommended_profile(g); want = game_settings.prefs(g, {'tall': 'on'}, rec, launcher)
        self.assertFalse([e for e in launcher.build_run_kwargs(g, want)['extra_env'] if 'SCREEN' in e])           # run_plan reads it from the game's code
        g.apply_binary(rec['res'], int(rec['shadows']))
        self.assertFalse(launcher.needs_apply({**g.status(), 'grass_dist': None, 'shaders': rec['shaders']}, rec, g)['binary'])
        self.assertTrue(launcher.needs_apply({**g.status(), 'grass_dist': None}, want, g)['binary'])
        g.apply_binary(rec['res'], int(rec['shadows']), tall=True)
        self.assertFalse(launcher.needs_apply({**g.status(), 'grass_dist': None}, want, g)['binary'])
        self.assertEqual(launcher.default_prefs(g)['res'], rec['res'])                                           # 2048x1280 is still called 1152p

    def test_hdr_only_where_the_host_can(self):
        g = self.game(); g.cfg['launcher'] = {**(g.cfg.get('launcher') or {}), 'hdr': False}; rec = launcher.recommended_profile(g)
        self.assertNotIn('hdr', [o['id'] for o in game_settings.options(g, launcher)])
        self.assertNotIn('DM_HDR', str(launcher.build_run_kwargs(g, rec)['extra_env']))
        g.cfg['launcher'] = {'hdr': True}; rec = launcher.recommended_profile(g)
        self.assertIn('DM_HDR=0', launcher.build_run_kwargs(g, rec)['extra_env'])
        self.assertIn('DM_HDR_GLOW=3', launcher.build_run_kwargs(g, rec)['extra_env'])   # control-command-H may turn it on later
        want = launcher.normalize_prefs(g, game_settings.prefs(g, {'hdr': 'on'}, rec, launcher), rec)
        self.assertIn('DM_HDR=1', launcher.build_run_kwargs(g, want)['extra_env']); self.assertIn('DM_HDR_GLOW=3', launcher.build_run_kwargs(g, want)['extra_env'])
        self.assertEqual(game_settings.values(g, want, launcher)['hdr'], 'on')

    def test_modes_set_only_what_they_differ_in(self):
        g = self.game(); self.assertEqual(game_settings.modes(g, launcher), [])
        g.cfg['launcher'] = {'fps30': True, 'modes': {'quality': {'res': '4k', 'frame_rate': '30'}, 'performance': {'res': '9000p', 'audio': 'off'}}}
        found = game_settings.modes(g, launcher)
        self.assertEqual([m['label'] for m in found], ['Quality', 'Normal'])          # Performance changes nothing the game offers: no button for it
        self.assertEqual((found[0]['values']['res'], found[0]['values']['frame_rate']), ('4k', '30')); self.assertNotIn('audio', found[0]['values'])
        rec = launcher.recommended_profile(g)
        want = launcher.normalize_prefs(g, game_settings.prefs(g, found[0]['values'], rec, launcher), rec)
        self.assertIn('DM_FPS_TARGET=30', launcher.build_run_kwargs(g, want)['extra_env'])
        self.assertIn('DM_FPS_TARGET=60', launcher.build_run_kwargs(g, rec)['extra_env'])
        back = game_settings.prefs(g, found[1]['values'], want, launcher)
        self.assertEqual({k: v for k, v in back.items() if k != 'grass'}, {k: v for k, v in rec.items() if k != 'grass'})
        shown = [o['id'] for o in game_settings.folded(game_settings.options(g, launcher), found) if not o['advanced']]
        self.assertNotIn('res', shown); self.assertNotIn('frame_rate', shown)

    def test_own_mix_is_remembered_with_the_mode_it_came_from(self):
        g = self.game(); g.cfg['launcher'] = {'modes': {'quality': {'res': '4k'}, 'performance': {'res': '1080p', 'upscale': 'on'}}}
        def now():
            active, have = launcher.load_profiles(g)
            return {'modes': game_settings.with_custom(g, game_settings.modes(g, launcher), game_settings.values(g, have[active], launcher))}
        self.assertNotIn('custom', [m['id'] for m in now()['modes']])
        launcher.set_options(g, now()['modes'][0]['values'])                        # Quality, and then a change of one's own
        launcher.set_options(g, {'shadows': '4096'})
        mine = now()['modes'][-1]; self.assertEqual((mine['id'], mine['base'], mine['values']['res'], mine['values']['shadows']), ('custom', 'quality', '4k', '4096'))
        launcher.set_options(g, now()['modes'][1]['values'])                        # back to Normal: the mix is still offered
        self.assertEqual(now()['modes'][-1], mine)
        launcher.set_options(g, {'audio': 'off'}); self.assertEqual(now()['modes'][-1], mine)   # sound belongs to no mode
        launcher.set_options(g, now()['modes'][1]['values'], reset=True)            # Reset to Default: only the modes are left
        self.assertNotIn('custom', [m['id'] for m in now()['modes']])
        launcher.set_options(g, {'shadows': '4096'}); launcher.set_options(g, now()['modes'][1]['values'], reset=True)     # also from the mix itself
        self.assertNotIn('custom', [m['id'] for m in now()['modes']])

    def test_a_change_made_with_a_reset_starts_from_the_mode_it_went_to(self):
        g = self.game(); g.cfg['launcher'] = {'modes': {'quality': {'res': '4k'}}}
        quality = game_settings.modes(g, launcher)[0]['values']
        launcher.set_options(g, quality); launcher.set_options(g, {'shadows': '4096'})
        launcher.set_options(g, {**quality, 'clouds': 'on', 'shadows': '1024'}, reset=True)      # the app sends both in one go
        active, have = launcher.load_profiles(g)
        mine = game_settings.with_custom(g, game_settings.modes(g, launcher), game_settings.values(g, have[active], launcher))[-1]
        self.assertEqual((mine['id'], mine['base'], mine['values']['shadows']), ('custom', 'quality', '1024'))

    def test_a_mix_from_before_modes_is_kept_when_leaving_it(self):
        g = self.game(); launcher.set_options(g, {'res': '1440p', 'shadows': '4096'})       # no modes yet
        g.cfg['launcher'] = {'modes': {'quality': {'res': '4k'}}}
        found = game_settings.modes(g, launcher); launcher.set_options(g, found[1]['values'])
        active, have = launcher.load_profiles(g)
        last = game_settings.with_custom(g, found, game_settings.values(g, have[active], launcher))[-1]
        self.assertEqual((last['id'], last['base'], last['values']['res'], last['values']['shadows']), ('custom', 'normal', '1440p', '4096'))

    def test_settings_come_in_two_groups(self):
        got = [(o['id'], o['group']) for o in game_settings.grouped(game_settings.options(self.game(), launcher))]
        self.assertEqual([k for k, _ in got][-2:], ['fps', 'audio']); self.assertEqual({t for k, t in got if k in ('look', 'res', 'shadows', 'upscale')}, {'Graphics'})
        self.assertEqual([t for _, t in got], sorted((t for _, t in got), key=lambda t: t != 'Graphics'))

    def test_a_broken_game_does_not_hide_the_others(self):
        def state(slug):
            if slug == 'bad': raise ValueError('the reason')
            return {'slug': slug}
        with mock.patch.object(launcher, '_game_state', state), mock.patch.object(launcher, 'discover_games', lambda: ['a', 'bad', 'b']), contextlib.redirect_stderr(io.StringIO()):
            games = launcher.dump_state_json()['games']
        self.assertEqual([g['slug'] for g in games], ['a', 'bad', 'b']); self.assertEqual(games[1]['status']['problems'], ['the reason'])

    def test_ai_prompt_names_the_skill_and_the_game(self):
        g = self.game(); text = launcher.ai_prompt(g)
        self.assertIn('skills/nxremaster/SKILL.md', text); self.assertIn(f'recipes/{g.name}', text)
        self.assertTrue((REPO / 'skills/nxremaster/SKILL.md').is_file())

    def test_sizes_the_host_makes(self):
        g = self.game()
        g.cfg['target_scale'] = {'720p': 1, '1080p': 1.5, '1440p': 2}
        g.cfg['launcher'] = {'recommended': {'res': '1440p'}}
        rec = launcher.recommended_profile(g)
        self.assertEqual(rec['res'], '1440p')
        self.assertEqual(game_settings.original(g, launcher)['res'], '720p')
        env = lambda res: launcher.build_run_kwargs(g, game_settings.prefs(g, {'res': res}, rec, launcher))['extra_env']
        self.assertIn('DM_TARGET_SCALE=2', env('1440p')); self.assertIn('DM_TARGET_SCALE=1.5', env('1080p')); self.assertIn('DM_TARGET_SCALE=1', env('720p'))
        self.assertNotIn('DM_TARGET_SCALE', str(launcher.build_run_kwargs(self.game(), rec)['extra_env']))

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

    def test_every_look_says_what_it_is(self):
        """One line for each look of each recipe in this repository, and none on other settings' choices."""
        for p in sorted((Path(__file__).resolve().parents[2] / 'recipes').glob('*/game.json')):
            g = launcher.nxremix.Game(p.parent.name)
            for o in game_settings.options(g, launcher):
                for c in o['choices']: self.assertEqual(bool(c.get('note')), o['id'] == 'look', f"{p.parent.name}: {o['label']}, {c['label']}")


if __name__ == '__main__':
    unittest.main()
