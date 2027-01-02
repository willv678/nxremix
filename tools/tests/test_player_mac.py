"""What a player can reach from the app must work with only what the app brought (tools/bundle_mac.py): its Python with a few packages, and macOS. No compiler, no git, no numpy.

The repository is copied beside a bundle.json, as on a player's Mac. Programs that macOS only has as "install the developer tools" windows are replaced by ones that write their name to a list."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / 'tools')]
TITLES = ('010076F0049A2000', '01007EF00011E000', '010055D009F78000', '0100AA80194B0000', '0100000000010000', '0100F2C0115B6000', '0400FF500E34A001', '0100000000099000')
MISSING = ('git', 'make', 'clang', 'clang++', 'cc', 'swiftc', 'xcodebuild', 'xcode-select', 'brew', 'python3', 'strings', 'nm', 'otool', 'lipo', 'zstd', 'ffmpeg', 'xcrun', 'metal', 'metallib')
# for contributors, with their own environment (docs, textures, measuring, building a release)
NOT_FOR_PLAYERS = {'core.assets', 'core.critic', 'core.shaders', 'tools.ab_shaders', 'tools.bayonetta_speed_test', 'tools.build_site', 'tools.bundle_mac', 'tools.frame_timers', 'tools.import_hero', 'tools.nxr', 'tools.phase6_bringup',
                   'tools.pikmin_textures', 'tools.remake_textures', 'tools.showcase', 'tools.video_showcase', 'tools.psrebuild', 'recipes.fire-emblem-three-houses.scenes'}
FOR_PLAYERS = ('core.assets.byml', 'core.assets.aamp', 'core.assets.rstb', 'core.assets.layout')             # a game's own settings files and menus, changed at every start
IMPORT = '''
import importlib.util, sys
from pathlib import Path
top = Path(sys.argv[1]); sys.path[:0] = [str(top), str(top / 'tools')]; brought = {'lz4', 'capstone', 'fontTools', 'nsz', 'zbic', 'backports', 'zstandard'}      # nsz brings zstandard
class Only:
    """Nothing but Python's own modules, the repository's and the packages the app brings."""
    def find_spec(self, name, path=None, target=None):
        first = name.split('.')[0]
        if first in sys.stdlib_module_names or first in brought or first.startswith('nxr_') or (top / first).is_dir(): return None
        if path is None and any((Path(d) / f'{first}.py').is_file() for d in sys.path if d.startswith(str(top))): return None
        if path is not None and any(str(p).startswith(str(top)) for p in path): return None
        raise ImportError(f'{name} is not in the Python the app brings')
sys.meta_path.insert(0, Only()); bad = 0
for i, f in enumerate(sys.argv[2:]):
    sys.path.insert(0, str(Path(f).parent))
    try:
        if f.startswith(str(top / 'core')): importlib.import_module('.'.join(Path(f).relative_to(top).with_suffix('').parts).removesuffix('.__init__'))
        else: s = importlib.util.spec_from_file_location(f'nxr_{i}', f); m = importlib.util.module_from_spec(s); sys.modules[s.name] = m; s.loader.exec_module(m)
    except Exception as e: bad = 1; print(f'{Path(f).relative_to(top)}: {type(e).__name__}: {e}')
    sys.path.pop(0)
sys.exit(bad)
'''


class PlayersMac(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t = tempfile.mkdtemp(suffix=' with space'); cls.addClassCleanup(shutil.rmtree, t); cls.t = Path(t).resolve(); cls.top = cls.t / 'NXRemaster'; cls.repo = cls.top / 'nx-remix'
        for d in ('core', 'tools', 'recipes'): shutil.copytree(REPO / d, cls.repo / d, ignore=shutil.ignore_patterns('tests', '__pycache__', 'local.json', 'build', '.venv', '*.png', '*.jpg'))
        (cls.top / 'bundle.json').write_text('{"id": "1", "recipes": []}'); (cls.top / 'nxnative/scripts').mkdir(parents=True); (cls.top / 'nxnative/scripts/build_ipa_from_nsp.py').touch()
        (cls.top / 'bin').mkdir(); cls.called = cls.t / 'called'
        for n in MISSING:
            f = cls.top / 'bin' / n; f.write_text(f'#!/bin/sh\necho "{n} $*" >> "{cls.called}"\nexit 1\n'); f.chmod(0o755)
        (cls.t / 'home').mkdir()
        cls.env = {'HOME': str(cls.t / 'home'), 'CFFIXED_USER_HOME': str(cls.t / 'home'), 'TMPDIR': t, 'PATH': f'{cls.top / "bin"}:/usr/bin:/bin:/usr/sbin:/sbin'}

    def setUp(self): self.called.unlink(missing_ok=True)
    def nothing_called(self): self.assertEqual(self.called.read_text() if self.called.exists() else '', '')
    def py(self, *a): return subprocess.run([sys.executable, *map(str, a)], cwd=self.repo, env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL)

    def act(self, **payload):
        r = self.py('tools/launcher.py', '--cli-action', json.dumps(payload)); return json.loads(r.stdout)

    def test_every_module_loads(self):
        files = []
        for f in sorted(self.repo.rglob('*.py')):
            name = '.'.join(f.relative_to(self.repo).with_suffix('').parts)
            if name in FOR_PLAYERS or not any(name == n or name.startswith(n + '.') for n in NOT_FOR_PLAYERS): files.append(f)
        self.assertGreater(len(files), 60)
        r = self.py('-c', IMPORT, self.repo, *files); self.assertEqual(r.stdout + r.stderr, ''); self.nothing_called()

    def test_the_window_opens(self):
        r = self.py('tools/launcher.py', '--dump-state'); self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(len(json.loads(r.stdout)['games']), len(list((self.repo / 'recipes').glob('*/game.json'))))
        r = self.py('tools/nxremix.py', 'setup', '--json'); self.assertEqual({c['id'] for c in json.loads(r.stdout)['checks']}, {'mac', 'macos'})
        for g in (self.repo / 'recipes').glob('*/game.json'): self.assertEqual(self.py('tools/nxremix.py', 'status', '--game', g.parent.name, '--json').returncode, 0)
        self.nothing_called()

    def test_adding_asks_for_nothing(self):
        for t in TITLES:                                                     # the last one has no recipe
            f = self.t / f'Game [{t}].nup'; f.write_bytes(b'')
            r = self.py('tools/nxremix.py', 'import-nsp', f, '--dry-run', '--app-out', self.t / 'Game.app'); self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(str(self.top / 'nxnative/scripts/build_ipa_from_nsp.py'), r.stdout)
        self.assertTrue(self.act(op='import_game', source=str(f), dry_run=True)['ok'])
        self.nothing_called()

    def test_play_uses_the_tools_the_app_brought(self):
        said = self.py('-c', 'import sys, shutil, os; sys.path.insert(0, "tools"); os.environ["PATH"] = "/usr/bin:/bin"; import launcher; launcher.main(["--cli-action", "{}"]); print(shutil.which("xcrun"), os.environ["DM_PREBUILT"], sep="\\n")')
        self.assertEqual(said.stdout.splitlines()[-2:], [str(self.top / 'bin/xcrun'), str(self.top / 'prebuilt')])

    def test_nxnative_is_the_one_beside_it(self):
        said = self.py('-c', 'import sys; sys.path[:0] = [".", "tools"]; import nxremix; from core import nxn; print(nxn.NXN); print(*{nxremix.Game(p.parent.name).cfg["nxnative"] for p in nxremix.REPO.glob("recipes/*/game.json")}, sep="\\n")')
        self.assertEqual(said.stdout.splitlines(), [str(self.top / 'nxnative')] * 2, said.stderr)

    def test_nothing_is_compiled(self):
        r = self.py('-c', '''import sys, json; sys.path[:0] = [".", "tools", "tools/metal_replay"]
import bench, nxremix, setup_mac
from pathlib import Path
setup_mac.add_brew_to_path()
b = Path(sys.argv[1]); (b / "profile/T").mkdir(parents=True); (b / "profile/T/game.tsv").write_text("fps_max\\t60\\n")
nxremix.finish_host({"title_id": "T", "profile": {"fps_max": "120"}, "own_host": {"branch": "x", "file": "dmhost"}}, b, setup_mac.nxnative_dir())
try: bench.binary(b / "replay")
except bench.BenchError as e: print(e)
g = nxremix.Game("bayonetta"); g.cfg["profile"] = {"fps_max": "120"}
try: nxremix.rebuild_host(g)
except nxremix.RemixError as e: print(e)''', self.t / 'build')
        self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(len(r.stdout.splitlines()), 2, r.stdout); self.nothing_called()


class Words(unittest.TestCase):
    def test_no_advice_to_get_xcode(self):
        import launcher, setup_mac
        said = 'the Metal compiler does not run (this macOS does not write compiled shaders to a file: update macOS, or install Xcode): install it with xcodebuild -downloadComponent MetalToolchain'
        with mock.patch.object(setup_mac, 'bundle', return_value={'id': '1'}):
            for t in (launcher.import_problem([said]), launcher.start_problem('Game', RuntimeError(said))): self.assertIn('Update macOS', t); self.assertNotIn('Xcode', t)
        with mock.patch.object(setup_mac, 'bundle', return_value=None): self.assertIn('Xcode', launcher.import_problem([said]))

    def test_the_macos_the_games_need(self):
        import setup_mac
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(setup_mac.min_macos(Path(t)), '26'); f = Path(t) / 'dm/mac/min_os.mk'; f.parent.mkdir(parents=True); f.write_text('# the oldest\nMACOS_MIN := 26.6\n'); self.assertEqual(setup_mac.min_macos(Path(t)), '26.6')
            for have, good in (('26.5.1', False), ('26.6', True), ('27.0', True)):
                with mock.patch.object(setup_mac.platform, 'mac_ver', return_value=(have, ('', '', ''), 'arm64')), mock.patch.object(setup_mac, 'bundle', return_value={'id': '1'}):
                    row = next(r for r in setup_mac.checks(Path(t)) if r['id'] == 'macos'); self.assertEqual((row['ok'], row['name']), (good, 'macOS 26.6 or later'))


if __name__ == '__main__': unittest.main()
