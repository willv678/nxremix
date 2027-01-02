"""tools/bring_up.py: the test save, one dumped frame, and a recipe moved to another nxnative. No game is started."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / 'tools'), str(REPO)]
import bring_up  # noqa: E402
import nxremix  # noqa: E402
import nxremix_init  # noqa: E402

ONE = nxremix.setup_mac.NXN_BRANCH
PASS = '[pass] F7 P 1 c0 ser=5 fmt=70 1280x720 clear\n'


class Fake:
    """As much of nxremix.Game as bring_up touches. `answers`: whether the game does what its ctl file says"""
    def __init__(self, tmp, answers=True):
        self.work, self.name, self.cfg, self.answers, self.stopped, self.env = tmp / 'work', 'a-game', {}, answers, [], None

    def guard(self, p): return p
    def run_dir(self, name): return self.work / 'runs' / name

    def run(self, name, **kw):
        self.env = kw['extra_env']; d = self.run_dir(name); d.mkdir(parents=True, exist_ok=True); (d / 'log.txt').write_text('start\n'); (d / 'ctl').write_text('')
        return 1


    def stop(self, name): self.stopped.append(name)


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.tmp = Path(t.name); self.g = Fake(self.tmp)


class Seed(Base):
    def save(self, d, text='x'): d.mkdir(parents=True, exist_ok=True); (d / 'slot').write_text(text); return d

    def test_the_players_save_is_copied_not_moved(self):
        own = self.save(self.tmp / 'own')
        self.assertIn('test save', bring_up.seed(self.g, own))
        self.assertEqual((self.g.work / 'seed/save/slot').read_text(), 'x'); self.assertEqual((own / 'slot').read_text(), 'x')

    def test_a_second_one_needs_force_and_keeps_the_first(self):
        own = self.save(self.tmp / 'own'); bring_up.seed(self.g, own)
        with self.assertRaisesRegex(ValueError, 'force'): bring_up.seed(self.g, own)
        self.save(self.g.run_dir('nxremix') / 'save', 'new'); bring_up.seed(self.g, own, run='nxremix', force=True)
        self.assertEqual((self.g.work / 'seed/save/slot').read_text(), 'new'); self.assertEqual((self.g.work / 'seed/save.old1/slot').read_text(), 'x')

    def test_no_save_says_how_to_make_one(self):
        (self.tmp / 'own').mkdir()
        with self.assertRaisesRegex(ValueError, '--new-save(.|\n)*--from-run nxremix'): bring_up.seed(self.g, self.tmp / 'own')

    def test_not_from_a_run_that_plays(self):
        self.save(self.g.run_dir('nxremix') / 'save')
        with self.assertRaisesRegex(ValueError, 'still playing'): bring_up.seed(self.g, self.tmp, run='nxremix', playing=lambda d: True)


class Dump(Base):
    def go(self, alive=lambda pid: True, **kw):
        """Answers the ctl file whenever the tool sleeps"""
        g, done = self.g, set()

        def sleep(_):
            ctl = g.run_dir('dump') / 'ctl'
            for l in ctl.read_text().splitlines() if ctl.is_file() and g.answers else ():
                if l in done: continue
                done.add(l)
                if l == 'passdump 1': (g.run_dir('dump') / 'log.txt').write_text(PASS)
                elif l.startswith('texdump '): Path(l[8:].replace('%d', '500')).write_bytes(b'png')
        clock = iter(x / 4 for x in range(100000))
        with mock.patch.object(bring_up.time, 'sleep', sleep), mock.patch.object(bring_up.time, 'time', lambda: next(clock)):
            return bring_up.dump(g, 'noon', alive, at=1, wait=20, say=lambda *_: None, **kw)

    def test_a_dump(self):
        d = self.go(env=['DM_KEYS=20:A'])
        self.assertEqual(d, self.g.work / 'dumps/noon'); self.assertIn(PASS, (d / 'log.txt').read_text()); self.assertTrue((d / 'tex/500.png').is_file())
        self.assertEqual(self.g.env, ['DM_KEYS=20:A', 'DM_NVN_PASSDUMP_ALL=1', f'DM_NVN_CBDUMP={d / "cb"}']); self.assertEqual(self.g.stopped, ['dump'])
        with self.assertRaisesRegex(ValueError, 'there already'): self.go()

    def test_a_failed_one_leaves_nothing_and_stops_the_game(self):
        self.g.answers = False
        with self.assertRaisesRegex(RuntimeError, 'no pass came back'): self.go()
        self.assertFalse((self.g.work / 'dumps/noon').exists()); self.assertEqual(self.g.stopped, ['dump'])
        with self.assertRaisesRegex(RuntimeError, 'stopped by itself'): self.go(alive=lambda pid: False)

    def test_not_for_vulkan_nor_beside_another_game(self):
        with self.assertRaisesRegex(RuntimeError, 'another game'): self.go(busy=lambda: ['Zelda'])
        self.g.cfg = {'backend': 'vulkan'}
        with self.assertRaisesRegex(ValueError, 'NVN games only'): self.go()
        with self.assertRaises(ValueError): bring_up.folder_of(self.g, '../x')


class Repoint(Base):
    def test_sizes(self):
        self.assertIn('    file_size=(100, 168),\n', bring_up.accept_size('    file_size=100,\n', 100, 168))
        self.assertIn('file_size=(90, 100, 168),   # why', bring_up.accept_size('    file_size=(90, 100),   # why\n', 100, 168))
        new = bring_up.accept_size('SIZE = 100\nif len(data) != SIZE: x\n', 100, 168)
        self.assertEqual(new, 'SIZE = (100, 168)\nif len(data) not in SIZE: x\n')
        self.assertIn('SIZE = (100, 168)', bring_up.accept_size('SIZE = (100,)       # note\n', 100, 168))
        self.assertIsNone(bring_up.accept_size('nothing here', 100, 168))
        self.assertEqual(bring_up.accept_size('SIZE = (100, 168)\n', 100, 168), 'SIZE = (100, 168)\n')

    def make_app(self, name, size, build='ab' * 16):
        dm = self.tmp / name / 'Contents/Resources/dm'; dm.mkdir(parents=True); (dm / 'main.patched.bin').write_bytes(bytes(size))
        (dm / 'main.fixups.tsv').write_text(f'# BUILD_ID\t{build}\n'); return self.tmp / name

    def recipe(self, old):
        """A draft as import-nsp writes it, on an older branch"""
        dump = self.tmp / 'b-aaaaaaaaaaaa'; dump.mkdir(); (dump / '1111111111111111_b.metal').write_text('fragment float4 f() {}')
        ap = nxremix_init.argparse.ArgumentParser(); nxremix_init.add_subcommand(ap.add_subparsers())
        (self.tmp / 'recipes').mkdir()
        a = ap.parse_args(['new-game', '--title', '0100ABCD12345000', '--name', 'A Game', '--app', str(old), '--shaders', str(dump), '--recipes', str(self.tmp / 'recipes'), '--build', str(self.tmp / 'one/build'),
                           '--work', str(self.tmp / 'one/work'), '--nxnative', str(self.tmp / 'nxn'), '--jobs', '1', '--branch', 'older'])
        return nxremix_init.new_game(a)[0]

    def test_a_draft_moves_and_the_old_build_stays(self):
        old, new = self.make_app('Old.app', 0x4000), self.make_app('New.app', 0x4044)
        folder = self.recipe(old); before = (folder / 'game.json').read_text(); self.assertEqual(json.loads(before)['host_ref']['branch'], 'older')
        (self.tmp / 'one/work/seed/save').mkdir(parents=True); (self.tmp / 'one/work/seed/save/slot').write_text('x')
        host = self.tmp / 'two/build/tools/dmhost'; host.parent.mkdir(parents=True); host.write_text('')
        go = lambda build: bring_up.repoint(folder, new, self.tmp / 'two/build', self.tmp / 'two/work', self.tmp / 'nxn2', host, ONE, 'bbbbbbbbbbbb', build, nxremix.LOCAL_KEYS)
        with contextlib.redirect_stderr(io.StringIO()): self.assertEqual(go('cd' * 16), 1)
        self.assertEqual((folder / 'game.json').read_text(), before)                    # another version of the game: nothing changed
        with contextlib.redirect_stdout(io.StringIO()) as out: self.assertEqual(go('ab' * 16), 0)
        c = json.loads((folder / 'game.json').read_text())
        self.assertEqual((c['chain'], c['host_ref']['branch'], c['app'], c['host']), ('bbbbbbbbbbbb', ONE, str(new), str(host)))
        self.assertNotIn('TO DO', out.getvalue()); self.assertEqual((self.tmp / 'two/work/game.before.json').read_text(), before)
        self.assertTrue((self.tmp / 'two/work/seed/save/slot').is_file()); self.assertTrue(old.is_dir())
        g = nxremix.Game(folder.name, recipes=folder.parent)
        self.assertEqual(g.status()['problems'], [])                                     # both tables take the longer file
        self.assertEqual(g.shadow_mod.plan(bytes(0x4044), {'shadow': 'stock'}), ([], []))
        self.assertEqual(g.shadow_mod.plan(bytes(0x4000), {'shadow': 'stock'}), ([], []))


class Import(Base):
    def dry(self, cfg, *extra):
        nsp = self.tmp / 'Game.nsp'; nsp.write_bytes(b''); err, out = io.StringIO(), io.StringIO()
        known = ('a-game', {'name': 'A Game', 'title_id': '0100ABCD12345000', 'app': '/Applications/A Game.app', 'build': '~/games/a-game-nxnative/build', **cfg}) if cfg is not None else None
        with mock.patch.object(nxremix.setup_mac, 'recipe_for', return_value=known), mock.patch.object(nxremix.player_app, 'target', return_value=None), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = nxremix.main(['import-nsp', str(nsp), '--nxnative', str(self.tmp / 'nxn'), '--dry-run', *extra])
        return rc, out.getvalue(), err.getvalue()

    def test_a_second_build_beside_the_first(self):
        rc, out, _ = self.dry({'host_ref': {'branch': 'older'}}, '--branch', ONE)
        self.assertEqual(rc, 0); self.assertIn('A Game (nxremaster-one).app', out); self.assertIn('games/a-game-nxremaster-one', out); self.assertIn('then point recipes/a-game/game.json at it', out)
        rc, out, _ = self.dry({'host_ref': {'branch': ONE}}, '--branch', ONE)           # it is there already: an import like any other
        self.assertIn('games/a-game-nxnative', out); self.assertNotIn('point recipes', out)

    def test_refused(self):
        rc, _, err = self.dry({'host_ref': {'branch': 'older'}}, '--branch', ONE, '--app-out', '/Applications/A Game.app'); self.assertEqual(rc, 1); self.assertIn('uses now', err)

    def test_a_vulkan_game_moves_too(self):
        """The one engine has DM_VK_RES, so these games are no longer kept on a branch of their own."""
        rc, out, err = self.dry({'backend': 'vulkan', 'host_ref': {'branch': 'older'}}, '--branch', ONE)
        self.assertEqual((rc, err), (0, '')); self.assertIn('then point recipes/a-game/game.json at it', out)

    def test_a_new_game_gets_the_one_engine_without_asking(self):
        """Also when the checkout is on an older branch."""
        (self.tmp / 'nxn/.git').mkdir(parents=True); (self.tmp / 'nxn/.git/HEAD').write_text('ref: refs/heads/older\n')
        rc, out, _ = self.dry(None); self.assertEqual(rc, 0); self.assertIn(f'nxnative-{ONE}/scripts/build_ipa_from_nsp.py', out)

    def test_a_failed_fetch_names_the_branch(self):
        (self.tmp / 'nxn').mkdir(); gone = nxremix.subprocess.CalledProcessError(128, 'git')
        for cfg, want in (({}, ONE), ({'host_ref': {'branch': 'older'}}, 'older')):
            with mock.patch.object(nxremix.setup_mac, 'host_tree', side_effect=gone): rc, _, err = self.dry(cfg)
            self.assertEqual(rc, 1); self.assertIn(f'could not fetch the nxnative this game needs ({want})', err)

    def test_a_new_game_on_the_branch(self):
        (self.tmp / 'nxn').mkdir()
        rc, out, _ = self.dry(None, '--branch', ONE)
        self.assertEqual(rc, 0); self.assertIn('nxnative-nxremaster-one/scripts/build_ipa_from_nsp.py', out); self.assertNotIn('point recipes', out)


if __name__ == '__main__':
    unittest.main()
