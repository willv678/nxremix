"""Offline tests for tools/nxremix_init.py. No game, no host, no nxnative checkout.

    python3 -m unittest discover -s tools/tests

The app is a stand-in in a temporary folder (a synthetic binary with a few planted constants), the
shader dump is a folder of hand-written MSL (core/scanner/tests/fixtures.py), and recipes are written
to a temporary folder. The generated recipe is then loaded by the real tools/nxremix.py.
"""
import argparse, contextlib, io, json, struct, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / 'tools'), str(REPO)]
import nxremix                                                   # noqa: E402
import nxremix_init as init                                      # noqa: E402
from core.res_scaler import arm64                                # noqa: E402
from core.scanner.tests import fixtures as X                     # noqa: E402

TITLE = '0100ABCD12345000'
NOP, MB = 0xd503201f, 1 << 20
SHADERS = {'1111111111111111': X.GBUF_WORLD, '2222222222222222': X.COMPOSITE, '3333333333333333': X.CHAR_NPR, '4444444444444444': X.UI,
           '5555555555555555': X.VS_WORLD, '6666666666666666': X.DEFERRED_LIGHT, '7777777777777777': X.BLOOM}


def binary() -> bytes:
    ws = [NOP] * 0x1000
    def put(off, *words):
        for i, w in enumerate(words): ws[off // 4 + i] = w
    put(0x100, arm64.pair_lo(8, 1280), arm64.pair_hi(8, 720))
    put(0x180, arm64.orr_imm(8, 1024 << 32, 1))
    put(0x200, arm64.size_movz(8, 310 * MB), NOP, arm64.size_movz(8, 1544 * MB))
    put(0x2000, 1280, 720)
    return struct.pack(f'<{len(ws)}I', *ws)


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(); self.addCleanup(self._tmp.cleanup)
        t = self.tmp = Path(self._tmp.name)
        self.app = t / 'Some Game.app'
        res = self.app / 'Contents/Resources'
        (res / 'dm/font').mkdir(parents=True); (res / 'msl').mkdir(); (self.app / 'Contents/MacOS').mkdir()
        (res / 'dm/main.patched.bin').write_bytes(binary())
        (self.app / 'Contents/MacOS/dmhost').write_text('#!/bin/sh\n')
        self.dump = t / 'dump'; self.dump.mkdir()
        for k, text in SHADERS.items(): (self.dump / f'{k}_b.metal').write_text(text)
        (self.dump / '4444444444444444_b.json').write_text(json.dumps({'stage': 'ps', 'pc_paired': '/Layout/menu.bflyt#BNSH@0x40'}))
        self.recipes = t / 'recipes'; self.recipes.mkdir()
        self.nxn = t / 'nxnative'; (self.nxn / 'dm/games' / TITLE).mkdir(parents=True)
        (self.nxn / 'dm/games' / TITLE / 'game.tsv').write_text('# profile\napp_pool\t0x100000000\tnote\nfps_target\t60\n')

    def args(self, *extra):
        ap = argparse.ArgumentParser(); init.add_subcommand(ap.add_subparsers(dest='cmd', required=True))
        return ap.parse_args(['new-game', '--title', TITLE, '--app', str(self.app), '--shaders', str(self.dump), '--name', 'Some Game: The Sequel',
                              '--recipes', str(self.recipes), '--nxnative', str(self.nxn), '--work', str(self.tmp / 'work'), '--jobs', '1', *extra])

    def make(self, *extra):
        out, summary = init.new_game(self.args(*extra))
        return out, summary


class Scaffold(Case):
    def test_writes_every_file_into_a_new_folder(self):
        out, s = self.make()
        self.assertEqual(out, self.recipes / 'some-game-the-sequel')
        self.assertEqual(sorted(p.name for p in out.iterdir()), sorted(init.FILES))
        self.assertEqual((s['shaders'], s['base'], s['chain']), (7, [1280, 720], None))
        self.assertEqual(list(self.recipes.iterdir()), [out])                               # no temporary folder left

    def test_game_json(self):
        out, _ = self.make()
        g = json.loads((out / 'game.json').read_text())
        self.assertEqual((g['title_id'], g['name'], g['binary'], g['res_profile']), (TITLE, 'Some Game: The Sequel', 'main.patched.bin', 'res_profile.py'))
        self.assertEqual(g['shaders'], {'roles': 'shader_roles.json', 'patches': 'shader_patches.json', 'sets': {'stock': []}})
        self.assertEqual(g['shadows'], {'module': 'shadow_patches.py', 'group': 'shadow', 'stock': 1024, 'sizes': [1024]})
        self.assertTrue(g['draft']); self.assertEqual(g['app'], str(self.app))
        self.assertEqual((g['target_scale']['Original'], g['launcher']['recommended']['res'] in g['target_scale']), (1, True))      # sharper before anything is patched
        self.assertTrue(g['host'].endswith(f'dm/host/gen/{TITLE}/dmhost'))

    def test_roles_and_patches_come_from_the_scanner(self):
        out, s = self.make()
        roles = json.loads((out / 'shader_roles.json').read_text())
        got = {k: v['role'] for k, v in roles['shaders'].items()}
        self.assertEqual(got, {'1111111111111111': 'GBUF_WORLD', '2222222222222222': 'COMPOSITE_TONEMAP', '3333333333333333': 'CHAR_NPR',
                               '4444444444444444': 'UI_2D', '5555555555555555': 'OTHER', '6666666666666666': 'DEFERRED_LIGHT', '7777777777777777': 'BLOOM_CHAIN'})
        self.assertEqual(roles['title_id'], TITLE); self.assertEqual(s['roles']['GBUF_WORLD'], 1)
        patches = {p['id']: p for p in json.loads((out / 'shader_patches.json').read_text())['patches']}
        self.assertEqual(patches['agx_hdr']['select']['keys'], ['2222222222222222'])
        self.assertEqual(patches['env_pbr']['select']['keys'], ['1111111111111111'])
        self.assertEqual(patches['char_npr']['select']['keys'], ['3333333333333333'])
        strict = json.loads((self.make('--slug', 'strict', '--min-confidence', '1.1')[0] / 'shader_patches.json').read_text())
        self.assertTrue(all(p['select']['keys'] == [] for p in strict['patches']))

    def test_candidates_and_profile_follow_the_binary(self):
        out, s = self.make()
        rows = [l.split('\t') for l in (out / 'res_candidates.tsv').read_text().splitlines() if l and not l.startswith('#')][1:]
        self.assertEqual({(r[0], r[3]) for r in rows}, {('0x100', 'res'), ('0x104', 'res'), ('0x2000', 'res'), ('0x2004', 'res'),
                                                        ('0x200', 'pools'), ('0x208', 'pools'), ('0x180', 'shadow')})
        self.assertEqual(s['probe']['res'], (4, 4))
        prof = nxremix.load_module(out / 'res_profile.py').PROFILE
        self.assertEqual((prof.memory.base, prof.memory.ref, prof.file_size, prof.sites), ((1280, 720), (3840, 2160), 0x4000, ()))
        self.assertEqual(prof.memory.app_pool_stock_mb, 4096)                               # read from nxnative's game.tsv
        self.assertEqual(nxremix.load_module(self.make('--slug', 'b', '--base', '1920x1080')[0] / 'res_profile.py').PROFILE.memory.base, (1920, 1080))

    def test_templates_are_in_the_form_their_readers_expect(self):
        out, _ = self.make()
        masks = json.loads((out / 'ui_masks.json').read_text())
        self.assertEqual((masks['version'], masks['units'], masks['game']), (1, 'norm', TITLE))
        self.assertEqual(masks['scenes'][masks['default_scene']]['boxes'], [])
        rules = (out / 'texture_rules.yaml').read_text()
        self.assertIn(f'game: "{TITLE}"', rules); self.assertIn('textures: {}', rules); self.assertIn('version: 1', rules)
        self.assertEqual((out / 'critic_rubric.txt').read_text(), (REPO / 'core/critic/rubric_default.txt').read_text())
        readme = (out / 'README.md').read_text()
        self.assertIn('| `GBUF_WORLD` | 1 |', readme); self.assertIn('skills/nxremaster/SKILL.md', readme)

    def test_no_shader_text_reaches_the_recipe(self):
        out, _ = self.make()
        for f in out.iterdir():
            text = f.read_text()
            for needle in ('spvDescriptorSet', 'fp_t_tcb', '.sample(', 'main0_out'): self.assertNotIn(needle, text, f.name)

    def test_without_a_binary(self):
        (self.app / 'Contents/Resources/dm/main.patched.bin').unlink()
        out, s = self.make()
        self.assertEqual((s['binary'], s['probe'], s['base']), (None, {}, [1920, 1080]))
        self.assertIn('No binary was found', (out / 'res_candidates.tsv').read_text())
        self.assertIn('binary: not found', (out / 'README.md').read_text())

    def test_nxnative_profile_is_optional(self):
        out, _ = self.make('--nxnative', str(self.tmp / 'nowhere'))
        self.assertEqual(nxremix.load_module(out / 'res_profile.py').PROFILE.memory.app_pool_stock_mb, 0)


class Refusals(Case):
    def test_existing_folder_is_never_touched(self):
        out, _ = self.make()
        before = {p.name: p.read_bytes() for p in out.iterdir()}
        (out / 'mine.txt').write_text('hand edits')
        with self.assertRaises(init.InitError): self.make()
        self.assertEqual({p.name: p.read_bytes() for p in out.iterdir() if p.name != 'mine.txt'}, before)
        self.assertEqual((out / 'mine.txt').read_text(), 'hand edits')

    def test_the_first_recipe_cannot_be_overwritten(self):
        a = self.args('--slug', 'fire-emblem-three-houses'); a.recipes = None                 # this repository's recipes/
        with self.assertRaises(init.InitError): init.new_game(a)

    def test_dry_run_writes_nothing(self):
        a = self.args('--dry-run')
        out = io.StringIO()
        with contextlib.redirect_stdout(out): rc = init.cmd_new_game(a)
        self.assertEqual(rc, 0); self.assertIn('dry run: would write', out.getvalue())
        self.assertEqual(list(self.recipes.iterdir()), [])

    def test_bad_input(self):
        for extra, needle in ((('--slug', 'Bad Slug'), 'slug'), (('--shaders', str(self.tmp / 'none')), 'no shader dump')):
            a = self.args(*extra)
            with self.assertRaises(init.InitError) as e: init.new_game(a)
            self.assertIn(needle, str(e.exception))
        a = self.args(); a.title = '1234'
        with self.assertRaises(init.InitError): init.new_game(a)
        empty = self.tmp / 'empty'; empty.mkdir(); (empty / 'x_b.metal').write_text('')
        self.assertEqual(init.new_game(self.args('--shaders', str(empty), '--slug', 'e'))[1]['roles'], {'OTHER': 1})
        err = io.StringIO()
        with contextlib.redirect_stderr(err): rc = init.cmd_new_game(self.args('--slug', 'Bad Slug'))
        self.assertEqual(rc, 1); self.assertIn('nxremix new-game:', err.getvalue())
        self.assertEqual(sorted(p.name for p in self.recipes.iterdir()), ['e'])               # a failed run leaves nothing behind

    def test_inputs_are_only_read(self):
        snap = lambda root: {str(p.relative_to(root)): p.read_bytes() for p in root.rglob('*') if p.is_file()}
        before = (snap(self.app), snap(self.dump), snap(self.nxn))
        self.make()
        self.assertEqual((snap(self.app), snap(self.dump), snap(self.nxn)), before)

    def test_helpers(self):
        self.assertEqual(init.slugify("Fire Emblem: Fortune's Weave"), 'fire-emblem-fortune-s-weave')
        self.assertEqual(init.chain_of(Path('/x/b-ac039319bdb1.img')), 'ac039319bdb1'); self.assertEqual(init.chain_of(Path('/x/b-ac039319bdb1')), 'ac039319bdb1')
        self.assertIsNone(init.chain_of(Path('/x/dump')))
        with self.assertRaises(init.InitError): init.slugify('!!!')


class LoadsInNxremix(Case):
    """The scaffold is a recipe tools/nxremix.py accepts as it is."""
    def setUp(self):
        super().setUp()
        self.out, _ = self.make()
        p = mock.patch.object(nxremix.subprocess, 'Popen', side_effect=AssertionError('a process was started')); p.start(); self.addCleanup(p.stop)
        self.game = nxremix.Game(self.out.name, recipes=self.recipes, work=self.tmp / 'work', app=self.app)

    def test_status_has_no_problem(self):
        s = self.game.status()
        self.assertEqual((s['res'], s['shadows'], s['shaders'], s['problems'], s['run']['problems']), ((1280, 720), 1024, 'stock', [], []))
        self.assertTrue(s['binary_is_stock'])
        self.assertEqual(s['host'], str(self.app / 'Contents/MacOS/dmhost'))                  # the draft host path does not exist: the app's own

    def test_run_dry_run(self):
        plan = self.game.run_plan()
        self.assertEqual(plan['problems'], []); self.assertEqual(plan['env']['DM_NVN_ANISO'], '16')
        self.assertNotIn('DM_APP_POOL_MB', plan['env']); self.assertNotIn('DM_TEX_OVERRIDE_DIR', plan['env'])

    def test_apply_stock_shaders_and_refuse_unconfirmed_patches(self):
        self.assertEqual(self.game.apply_shaders('stock'), {'set': 'stock', 'patches': [], 'shaders': 0, 'built': 0})
        with self.assertRaises(nxremix.RemixError): self.game.apply_shaders('agx')            # no such set until a person adds one
        with self.assertRaises(nxremix.RemixError): self.game.apply_binary(shadows=2048)      # not in the draft's sizes
        self.assertEqual(self.game.apply_binary(res='1440p', dry_run=True), 0)                # no confirmed site: nothing to write
        sw, problems = self.game.shadow_mod.plan(bytearray(0x4000), {'shadow': '2048'})
        self.assertEqual(sw, []); self.assertIn('no shadow-map site is confirmed', problems[0])

    def test_hookup_as_documented(self):
        """The three lines of docs/v1_platform_handoff.md, on a parser shaped like tools/nxremix.py's."""
        ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest='cmd', required=True)
        s = sp.add_parser('status'); s.add_argument('--game', required=True)
        init.add_subcommand(sp)
        a = ap.parse_args(['new-game', '--title', TITLE, '--app', str(self.app), '--shaders', str(self.dump), '--slug', 'second',
                           '--recipes', str(self.recipes), '--nxnative', str(self.nxn), '--jobs', '1'])
        self.assertEqual(a.cmd, 'new-game')
        with contextlib.redirect_stdout(io.StringIO()): self.assertEqual(a.f(a), 0)
        self.assertTrue((self.recipes / 'second/game.json').is_file())
        self.assertEqual(ap.parse_args(['status', '--game', 'x']).cmd, 'status')              # the other commands are untouched

    def test_the_three_lines_are_in_nxremix(self):
        """docs/v1_platform_handoff.md gave three lines and the line each goes after. They are in tools/nxremix.py since the
        Phase 6 merge: check each one is there, once, after its anchor, and drive new-game and status through its main()."""
        src = (REPO / 'tools/nxremix.py').read_text()
        edits = (("from core.res_scaler.tiers import NAMED, is_tall, parse_resolution, tall as tall_size              # noqa: E402\n",
                  "sys.path.insert(0, str(REPO / 'tools')); import nxremix_init          # noqa: E402\n"),
                 ("    sp = ap.add_subparsers(dest='cmd', required=True)\n", "    nxremix_init.add_subcommand(sp)\n"),
                 ("    a = ap.parse_args(argv)\n", "    if a.cmd == 'new-game': return a.f(a)\n"))
        for after, line in edits:
            self.assertEqual(src.count(after + line), 1, f'not in tools/nxremix.py after its anchor: {line!r}')
            self.assertEqual(src.count(line), 1)
        import nxremix
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = nxremix.main(['new-game', '--title', TITLE, '--app', str(self.app), '--shaders', str(self.dump), '--slug', 'hooked',
                               '--recipes', str(self.recipes), '--nxnative', str(self.nxn), '--jobs', '1'])
        self.assertEqual(rc, 0); self.assertIn('wrote', out.getvalue())
        self.assertTrue((self.recipes / 'hooked/shader_roles.json').is_file())
        err = io.StringIO()
        with contextlib.redirect_stderr(err): rc = nxremix.main(['status', '--game', 'no-such-recipe'])
        self.assertEqual(rc, 1); self.assertIn('no recipe', err.getvalue())                  # the existing commands behave as before

    def test_vulkan_shader_dir_scaffolds_cleanly(self):
        vk_dir = self.tmp / 'shader/vk'
        vk_dir.mkdir(parents=True)
        (vk_dir / 'vk_shaders.tsv').write_text(
            '# Vulkan shaders\n'
            '0095ae916becac32\tfrag\tu:0.1=1\t/0095ae916becac32.spv\n'
            '01f1fa35f9cee60c\tvert\tu:3.0=0*4\t/01f1fa35f9cee60c.spv\n'
        )
        (vk_dir / 'vk_shaders.metallib').write_bytes(b'MTLB')
        out, s = self.make('--slug', 'vk-game', '--shaders', str(vk_dir))
        self.assertEqual((s['backend'], s['shaders'], s['chain']), ('vulkan', 2, None))
        g = json.loads((out / 'game.json').read_text())
        self.assertEqual((g['backend'], g['chain'], g['env']), ('vulkan', 'vulkan', {}))
        roles = json.loads((out / 'shader_roles.json').read_text())
        self.assertEqual((roles['backend'], roles['shaders']), ('vulkan', {}))
        patches = json.loads((out / 'shader_patches.json').read_text())
        self.assertEqual((patches['backend'], patches['patches']), ('vulkan', []))
        self.assertIn('Backend: Vulkan.', (out / 'README.md').read_text())
        vk_game = nxremix.Game('vk-game', recipes=self.recipes, work=self.tmp / 'work', app=self.app)
        self.assertEqual(vk_game.status()['problems'], [])

    def test_opengl_shader_dir_scaffolds_cleanly(self):
        vk_dir = self.tmp / 'shader/vk'
        vk_dir.mkdir(parents=True)
        (vk_dir / 'gl_shaders.tsv').write_text(
            '# Vulkan shaders\n'
            '0095ae916becac32\tfrag\tu:0.1=1\t/0095ae916becac32.spv\n'
            '01f1fa35f9cee60c\tvert\tu:3.0=0*4\t/01f1fa35f9cee60c.spv\n'
        )
        (vk_dir / 'gl_shaders.metallib').write_bytes(b'MTLB')
        out, s = self.make('--slug', 'vk-game', '--shaders', str(vk_dir))
        self.assertEqual((s['backend'], s['shaders'], s['chain']), ('gl', 2, None))
        g = json.loads((out / 'game.json').read_text())
        self.assertEqual((g['backend'], g['chain'], g['env']), ('gl', 'gl', {}))
        roles = json.loads((out / 'shader_roles.json').read_text())
        self.assertEqual((roles['backend'], roles['shaders']), ('gl', {}))
        patches = json.loads((out / 'shader_patches.json').read_text())
        self.assertEqual((patches['backend'], patches['patches']), ('gl', []))
        self.assertNotIn('target_scale', g)          # the host's larger picture is for NVN games
        vk_game = nxremix.Game('vk-game', recipes=self.recipes, work=self.tmp / 'work', app=self.app)
        self.assertEqual(vk_game.status()['problems'], [])


if __name__ == '__main__':
    unittest.main()
