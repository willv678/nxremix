"""tools/player_app.py and the launcher's path for a game that is one finished app. No app is started, no preference written."""
import subprocess, sys, unittest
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

    def test_an_app_made_before_a_setting_still_plays(self):
        import json, tempfile
        with tempfile.TemporaryDirectory() as t, mock.patch.object(player_app, 'bundle', lambda g: Path(t)):
            dm = Path(t) / 'Contents/Resources/dm'; dm.mkdir(parents=True)
            self._parts(Path(t)); (dm / 'main.words.tsv').write_bytes((self.g.dir / 'patches.tsv').read_bytes())
            have = [{'env': o['env']} for o in player_app.options(self.g) if o['env'] != 'DM_NVN_STEPS']
            (dm / 'launcher.json').write_text(json.dumps({'settings': have}))
            st = launcher._player_state(self.g); shown = [o['id'] for o in st['options']]
            self.assertEqual(st['status']['problems'], [])                      # a problem takes Play away
            self.assertNotIn('DM_NVN_STEPS', shown); self.assertEqual(len(shown), len(have))
            (dm / 'launcher.json').write_text('broken'); self.assertEqual(player_app.offered(self.g), player_app.options(self.g))

    def _parts(self, app):
        for f in ('Info.plist', 'MacOS/nxnative', 'MacOS/dmhost', 'Resources/dm/main.patched.bin', 'Resources/dm/env.txt'):
            (app / 'Contents' / f).parent.mkdir(parents=True, exist_ok=True); (app / 'Contents' / f).write_text('')

    def test_a_missing_part_says_so_in_plain_words(self):
        import json, plistlib, tempfile
        with tempfile.TemporaryDirectory() as t, mock.patch.object(player_app, 'bundle', lambda g: Path(t)):
            c = Path(t) / 'Contents'; dm = c / 'Resources/dm'; self._parts(Path(t))
            (dm / 'main.words.tsv').write_bytes((self.g.dir / 'patches.tsv').read_bytes())
            (dm / 'launcher.json').write_text(json.dumps({'settings': [{'env': o['env']} for o in player_app.options(self.g)]}))
            self.assertEqual(player_app.problems(self.g), [])                # made without a texture pack: nothing is missing
            (c / '_CodeSignature').mkdir(); (c / '_CodeSignature/CodeResources').write_bytes(plistlib.dumps({'files2': {'Resources/dm/characters.nxtp': {}}}))
            for part in ('Resources/dm/characters.nxtp', 'Resources/dm/env.txt', 'MacOS/dmhost'):
                (c / part).unlink(missing_ok=True)
                st = launcher._player_state(self.g)['status']
                self.assertIn(part, st['problems'][0]); self.assertIn(part, st['details'])
                self.assertEqual((st['why'], st['fix']), ('A part of this game is missing. ' + launcher.REPLACE, 'replace'))
                (c / part).write_text('')
            self.assertEqual(launcher._player_state(self.g)['status']['why'], '')
            (dm / 'main.words.tsv').write_text('older'); why = launcher._player_state(self.g)['status']['why']
            self.assertIn('older NXRemaster', why); self.assertNotIn('make_app', why)

    def test_the_original_app_blocks_a_start(self):
        exe = f'{self.g.app}/Contents/MacOS/dmhost /x'
        self.assertTrue(player_app.original_running(self.g, [(7, exe)]))
        self.assertFalse(player_app.original_running(self.g, [(7, '/bin/zsh -c ' + exe)]))



SLUG = 'xenoblade-chronicles-de'
LIB = 'd00dfeed0123'
STEPS = b'DM_NVN_STEPS\0expected watch <name> depth <key>\0'                     # what a host says that can draw the new light
FAKE_MAKER = """import json
from pathlib import Path
def build(app, host, out, replace=False, textures=None):
    if (Path(__file__).parent / 'fail').exists(): raise SystemExit('the settings file has no `x`:\\n  more')
    out.mkdir(parents=True); (out / 'made.json').write_text(json.dumps([str(app), str(host), replace, textures]))
    return 'made'
"""


class AddingTheGame(unittest.TestCase):
    """import-nsp for a game that ends as a finished app. The build is a stand-in, the home folder and the recipe are copies."""

    def setUp(self):
        import json, os, shutil, tempfile
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.tmp = Path(t.name).resolve()
        self.cfg = json.loads((REPO / 'recipes' / SLUG / 'game.json').read_text())
        self.recipe = self.tmp / 'repo/recipes' / SLUG
        shutil.copytree(REPO / 'recipes' / SLUG, self.recipe, ignore=shutil.ignore_patterns('__pycache__', 'local.json'))
        (self.recipe / 'make_app.py').write_text(FAKE_MAKER)
        (self.recipe / 'game.json').write_text(json.dumps({**self.cfg, 'app': '/nowhere/X.app'}))
        for p in (mock.patch.dict(os.environ, {'HOME': str(self.tmp / 'home')}), mock.patch.object(nxremix, 'REPO', self.tmp / 'repo')): p.start(); self.addCleanup(p.stop)
        from core import nxn
        p = mock.patch.object(nxn, 'NXN', nxn.NXN); p.start(); self.addCleanup(p.stop)
        self.out = player_app.target(self.cfg); self.assertIn(self.tmp, self.out.parents)
        self.nxn = self.tmp / 'nxnative'; (self.nxn / 'scripts').mkdir(parents=True); (self.nxn / '.git').mkdir()
        (self.nxn / 'scripts/build_ipa_from_nsp.py').write_text('')
        (self.nxn / '.git/HEAD').write_text(f'ref: refs/heads/{self.cfg["host_ref"]["branch"]}\n')
        self.src = self.tmp / f'Game [{self.cfg["title_id"]}].nup'; self.src.write_bytes(b'nup')
        self.app, self.work, self.packed = self.tmp / 'Apps/Game.app', self.tmp / 'w', 0

    def pack(self, title=None, build=None, lib=LIB, words=True, steps=True):
        """What nxnative's script leaves: the packed app and its build folder."""
        import plistlib
        c = self.app / 'Contents'
        for d in ('MacOS', 'Resources/dm', f'PlugIns/ShaderLibraries.bundle/Contents/Resources/msl/b-{LIB}'): (c / d).mkdir(parents=True, exist_ok=True)
        (c / 'Info.plist').write_bytes(plistlib.dumps({'DMTitleID': title or self.cfg['title_id'], 'CFBundleIdentifier': 'org.nxnative.x'}))
        (c / 'MacOS/dmhost').write_bytes(b'\0' + lib.encode() + b'\0' + (b'%s.words.tsv\0' if words else b'') + (STEPS if steps else b'DM_NVN_STEPS\0'))
        (c / 'Resources/dm/main.fixups.tsv').write_text(f'# BUILD_ID\t{build or self.cfg["build_id"]}\n')

    def add(self, *more, src=None, **pack):
        import contextlib, io
        def run(cmd, **_):
            self.packed += 1; self.pack(**pack); (self.work / 'build/shader').mkdir(parents=True, exist_ok=True)
            return mock.Mock(returncode=0)
        said = io.StringIO()
        with mock.patch.object(nxremix.stoppable, 'run', side_effect=run), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            rc = nxremix.main(['import-nsp', str(src or self.src), '--work-dir', str(self.work), '--app-out', str(self.app), '--nxnative', str(self.nxn), *more])
        return rc, said.getvalue()

    def made(self):
        import json
        return json.loads((self.out / 'made.json').read_text())

    def test_the_finished_app_is_made_with_the_packed_apps_own_host(self):
        rc, said = self.add()
        self.assertEqual((rc, self.packed), (0, 1), said)
        self.assertEqual(self.made(), [str(self.app), str(self.app / 'Contents/MacOS/dmhost'), False, None])
        self.assertIn('\n' + player_app.STEP + 'making ', said)
        self.assertTrue((self.recipe / 'local.json').is_file())                 # this Mac's paths, as for every other recipe
        from core import nxn
        self.assertEqual(nxn.NXN, self.nxn)

    def test_a_finished_app_that_exists_is_left_alone(self):
        self.out.mkdir(parents=True); (self.out / 'mine').write_text('x')
        rc, said = self.add()
        self.assertEqual((rc, self.packed, [f.name for f in self.out.iterdir()]), (0, 0, ['mine']))
        self.assertTrue(said.startswith(player_app.KEPT)); self.assertFalse(self.app.exists())
        self.assertEqual(nxremix.finish_app(SLUG, self.app, self.nxn), 0);   # a file only recognised after the build
        self.assertEqual([f.name for f in self.out.iterdir()], ['mine'])

    def test_a_failed_last_step_is_an_error_and_can_be_tried_again(self):
        (self.recipe / 'fail').write_text('')
        rc, said = self.add()
        self.assertEqual(rc, 1); self.assertFalse(self.out.exists())
        last = said.strip().splitlines()[-1]
        self.assertTrue(last.startswith(player_app.FAILED)); self.assertIn('has no `x`. Add the game again', last)
        (self.recipe / 'fail').unlink()
        rc, said = self.add()
        self.assertEqual((rc, self.packed), (0, 1), said); self.assertTrue(self.out.is_dir())   # the packed app was used, not built again

    def test_a_packed_app_that_does_not_fit_is_not_replaced(self):
        for wrong, why in (({'title': '0100000000010000'}, 'another game'), ({'lib': 'ffffffffffff'}, 'do not belong together'),
                           ({'words': False}, 'cannot use'), ({'steps': False}, 'cannot use'), ({'build': 'ab' * 16}, 'another version')):
            self.pack(**wrong); before = (self.app / 'Contents/MacOS/dmhost').read_bytes()
            rc, said = self.add()
            self.assertEqual((rc, self.packed), (1, 0)); self.assertIn(why, said); self.assertIn('Move it', said)
            self.assertEqual((self.app / 'Contents/MacOS/dmhost').read_bytes(), before); self.assertFalse(self.out.exists())
        self.assertEqual(player_app.unfit(self.recipe, self.cfg, self.tmp / 'nothing.app'), 'It is not a complete game app.')

    def test_a_build_with_the_wrong_nxnative_says_what_to_do(self):
        rc, said = self.add(words=False)
        self.assertEqual(rc, 1); self.assertIn(f'[{self.cfg["title_id"]}]', said.splitlines()[-1]); self.assertFalse(self.out.exists())

    def test_a_dry_run_names_the_last_step_and_writes_nothing(self):
        rc, said = self.add('--dry-run')
        self.assertEqual((rc, self.packed), (0, 0)); self.assertIn(f'then make {self.out}', said); self.assertFalse(self.work.exists())

    def test_other_recipes_have_no_last_step(self):
        self.assertIsNone(player_app.target({'title_id': 'x'}))

    def test_what_the_mac_app_shows(self):
        text, done = launcher.import_progress(player_app.STEP + 'making X…'); self.assertEqual((text, done), ('Last step: making X…', 0.99))
        self.assertEqual(launcher.import_problem(['looked for prod.keys', 'x', player_app.FAILED + 'Too bad.']), 'Too bad.')
        self.assertIn('free space', launcher.import_problem(['cp: No space left on device', player_app.FAILED + 'Too bad.']))
        lines = [player_app.KEPT + 'X is already on this Mac.\n']
        with mock.patch('subprocess.Popen', return_value=mock.Mock(stdout=lines, wait=lambda: 0)):
            self.assertEqual(launcher.run_cli_action({'op': 'import_game', 'source': str(self.src)})['message'], 'X is already on this Mac.')

    @unittest.skipUnless(sys.platform == 'darwin', 'cp -c and codesign')
    def test_the_real_script_makes_an_app_from_a_small_stand_in(self):
        import json, plistlib, shutil, struct
        shutil.copy2(REPO / 'recipes' / SLUG / 'make_app.py', self.recipe / 'make_app.py')
        (self.recipe / 'make_app.py').write_text((self.recipe / 'make_app.py').read_text().replace('REPO = HERE.parents[1]', f'REPO = Path({str(REPO)!r})'))
        ini = '\n'.join(f'{k} = 0' for k in json.loads((self.recipe / 'settings.json').read_text())['ini']).encode()
        (self.nxn / 'dm/tools').mkdir(parents=True)
        (self.nxn / 'dm/tools/romfs_image.py').write_text(f"def read_index(img): return {{'monolib/shader/lib_nx.ini': (0, 0, {len(ini)})}}\n")
        self.pack(); c = self.app / 'Contents'
        shutil.copyfile('/usr/bin/true', c / 'MacOS/nxnative')
        info = plistlib.loads((c / 'Info.plist').read_bytes()); (c / 'Info.plist').write_bytes(plistlib.dumps({**info, 'CFBundleExecutable': 'nxnative', 'CFBundlePackageType': 'APPL'}))
        rows = [r.split('\t') for r in (self.recipe / 'patches.tsv').read_text().splitlines() if r and not r.startswith(('#', 'when\t'))]
        data = bytearray(max(int(r[1], 16) for r in rows) + 4)
        for r in rows: struct.pack_into('<I', data, int(r[1], 16), int(r[2], 16))
        (c / 'Resources/dm/main.patched.bin').write_bytes(data); (c / 'Resources/dm/launcher.json').write_text('{"settings": []}')
        aoc = c / 'PlugIns/AddOnContent.bundle/Contents/Resources/aoc'; aoc.mkdir(parents=True); (aoc / 'a.img').write_bytes(ini)
        for b in ('AddOnContent', 'ShaderLibraries'):                          # signed on their own, as nxnative packs them
            (c / f'PlugIns/{b}.bundle/Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': f'x.{b}', 'CFBundlePackageType': 'BNDL'}))
            subprocess.run(['codesign', '--force', '--sign', '-', str(c / f'PlugIns/{b}.bundle')], check=True, capture_output=True)
        old, path = sys.modules.pop('romfs_image', None), list(sys.path)
        try: player_app.make(self.recipe, self.cfg, self.app, self.nxn)
        finally:
            sys.modules.pop('romfs_image', None); sys.path[:] = path
            if old: sys.modules['romfs_image'] = old
        dm = self.out / 'Contents/Resources/dm'
        self.assertEqual((dm / 'main.words.tsv').read_bytes(), (self.recipe / 'patches.tsv').read_bytes())
        self.assertEqual(plistlib.loads((self.out / 'Contents/Info.plist').read_bytes())['CFBundleIdentifier'], self.cfg['player']['bundle_id'])
        self.assertIn(LIB.encode(), (self.out / 'Contents/MacOS/dmhost').read_bytes())
        self.assertEqual(plistlib.loads((c / 'Info.plist').read_bytes())['CFBundleIdentifier'], 'org.nxnative.x')      # the packed app is as it was


if __name__ == '__main__': unittest.main()
