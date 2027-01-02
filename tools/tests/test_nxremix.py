"""Offline tests for tools/nxremix.py. No game, no host, nothing started.

    python3 -m unittest discover -s tools/tests

The app is a stand-in built in a temporary folder: a blank image of the binary's size with the
recipe's stock words planted at its sites, an empty font folder and a placeholder shader image.
The recipe is the real one (recipes/fire-emblem-three-houses), so its game.json, its resolution
profile and its shadow table are what is exercised. Shader patching and building are replaced by
recording stand-ins (they need the game's build and the Metal compiler; core/tests covers them).
Process start is replaced too: a test that reaches subprocess.Popen without asking for it fails.
"""
import argparse, contextlib, dataclasses, io, json, os, shutil, struct, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / 'tools'), str(REPO)]
import nxremix                                                   # noqa: E402
import nxr                                                       # noqa: E402
from core.res_scaler.asm import digest                           # noqa: E402
from core.res_scaler import patcher as res_patcher               # noqa: E402
from core.res_scaler.tiers import NAMED                          # noqa: E402
from core.shader_patcher import verify_sets                       # noqa: E402

GAME = 'fire-emblem-three-houses'
RECIPE = REPO / 'recipes' / GAME
CFG = json.loads((RECIPE / 'game.json').read_text())


def _load_for_zeros(path, _load=nxremix.load_module):
    """A recipe's module; its `code` sites expect the zeros of the made-up game file here, since the game's own bytes are not in this repository."""
    m = _load(path)
    if any(s.kind == 'code' for s in getattr(getattr(m, 'PROFILE', None), 'sites', ())):
        m.PROFILE = dataclasses.replace(m.PROFILE, sites=tuple(dataclasses.replace(s, stock=digest(bytes(s.width))) if s.kind == 'code' else s for s in m.PROFILE.sites))
    return m


nxremix.load_module = _load_for_zeros
PROFILE = nxremix.load_module(RECIPE / CFG['res_profile']).PROFILE
SHADOW = nxremix.load_module(RECIPE / CFG['shadows']['module'])
REAL_USE = nxremix.use_existing
REAL_POPEN = nxremix.subprocess.Popen                                   # the tests below forbid it
POOL_MB = {'1080p': None, '1152p': 3840, '1440p': 4096, '1800p': 6144, '4k': 6144}     # python3 -m core.res_scaler --tiers


def stock_image() -> bytearray:
    data = bytearray(PROFILE.file_size)
    for s in PROFILE.sites:
        if s.kind != 'code': struct.pack_into('<Q' if s.width == 8 else '<I', data, s.offset, s.stock)
    for off, (_, stock, _) in SHADOW.GROUPS[CFG['shadows']['group']].items(): data[off:off + len(stock) // 2] = bytes.fromhex(stock)
    return data


def make_app(root: Path) -> Path:
    app = root / 'Game.app'
    res = app / 'Contents/Resources'
    (res / 'dm/font').mkdir(parents=True); (res / 'msl').mkdir(); (app / 'Contents/MacOS').mkdir()
    (res / 'dm' / CFG['binary']).write_bytes(stock_image())
    (res / 'dm/shader_map.tsv').write_text('package\tindex\tstage\tkey\tsource\n')
    (res / 'msl' / f'b-{CFG["chain"]}.img').write_bytes(b'stock shader image')
    (app / 'Contents/MacOS/dmhost').write_text('#!/bin/sh\n')
    return app


def res_sizes(size): return size if isinstance(size, tuple) else (size,)



class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app_tmp = tempfile.TemporaryDirectory()
        cls.app = make_app(Path(cls._app_tmp.name))
        cls.stock = (cls.app / 'Contents/Resources/dm' / CFG['binary']).read_bytes()

    @classmethod
    def tearDownClass(cls): cls._app_tmp.cleanup()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(); self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.work = self.tmp / 'work'
        self.host = self.tmp / 'hooks/dmhost'; self.host.parent.mkdir(); self.host.write_text('#!/bin/sh\n')
        p = mock.patch.object(nxremix.subprocess, 'Popen', side_effect=AssertionError('a process was started')); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(nxremix.subprocess, 'run', side_effect=AssertionError('a tool was run')); p.start(); self.addCleanup(p.stop)

    def game(self, **kw):
        g = nxremix.Game(GAME, **{'work': self.work, 'app': self.app, 'host': self.host, **kw})
        g.patched, g.built = [], []

        def patch(ids, out):
            g.patched.append(list(ids))
            texts = {f'{i:016x}': f'// patched with {", ".join(ids)}\n' for i in range(1, 1 + 2 * len(ids))}
            for k, t in texts.items(): (out / f'{k}_b.metal').write_text(t)
            return texts

        def build(key, msl, out):
            g.built.append(key); (out / f'{key}_b.metallib').write_bytes(b'lib:' + msl.read_bytes())
        g.patch_shaders, g.build_shader = patch, build
        return g

    def cli(self, *args, expect=0):
        """Run the command line → its stdout. The stand-in app, work folder and host are passed for it."""
        argv = [*args, '--game', GAME, '--work', str(self.work), '--app', str(self.app), '--host', str(self.host)]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err): rc = nxremix.main(argv)
        self.assertEqual(rc, expect, out.getvalue() + err.getvalue())
        return out.getvalue() + err.getvalue()

    def tree(self, root=None):
        root = root or self.tmp
        return sorted(str(p.relative_to(root)) for p in root.rglob('*'))


class Binary(Case):
    def test_apply_is_idempotent_and_keeps_the_stock_file_once(self):
        g = self.game()
        self.assertEqual(g.apply_binary('4k', 2048), 30)             # 25 words of res + pools + output + ui2d, 5 of the shadow group
        first = g.binary.read_bytes()
        self.assertNotEqual(first, self.stock)
        self.assertEqual(g.backup.read_bytes(), self.stock)          # kept from the app's file, before the first write
        kept = (g.backup.stat().st_mtime_ns, g.backup.stat().st_ino)
        self.assertEqual(g.apply_binary('4k', 2048), 0)              # the same again: nothing to write
        self.assertEqual(g.binary.read_bytes(), first)
        self.assertEqual((g.backup.stat().st_mtime_ns, g.backup.stat().st_ino), kept)   # never written again, even with a patched copy beside it
        self.assertEqual(g.backup.read_bytes(), self.stock)
        self.assertEqual((self.app / 'Contents/Resources/dm' / CFG['binary']).read_bytes(), self.stock)   # the app is only read
        self.assertEqual(g.state()['stock_sha256'], nxremix.sha256(g.backup))

    def test_a_game_added_again_replaces_the_copy_of_its_code(self):
        app = make_app(self.tmp); own = app / 'Contents/Resources/dm' / CFG['binary']
        g = self.game(app=app); g.apply_binary('4k', 2048); first = g.binary.read_bytes()
        g.apply_binary('4k', 2048); self.assertEqual(g.binary.read_bytes(), first)                  # the same app: the copy stays
        for known in (True, False):                                                                 # also for a copy from before the app's code was written down
            new = bytearray(own.read_bytes()); new[-1] ^= 1; own.write_bytes(new)
            if not known: g.save_state(app_sha256=None); os.utime(own, (own.stat().st_atime, g.backup.stat().st_mtime + 5))
            g.apply_binary('4k', 2048)
            self.assertEqual(g.backup.read_bytes(), bytes(new)); self.assertEqual(g.binary.read_bytes()[-1], new[-1])
            self.assertEqual(g.binary.read_bytes()[:-1], first[:-1])                                # and the settings are in the new one

    def test_a_copy_an_older_recipe_made_is_made_again(self):
        g = self.game(); g.apply_binary('4k', 2048); want = g.binary.read_bytes()
        self.assertFalse(g.outdated()['binary'])
        old = bytearray(want); off = next(iter(g.shadow_mod.GROUPS['shadow'])); old[off:off + 4] = b'\x01\x02\x03\x04'
        g.binary.write_bytes(old); g.save_state(binary_mark='older')
        self.assertTrue(g.outdated()['binary']); self.assertTrue(g.binary_state()['problems'])
        g.apply_binary('4k', 2048)
        self.assertEqual(g.binary.read_bytes(), want); self.assertFalse(g.outdated()['binary'])

    def test_a_game_built_before_the_host_learned_something_is_rewritten_once(self):
        g = self.game(); bid = 'ab' * 16
        src = self.tmp / 'build/extract/v1/ExeFS/main'; src.parent.mkdir(parents=True); src.write_bytes(b'NSO0' + bytes(0x3c) + bytes.fromhex(bid) + bytes(16))
        g.build, g.cfg = self.tmp / 'build', {**g.cfg, 'needs_cut': 'the new rule', 'extract': 'extract', 'build_id': bid, 'nxnative': str(self.tmp)}
        g.apply_binary('4k'); cuts = g.clone / 'main.cuts.tsv'
        self.assertFalse(g.code_outdated())                          # no table to tell from: left alone
        cuts.write_text('0x10\tan old rule\n'); self.assertTrue(g.outdated()['code'])

        def rewriter(cmd, **kw):
            out = Path(cmd[3]); (out / CFG['binary']).write_bytes(self.stock); (out / 'main.cuts.tsv').write_text('0x10\tthe new rule\n')
            return mock.Mock(returncode=0, stdout='')
        with mock.patch.object(nxremix.subprocess, 'run', side_effect=rewriter): self.assertTrue(g.update_code())
        self.assertFalse(g.code_outdated()); self.assertEqual(g.binary.read_bytes(), self.stock); self.assertFalse((g.cli / 'rewrite').exists())
        cuts.write_text('0x10\tan old rule\n'); before = g.binary.read_bytes()
        with mock.patch.object(nxremix.subprocess, 'run', return_value=mock.Mock(returncode=1, stdout='no such rule')):
            with self.assertRaisesRegex(nxremix.RemixError, 'no such rule'): g.update_code()
        self.assertEqual(g.binary.read_bytes(), before)
        src.unlink(); self.assertFalse(g.update_code())              # the build was cleaned up: the game stays as it is

    def test_a_recipe_puts_its_own_numbers_in_the_profile(self):
        self.assertEqual(nxremix.host_profile.merge('a\t1\nfps_max\t60\nb\t2\n', {'fps_max': '120', 'c': '3'}), 'a\t1\nfps_max\t120\nb\t2\nc\t3\n')

    def test_a_look_an_older_recipe_made_is_out_of_date(self):
        g = self.game(); name = next(n for n, ids in g.sets.items() if ids)
        g.apply_shaders(name); self.assertFalse(g.outdated()['shaders'])
        g.save_state(shader_mark='older'); self.assertTrue(g.outdated()['shaders'])

    def test_every_tier_reads_back_and_matches_a_fresh_apply(self):
        fresh = {}
        for res in nxremix.RES_CHOICES:
            g = self.game(work=self.tmp / f'w-{res}')
            g.apply_binary(res)
            b = g.binary_state()
            self.assertEqual((b['res'], b['app_pool_mb'], b['shadows'], b['problems']), (NAMED[res], POOL_MB[res], 1024, []), res)
            fresh[res] = g.binary.read_bytes()
        self.assertEqual(fresh['1080p'], self.stock)
        g = self.game()
        for res in ('4k', '1440p', '1800p', '4k', '1080p'):          # walking between tiers lands on the same bytes as going there from stock
            g.apply_binary(res)
            self.assertEqual(g.binary.read_bytes(), fresh[res], res)

    def test_shadow_sizes_are_independent_of_the_render_size(self):
        g = self.game()
        g.apply_binary('1440p', 4096)
        self.assertEqual((g.binary_state()['res'], g.binary_state()['shadows']), ((2560, 1440), 4096))
        self.assertEqual(g.apply_binary(shadows=2048), 5)
        self.assertEqual((g.binary_state()['res'], g.binary_state()['shadows']), ((2560, 1440), 2048))
        self.assertEqual(g.apply_binary(shadows=1024), 5); self.assertEqual(g.apply_binary(shadows=1024), 0)
        self.assertEqual(g.apply_binary('1080p'), 25)
        self.assertEqual(g.binary.read_bytes(), self.stock)

    def test_unknown_bytes_change_nothing(self):
        g = self.game(); g.ensure_clone()
        data = bytearray(g.binary.read_bytes()); struct.pack_into('<I', data, PROFILE.sites[0].offset, 0x12345678); g.binary.write_bytes(data)
        with self.assertRaises(nxremix.RemixError) as e: g.apply_binary('4k', 2048)
        self.assertIn('unknown bytes', str(e.exception))
        self.assertEqual(g.binary.read_bytes(), bytes(data))        # all or nothing: the shadow words were not written either
        self.assertTrue(g.binary_state()['problems'])
        with self.assertRaises(nxremix.RemixError): self.game().apply_binary(shadows=512)

    def test_revert_is_byte_exact_and_idempotent(self):
        g = self.game()
        self.assertFalse(g.revert_binary())                          # nothing applied yet: nothing to do, nothing created
        self.assertFalse(g.cli.exists())
        g.apply_binary('1800p', 4096)
        self.assertTrue(g.revert_binary())
        self.assertEqual(g.binary.read_bytes(), self.stock)
        self.assertFalse(g.revert_binary())
        self.assertEqual(g.binary_state()['res'], (1920, 1080))
        g.apply_binary('4k')
        g.backup.write_bytes(b'not the stock file')                  # a kept copy that changed is not trusted
        with self.assertRaises(nxremix.RemixError): g.revert_binary()

    def test_dry_run_plans_without_writing(self):
        g = self.game()
        self.assertEqual(g.apply_binary('4k', 2048, dry_run=True), 30)
        self.assertFalse(self.work.exists())                         # no copy, no backup, no state
        g.apply_binary('1440p')
        before = self.tree(self.work), g.binary.read_bytes()
        self.assertEqual(g.apply_binary('4k', 4096, dry_run=True), 23)   # 18 size-dependent words (the 7 of ui2d are the same at every size) + 5 shadow words
        self.assertEqual((self.tree(self.work), g.binary.read_bytes()), before)

    def test_write_targets_are_guarded(self):
        g = self.game()
        for bad in (self.app / 'Contents/Resources/dm/x', REPO / 'out/x', nxremix.REAL_DATA / '0100/save', g.build / 'shader/x'):
            with self.assertRaises(nxremix.RemixError): g.guard(bad)
        self.assertEqual(g.guard(self.work / 'cli/dm'), (self.work / 'cli/dm').resolve())
        with self.assertRaises(nxremix.RemixError): self.game(work=REPO / 'scratch-work').apply_binary('4k')
        self.assertFalse((REPO / 'scratch-work').exists())


class Shaders(Case):
    def test_sets_patch_build_and_rebuild_only_what_changed(self):
        g = self.game()
        r = g.apply_shaders('phase1')
        self.assertEqual(g.patched, [['agx_hdr', 'gtao', 'char_npr']])
        self.assertEqual((r['shaders'], r['built'], len(g.built)), (6, 6, 6))
        lib = g.msl_dir('phase1') / f'b-{CFG["chain"]}'
        self.assertEqual(len(list(lib.glob('*_b.metallib'))), 6)
        img = g.msl_dir('phase1') / f'b-{CFG["chain"]}.img'
        self.assertTrue(img.is_symlink()); self.assertEqual(img.read_bytes(), b'stock shader image')    # the rest comes from the stock image
        self.assertEqual(g.state()['shaders'], 'phase1')
        self.assertEqual(g.apply_shaders('phase1')['built'], 0)      # same source: nothing rebuilt
        self.assertEqual(len(g.built), 6)
        (lib / f'{1:016x}_b.metallib').unlink()                      # a missing library is built again
        self.assertEqual(g.apply_shaders('phase1')['built'], 1)
        r = g.apply_shaders('agx')                                   # another set has its own folder
        self.assertEqual((g.patched[-1], r['shaders'], g.state()['shaders']), (['agx_hdr'], 2, 'agx'))
        self.assertTrue((g.msl_dir('phase1') / f'b-{CFG["chain"]}').is_dir())
        with self.assertRaises(nxremix.RemixError): g.apply_shaders('nope')

    def test_parallax_viewport_follows_the_render_size(self):
        """env_pbr rebuilds the parallax view ray from gl_FragCoord, so its viewport is the binary's render size: the set
        records what it was built for, and a later --res without rebuilding the set is a problem for run."""
        g = self.game()
        self.assertEqual(self.env_pbr(g.patches_for_viewport())['params']['viewport'], [1920, 1080])   # the stock binary
        g.apply_binary('4k'); g.apply_shaders('phase2')
        self.assertEqual(g.set_viewport('phase2'), (3840, 2160))
        self.assertEqual(self.env_pbr(g.patches)['params']['viewport'], [3840, 2160])                 # the recipe itself is untouched
        self.assertFalse([p for p in g.run_plan()['problems'] if 'G-buffer' in p])
        g.apply_binary('1440p')
        self.assertEqual(self.env_pbr(g.patches_for_viewport())['params']['viewport'], [2560, 1440])
        self.assertTrue([p for p in g.run_plan()['problems'] if 'built for a 3840x2160 G-buffer' in p])
        g.apply_shaders('phase2')
        self.assertEqual(g.set_viewport('phase2'), (2560, 1440))
        g.apply_shaders('phase1'); self.assertIsNone(g.set_viewport('phase1'))                       # no parallax in the set

    @staticmethod
    def env_pbr(patches): return next(p for p in patches['patches'] if p['id'] == 'env_pbr')

    def test_a_shader_dropped_from_the_set_goes_back_to_stock(self):
        g = self.game(); g.apply_shaders('phase1')
        patch = g.patch_shaders
        g.patch_shaders = lambda ids, out: dict(list(patch(ids, out).items())[:4])
        g.apply_shaders('phase1')
        lib = g.msl_dir('phase1') / f'b-{CFG["chain"]}'
        self.assertEqual(sorted(p.name[:16] for p in lib.glob('*_b.metallib')), [f'{i:016x}' for i in range(1, 5)])

    def test_a_grass_set_writes_its_grass_tsv(self):
        """The host gives shells to any draw that binds a tagged texture unless grass.tsv names the shaders that call nxr_grass:
        apply writes the file beside the set's libraries, with the recipe's tagged hashes, its values and one fs row a hooked shader."""
        g = self.game(); patch = g.patch_shaders

        def with_hooks(ids, out):
            texts = patch(ids, out); g.grass_keys = sorted(texts)[:3]; return texts
        g.patch_shaders = with_hooks
        g.apply_shaders('phase3g')
        f = g.set_dir('phase3g') / 'grass.tsv'
        rows = [l.split() for l in f.read_text().splitlines() if l and not l.startswith('#')]
        self.assertEqual([r[1] for r in rows if r[0] == 'fs'], [f'{i:016x}' for i in (1, 2, 3)])
        hashes = [r[0] for r in rows if len(r) == 1]
        self.assertEqual(hashes, g.grass_hashes()); self.assertIn('f9e6564ad942d504', hashes); self.assertGreaterEqual(len(hashes), 4)
        self.assertTrue(all(len(h) == 16 for h in hashes))
        self.assertEqual({r[0]: r[1] for r in rows if len(r) == 2 and r[0] != 'fs'}, {k: str(v) for k, v in g.cfg['grass']['params'].items()})
        self.assertIn('stand', g.cfg['grass']['params'])
        g.patch_shaders = patch; g.apply_shaders('phase3g')                               # no shader took the hook: no file, so no run with shells on every shader
        self.assertFalse(f.exists())
        g.apply_shaders('phase3'); self.assertFalse((g.set_dir('phase3') / 'grass.tsv').exists())

    def test_stock_and_dry_run_touch_nothing(self):
        g = self.game()
        self.assertEqual(g.apply_shaders('phase2', dry_run=True)['patches'], ['agx_hdr', 'gtao', 'char_npr', 'env_pbr'])
        self.assertEqual((g.patched, g.built, self.work.exists()), ([], [], False))
        self.assertEqual(g.msl_dir(), self.app / 'Contents/Resources/msl')
        g.apply_shaders('stock')
        self.assertEqual((g.patched, g.built, g.state()['shaders']), ([], [], 'stock'))

    def test_recipe_sets_name_real_patches(self):
        ids = {p['id'] for p in json.loads((RECIPE / CFG['shaders']['patches']).read_text())['patches']}
        for name, members in CFG['shaders']['sets'].items(): self.assertLessEqual(set(members), ids, name)
        self.assertEqual(list(CFG['shaders']['sets']), ['stock', 'agx', 'phase1', 'phase2', 'phase3', 'phase3g', 'phase3lite', 'phase3nopom', 'phase3_1440p', 'phase3mid', 'phase3_1800p', 'phase4', 'phase4_1440p', 'phase5', 'phase5_1440p', 'phase5g', 'phase5_1800p', 'phase5h',
                          'phase6', 'phase6_1800p', 'phase6_1440p', 'phase6g', 'phase6h', 'phase6_gi', 'phase6_ng', 'phase6_water',
                          'phase6_fast', 'phase6_fast_1440p', 'phase6g_fast', 'phase6_nopcss', 'phase6_live', 'phase6_fast_water', 'phase7_1440p', 'phase7_showcase'])
        g = self.game()
        self.assertEqual((g.needs_hooks('stock'), g.needs_hooks('agx'), g.needs_hooks('phase1'), g.needs_hooks('phase2')),
                         ([], [], ['gtao'], ['gtao', 'env_pbr']))


class Run(Case):
    def plan(self, g=None, **kw): return (g or self.game()).run_plan(**kw)

    def test_the_recipes_pipelines_join_the_players_own(self):
        g = self.game(); mine = g.pipelines('phase5') / 'pso_user.tsv'; mine.parent.mkdir(parents=True); mine.write_text('S\tmine_b\t1\n')
        want = len((RECIPE / 'pipelines.tsv').read_text().splitlines())
        self.assertEqual(g.learn_pipelines('phase5'), want); self.assertEqual(mine.read_text().splitlines()[0], 'S\tmine_b\t1')
        self.assertEqual(g.learn_pipelines('phase5'), 0); self.assertEqual(len(mine.read_text().splitlines()), want + 1)

    def test_16_10_and_back(self):
        g = self.game(); g.apply_binary('1080p', 2048, tall=True)
        b = g.binary_state(); self.assertEqual((b['res'], b['problems'], b['groups']['shape']), ((1920, 1200), [], 'patched'))
        self.assertEqual(b['app_pool_mb'], 6144)
        env = g.run_plan('t')['env']; self.assertEqual(env['DM_SCREEN_ASPECT'], '1.6')
        g.apply_binary(None, 2048); self.assertEqual(g.binary_state()['res'], (1920, 1200))                       # something else changed: the shape stays
        g.apply_binary('1440p', 2048); self.assertEqual(g.binary_state()['res'], (2560, 1600))
        g.apply_binary('1440p', 2048, tall=False)
        b = g.binary_state(); self.assertEqual((b['res'], b['problems'], b['groups']['shape']), ((2560, 1440), [], 'stock'))
        self.assertNotIn('DM_SCREEN_ASPECT', g.run_plan('t')['env'])
        g.apply_binary('1080p', 1024); self.assertEqual(g.binary.read_bytes(), self.stock)

    def test_the_camera_angle_follows_the_shape(self):
        g = self.game(); wide, tall = g.patches_for_viewport((1920, 1080)), g.patches_for_viewport((1920, 1200))
        at = lambda doc, pid: next(p for p in doc['patches'] if p['id'] == pid)['defines']
        self.assertEqual(at(wide, 'env_pbr_hex')['NXR_POM_TAN_HALF_FOV_Y'], '0.36397')
        self.assertAlmostEqual(float(at(tall, 'env_pbr_hex')['NXR_POM_TAN_HALF_FOV_Y']), 0.36397 / 0.9, 4)
        self.assertAlmostEqual(float(at(tall, 'ssgi_bounce_half')['NXR_SSGI_TAN_HALF_FOV_Y']), 0.36397 / 0.9, 4)      # a module's own default

    def test_dry_run_across_resolution_tiers(self):
        """The pool the host is started with follows the bytes in the binary, tier by tier; the recipe's switches are always there."""
        for res in nxremix.RES_CHOICES:
            self.cli('apply', '--res', res)
            before = self.tree()
            out = self.cli('run', '--dry-run')
            self.assertEqual(self.tree(), before, res)                                   # no run folder, no file
            p = self.plan()
            self.assertEqual(p['cmd'], [str(self.host), str(self.work / 'cli/dm')])
            self.assertEqual(p['env'].get('DM_APP_POOL_MB'), None if POOL_MB[res] is None else str(POOL_MB[res]), res)
            self.assertEqual((p['env']['DM_NVN_ANISO'], p['env']['DM_EXPOSE_SCENE_DEPTH'], p['problems']), ('16', '1', []))
            self.assertIn('dry run: nothing started, nothing written', out)
            self.assertIn(f'cmd  {self.host} {self.work / "cli/dm"}', out)
            for k, v in p['env'].items(): self.assertIn(f' {k}={v}\n', out)             # the printed environment is the whole one
            (self.assertNotIn if POOL_MB[res] is None else self.assertIn)('DM_APP_POOL_MB=', out)
            (self.assertIn if POOL_MB[res] is None else self.assertNotIn)('stock render size: DM_APP_POOL_MB not set', out)
        self.assertFalse((self.work / 'runs').exists())

    def test_pool_follows_the_bytes_not_the_state_file(self):
        g = self.game(); g.apply_binary('4k')
        res_patcher.patch_file(PROFILE, g.binary, res_patcher.target_for(PROFILE, 2560, 1440), PROFILE.default_groups)   # changed behind the tool's back
        self.assertEqual(self.plan(g)['env']['DM_APP_POOL_MB'], '4096')
        res_patcher.patch_file(PROFILE, g.binary, None, ('pools',))                      # render size without its pools
        p = self.plan(g)
        self.assertTrue(any('pools' in x for x in p['problems']), p['problems'])
        self.cli('run', '--dry-run', expect=1)

    def test_before_any_apply_it_is_the_stock_game(self):
        p = self.plan()
        self.assertEqual(p['cmd'], [str(self.host), str(self.app / 'Contents/Resources/dm')])
        self.assertEqual(p['env']['DM_MSL_DIR'], str(self.app / 'Contents/Resources/msl'))
        self.assertNotIn('DM_APP_POOL_MB', p['env']); self.assertNotIn('DM_TEX_OVERRIDE_DIR', p['env'])
        self.assertEqual(p['problems'], []); self.assertFalse(self.work.exists())

    def test_missing_cache_falls_back(self):
        g = self.game()
        p = self.plan(g)
        self.assertNotIn('DM_TEX_OVERRIDE_DIR', p['env'])
        self.assertTrue(any('no texture cache' in n and 'DM_TEX_OVERRIDE_DIR not set' in n for n in p['notes']))
        self.assertEqual(p['problems'], [])                                             # a missing cache is not an error
        g.cache.mkdir(parents=True)                                                     # an empty folder is still no cache
        (g.cache / 'cache_manifest.json').write_text('{}'); (g.cache / 'notes.txt').write_text('x')
        self.assertNotIn('DM_TEX_OVERRIDE_DIR', self.plan(g)['env'])
        self.assertEqual(g.cache_state()['exists'], False)
        (g.cache / '0123456789abcdef_albedo.ktx2').write_bytes(b'k'); (g.cache / '0123456789abcdef_normal.ktx2').write_bytes(b'k')
        p = self.plan(g)
        self.assertEqual(p['env']['DM_TEX_OVERRIDE_DIR'], str(g.cache))
        self.assertEqual(g.cache_state()['files'], {'albedo': 1, 'normal': 1, 'rough': 0})
        self.assertFalse(any('no texture cache' in n for n in p['notes']))
        other = self.tmp / 'elsewhere'; other.mkdir(); (other / 'fedcba9876543210_rough.ktx2').write_bytes(b'k')
        self.assertEqual(self.plan(self.game(cache=other))['env']['DM_TEX_OVERRIDE_DIR'], str(other))    # --cache
        self.assertNotIn('DM_TEX_OVERRIDE_DIR', self.plan(self.game(cache=self.tmp / 'missing'))['env'])

    def test_experimental_grass_needs_the_sets_file_and_a_cache(self):
        g = self.game(); patch = g.patch_shaders
        g.apply_shaders('phase3')
        self.assertTrue(any('has no grass hook' in p for p in self.plan(g, grass=True)['problems']))
        g.apply_shaders('phase3g')                                                      # the stand-in patcher hooks no shader: no grass.tsv
        probs = self.plan(g, grass=True)['problems']
        self.assertTrue(any('grass.tsv' in p for p in probs)); self.assertTrue(any('no texture cache' in p for p in probs))
        self.assertNotIn('DM_SHELL_GRASS', self.plan(g)['env'])

        def with_hooks(ids, out):
            texts = patch(ids, out); g.grass_keys = sorted(texts)[:2]; return texts
        g.patch_shaders = with_hooks; g.apply_shaders('phase3g')
        g.cache.mkdir(parents=True); (g.cache / '0123456789abcdef_albedo.ktx2').write_bytes(b'k'); (g.cache / 'grass.tsv').write_text('an older file\n')
        p = self.plan(g, grass=True)
        self.assertEqual((p['problems'], p['env']['DM_SHELL_GRASS'], p['env']['DM_TEX_OVERRIDE_DIR']), ([], '1', str(g.cache)))
        self.assertEqual((g.cache / 'grass.tsv').read_text(), 'an older file\n')         # a plan reads only
        (self.work / 'seed/save').mkdir(parents=True)
        with mock.patch.object(nxremix.subprocess, 'Popen', lambda cmd, **kw: argparse.Namespace(pid=4194002)): g.run(grass=True)
        self.assertEqual((g.cache / 'grass.tsv').read_text(), (g.set_dir('phase3g') / 'grass.tsv').read_text())
        self.assertIn(f'fs {1:016x}\n', (g.cache / 'grass.tsv').read_text())

    def test_shader_set_picks_the_library_folder(self):
        g = self.game(); g.apply_shaders('phase1')
        self.assertEqual(self.plan(g)['env']['DM_MSL_DIR'], str(self.work / 'cli/shaders/phase1/msl'))
        import shutil
        shutil.rmtree(g.msl_dir('phase1') / f'b-{CFG["chain"]}')                      # the set is active but its libraries are gone
        self.assertTrue(any('phase1' in x and 'apply --shaders' in x for x in self.plan(g)['problems']))
        g.save_state(shaders='stock')
        self.assertEqual(self.plan(g)['env']['DM_MSL_DIR'], str(self.app / 'Contents/Resources/msl'))

    def test_host_fallback_only_for_a_stock_setup(self):
        gone = self.tmp / 'nowhere/dmhost'
        p = self.plan(self.game(host=gone))
        self.assertEqual((p['cmd'][0], p['problems']), (str(self.app / 'Contents/MacOS/dmhost'), []))   # stock everything: the app's own host will do
        g = self.game(host=gone); g.apply_binary('4k')
        self.assertTrue(any('not found' in x for x in self.plan(g)['problems']))        # DM_APP_POOL_MB needs the hooks host
        g = self.game(host=gone, work=self.tmp / 'w2'); g.apply_shaders('phase1')
        self.assertTrue(any('gtao' in x for x in self.plan(g)['problems']))             # so does a shader that declares the hook slots

    def test_environment_matches_nxr_start(self):
        """nxr.py start is the launcher the live runs used. With the same options, every variable it sets is set here to the
        same value (this tool adds the recipe's switches and the pool on top)."""
        g = self.game(); g.apply_binary('4k'); g.apply_shaders('agx')
        (self.work / 'seed/save').mkdir(parents=True); (self.work / 'seed/save/slot').write_text('seed')
        res = self.app / 'Contents'
        got = {}

        def popen(cmd, **kw):
            got.update(cmd=cmd, env=kw['env'], cwd=kw['cwd']); kw['stdout'].close(); return argparse.Namespace(pid=4194000)
        with mock.patch.multiple(nxr, APP=res, RES=res / 'Resources', WORK=self.work, SEED=self.work / 'seed/save', RUNS=self.work / 'runs'), \
                mock.patch.object(nxr.subprocess, 'Popen', popen), contextlib.redirect_stdout(io.StringIO()):
            nxr.cmd_start(argparse.Namespace(run='nxremix', new_save=False, msl=str(g.msl_dir()), host=str(self.host), dm=str(g.clone), keys=None, shot=None,
                                             window=False, wallclock=False, env=[]))
        theirs = dict(l.split('=', 1) for l in (self.work / 'runs/nxremix/env.txt').read_text().splitlines())
        theirs = {k: v for k, v in theirs.items() if k not in os.environ or os.environ[k] != v}          # only what nxr set itself
        p = g.run_plan('nxremix', window=False, detclock=True, mute=True)
        self.assertEqual([str(c) for c in got['cmd']], p['cmd'])
        self.assertEqual(str(got['cwd']), p['cwd'])
        self.assertGreater(len(theirs), 15)
        for k, v in theirs.items(): self.assertEqual(p['env'].get(k), v, k)
        self.assertEqual(set(p['env']) - set(theirs), {'DM_APP_POOL_MB', 'DM_NVN_ANISO', 'DM_EXPOSE_SCENE_DEPTH', 'DM_EXPOSE_SCENE_GBUF',
                                                              'DM_PSO_USER'})
        self.assertNotIn('/runs/', str(p['env']['DM_PSO_USER']))       # a run folder is emptied at every start

    def test_start_is_sandboxed(self):
        g = self.game(); g.apply_binary('4k')
        with self.assertRaises(nxremix.RemixError) as e: g.run()                      # no seed save: nothing started, no run folder
        self.assertIn('seed', str(e.exception)); self.assertFalse((self.work / 'runs').exists())
        (self.work / 'seed/save').mkdir(parents=True); (self.work / 'seed/save/slot').write_text('seed')
        got = {}

        def popen(cmd, **kw):
            got.update(cmd=cmd, **kw); return argparse.Namespace(pid=4194001)
        with mock.patch.object(nxremix.subprocess, 'Popen', popen): pid = g.run(extra_env=['DM_X=1'])
        d = self.work / 'runs/nxremix'
        self.assertEqual((pid, (d / 'pid').read_text(), (d / 'save/slot').read_text()), (4194001, '4194001', 'seed'))
        expected_cmd0 = str(d.resolve() / 'Fire Emblem  Three Houses 1.2.0.app/Contents/MacOS' / self.host.name) if sys.platform == 'darwin' else str(self.host)
        self.assertEqual(got['cmd'], [expected_cmd0, str(g.clone)]); self.assertTrue(got['start_new_session'])
        env = got['env']
        self.assertEqual((env['DM_APP_POOL_MB'], env['DM_NVN_ANISO'], env['DM_EXPOSE_SCENE_DEPTH'], env['DM_SAVE_SYNC'], env['DM_X']), ('6144', '16', '1', '0', '1'))
        for k in ('DM_ROOT', 'DM_SAVE', 'DM_TEMP', 'DM_SYSTEM_DIR', 'DM_ALBUM_DIR', 'DM_CTL'):
            self.assertTrue(Path(env[k]).resolve().is_relative_to(d.resolve()), k)       # every path the host writes is in the run folder
        self.assertFalse(any(str(nxremix.REAL_DATA) in v for v in env.values()))
        self.assertNotIn('DM_SAVE_SYNC_CHOICE', env)
        self.assertEqual((d / 'host.txt').read_text(), f'{self.host}\n')               # nxr.py's files, so its ctl / shot / stop work on the run
        self.assertIn('DM_APP_POOL_MB=6144\n', (d / 'env.txt').read_text())
        self.assertEqual((self.work / 'seed/save/slot').read_text(), 'seed')
        if sys.platform == 'darwin':
            with mock.patch.object(nxremix.subprocess, 'Popen', popen): g.run(name='nxremix_hl', window=False)
            self.assertEqual(got['cmd'], [str(self.host), str(g.clone)])
        self.assertFalse(g.stop())                                                     # that pid is not a process
        with self.assertRaises(nxremix.RemixError): self.game().run_plan(extra_env=['broken']) and self.game().run(extra_env=['broken'])


class Phase6(Case):
    """The Phase 6 wiring: the sets, the per-set host / switches / grass values, apply --patches, new-game."""
    P6 = ['agx_hdr', 'gtao_p5', 'char_npr_p6', 'env_pbr_hex', 'bloom_warm', 'env_light_p5', 'pcss', 'sun_post_ag', 'sun_relay', 'bloom_bright',
          'adaptive_grade', 'grade_key', 'env_sky_clouds_quad']

    def test_play_goes_on_from_the_last_played_save(self):
        g = self.game(); seed = self.work / 'seed/save'; seed.mkdir(parents=True); (seed / 'slot').write_text('seed')
        slot = self.work / 'runs/nxremix/save/slot'
        popen = lambda cmd, **kw: argparse.Namespace(pid=4194001)
        with mock.patch.object(nxremix.subprocess, 'Popen', popen):
            g.run(keep_save=True); self.assertEqual(slot.read_text(), 'seed')
            slot.write_text('ten hours')
            g.run(); self.assertEqual(slot.read_text(), 'seed')                 # a test run starts from the seed ...
            slot.write_text('test')
            g.run(keep_save=True); self.assertEqual(slot.read_text(), 'ten hours')   # ... and does not cost the player anything
        self.assertEqual((seed / 'slot').read_text(), 'seed')

    def test_the_first_play_on_a_new_mac(self):
        g = self.game(); slot = self.work / 'runs/nxremix/save/slot'; real = self.tmp / 'real'
        with mock.patch.object(nxremix.subprocess, 'Popen', lambda cmd, **kw: argparse.Namespace(pid=4194001)), mock.patch.object(nxremix, 'REAL_DATA', real):
            with self.assertRaises(nxremix.RemixError): g.run()                 # a test run wants its seed
            g.run(keep_save=True); self.assertTrue(slot.parent.is_dir()); self.assertFalse(slot.exists())    # no save anywhere: a new game
            own = real / g.title / 'save'; own.mkdir(parents=True); (own / 'slot').write_text('mine')
            for f in ('played',): (self.work / 'runs/nxremix' / f).unlink()
            g.run(name='other', keep_save=True)
        self.assertEqual((self.work / 'runs/other/save/slot').read_text(), 'mine'); self.assertEqual((own / 'slot').read_text(), 'mine')

    def test_the_sets(self):
        s = CFG['shaders']['sets']
        self.assertEqual(s['phase6'], self.P6); self.assertEqual(s['phase6_1800p'], self.P6)
        self.assertEqual(s['phase6_1440p'], self.P6[:-1] + ['env_sky_clouds'])                    # per-pixel sky with cirrus where it fits
        self.assertEqual(s['phase6g'], [('env_pbr_foliage_p6' if i == 'env_pbr_hex' else i) for i in self.P6])
        self.assertEqual(s['phase6h'], [('gtao_p6h' if i == 'gtao_p5' else i) for i in self.P6])
        self.assertEqual(s['phase6_gi'], self.P6 + ['ssgi_bounce'])
        self.assertEqual(s['phase6_ng'], self.P6 + ['char_ng_tag_hair', 'char_ng_tag_skin', 'char_ng_tag_metal', 'char_nextgen'])
        self.assertEqual(s['phase6_water'], self.P6 + ['water_surface_p6', 'water_light_p6'])
        self.assertEqual(s['phase6_nopcss'], [i for i in self.P6 if i != 'pcss']); self.assertEqual(s['phase6_fast'], s['phase6h'] + ['ssgi_bounce_half'])
        want_crisp = lambda ids: [x for i in ids if i != 'env_sky_clouds_quad'
                                  for x in (('char_npr_p6_crisp', 'char_mip_crisp') if i == 'char_npr_p6' else (i,))]
        self.assertEqual(s['phase6_fast_1440p'], want_crisp(s['phase6_fast']))
        self.assertEqual(s['phase6g_fast'], want_crisp([('gtao_p6h' if i == 'gtao_p5' else i) for i in s['phase6g']] + ['ssgi_bounce_half']))
        # Phase 5 is what it was (the A/B baseline)
        p5 = ['agx_hdr', 'gtao_p5', 'char_npr_p5', 'char_npr_p5f', 'env_pbr_p5', 'bloom_warm', 'env_light_p5', 'sun_post_p5', 'sun_relay', 'bloom_bright']
        for name in ('phase5', 'phase5_1440p', 'phase5_1800p'): self.assertEqual(s[name], p5, name)
        for name, ids in s.items():                                                              # never two patches for one hook
            if not name.startswith('phase6'): continue
            for group in (('env_pbr',), ('gtao',), ('char_npr',), ('sun_post',), ('env_sky_clouds',), ('env_light',)):
                if group == ('env_sky_clouds',) and name in ('phase6_fast_1440p', 'phase6g_fast'):
                    self.assertEqual(len([i for i in ids if i.startswith(group)]), 0, (name, group))
                else:
                    self.assertEqual(len([i for i in ids if i.startswith(group)]), 1, (name, group))
            self.assertLess(max(ids.index('agx_hdr'), ids.index('sun_post_ag')), ids.index('adaptive_grade'))

    def test_patch_order_in_the_file_is_the_order_they_chain_in(self):
        """apply runs a set's patches in the recipe file's order, not the set's: the composite needs the tonemap and sun_post
        ahead of adaptive_grade and ssgi_bounce."""
        ids = [p['id'] for p in json.loads((RECIPE / CFG['shaders']['patches']).read_text())['patches']]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids.index('sun_post_ag'), ids.index('sun_post_p5') + 1)
        self.assertLess(max(ids.index('char_npr_p5'), ids.index('char_npr_p6')), ids.index('char_nextgen'))      # behind either char_npr
        self.assertLess(ids.index('env_light_p5'), ids.index('water_light_p6'))
        for later in ('adaptive_grade', 'ssgi_bounce', 'backlit_wrap_p6'): self.assertLess(max(ids.index('agx_hdr'), ids.index('sun_post_ag')), ids.index(later), later)

    def test_a_set_brings_its_own_switches_and_host(self):
        g = nxremix.Game(GAME, work=self.work, app=self.app)                                     # no --host: the recipe decides
        g.patch_shaders, g.build_shader = self.game().patch_shaders, self.game().build_shader
        self.assertEqual(g.set_host('phase6'), g.host)
        g.cfg['shaders']['set_host'] = {'phase6h': '~/own/dmhost-special'}                        # a recipe may still name one for a set
        self.assertEqual(g.set_host('phase6h'), Path.home() / 'own/dmhost-special'); self.assertEqual(g.set_host('phase6'), g.host)
        self.assertEqual(self.game().set_host('phase6h'), self.host)                             # --host wins
        g = self.game(); g.apply_binary('4k'); g.apply_shaders('phase6h')
        plan = g.run_plan()
        self.assertEqual((plan['env']['DM_HALF_RES_AO'], plan['env']['DM_HALF_RES_AO_FS'], plan['env']['DM_HALF_RES_AO_TUNE']),
                         ('1', '1abcf3e67b889673,b62363f4324d97db,d173c968bf96d599', 'radius=0.12,power=1.6'))
        self.assertEqual(plan['env']['DM_EXPOSE_SCENE_DEPTH'], '1'); self.assertNotIn('DM_NXR_HALF_KERNEL', plan['env'])
        g.apply_shaders('phase6')
        plan = g.run_plan()
        self.assertFalse([k for k in plan['env'] if k.startswith('DM_HALF_RES_AO')]); self.assertEqual(plan['problems'], [])
        g.apply_shaders('phase5'); self.assertFalse([k for k in g.run_plan()['env'] if k.startswith(('DM_HALF_RES_AO', 'DM_SHELL_GRASS'))])
        self.assertEqual(g.needs_hooks('phase6'), ['gtao_p5', 'env_pbr_hex', 'sun_post_ag'])
        self.assertEqual(g.needs_hooks('phase6_fast'), ['gtao_p6h', 'env_pbr_hex', 'sun_post_ag', 'ssgi_bounce_half'])

    def test_windowed_audio_default_and_fps_flag(self):
        g = self.game()
        p = g.run_plan()
        self.assertEqual(p['env']['DM_AUDIO'], '1')
        self.assertNotIn('DM_METAL_HUD', p['env']); self.assertNotIn('MTL_HUD_ENABLED', p['env'])
        self.assertEqual(g.run_plan(mute=True)['env']['DM_AUDIO'], '0')
        self.assertNotIn('DM_AUDIO', g.run_plan(window=False)['env'])
        pfps = g.run_plan(fps=True)
        self.assertEqual((pfps['env']['DM_METAL_HUD'], pfps['env']['MTL_HUD_ENABLED']), ('1', '1'))
        out = self.cli('run', '--dry-run', '--fps')
        self.assertIn('DM_AUDIO=1', out); self.assertIn('DM_METAL_HUD=1', out); self.assertIn('MTL_HUD_ENABLED=1', out)

    def test_the_first_start_is_prepared_with_the_games_own_depth(self):
        """The host's tool starts no game, so it cannot see which depth the game uses: the wrong one is made for nothing."""
        g = self.game(); g.apply_binary('4k'); said = []
        plan = {'problems': [], 'profile': None, 'shaders': 'stock', 'env': {}, 'cmd': ['/bin/sh', '-c', 'echo "depth ${DM_PSO_PREBUILD_DEPTH:-gl} $DM_PSO_PREBUILD"; echo "pipeline prebuild: 50 of 100 pairs, x"']}
        log = self.work / 'runs/prepare/log.txt'
        with mock.patch.object(g, 'run_plan', return_value=plan), mock.patch.object(nxremix.subprocess, 'Popen', REAL_POPEN):
            self.assertTrue(g.prepare_pipelines(said.append)); self.assertIn('depth gl tool', log.read_text()); self.assertEqual(said, [0.25])
            (g.res / 'game_profile.tsv').write_text('name\tx\ndepth_mode\tzero\n')
            self.assertTrue(g.prepare_pipelines()); self.assertIn('depth zero tool', log.read_text())

    def test_a_texture_pack_is_used_once_it_is_made_and_not_for_the_original_look(self):
        g = self.game(); g.cfg['texture_pack'] = 'textures/people.nxtp'; g.apply_binary('4k'); g.apply_shaders('phase6_fast')
        self.assertNotIn('DM_NVN_TEXPACK', g.run_plan()['env'])
        f = self.work / 'textures/people.nxtp'; f.parent.mkdir(parents=True); f.write_bytes(b'x')
        self.assertEqual(g.run_plan()['env']['DM_NVN_TEXPACK'], str(f))
        g.apply_shaders('stock'); self.assertNotIn('DM_NVN_TEXPACK', g.run_plan()['env'])

    def test_the_fast_sets_start_a_host_with_half_size_passes_the_camera_block_and_the_history(self):
        g = nxremix.Game(GAME, work=self.work, app=self.app)
        for name in ('phase6_fast', 'phase6_fast_1440p', 'phase6g_fast'): self.assertTrue(verify_sets.has_half_passes(g.set_host(name)), name)
        g = self.game(); g.apply_binary('4k'); g.apply_shaders('phase6_fast')
        plan = g.run_plan(); env = plan['env']
        self.assertEqual((env['DM_HALF_RES_AO'], env['DM_CAMERA_BLOCK'], env['DM_HALF_RES_TEMPORAL'], env['DM_EXPOSE_SCENE_DEPTH'], env['DM_EXPOSE_SCENE_GBUF']), ('1',) * 5)
        self.assertEqual(env['DM_CAMERA_BLOCK_TABLE'], str(RECIPE / 'camera_uniforms.tsv')); self.assertTrue(Path(env['DM_CAMERA_BLOCK_TABLE']).is_file())
        self.assertEqual(env['DM_HALF_RES_AO_FS'], '1abcf3e67b889673,b62363f4324d97db,d173c968bf96d599')
        self.assertEqual((env['DM_HALF_RES_SSGI'], env['DM_HALF_RES_SSGI_TUNE'], env['DM_HALF_RES_AO_TUNE']), ('1', 'zoff=0.0001667,normal=0', 'radius=0.12,power=1.6,fov=0.36397'))
        self.assertEqual(plan['problems'], []); self.assertNotIn('DM_SHELL_GRASS_LAYERS', env); self.assertNotIn('DM_NXR_HALF_KERNEL', env)
        g.cfg['shaders']['set_env']['phase6_fast']['DM_CAMERA_BLOCK_TABLE'] = '{recipe}/no_such_table.tsv'
        self.assertTrue([p for p in g.run_plan()['problems'] if 'no_such_table.tsv' in p])
        g = self.game(); patch = g.patch_shaders

        def with_hooks(ids, out):
            texts = patch(ids, out); g.grass_keys = sorted(texts)[:2]; return texts
        g.patch_shaders = with_hooks; g.apply_shaders('phase6g_fast')
        gt = (g.set_dir('phase6g_fast') / 'grass.tsv').read_text()
        self.assertIn('stand 0.08', gt)
        self.assertIn('lod 800 2400 0.55 0.60', gt)
        env = g.run_plan(grass=True)['env']
        self.assertEqual((env['DM_SHELL_GRASS_LAYERS'], env['DM_SHELL_GRASS_CULL'], env['DM_HALF_RES_TEMPORAL'], env['DM_SHELL_GRASS']), ('6', '1', '1', '1'))

    def test_phase6g_writes_foliage_values_and_leaves_the_older_grass_sets_theirs(self):
        g = self.game(); patch = g.patch_shaders

        def with_hooks(ids, out):
            texts = patch(ids, out); g.grass_keys = sorted(texts)[:2]; return texts
        g.patch_shaders = with_hooks

        def values(name):
            g.apply_shaders(name)
            rows = [l.split() for l in (g.set_dir(name) / 'grass.tsv').read_text().splitlines() if l and not l.startswith('#')]
            return {r[0]: r[1] for r in rows if len(r) == 2 and r[0] != 'fs'}
        self.assertTrue(g.set_has_grass('phase6g')); self.assertFalse(g.set_has_grass('phase6'))
        v6 = values('phase6g')
        self.assertEqual((v6['stand'], v6['reach'], v6['height'], v6['density']), ('0.08', '0.03', '0.03', '160'))
        for name in ('phase3g', 'phase5g'): self.assertEqual(values(name), {k: str(v) for k, v in CFG['grass']['params'].items()}, name)
        self.assertEqual(CFG['grass']['params']['stand'], 0.0)
        g.apply_shaders('phase6g')
        self.assertEqual(g.run_plan(grass=True)['env']['DM_SHELL_GRASS_LAYERS'], '10')

    def test_apply_patches_takes_a_preset_and_leaves_the_recipe(self):
        recipe = RECIPE / CFG['shaders']['patches']
        before = recipe.read_bytes()
        doc = json.loads(before)
        next(p for p in doc['patches'] if p['id'] == 'agx_hdr').setdefault('defines', {})['NXR_AGX_MIX'] = '0.5'
        preset = self.tmp / 'presets/soft/shader_patches.json'; preset.parent.mkdir(parents=True); preset.write_text(json.dumps(doc))
        g = self.game(patches=preset)
        self.assertEqual(g.patch_by_id('agx_hdr')['defines']['NXR_AGX_MIX'], '0.5'); self.assertEqual(g.patches_file, preset.resolve())

        def apply(g, **kw):                                                                  # the command, on a game whose build steps are stand-ins
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = nxremix.cmd_apply(g, argparse.Namespace(**{'res': None, 'shadows': None, 'shaders': 'phase5', 'patches': None, 'dry_run': False, **kw}))
            self.assertEqual(rc, 0); return out.getvalue()
        self.assertIn(f'patches from {preset.resolve()}', apply(g, patches=str(preset)))
        s = json.loads(self.cli('status', '--json'))
        self.assertEqual((s['shaders'], s['patches_file']), ('phase5', str(preset.resolve())))
        self.assertIn('apply --patches', self.cli('status')); self.assertTrue([n for n in s['run']['notes'] if 'apply --patches' in n])
        self.assertNotIn('patches from', apply(self.game()))                                 # the recipe's own again
        s = json.loads(self.cli('status', '--json')); self.assertIsNone(s['patches_file'])
        self.assertNotIn('patches_file', json.loads((self.work / 'cli/state.json').read_text()))
        apply(self.game(patches=preset), patches=str(preset)); self.cli('revert', '--shaders')
        self.assertIsNone(json.loads(self.cli('status', '--json'))['patches_file'])
        self.assertEqual(recipe.read_bytes(), before)

    def test_apply_patches_refusals(self):
        self.assertIn('--patches goes with --shaders', self.cli('apply', '--res', '4k', '--patches', str(RECIPE / CFG['shaders']['patches']), expect=1))
        self.assertIn('no such file', self.cli('apply', '--shaders', 'phase5', '--patches', str(self.tmp / 'none.json'), expect=1))
        bad = self.tmp / 'bad.json'; bad.write_text('{"patches": [{"id": "agx_hdr"}]}')
        self.assertIn('no `patches` list', self.cli('apply', '--shaders', 'phase5', '--patches', str(bad), expect=1))
        bad.write_text('not json'); self.assertIn('not JSON', self.cli('apply', '--shaders', 'phase5', '--patches', str(bad), expect=1))
        few = self.tmp / 'few.json'; few.write_text(json.dumps({'patches': [{'id': 'agx_hdr', 'patcher': 'filmic_to_agx'}]}))
        self.assertIn('gtao_p5', self.cli('apply', '--shaders', 'phase5', '--patches', str(few), expect=1))   # the set names patches the file lacks
        self.assertFalse((self.work / 'cli/shaders').exists())

    def test_new_game_is_a_command_of_nxremix(self):
        """tools/nxremix_init.py through nxremix.py's own main (docs/v1_platform_handoff.md's three lines, applied)."""
        out, err = io.StringIO(), io.StringIO()
        with self.assertRaises(SystemExit) as e, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err): nxremix.main(['new-game', '--help'])
        self.assertEqual(e.exception.code, 0); self.assertIn('--title', out.getvalue())
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(err): nxremix.main(['new-game'])   # its own required arguments, not --game
        self.assertNotIn('--game', err.getvalue())


class CommandLine(Case):
    def test_a_look_of_added_passes_only(self):
        """No shader is patched: the app's own libraries stay, and the passes are written, go stale and are built again"""
        g = self.game(); g.sets['light'] = []; g.passes = {'some': 'passes'}; files = {'steps.txt': 'step one', 'one.metal': '// one'}
        g.cfg['shaders'] = {**g.cfg['shaders'], 'set_passes': {'light': ['one']}}; g.passes_files = lambda name: files
        g.apply_shaders('light'); steps = g.set_dir('light') / 'passes/steps.txt'
        self.assertEqual((steps.read_text(), g.built, g.msl_dir('light')), ('step one', [], g.asset('msl')))
        self.assertEqual((g.outdated()['shaders'], g.status()['passes_built']), (False, True))
        files['one.metal'] = '// better'; self.assertTrue(g.outdated()['shaders'])
        g.apply_shaders('light'); self.assertFalse(g.outdated()['shaders'])
        steps.unlink(); self.assertFalse(g.status()['passes_built'])
        g.apply_shaders('stock'); self.assertFalse(g.outdated()['shaders'])

    def test_apply_status_revert_round_trip(self):
        out = self.cli('status')
        self.assertIn('binary   stock: 1920x1080 (1080p), shadow map 1024', out); self.assertIn('not made yet', out)
        self.assertFalse(self.work.exists())                                             # status only reads
        out = self.cli('apply', '--res', '4k', '--shadows', '2048', '--dry-run')
        self.assertIn('binary: would write 30 word(s)', out); self.assertFalse(self.work.exists())
        out = self.cli('apply', '--res', '4k', '--shadows', '2048')
        self.assertIn('binary: wrote 30 word(s)', out); self.assertIn('now: 3840x2160 (4k), shadow map 2048, shaders `stock`; run sets DM_APP_POOL_MB=6144', out)
        self.assertIn('binary: already in that state, nothing written', self.cli('apply', '--res', '4k', '--shadows', '2048'))
        s = json.loads(self.cli('status', '--json'))
        self.assertEqual((s['res'], s['shadows'], s['app_pool_mb'], s['binary_is_stock'], s['shaders'], s['clone_made'], s['backup_kept']),
                         ([3840, 2160], 2048, 6144, False, 'stock', True, True))
        self.assertEqual(s['groups'], {'shape': 'stock', 'res': '3840x2160', 'pools': 'patched', 'output': '3840x2160', 'ui2d': 'patched', 'text': 'stock'})
        self.assertEqual(s['run']['env']['DM_APP_POOL_MB'], '6144'); self.assertEqual(s['cache']['exists'], False)
        out = self.cli('status')
        self.assertIn('binary   patched: 3840x2160 (4k), shadow map 2048', out); self.assertIn('run      DM_APP_POOL_MB=6144 DM_NVN_ANISO=16 DM_EXPOSE_SCENE_DEPTH=1', out)
        self.assertIn('binary: stock restored', self.cli('revert'))
        self.assertEqual((self.work / 'cli/dm' / CFG['binary']).read_bytes(), self.stock)
        out = self.cli('revert')
        self.assertIn('binary: already stock, nothing written', out); self.assertIn('shaders: already stock', out)
        s = json.loads(self.cli('status', '--json'))
        self.assertEqual((s['res'], s['shadows'], s['app_pool_mb'], s['binary_is_stock']), ([1920, 1080], 1024, None, True))

    def test_revert_parts_and_purge(self):
        g = self.game(); g.apply_binary('1440p'); g.apply_shaders('phase1')
        self.assertIn('`phase1` → stock', self.cli('revert', '--shaders'))
        self.assertEqual(self.game().binary_state()['res'], (2560, 1440))               # --shaders left the binary alone
        self.assertTrue((self.work / 'cli/shaders/phase1').is_dir())                     # and kept the built set for next time
        self.cli('revert', '--binary')
        self.assertEqual(g.binary.read_bytes(), self.stock)
        self.cli('revert', '--purge')
        self.assertFalse((self.work / 'cli/shaders').exists()); self.assertTrue(g.backup.is_file())

    @unittest.skipUnless(sys.platform == 'darwin', 'the .app wrapper is made on macOS only')
    def test_runtime_bundle_game_mode_plist(self):
        import plistlib
        g = self.game()
        d = self.work / 'runs/gm_test'
        d.mkdir(parents=True)
        cmd = g._runtime_bundle_cmd(d, [str(self.host), str(g.clone)])
        exe = Path(cmd[0])
        self.assertEqual(exe.name, self.host.name)
        self.assertTrue(exe.is_file())
        plist = plistlib.loads((d / 'Fire Emblem  Three Houses 1.2.0.app/Contents/Info.plist').read_bytes())
        self.assertEqual(plist['LSApplicationCategoryType'], 'public.app-category.games')
        self.assertIs(plist['LSSupportsGameMode'], True)

    def test_a_size_the_game_code_does_not_hold_is_refused_with_the_way_to_get_it(self):
        g = self.game(); g.cfg['target_scale'] = {'900p': 1, '1440p': 1.6}
        args = argparse.Namespace(res='1440p', shadows=None, shaders=None, patches=None, dry_run=False)
        with self.assertRaisesRegex(nxremix.RemixError, r'DM_TARGET_SCALE=1\.6'): nxremix.cmd_apply(g, args)
        args.res = '4k'
        with self.assertRaisesRegex(nxremix.RemixError, '900p, 1440p'): nxremix.cmd_apply(g, args)

    def test_refusals(self):
        self.assertIn('nothing to apply', self.cli('apply', expect=1))
        self.assertIn('no shader set `fancy`', self.cli('apply', '--shaders', 'fancy', expect=1))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err): rc = nxremix.main(['status', '--game', 'no-such-game'])
        self.assertEqual(rc, 1); self.assertIn('no recipe `no-such-game`', err.getvalue()); self.assertIn(GAME, err.getvalue())
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()): nxremix.main(['apply', '--game', GAME, '--res', '720p'])
        self.assertIn('not running', self.cli('stop'))

    def test_real_recipe_paths_are_only_read(self):
        """With the recipe's own paths (the real app and work folder, when they are on this machine) status and a dry run
        read and print; they create nothing."""
        g = nxremix.Game(GAME)
        if not (g.res / 'dm' / CFG['binary']).is_file(): self.skipTest('the app is not installed here')
        before = g.cli.exists(), (g.work / 'runs/nxremix').exists()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            nxremix.main(['status', '--game', GAME]); nxremix.main(['run', '--game', GAME, '--dry-run'])
        self.assertEqual((g.cli.exists(), (g.work / 'runs/nxremix').exists()), before)
        self.assertRegex(out.getvalue(), r'DM_NVN_ANISO=(8|16)')

    def test_rewrite_tsv_pool_and_find_built_shaders(self):
        txt = '# header\napp_pool\t0xcd500000\tnote\nmem_reserve\t0x100000000\n'
        rewritten = nxremix._rewrite_tsv_pool(txt, 6144, 8192)
        self.assertIn('app_pool\t0x180000000\tnote', rewritten)
        self.assertIn('mem_reserve\t0x200000000', rewritten)
        with tempfile.TemporaryDirectory() as td:
            b = Path(td)
            self.assertIsNone(nxremix._find_built_shaders(b))
            vk = b / 'shader/vk'
            vk.mkdir(parents=True)
            (vk / 'vk_shaders.tsv').write_text('# vk\n')
            self.assertEqual(nxremix._find_built_shaders(b), vk)
            nvn = b / 'shader/cache/b-deadbeef1234.img'
            nvn.parent.mkdir(parents=True)
            nvn.write_bytes(b'IMG')
            self.assertEqual(nxremix._find_built_shaders(b), nvn)

    def test_import_nsp_dry_run(self):
        with tempfile.TemporaryDirectory() as td:
            nsp = Path(td) / 'My Game.nsp'
            nsp.write_bytes(b'nsp')
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = nxremix.main(['import-nsp', str(nsp), '--name', 'My Game', '--slug', 'my-game', '--dry-run'])
            self.assertEqual(rc, 0)
            self.assertIn('build_ipa_from_nsp.py', out.getvalue())
            self.assertIn('recipes/my-game/', out.getvalue())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = nxremix.main(['import-nsp', str(nsp), '--title-id', CFG['title_id'], '--dry-run'])
            self.assertEqual(rc, 0)
            self.assertIn(f'recipes/{GAME}/', out.getvalue())
            self.assertNotIn('scaffold', out.getvalue())

    def test_import_stops_before_it_fetches_anything(self):
        """No keys, or no game in the folder: said at once, not after another nxnative was downloaded for the recipe."""
        self._fake_nxnative(); folder = self.tmp / 'in'; folder.mkdir()
        def said():
            err = io.StringIO()
            with mock.patch.object(nxremix.setup_mac, 'keys_file', return_value=self.tmp / 'none'), mock.patch.object(nxremix.setup_mac, 'host_tree', side_effect=AssertionError('fetched')), \
                 mock.patch.object(nxremix.stoppable, 'run', side_effect=AssertionError('built')), contextlib.redirect_stderr(err):
                self.assertEqual(nxremix.main(['import-nsp', str(folder), '--nxnative', str(self.nxn)]), 1)
            return err.getvalue()
        self.assertIn('no game file', said())
        (folder / f'Game [{CFG["title_id"]}].nsp').write_bytes(b'x'); self.assertIn('prod.keys', said())

    def _import(self, title, build_id):
        """import-nsp with the build faked → (exit code, output, the commands that were started)."""
        src, work, app = self.tmp / 'Game.nup', self.tmp / 'nxn', self.tmp / 'Game.app'
        src.write_bytes(b'nup')
        ran = []

        def run(cmd, **_):
            ran.append([str(c) for c in cmd])
            if cmd[0] == 'make' and (own := CFG.get('own_host')):
                f = Path(cmd[2]) / 'gen' / title / own['file']; f.parent.mkdir(parents=True, exist_ok=True); f.write_bytes(b'host')
            (work / 'build/tools').mkdir(parents=True, exist_ok=True); (work / 'build/tools/dmhost').write_bytes(b'host')        # nxnative leaves the host it packed there
            (work / 'build/shader/cache/b-deadbeef1234').mkdir(parents=True, exist_ok=True); (work / 'build/profile' / title).mkdir(parents=True, exist_ok=True)
            (app / 'Contents/Resources/dm').mkdir(parents=True, exist_ok=True)
            (app / 'Contents/Resources/dm/main.fixups.tsv').write_text(f'# BUILD_ID\t{build_id}\n')
            return mock.Mock(returncode=0)
        out = io.StringIO()
        with mock.patch.object(nxremix.stoppable, 'run', side_effect=run), contextlib.redirect_stdout(out):
            rc = nxremix.main(['import-nsp', str(src), '--slug', 'some-game', '--work-dir', str(work), '--app-out', str(app), '--nxnative', str(self.nxn)])
        return rc, out.getvalue(), ran

    def _fake_nxnative(self):
        self.nxn = self.tmp / 'nxnative'
        (self.nxn / 'scripts').mkdir(parents=True); (self.nxn / 'scripts/build_ipa_from_nsp.py').write_text('')
        (self.nxn / 'dm/games').mkdir(parents=True)
        (self.nxn / 'dm/games/README.md').write_text('| [Other](x/README.md) | `0100ABCDEF012000` | 1.0 | 7 | Koei Tecmo\'s KTGL | NVN | - |\n')

    def test_import_uses_the_recipe_that_exists(self):
        self._fake_nxnative()
        with mock.patch.object(nxremix, 'use_existing', side_effect=lambda *a: REAL_USE(*a, recipes=self.recipes_copy())):
            rc, out, ran = self._import(CFG['title_id'], CFG['build_id'])
        self.assertEqual((rc, [c for c in ran if 'new-game' in c]), (0, []))      # nothing is scaffolded
        self.assertNotIn('--provisional', ran[0])                      # nxnative's own settings for the game, not guesses
        if own := CFG.get('own_host'): self.assertEqual(ran[-1][0], 'make'); self.assertIn(own['make'][0], ran[-1])      # and the player the recipe's looks need
        else: self.assertFalse([c for c in ran if c[0] == 'make'])      # the one engine needs none
        local = json.loads((self.recipes_copy() / GAME / 'local.json').read_text())
        self.assertEqual(Path(local['host']).read_bytes(), b'host')
        self.assertNotIn(Path(local['build']), Path(local['work']).parents)       # the guard refuses to write inside the build
        self.assertIn('no new one is made', out); self.assertIn('--shaders phase6_fast_1440p', out); self.assertNotIn('WARNING', out)

    def test_import_warns_about_another_build(self):
        self._fake_nxnative()
        with mock.patch.object(nxremix, 'use_existing', side_effect=lambda *a: REAL_USE(*a, recipes=self.recipes_copy())):
            rc, out, _ = self._import(CFG['title_id'], 'ab' * 16)
        self.assertEqual(rc, 0); self.assertIn('WARNING', out); self.assertNotIn('Use it:', out)

    def test_a_recipes_profile_values(self):
        f = self.tmp / 'game.tsv'; f.write_text('title_id\t01\nfps_max\t60\n')
        self.assertTrue(nxremix.set_profile(f, {'fps_max': '120', 'fps_target': '60'})); self.assertEqual(f.read_text(), 'title_id\t01\nfps_max\t120\nfps_target\t60\n')
        self.assertFalse(nxremix.set_profile(f, {'fps_max': '120', 'fps_target': '60'}))

    def test_import_of_a_new_game_scaffolds_and_names_the_same_engine(self):
        self._fake_nxnative()
        rc, out, ran = self._import('0100ABCDEF012000', 'cd' * 16)
        self.assertEqual((rc, len(ran)), (0, 2))
        self.assertIn('new-game', ran[1]); self.assertIn("Koei Tecmo's KTGL", ran[1])
        self.assertIn(CFG['name'], out); self.assertIn('--passdump', out)

    def recipes_copy(self):
        """A recipes folder whose recipe names an app this machine does not have."""
        d = self.tmp / 'recipes'
        if not d.is_dir():
            shutil.copytree(REPO / 'recipes' / GAME, d / GAME, ignore=shutil.ignore_patterns('__pycache__'))
            c = json.loads((d / GAME / 'game.json').read_text()); c['app'] = '/nowhere/Game.app'
            (d / GAME / 'game.json').write_text(json.dumps(c))
        return d

    def test_a_vulkan_game_gets_the_window_size_of_its_patched_targets(self):
        cfg = json.loads((REPO / 'recipes/pikmin-1/game.json').read_text())
        self.assertNotIn('DM_VK_RES', cfg['env'])                      # a fixed value would not follow the binary
        g = nxremix.Game('pikmin-1', work=self.work, app=self.tmp / 'P.app', host=self.host)
        data = bytearray(g.profile.file_size)
        for s in g.profile.sites: struct.pack_into('<I', data, s.offset, s.stock)
        (g.res / 'dm').mkdir(parents=True); (g.res / 'dm' / cfg['binary']).write_bytes(data)
        self.assertNotIn('DM_VK_RES', g.run_plan()['env'])
        for tier, want in (('4k', '3840x2160'), ('1440p', '2560x1440')):
            g.apply_binary(tier, 512)                                   # the app always passes a shadow size too
            self.assertEqual(g.run_plan()['env']['DM_VK_RES'], want)
            self.assertEqual(g.binary_state()['problems'], [])
        g.apply_binary('1080p')
        self.assertNotIn('DM_VK_RES', g.run_plan()['env'])

    def test_every_recipe_reads_back_what_it_patched(self):
        for f in sorted((REPO / 'recipes').glob('*/game.json')):
            if json.loads(f.read_text()).get('player_app'): continue
            g = nxremix.Game(f.parent.name, work=self.work, app=self.tmp / 'R.app', host=self.host)
            for group, table in g.shadow_mod.GROUPS.items():
                choices = {c for _, _, ch in table.values() for c in ch} | {'stock'}
                for choice in choices if table else ():
                    data = bytearray(max(res_sizes(getattr(g.shadow_mod, 'SIZE', g.profile.file_size))))
                    for off, (_, stock, _c) in table.items(): data[off:off + len(stock) // 2] = bytes.fromhex(stock)
                    writes, problems = g.shadow_mod.plan(data, {group: choice})
                    self.assertEqual(problems, [], (g.name, group, choice))
                    for off, new in writes: data[off:off + len(new)] = new
                    self.assertEqual(set(g.shadow_mod.state(data, table).values()), {choice}, (g.name, group))

    def test_apply_undoes_edits_it_does_not_know(self):
        cfg = json.loads((REPO / 'recipes/pikmin-1/game.json').read_text())
        g = nxremix.Game('pikmin-1', work=self.work, app=self.tmp / 'P.app', host=self.host)
        data = bytearray(g.profile.file_size)
        for s in g.profile.sites: struct.pack_into('<I', data, s.offset, s.stock)
        (g.res / 'dm').mkdir(parents=True); (g.res / 'dm' / cfg['binary']).write_bytes(data)
        g.apply_binary('1440p'); want = g.binary.read_bytes()
        with open(g.binary, 'r+b') as f: f.seek(0x100); f.write(b'\x01\x02\x03\x04')
        self.assertEqual(g.apply_binary('1440p'), 1); self.assertEqual(g.binary.read_bytes(), want)

    def test_pikmin_draws_the_world_at_the_output_width(self):
        cfg = json.loads((REPO / 'recipes/pikmin-1/game.json').read_text())
        g = nxremix.Game('pikmin-1', work=self.work, app=self.tmp / 'P.app', host=self.host)
        data = bytearray(g.profile.file_size)
        for s in g.profile.sites: struct.pack_into('<I', data, s.offset, s.stock)
        (g.res / 'dm').mkdir(parents=True); (g.res / 'dm' / cfg['binary']).write_bytes(data)
        for tier, scale in (('1080p', 3), ('1440p', 4), ('1800p', 5), ('4k', 6)):
            g.apply_binary(tier)
            p = g.run_plan()
            self.assertEqual({e['to'] for e in p['romfs_edits']}, {f'"Upscale" : {scale}'}, tier)
            self.assertEqual(g.binary_state()['problems'], [])
        with open(g.binary, 'r+b') as f:                                # a copy patched before the world buffer was known
            s = next(s for s in g.profile.sites if s.note == 'world buffer W'); f.seek(s.offset); f.write(struct.pack('<I', s.stock))
        self.assertTrue(g.binary_state()['problems'])
        g.apply_binary('4k'); self.assertEqual(g.binary_state()['problems'], [])
        self.assertEqual(p['env']['DM_ROMFS_OVERLAY'], str(g.run_dir('nxremix') / 'overlay'))
        (g.work / 'texture-overlay').mkdir()
        self.assertTrue(g.run_plan()['env']['DM_ROMFS_OVERLAY'].endswith('/overlay:' + str(g.work / 'texture-overlay')))
        self.assertTrue(g.run_plan(extra_env=['DM_ROMFS_OVERLAY=/x'])['env']['DM_ROMFS_OVERLAY'].endswith('/overlay:/x'))

    def test_a_game_text_file_is_served_with_the_change(self):
        g = nxremix.Game('pikmin-1', work=self.work, app=self.tmp / 'P.app', host=self.host)
        nx = self.tmp / 'nx/dm/tools'; nx.mkdir(parents=True); g.cfg['nxnative'] = str(self.tmp / 'nx')
        (nx / 'romfs_image.py').write_text("def read_index(p): return {'hagi.config': (False, 4, 28)}\n")
        g.res.mkdir(parents=True, exist_ok=True); (g.res / 'romfs.img').write_bytes(b'head' + b'"Upscale" : 3 "Upscale" : 2 ')
        edit = {**g.cfg['romfs_edits'][0], 'to': '"Upscale" : 6'}
        g.write_romfs_edits([edit], self.tmp / 'o')
        self.assertEqual((self.tmp / 'o/hagi.config').read_text(), '"Upscale" : 6 "Upscale" : 6 ')
        with self.assertRaises(nxremix.RemixError): g.write_romfs_edits([{**edit, 'count': 1}], self.tmp / 'o')

    def test_local_json_points_a_recipe_at_this_machine(self):
        d = self.recipes_copy()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            nxremix.use_existing(GAME, self.app, self.tmp / 'build', self.tmp / 'w', self.tmp / 'nxnative', CFG['build_id'], recipes=d)
        self.assertTrue((d / GAME / 'local.json').is_file())
        g = nxremix.Game(GAME, recipes=d)
        self.assertEqual((g.app, g.work, g.build), (self.app, self.tmp / 'w', self.tmp / 'build'))
        self.assertEqual(g.set_host('phase6_fast'), g.host)            # the author's per-set hosts are not this machine's
        self.assertEqual(json.loads((d / GAME / 'game.json').read_text())['app'], '/nowhere/Game.app')


if __name__ == '__main__':
    unittest.main()
