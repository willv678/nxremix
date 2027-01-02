"""tools/host_profile.py and what uses it, on made-up trees: nothing is built or started."""
import contextlib
import io
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import host_profile as hp     # noqa: E402
import game_settings          # noqa: E402
import launcher               # noqa: E402
import nxremix                # noqa: E402
from test_nxremix import Case, CFG      # noqa: E402

TITLE = CFG['title_id']
WANT = {'title_id': TITLE, 'profile': {'fps_max': '120', 'fps_target': '60'}}


class Trees(Case):
    def tree(self, fps_max=60, name='nxn', target=60):
        """An nxnative checkout with one built host. A host that stops at 60 holds the message that says so, as the real one does."""
        t = self.tmp / name; d = t / 'dm/host/gen' / TITLE; d.mkdir(parents=True, exist_ok=True)
        (t / 'dm/host/Makefile').write_text(''); own = t / 'dm/games' / TITLE; own.mkdir(parents=True, exist_ok=True)
        (own / 'game.tsv').write_text(f'title_id\t{TITLE}\nname\tx\n'); (own / 'patches.py').write_text('# kept')
        self.write(d / 'dmhost', fps_max, target); return d / 'dmhost'

    def write(self, host, fps_max, target=60):
        (host.parent / 'game_profile.h').write_text(f'#pragma once\n#define DM_GAME_ID "{TITLE}"\n#define DM_GAME_FPS_MAX {fps_max}\n#define DM_GAME_FPS_TARGET {target}\n#define DM_GAME_APP_POOL 0x1000ull\n#define DM_GAME_PRESENT_DISPLAY 1\n')
        host.write_bytes(b'\0' + (hp.STOPS_AT_60 if fps_max < 120 else b'') + b'\0' * fps_max)
        now = host.stat().st_mtime; os.utime(host.parent / 'game_profile.h', (now - 5, now - 5))

    def recipe(self, host):
        g = self.game(host=host); g.cfg = {**g.cfg, 'profile': WANT['profile'], 'launcher': {**g.cfg.get('launcher', {}), 'fps120': 'testing', 'modes': {'performance': {'frame_rate': '120'}}}}
        g.shadow_mod = mock.Mock(wraps=g.shadow_mod, GROUPS={**g.shadow_mod.GROUPS, 'fps': {}})
        return g


class Values(Trees):
    def test_compares(self):
        h = self.tree(60, target=0)
        self.assertEqual(hp.differences(WANT, h), [('fps_max', '120', '60'), ('fps_target', '60', '0')]); self.assertTrue(hp.refuses_120(WANT, h))
        self.assertEqual(hp.differences(WANT, self.tree(120, 'b')), [])
        same = {'title_id': TITLE, 'profile': {'app_pool': '4096', 'present_interval': 'display'}}; self.assertEqual(hp.differences(same, h), [])
        self.assertEqual(hp.differences({**same, 'profile': {'app_pool': '0x2000', 'mem_used': '1'}}, h), [('app_pool', '0x2000', '4096'), ('mem_used', '1', 'not set')])
        self.assertEqual(hp.differences({'title_id': TITLE}, h), [])                                    # a recipe with no numbers of its own

    def test_a_moved_host_and_an_unfinished_build(self):
        h = self.tree(60); moved = self.tmp / 'dmhost'; moved.write_bytes(h.read_bytes()); self.assertTrue(hp.refuses_120(WANT, moved))
        moved.write_bytes(b'nothing to read'); self.assertEqual(hp.differences(WANT, moved), [])          # not known: no false alarm
        self.assertEqual(hp.differences(WANT, self.tmp / 'gone'), [])
        head = h.parent / 'game_profile.h'; head.write_text(head.read_text().replace('FPS_MAX 60', 'FPS_MAX 120')); os.utime(head, (2e9, 2e9))
        self.assertTrue(hp.refuses_120(WANT, h))                                                         # the header is new, the program is not

    def test_a_host_that_reads_its_numbers(self):
        h = self.tree(60); h.write_bytes(hp.READS + hp.STOPS_AT_60); self.assertEqual(hp.differences(WANT, h), [])

    def test_words(self):
        w = ' '.join(hp.words(WANT, self.tree(60), 'some-game')); self.assertIn('fps_max) is 60, the recipe needs 120', w); self.assertIn('stays at 60', w)
        self.assertIn('build-host --game some-game --recipe-profile', w)
        lone = self.tmp / 'dmhost'; lone.write_bytes(hp.STOPS_AT_60); self.assertIn('Add the game again', ' '.join(hp.words(WANT, lone, 'x')))
        self.assertEqual(hp.words(WANT, self.tree(120, 'b'), 'x'), [])


class Building(Trees):
    def test_the_folder_goes_in_the_environment(self):
        """make does not hand its arguments to $(shell ...), which picks the profile: tried with a real make."""
        with mock.patch.dict(os.environ, {'DM_GAMES_DIR': '/other', 'DM_GAMES_FIRST': '1'}):
            cmd, env = hp.make_host(self.tmp, TITLE, self.tmp / 'root', ['A=1']); self.assertNotIn('DM_GAMES_DIR', hp.make_host(self.tmp, TITLE, None)[1])
        self.assertEqual((env['DM_GAMES_DIR'], env['DM_GAMES_FIRST']), (str(self.tmp / 'root'), '1')); self.assertFalse([c for c in cmd if c.startswith('DM_')])
        d = self.tmp / 'dm/host'; d.mkdir(parents=True); (d / 'Makefile').write_text('X := $(shell echo "$$DM_GAMES_DIR")\ndmhost:\n\t@echo "$(X)"\n')
        with mock.patch.object(subprocess, 'run', REAL_RUN), mock.patch.object(subprocess, 'Popen', REAL_POPEN):
            self.assertIn(str(self.tmp / 'root'), subprocess.run(cmd, env=env, capture_output=True, text=True).stdout)

    def rebuild(self, g, result=120, rc=0):
        ran = []
        def run(cmd, env=None, **_):
            ran.append((cmd, env, (Path(env['DM_GAMES_DIR']) / TITLE / 'game.tsv').read_text()))
            if not rc: self.write(Path(cmd[2]) / 'gen' / TITLE / 'dmhost', result)
            return mock.Mock(returncode=rc)
        return ran, mock.patch.object(nxremix.stoppable, 'run', side_effect=run)

    def test_rebuild(self):
        h = self.tree(60); g = self.recipe(h); g.build = self.tmp / 'no build'; ran, fake = self.rebuild(g); own = h.parents[4] / 'dm/games' / TITLE / 'game.tsv'; before = own.read_text()
        with fake, contextlib.redirect_stdout(io.StringIO()): self.assertEqual(nxremix.rebuild_host(g), 0)
        self.assertIn('fps_max\t120\n', ran[0][2]); self.assertIn('name\tx\n', ran[0][2]); self.assertEqual(own.read_text(), before)
        self.assertTrue((self.work / 'host/profile-recipe' / TITLE / 'patches.py').is_file()); self.assertEqual(g.status()['host_wrong'], [])
        ran, fake = self.rebuild(g, result=60)
        with fake, contextlib.redirect_stdout(io.StringIO()), self.assertRaises(nxremix.RemixError): nxremix.rebuild_host(g)       # built, and still wrong: said

    def test_import_looks_at_the_host_too(self):
        """The profile holds the values, but something else has built the host since."""
        h = self.tree(60); nxn = h.parents[4]; b = self.tmp / 'build'; (b / 'profile' / TITLE).mkdir(parents=True); (b / 'profile' / TITLE / 'game.tsv').write_text('fps_max\t120\nfps_target\t60\n')
        for fps_max, times in ((60, 1), (120, 0)):
            self.write(h, fps_max); ran, fake = self.rebuild(None)
            with fake, contextlib.redirect_stdout(io.StringIO()): nxremix.finish_host(WANT, b, nxn)
            self.assertEqual(len(ran), times)


    def test_import_leaves_a_host_that_reads_its_numbers(self):
        """The one engine: nothing is built and the profile stays as it was, whether the host is in nxnative or came with the game's build."""
        h = self.tree(60); nxn = h.parents[4]; b = self.tmp / 'build'; tsv = b / 'profile' / TITLE / 'game.tsv'; tsv.parent.mkdir(parents=True); tsv.write_text('fps_max\t60\n')
        lone = b / 'tools/dmhost'; lone.parent.mkdir()
        def finish():
            ran, fake = self.rebuild(None)
            with fake, contextlib.redirect_stdout(io.StringIO()) as out: nxremix.finish_host(WANT, b, nxn)
            return len(ran), out.getvalue()
        h.write_bytes(hp.READS + hp.STOPS_AT_60); self.assertEqual(finish(), (0, ''))
        h.unlink(); lone.write_bytes(hp.READS); self.assertEqual(finish(), (0, ''))
        self.assertEqual(tsv.read_text(), 'fps_max\t60\n')
        lone.write_bytes(hp.STOPS_AT_60); self.assertEqual(finish()[0], 1)                              # an older one is built again
        self.assertIn('fps_max\t120', tsv.read_text())


class Shown(Trees):
    def test_status(self):
        g = self.recipe(self.tree(60)); out = io.StringIO()
        with contextlib.redirect_stdout(out): nxremix.cmd_status(g, mock.Mock(json=False))
        self.assertIn('WRONG    The program that runs this game was built without', out.getvalue()); self.assertEqual(out.getvalue().count('was built without'), 1)
        self.assertEqual(self.recipe(self.tree(120, 'b')).status()['host_wrong'], [])

    def rate(self, g): return next((o['choices'] for o in game_settings.options(g, launcher) if o['id'] == 'frame_rate'), None)

    def test_the_120_choice(self):
        g = self.recipe(self.tree(120)); self.assertEqual(self.rate(g)[-1]['label'], '120 fps (testing)'); want = {'shaders': 'stock', 'res': '1080p', 'frame_gen': 'native120'}
        self.assertIn('DM_FPS_TARGET=120', launcher.build_run_kwargs(g, want)['extra_env'])
        g = self.recipe(self.tree(60, 'b')); self.assertEqual(self.rate(g)[-1]['label'], '120 fps (testing), needs a rebuild')
        self.assertNotIn('DM_FPS_TARGET=120', launcher.build_run_kwargs(g, want)['extra_env'])
        lone = self.tmp / 'dmhost'; lone.write_bytes(hp.STOPS_AT_60); g = self.recipe(lone)
        self.assertFalse(launcher.has_fps120(g)); self.assertIsNone(self.rate(g)); self.assertEqual(launcher.normalize_prefs(g, want, {}).get('frame_gen'), None)

    def test_choosing_it_builds_first(self):
        g = self.recipe(self.tree(60)); want = {'shaders': 'stock', 'res': '1080p', 'shadows': '1024', 'frame_gen': 'native120'}; said = []
        with mock.patch.object(nxremix, 'rebuild_host', return_value=1) as built, self.assertRaises(nxremix.RemixError) as e:
            launcher._apply_and_maybe_launch(g, want, None, launch_after=False, progress_cb=lambda m, f=None: said.append(m))
        built.assert_called_once(); self.assertIn('Choose 60 fps', str(e.exception)); self.assertIn('for 120 fps', said[0])


REAL_RUN, REAL_POPEN = subprocess.run, subprocess.Popen

if __name__ == '__main__': unittest.main()
