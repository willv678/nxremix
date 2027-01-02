"""Cancel while a game is added: launcher.py, nxremix.py import-nsp and a stand-in for nxnative's build script, as real programs with children."""
import json, os, shutil, signal, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]

# Like nxnative's: its tools run in a session of their own, and it ends them when it is asked to stop. One of them does not listen.
BUILD = """import os, signal, subprocess, sys, time
from pathlib import Path
work, app = Path(sys.argv[sys.argv.index('--work-dir') + 1]), Path(sys.argv[sys.argv.index('-o') + 1])
work.mkdir(parents=True, exist_ok=True); log = open(work / 'pids', 'a'); tries = work / 'tries'
tries.write_text(str(int(tries.read_text() or 0) + 1 if tries.exists() else 1))
if (work / 'finish').exists():
    (app / 'Contents/Resources/dm').mkdir(parents=True); sys.exit(3)
part = app.with_name(app.name + '.partial'); (part / 'Contents').mkdir(parents=True, exist_ok=True); (part / 'Contents/half').write_text('x')
if (work / 'whole').exists(): part.rename(app); app.with_name(app.name + '.key').write_text('k')
tool = subprocess.Popen(['/bin/sh', '-c', 'sleep 300 & echo $! >> "$0"; wait', str(work / 'pids')], start_new_session=True)
deaf = subprocess.Popen([sys.executable, '-c', 'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(1, flush=True); time.sleep(300)'], stdout=subprocess.PIPE)
deaf.stdout.readline()
print(os.getpid(), tool.pid, deaf.pid, sep='\\n', file=log, flush=True)
def end(*_): os.killpg(tool.pid, signal.SIGTERM); tool.wait(); (work / 'ended').write_text('x'); sys.exit(143)
signal.signal(signal.SIGTERM, end)
for n in range(600): print('[02:56:49] [3/8] Mac shaders \u00b7 compiling: 50%', flush=True); time.sleep(0.5)
"""


def alive(pid):
    said = subprocess.run(['ps', '-o', 'stat=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(said) and not said.startswith('Z')


class Cancel(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.tmp = Path(t.name).resolve()
        self.repo = self.tmp / 'nx-remix'                                    # a copy: /Applications in it is a folder of this test
        shutil.copytree(REPO, self.repo, ignore=shutil.ignore_patterns('.git', 'build', 'app', '__pycache__', 'local.json', 'docs'))
        f = self.repo / 'tools/setup_mac.py'; self.apps = self.tmp / 'Apps'; self.apps.mkdir(); place = "def apps_folder(shared: Path = Path('/Applications'))"
        self.assertIn(place, f.read_text())                                  # else the test would write to the real one
        f.write_text(f.read_text().replace(place, f'def apps_folder(shared: Path = Path({str(self.apps)!r}))'))
        (self.tmp / 'nxnative/scripts').mkdir(parents=True); (self.tmp / 'nxnative/scripts/build_ipa_from_nsp.py').write_text(BUILD)
        self.src = self.tmp / 'Some Game.nup'; self.src.write_bytes(b'nup')
        self.build = self.tmp / 'home/games/some-game-nxnative/build'; self.build.mkdir(parents=True)
        self.app = self.apps / 'Some Game.app'

    def add(self):
        env = {**os.environ, 'HOME': str(self.tmp / 'home'), 'NXNATIVE': str(self.tmp / 'nxnative')}
        return subprocess.Popen([sys.executable, 'tools/launcher.py', '--cli-action', json.dumps({'op': 'import_game', 'source': str(self.src)})], cwd=self.repo, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def wait_for(self, what):
        end = time.monotonic() + 60
        while not what():
            if time.monotonic() > end: self.fail('nothing happened')
            time.sleep(0.05)

    def pids(self): return [int(p) for p in (self.build / 'pids').read_text().split()] if (self.build / 'pids').is_file() else []

    def cancel(self, sig=signal.SIGTERM):
        p = self.add(); self.addCleanup(lambda: p.poll() is None and p.kill())
        have = len(self.pids()); self.wait_for(lambda: len(self.pids()) == have + 4)
        mine = self.pids()[have:]; self.assertTrue(all(map(alive, mine)))
        p.send_signal(sig); out, err = p.communicate(timeout=90)
        return mine, out, err

    def test_cancel_ends_everything_and_leaves_no_app(self):
        for n in (1, 2):                                                     # the same game can be added again, and cancelled again
            mine, out, err = self.cancel()
            self.assertEqual(json.loads(out), {'ok': False, 'cancelled': True}, err)
            self.assertIn('Step 3 of 8', err)
            self.assertEqual([p for p in mine if alive(p)], [])
            self.assertTrue((self.build / 'ended').is_file()); (self.build / 'ended').unlink()       # the build script tidied up itself, it was not killed
            self.assertEqual(list(self.apps.iterdir()), [])
            self.assertEqual((self.build / 'tries').read_text(), str(n))
        self.src = self.src.rename(self.tmp / 'home' / self.src.name)        # moved since
        (self.build / 'finish').write_text('')
        out, _ = self.add().communicate(timeout=60)
        self.assertEqual(((self.build / 'tries').read_text(), json.loads(out)['ok']), ('3', False)); self.assertTrue(self.app.is_dir())

    def test_an_app_this_import_made_goes_and_an_older_one_stays(self):
        (self.build / 'whole').write_text('')
        self.cancel(); self.assertEqual(list(self.apps.iterdir()), [])
        (self.build / 'whole').unlink(); (self.app / 'mine').mkdir(parents=True)
        self.cancel(); self.assertEqual([p.name for p in self.apps.rglob('*')], ['Some Game.app', 'mine'])

    def test_the_apps_end_stops_it_too(self):
        """Force Quit: nobody reads the progress any more."""
        p = self.add(); self.wait_for(lambda: len(self.pids()) == 4)
        p.stdout.close(); p.stderr.close(); p.wait(timeout=90)
        self.assertEqual([x for x in self.pids() if alive(x)], []); self.assertEqual(list(self.apps.iterdir()), [])


class Tidy(unittest.TestCase):
    def test_an_app_that_was_being_replaced_comes_back(self):
        sys.path[:0] = [str(REPO / 'tools'), str(REPO)]
        import nxremix
        for name in ('X.app', '.nxnative-X.app'):                      # what older and newer versions of nxnative call it
          with tempfile.TemporaryDirectory() as t:
            app = Path(t) / 'X.app'; (Path(t) / f'{name}.old/mine').mkdir(parents=True); (Path(t) / f'{name}.partial').mkdir()
            nxremix.tidy(app, True); self.assertEqual([p.name for p in Path(t).rglob('*')], ['X.app', 'mine'])


class MadeReady(unittest.TestCase):
    """After a game was added, what the first Play would prepare is made at once. Whatever happens there, the game stays added."""
    def act(self, ready):
        sys.path.insert(0, str(REPO / 'tools')); import launcher
        src = tempfile.NamedTemporaryFile(suffix='.nsp'); self.addCleanup(src.close); g = mock.Mock(); g.prepare_pipelines.side_effect = ready
        with (mock.patch.object(launcher.setup_mac, 'recipe_for', return_value=('a-game', {'title_id': 'x'})), mock.patch.object(launcher.setup_mac, 'without_update', return_value=False),
              mock.patch.object(launcher.nxremix, 'Game', return_value=g), mock.patch.object(launcher.player_app, 'target', return_value=None), mock.patch.object(launcher, 'running_pid', return_value=None),
              mock.patch.object(launcher, '_import_with_progress', return_value=None), mock.patch.object(launcher, 'load_profiles', return_value=('Recommended', {'Recommended': {}})),
              mock.patch.object(launcher, '_apply_and_maybe_launch') as apply):
            g.name = 'a-game'; said = []; out = launcher.run_cli_action({'op': 'import_game', 'source': src.name}, lambda text, done=None: said.append((text, done)))
        self.assertFalse(apply.call_args.kwargs['launch_after']); return out, said

    def test_ready_cancelled_or_failed(self):
        out, said = self.act(lambda say: say(0.5)); import stoppable       # its folder is on the path now
        self.assertEqual(out, {'ok': True, 'message': 'Game added.'}); self.assertEqual(said[-1][1], 0.5)
        for wrong in (stoppable.Stopped, OSError('no')): self.assertEqual(self.act(wrong)[0], {'ok': True, 'message': 'Game added.'})


if __name__ == '__main__': unittest.main()
