"""Offline tests for tools/phase6_bringup.py. No game, no host, no ffmpeg, nothing started.

    python3 -m unittest discover -s tools/tests -p "test_phase6_bringup.py"

Every command the tool would run goes to a stand-in (`World`) that plays the parts of nxremix.py, the scene scripts,
the critic, verify_sets, video_showcase.py, build_site.py and npm in a temporary work folder: it keeps a made-up work
copy state, writes run folders with host.txt, env.txt, log.txt, shots and a frames.tsv, and answers the gate and the
sanity check as each test sets them. A command the stand-in does not know fails the test. The recipe read is the real
one. The two image functions are tested on made-up PNGs when numpy and Pillow are there (the work folder's venv).
"""
import contextlib, io, json, statistics, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / 'tools'), str(REPO)]
import phase6_bringup as P                                       # noqa: E402
from core.shader_patcher import verify_sets                       # noqa: E402

try:
    import numpy as np
    from PIL import Image
except ImportError:
    np = None

SETS_PINNED = {'phase6h', 'phase6_fast', 'phase6g_fast'}
GPU = {'stock': 9.0, 'phase5_1800p': 22.0, 'phase6_1800p': 23.5, 'phase6h': 19.0, 'phase6_fast': 18.0, 'phase6g_fast': 21.0, 'phase5': 30.0}
LOG = {'ao': '[dm] DM_HALF_RES_AO: run #1 (frame 9, before pass 4, 1600x900)\n', 'camera': '[dm] DM_CAMERA_BLOCK: block #1 (frame 9): eye 1 2 3, history usable\n',
       'history': '[dm] DM_HALF_RES_TEMPORAL: two 1600x900 RGBA16Float history targets\n', 'bounce': '[dm] DM_HALF_RES_SSGI: the lit scene is 3200x1800\n'}


class World:
    """The machine as the tool sees it through its commands."""

    def __init__(self, root: Path):
        self.root, self.work = root, root / 'work'
        self.pinned = root / 'p6host/dm/host/gen/T/dmhost-ac039319bdb1'
        self.host = root / 'gbuf/dm/host/gen/T/dmhost'
        for h, text in ((self.pinned, b'DM_HALF_RES_AO DM_CAMERA_BLOCK DM_HALF_RES_TEMPORAL DM_HALF_RES_SSGI shotf'), (self.host, b'shotf DM_EXPOSE_SCENE_GBUF')):
            h.parent.mkdir(parents=True); h.write_bytes(text); h.chmod(0o755)
        (self.work / 'seed/save/slot02').mkdir(parents=True); (self.work / 'seed/save/slot02/data').write_bytes(b'seed')
        (self.work / 'refs').mkdir()
        for n in ('press_any', 'save_list_file3', 'slot3_spawn', *(f'tour_{s}' for s in P.SCENES)): (self.work / 'refs' / f'{n}.png').write_bytes(b'x')
        (self.work / 'pbr-cache-p5').mkdir()
        self.site = root / 'site'
        (self.site / 'tools').mkdir(parents=True); (self.site / 'tools/build_site.py').write_text('')
        (self.site / 'site').mkdir()
        self.site_inputs = {'work': '~/w', 'showcase': '{work}/report/morning_showcase', 'videos': ['{work}/report/site_video'],
                            'astro': {'pairs': 'stock', 'clips': False}, 'bench': [{'file': '{repo}/docs/phase4.md', 'label': 'docs/phase4.md'}],
                            'profiles': [{'phase': 5, 'scene': 'Stable', 'res': '4K', 'log': '{work}/runs/p5v5_stable/log.txt'}],
                            'gate': {'mask': '{repo}/recipes/x/ui_masks.json', 'mask_scene': 'explore_hud', 'pairs': [{'scene': 'Stable', 'stock': 'a', 'candidate': 'b'}]}}
        (self.site / 'site/inputs.json').write_text(json.dumps(self.site_inputs))
        (root / 'portfolio/public/projects/nxremix').mkdir(parents=True)
        self.state = {'res': [3200, 1800], 'shadows': 4096, 'shaders': 'phase5_1800p', 'patches_file': None}
        self.calls, self.ps, self.commit, self.verify = [], '  501 /sbin/launchd\n  777 /usr/bin/python3\n', '48b3fabc\n', '4 set(s), 0 problem(s)'
        self.hud = {}               # candidate run → changed HUD pixels
        self.sane = {}              # run → (verdict, fails, flags)
        self.route_rc = {}          # run → list of exit statuses, one a boot (default 0)
        self.wrong_host = set()     # runs started on the recipe host whatever the set
        self.no_marker = {}         # run → markers the log lacks
        self.gpu = dict(GPU)

    def args(self, extra=()):
        return P.parser().parse_args(['--work', str(self.work), '--out', str(self.root / 'report'), '--pinned-host', str(self.pinned),
                                      '--site-repo', str(self.site), '--astro-assets', str(self.root / 'portfolio/public/projects/nxremix/fe3h'),
                                      '--site-python', '/venv/python', *extra])

    def bringup(self, *extra):
        self.said = []
        b = P.Bringup(self.args(extra), runner=self, say=self.said.append)
        b.host = self.host
        return b

    def names(self, word):
        return [c for c in self.calls if any(word in x for x in c)]

    def __call__(self, argv, timeout, cwd):
        self.calls.append(argv)
        assert timeout and timeout > 0, argv
        exe, a = Path(argv[0]).name, argv
        opt = lambda k: a[a.index(k) + 1] if k in a else None                                    # noqa: E731
        if exe == 'ps': return P.Result(0, self.ps)
        if exe == 'git': return P.Result(0, self.commit)
        if exe == 'npm': return P.Result(0, 'built')
        if '-c' in a: return P.Result(0, '')
        if '-m' in a and 'core.shader_patcher.verify_sets' in a: return P.Result(0 if ' 0 problem' in self.verify else 1, self.verify)
        script = next((Path(x).name for x in a[1:4] if x.endswith('.py')), None)
        if script == 'nxremix.py':
            sub = a[2]
            if sub == 'status': return P.Result(0, json.dumps({**self.state, 'problems': [], 'run': {'problems': []}}))
            if sub == 'apply':
                if opt('--shaders') in getattr(self, 'apply_fails', ()): return P.Result(1, 'nxremix: shader did not build')
                self.state.update(res=list(P.TIERS[opt('--res')]), shaders=opt('--shaders'))
                return P.Result(0, 'ok')
            if sub == 'run':
                name = opt('--name'); d = self.work / 'runs' / name
                (d / 'shots').mkdir(parents=True, exist_ok=True)
                pinned = self.state['shaders'] in SETS_PINNED and name not in self.wrong_host
                (d / 'host.txt').write_text(f'{self.pinned if pinned else self.host}\n')
                env = {'DM_SAVE': str(d / 'save'), 'DM_SAVE_SYNC': '0', **dict(x.split('=', 1) for i, x in enumerate(a) if a[i - 1] == '--env')}
                (d / 'env.txt').write_text(''.join(f'{k}={v}\n' for k, v in env.items()))
                on = {'phase6h': ['ao'], 'phase6_fast': list(LOG), 'phase6g_fast': list(LOG)}.get(self.state['shaders'], [])
                if 'DM_HALF_RES_TEMPORAL' in env: on = ['ao', 'camera', 'history']
                (d / 'log.txt').write_text('[dm] [nvn-mtl] [gpuprof] frame 300: render 20.0 ms\n' + ''.join(LOG[k] for k in on if k not in self.no_marker.get(name, ())))
                self.current = name
                return P.Result(0, 'started')
            if sub == 'stop': return P.Result(0, 'stopped')
        if script in ('tour.py', 'battlefield.py'):
            name = a[2]; d = self.work / 'runs' / name
            rc = self.route_rc.get(name, [0]).pop(0) if self.route_rc.get(name) else 0
            if rc: return P.Result(rc, 'never reached the save list')
            scene = name.rsplit('_', 1)[1]
            n = int(opt('--burst').split(',')[0])
            for f in [f'{scene}.png'] + [f'{scene}_b{i:02d}.png' for i in range(n)]: (d / 'shots' / f).write_bytes(b'png')
            ms = self.gpu[self.state['shaders']] + (-1.0 if 'p6ht' in name else 0.0)
            (d / 'frames.tsv').write_text('frame\tname\tvalue\n' + ''.join(f'{i}\t@gpu_ms\t{ms if i > 300 else 99.0}\n{i}\t@frame_ms\t1.0\n' for i in range(600)))
            return P.Result(0, 'shot')
        if script == 'phase6_bringup.py' and a[3] == '_pair':
            cand = Path(opt('--cand')).parents[1].name
            ch = self.hud.get(cand, 0)
            Path(opt('--json')).parent.mkdir(parents=True, exist_ok=True)
            Path(opt('--json')).write_text(json.dumps({'stock': opt('--stock').replace('_b[0-9]*', '_b03'), 'candidate': opt('--cand').replace('_b[0-9]*', '_b07'),
                                                      'changed_pixels': ch, 'max_diff': 2 if ch else 0, 'pixels': 368401, 'tried': 8}))
            return P.Result(0, '')
        if script == 'compare.py':
            cand = Path(a[4]).parents[1].name
            return P.Result(getattr(self, 'compare_rc', 1 if self.hud.get(cand, 0) else 0), 'compare: verdict')
        if script == 'phase6_bringup.py' and a[3] == '_sanity':
            cand = Path(opt('--cand')).parents[1].name
            verdict, fails, flags = self.sane.get(cand, ('PASS', [], []))
            Path(opt('--json')).parent.mkdir(parents=True, exist_ok=True)
            Path(opt('--json')).write_text(json.dumps({'verdict': verdict, 'fails': fails, 'flags': flags}))
            return P.Result({'PASS': 0, 'FAIL': 1, 'FLAG': 3}[verdict], '')
        if script == 'video_showcase.py':
            out = Path(opt('--out')); out.mkdir(parents=True, exist_ok=True)
            (out / 'manifest.json').write_text(json.dumps({'scenes': [{'name': s['name']} for s in json.loads(Path(a[3]).read_text())['scenes']]}))
            return P.Result(0, str(out / 'index.html'))
        if script == 'build_site.py': return P.Result(0, 'synced')
        raise AssertionError(f'a command the stand-in does not know: {argv}')


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.w = World(Path(self.tmp.name).resolve()); self.disk(500)

    def disk(self, gb):
        """The free space the tool sees: this Mac's own may be low, and is not what is tested."""
        m = mock.patch.object(P.shutil, 'disk_usage', return_value=SimpleNamespace(free=gb * 1e9)); m.start(); self.addCleanup(m.stop)

    def text(self): return '\n'.join(self.w.said)

    def applied(self): return [(c[c.index('--res') + 1], c[c.index('--shaders') + 1]) for c in self.w.calls if 'apply' in c[:3]]


class DryRun(Base):
    def test_all_steps_print_every_command_and_touch_nothing(self):
        before = sorted(p for p in self.w.root.rglob('*'))
        b = self.w.bringup('--all', '--dry-run')
        outcomes = [b.run_step(n) for n in range(5)]
        t = self.text()
        self.assertEqual(outcomes, ['PASS'] * 5)
        self.assertEqual(self.w.calls, [], 'a dry run ran a command')
        self.assertEqual(sorted(p for p in self.w.root.rglob('*')), before, 'a dry run wrote a file')
        for want in ('verify_sets --game fire-emblem-three-houses --sets phase6_1800p phase6h phase6_fast phase6g_fast',
                     'apply --game fire-emblem-three-houses --work', '--shaders phase6_1800p', '--shaders phase6h', '--shaders phase6_fast', '--shaders phase6g_fast',
                     '--name p6b_p6_1800p_stable --headless --detclock --mute --env DM_NVN_GPUPROF=every:300',
                     '--env DM_CAMERA_BLOCK=1', '--env DM_HALF_RES_TEMPORAL=1', '--experimental-grass',
                     'DM_HALF_RES_AO=1', 'DM_HALF_RES_SSGI=1', str(self.w.pinned), 'tour.py p6b_p6_1800p_stable --fpress --no-save-refs --dest stable=Right,Down,Down',
                     'battlefield.py p6b_p6fast_1800p_battlefield', '--strict-ui --ui-tol 0', 'time limit 420 s', 'time limit 3600 s',
                     'video_showcase.py', 'tools/build_site.py --inputs', 'npm run build', 'p6b_p6ht_4k_cathedral', str(self.w.root / 'report/site/inputs.json')):
            self.assertIn(want, t)
        self.assertEqual(b.n_capture, 37)

    def test_main_dry_run_exits_zero_and_gives_the_time_estimate(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = P.main(['--all', '--dry-run', '--work', str(self.w.work), '--out', str(self.w.root / 'r')], runner=self.w)
        self.assertEqual(rc, 0); self.assertIn('37 capture(s)', buf.getvalue()); self.assertEqual(self.w.calls, [])

    def test_the_cuts_shrink_the_plan(self):
        b = self.w.bringup('--all', '--dry-run', '--gate-ref', 'phase5', '--skip-ao-only', '--tiers', '1800p', '--no-battlefield')
        for n in range(5): b.run_step(n)
        self.assertEqual(b.n_capture, 5 + 5 + 2 + 10)           # p5, p6, p6ht on two scenes, the two fast sets
        self.assertNotIn('--shaders stock', self.text()); self.assertNotIn('--res 4k', self.text())


class Preflight(Base):
    def run0(self, *extra):
        b = self.w.bringup('--step', '0', *extra)
        return b.run_step(0), self.text()

    def test_clean_machine_passes(self):
        outcome, t = self.run0()
        self.assertIn(outcome, ('PASS', 'FLAG'), t)             # FLAG: ffmpeg may be missing where the tests run (a warning)
        self.assertNotIn('FAIL  ', t)
        self.assertIn('4 set(s), 0 problem(s)', t)
        self.assertEqual(self.applied(), [], 'preflight changed the work copy')

    def test_a_full_disk_stops_it(self):
        self.disk(11); outcome, t = self.run0()
        self.assertEqual(outcome, 'FAIL'); self.assertIn('FAIL  free disk space: 11 GB', t)

    def test_missing_pinned_host(self):
        self.w.pinned.unlink()
        outcome, t = self.run0()
        self.assertEqual(outcome, 'FAIL'); self.assertIn('pinned host exists', t)

    def test_pinned_host_without_a_switch(self):
        self.w.pinned.write_bytes(b'DM_HALF_RES_AO shotf')
        outcome, t = self.run0()
        self.assertEqual(outcome, 'FAIL'); self.assertIn('DM_HALF_RES_SSGI', t)

    def test_wrong_host_commit(self):
        self.w.commit = 'e88ab50c\n'
        self.assertEqual(self.run0()[0], 'FAIL')
        self.assertNotEqual(self.run0('--host-commit', 'e88ab50c')[0], 'FAIL')

    def test_a_running_host_of_either_name_blocks_and_skips_the_compile(self):
        for comm in ('/x/gen/T/dmhost', '/x/gen/T/dmhost-ac039319bdb1'):
            self.w.calls.clear(); self.w.ps = f'  12 /bin/zsh\n 9001 {comm}\n'
            outcome, t = self.run0()
            self.assertEqual(outcome, 'FAIL'); self.assertIn('pid 9001', t)
            self.assertEqual(self.w.names('verify_sets'), [], 'compiled while a host was running')

    def test_seed_missing_or_changed(self):
        self.assertNotEqual(self.run0()[0], 'FAIL')
        (self.w.work / 'seed/save/slot02/data').write_bytes(b'saved over')
        outcome, t = self.run0()
        self.assertEqual(outcome, 'FAIL'); self.assertIn('changed since the first preflight', t)
        self.assertNotEqual(self.run0('--accept-seed')[0], 'FAIL')
        (self.w.work / 'seed/save/slot02/data').unlink()
        self.assertEqual(self.run0()[0], 'FAIL')

    def test_a_set_that_does_not_build(self):
        self.w.verify = '4 set(s), 2 problem(s)'
        outcome, t = self.run0()
        self.assertEqual(outcome, 'FAIL'); self.assertIn('2 problem(s)', t)
        self.assertNotEqual(self.run0('--skip-compile')[0], 'FAIL')

    def test_shadow_map_must_be_4096(self):
        self.w.state['shadows'] = 2048
        outcome, t = self.run0()
        self.assertEqual(outcome, 'FAIL'); self.assertIn('pcss assumes 4096', t)


class Step1(Base):
    def test_pass_leaves_phase6_applied_and_gates_every_scene(self):
        b = self.w.bringup('--step', '1')
        self.assertEqual(b.run_step(1), 'PASS', self.text())
        self.assertEqual(self.w.state['shaders'], 'phase6_1800p')
        gates = self.w.names('compare.py')
        self.assertEqual(len(gates), 10)                        # the Phase 5 control and phase6, five scenes each
        for g in gates:
            self.assertEqual(g[g.index('--strict-ui'):g.index('--strict-ui') + 3], ['--strict-ui', '--ui-tol', '0'])
            self.assertIn('explore_hud', g); self.assertTrue(g[3].endswith('_b03.png') and '_stock_' in g[3])
        s = json.loads((self.w.root / 'report/session.json').read_text())
        self.assertEqual(s['origin'], {'tier': '1800p', 'shadows': 4096, 'shaders': 'phase5_1800p', 'patches_file': None})
        self.assertEqual(s['captures']['p6b_p6_1800p_cathedral']['gpu_ms'], 23.5)
        self.assertEqual(s['captures']['p6b_p6_1800p_cathedral']['gpu_frames'], 241)
        self.assertEqual(s['gates']['p6b_p6_1800p_stable']['verdict'], 'PASS')
        self.assertIn('Phase 5 22.0 ms -> phase6 23.5 ms: +1.50 ms (+6.8%)', self.text())
        self.assertEqual(len(self.w.names(' stop ')) + len([c for c in self.w.calls if 'stop' in c[:3]]), 15)
        # the first scene is taken through all three variants before the other four are started
        order = [c[c.index('--name') + 1] for c in self.w.calls if 'run' in c[:3]]
        self.assertEqual(order[:3], ['p6b_stock_1800p_stable', 'p6b_p5_1800p_stable', 'p6b_p6_1800p_stable'])
        self.assertTrue((self.w.root / 'report/phase6_table.md').is_file())
        self.assertTrue(all((self.w.root / 'report/logs').glob('*_start_p6b_p6_1800p_stable.log')))

    def test_hud_regression_stops_at_once_and_rolls_back(self):
        self.w.hud['p6b_p6_1800p_stable'] = 2851
        b = self.w.bringup('--step', '1')
        self.assertEqual(b.run_step(1), 'FAIL')
        t = self.text()
        self.assertIn('HUD regression in p6b_p6_1800p_stable: 2851 of 368401', t); self.assertIn('ROLLBACK', t)
        self.assertEqual(self.w.state['shaders'], 'phase5_1800p'); self.assertEqual(self.w.state['res'], [3200, 1800])
        last = [c for c in self.w.calls if 'apply' in c[:3]][-1]
        self.assertEqual(last[last.index('--shadows') + 1], '4096')
        started = [c[c.index('--name') + 1] for c in self.w.calls if 'run' in c[:3]]
        self.assertEqual(started, ['p6b_stock_1800p_stable', 'p6b_p5_1800p_stable', 'p6b_p6_1800p_stable'], 'captures went on after the regression')
        self.assertEqual(json.loads((self.w.root / 'report/session.json').read_text())['steps']['1']['outcome'], 'FAIL')

    def test_main_exit_status_and_no_later_step_after_a_failure(self):
        self.w.hud['p6b_p6_1800p_stable'] = 1
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = P.main(['--step', '1', '--step', '3', '--work', str(self.w.work), '--out', str(self.w.root / 'report'), '--pinned-host', str(self.w.pinned)], runner=self.w)
        self.assertEqual(rc, 1); self.assertNotIn('== step 3', buf.getvalue()); self.assertIn('step 1 (phase6 on the recipe host): FAIL', buf.getvalue())

    def test_no_rollback_leaves_the_failing_set(self):
        self.w.hud['p6b_p6_1800p_stable'] = 5
        self.assertEqual(self.w.bringup('--step', '1', '--no-rollback').run_step(1), 'FAIL')
        self.assertEqual(self.w.state['shaders'], 'phase6_1800p')

    def test_control_failure_is_reported_as_the_mask_not_phase6(self):
        self.w.hud['p6b_p5_1800p_stable'] = 40
        b = self.w.bringup('--step', '1')
        self.assertEqual(b.run_step(1), 'FAIL')
        self.assertIn('control failed before any Phase 6 frame', self.text()); self.assertIn('--gate-ref phase5', self.text())
        self.assertNotIn(('1800p', 'phase6_1800p'), self.applied())
        self.assertEqual(self.w.state['shaders'], 'phase5_1800p')

    def test_gate_ref_phase5_takes_no_stock_capture(self):
        b = self.w.bringup('--step', '1', '--gate-ref', 'phase5')
        self.assertEqual(b.run_step(1), 'PASS', self.text())
        self.assertNotIn(('1800p', 'stock'), self.applied())
        g = self.w.names('compare.py')
        self.assertEqual(len(g), 5); self.assertIn('p6b_p5_1800p_', g[0][3])

    def test_disagreeing_pair_search_and_compare_fail(self):
        self.w.compare_rc = 1                                   # compare.py says FAIL while the pair search counted 0
        b = self.w.bringup('--step', '1')
        self.assertEqual(b.run_step(1), 'FAIL'); self.assertIn('not trusting either', self.text())

    def test_route_failure_is_retried_once_then_fails_and_always_stops_the_run(self):
        self.w.route_rc['p6b_p6_1800p_stable'] = [1]
        self.assertEqual(self.w.bringup('--step', '1').run_step(1), 'PASS', self.text())
        self.assertEqual(len([c for c in self.w.calls if 'run' in c[:3] and 'p6b_p6_1800p_stable' in c]), 2)
        self.setUp()
        self.w.route_rc['p6b_p6_1800p_stable'] = [124, 1]
        self.assertEqual(self.w.bringup('--step', '1').run_step(1), 'FAIL')
        self.assertEqual(len([c for c in self.w.calls if 'stop' in c[:3] and 'p6b_p6_1800p_stable' in c]), 2)
        self.assertEqual(self.w.state['shaders'], 'phase5_1800p')

    def test_a_host_that_appears_mid_ladder_stops_it_and_is_not_touched(self):
        b = self.w.bringup('--step', '1')
        self.w.ps = ' 4242 /Applications/Game.app/Contents/MacOS/dmhost\n'
        self.assertEqual(b.run_step(1), 'FAIL')
        self.assertIn('never stops a process it did not start', self.text())
        self.assertEqual([c for c in self.w.calls if 'run' in c[:3] or 'stop' in c[:3] or Path(c[0]).name in ('kill', 'pkill')], [])

    def test_failed_apply_fails_the_step(self):
        self.w.apply_fails = ('phase6_1800p',)
        self.assertEqual(self.w.bringup('--step', '1').run_step(1), 'FAIL')
        self.assertIn('shader did not build', self.text()); self.assertEqual(self.w.state['shaders'], 'phase5_1800p')

    def test_second_invocation_keeps_finished_captures_and_force_retakes(self):
        self.w.bringup('--step', '1').run_step(1)
        self.w.calls.clear()
        self.assertEqual(self.w.bringup('--step', '1').run_step(1), 'PASS')
        self.assertEqual([c for c in self.w.calls if 'run' in c[:3]], []); self.assertEqual(self.w.names('compare.py'), [])
        self.w.calls.clear()
        self.w.bringup('--step', '1', '--force', '--scenes', 'stable').run_step(1)
        self.assertEqual(len([c for c in self.w.calls if 'run' in c[:3]]), 3)


class Step2(Base):
    def test_measures_both_variants_at_both_tiers_and_restores(self):
        self.w.bringup('--step', '1').run_step(1)
        self.w.calls.clear()
        b = self.w.bringup('--step', '2')
        self.assertEqual(b.run_step(2), 'PASS', self.text())
        t = self.text()
        self.assertIn('Cathedral 1800p: Phase 5 22.0 ms -> phase6h 19.0 ms: -3.00 ms (-13.6%)', t)
        self.assertIn('Cathedral 4k: Phase 5 30.0 ms -> phase6h + camera + history 18.0 ms: -12.00 ms (-40.0%)', t)
        self.assertIn('phase6 23.5 ms -> phase6h 19.0 ms', t)      # like for like against step 1
        self.assertEqual(self.w.state, {'res': [3200, 1800], 'shadows': 4096, 'shaders': 'phase6_1800p', 'patches_file': None})
        runs = {c[c.index('--name') + 1]: c for c in self.w.calls if 'run' in c[:3]}
        self.assertEqual(len(runs), 2 * 2 + 2 * 2 + 2)            # p6h and p6ht at two tiers, Phase 5 at 4K; 1800p Phase 5 kept from step 1
        self.assertNotIn('DM_CAMERA_BLOCK=1', runs['p6b_p6h_1800p_academy'])
        ht = runs['p6b_p6ht_4k_academy']
        for want in ('DM_CAMERA_BLOCK=1', 'DM_HALF_RES_TEMPORAL=1', f'DM_CAMERA_BLOCK_TABLE={P.RECIPE / "camera_uniforms.tsv"}'): self.assertIn(want, ht)
        s = json.loads((self.w.root / 'report/session.json').read_text())
        self.assertEqual(s['captures']['p6b_p6h_4k_academy']['host'], str(self.w.pinned))
        self.assertEqual(s['deltas']['p6h|p5|1800p|academy']['ms'], -3.0)
        self.assertEqual(s['gates']['p6b_p6h_4k_academy']['ref'], 'p6b_p5_4k_academy')      # no stock capture at 4K
        self.assertEqual(s['gates']['p6b_p6h_1800p_academy']['ref'], 'p6b_stock_1800p_academy')

    def test_started_on_the_wrong_host_fails_and_stops_the_run(self):
        self.w.wrong_host.add('p6b_p6h_1800p_cathedral')
        b = self.w.bringup('--step', '2', '--tiers', '1800p')
        self.assertEqual(b.run_step(2), 'FAIL')
        self.assertIn('was started on', self.text())
        self.assertTrue([c for c in self.w.calls if 'stop' in c[:3] and 'p6b_p6h_1800p_cathedral' in c])
        self.assertEqual(self.w.state['shaders'], 'phase5_1800p')

    def test_a_pass_that_did_not_run_and_a_missing_drop_are_flags(self):
        self.w.no_marker['p6b_p6ht_1800p_cathedral'] = ('history',)
        self.w.gpu['phase6h'] = 25.0
        b = self.w.bringup('--step', '2', '--tiers', '1800p', '--skip-ao-only')
        self.assertEqual(b.run_step(2), 'FLAG')
        t = self.text()
        self.assertIn('no "DM_HALF_RES_TEMPORAL: two " line', t); self.assertIn('no frame-time drop', t)
        self.assertEqual([c for c in self.w.calls if 'run' in c[:3] and any('p6b_p6h_' in x for x in c)], [])


class Step3(Base):
    def test_table_checks_and_promotion(self):
        self.w.bringup('--step', '1').run_step(1)
        self.w.route_rc['p6b_p6gfast_1800p_battlefield'] = [1]
        self.w.sane['p6b_p6gfast_1800p_greenhouse'] = ('FLAG', [], ['character box brightness is 1.90 times the reference'])
        b = self.w.bringup('--step', '3')
        self.assertEqual(b.run_step(3), 'FLAG', self.text())
        self.assertEqual(self.w.state['shaders'], 'phase6_fast')
        md = (self.w.root / 'report/phase6_table.md').read_text()
        self.assertIn('| scene | Stock shaders | Phase 5 | phase6 | phase6_fast | phase6g_fast | phase6_fast vs Phase 5 |', md)
        self.assertIn('| Stable | 9.0 ms (60 fps) | 22.0 ms (45 fps) | 23.5 ms (43 fps) | 18.0 ms (56 fps) | 21.0 ms (48 fps) | -4.0 ms (-18.2%) |', md)
        self.assertIn('| Battlefield | - | - | - | 18.0 ms (56 fps) | - | - |', md)
        self.assertIn('| p6b_p6fast_1800p_stable | PASS: 0 of 368401 px, max 0 | PASS | all ran |', md)
        self.assertIn('| p6b_p6gfast_1800p_greenhouse | PASS: 0 of 368401 px, max 0 | FLAG | all ran |', md)
        t = self.text()
        self.assertIn('battlefield not reached with phase6g_fast', t); self.assertIn('1.90 times the reference', t)
        grass = [c for c in self.w.calls if 'run' in c[:3] and '--experimental-grass' in c]
        self.assertEqual(len(grass), 6); self.assertTrue(all('p6gfast' in c[c.index('--name') + 1] for c in grass))
        san = self.w.names('_sanity')
        self.assertIn('--no-char', next(c for c in san if 'battlefield' in c[c.index('--cand') + 1]))
        self.assertTrue(next(c for c in san if c[c.index('--cand') + 1].endswith('p6b_p6fast_1800p_stable/shots/stable.png'))[-1].endswith('p6b_p5_1800p_stable/shots/stable.png'))

    def test_broken_shading_fails_and_rolls_back(self):
        self.w.sane['p6b_p6fast_1800p_stable'] = ('FAIL', ['character box: exactly-black pixels 0.10% to 41.00%'], [])
        b = self.w.bringup('--step', '3', '--gate-ref', 'phase5')
        self.assertEqual(b.run_step(3), 'FAIL')
        self.assertIn('broken shading', self.text()); self.assertEqual(self.w.state['shaders'], 'phase5_1800p')
        # judged again on the next invocation (a limit may have been changed) without taking the capture again
        self.w.sane.clear(); self.w.calls.clear()
        self.assertEqual(self.w.bringup('--step', '3', '--gate-ref', 'phase5', '--no-battlefield').run_step(3), 'PASS', self.text())
        self.assertEqual([c for c in self.w.calls if 'run' in c[:3] and 'p6b_p6fast_1800p_stable' in c], [])
        self.assertEqual(len([c for c in self.w.names('_sanity') if 'p6b_p6fast_1800p_stable' in c[c.index('--cand') + 1]]), 1)

    def test_hud_regression_in_the_fast_set_rolls_back_to_what_step_3_found(self):
        self.w.bringup('--step', '1').run_step(1)
        self.w.hud['p6b_p6fast_1800p_marketplace'] = 12
        self.assertEqual(self.w.bringup('--step', '3').run_step(3), 'FAIL')
        self.assertEqual(self.w.state['shaders'], 'phase6_1800p')


class Step4(Base):
    def ladder(self):
        for n in (1, 3): self.w.bringup('--step', str(n), '--no-battlefield').run_step(n)
        self.w.calls.clear()

    def test_spec_staged_inputs_and_the_emitted_command(self):
        self.w.hud['p6b_p6fast_1800p_cathedral'] = 0
        self.ladder()
        before = (self.w.site / 'site/inputs.json').read_text()
        b = self.w.bringup('--step', '4')
        self.assertEqual(b.run_step(4), 'PASS', self.text())
        self.assertEqual((self.w.site / 'site/inputs.json').read_text(), before, 'the site checkout was edited')
        rep = self.w.root / 'report'
        spec = json.loads((rep / 'video_spec.json').read_text())
        self.assertEqual(spec['fps'], 20); self.assertEqual([s['name'] for s in spec['scenes']], [v[0] for v in P.SCENES.values()])
        st = spec['scenes'][0]
        self.assertTrue(st['before'].endswith('runs/p6b_stock_1800p_stable/shots/stable_b[0-9]*.png'))
        self.assertTrue(st['after'].endswith('runs/p6b_p6fast_1800p_stable/shots/stable_b[0-9]*.png'))
        self.assertEqual((st['before_label'], st['after_label']), ('Stock shaders, 1800p', 'Phase 6 (phase6_fast), 1800p'))
        inp = json.loads((rep / 'site/inputs.json').read_text())
        self.assertEqual(inp['videos'], [str(rep / 'video')]); self.assertTrue(inp['astro']['clips']); self.assertEqual(inp['astro']['pairs'], 'stock')
        self.assertEqual(inp['showcase'], '{work}/report/morning_showcase')
        self.assertEqual(len(inp['gate']['pairs']), 5); self.assertEqual(inp['gate']['mask'], '{repo}/recipes/x/ui_masks.json')
        self.assertEqual(inp['gate']['pairs'][3], {'scene': 'Officers Academy', 'stock': str(self.w.work / 'runs/p6b_stock_1800p_academy/shots/academy_b[0-9]*.png'),
                                                   'candidate': str(self.w.work / 'runs/p6b_p6fast_1800p_academy/shots/academy_b[0-9]*.png')})
        self.assertEqual([p['phase'] for p in inp['profiles']], [5] + [6] * 5)
        self.assertEqual(inp['profiles'][1], {'phase': 6, 'scene': 'Stable', 'res': '1800p', 'log': str(self.w.work / 'runs/p6b_p6fast_1800p_stable/log.txt'),
                                              'note': 'Shader set phase6_fast.'})
        self.assertEqual(inp['bench'][0]['file'], str(rep / 'phase6_bench.md')); self.assertEqual(inp['bench'][1]['label'], 'docs/phase4.md')
        self.assertIn('| scene | Phase 5, 1800p | Phase 6, 1800p |', (rep / 'phase6_bench.md').read_text())
        self.assertIn('| Stable | 22.0 ms (45 fps) | 18.0 ms (56 fps) |', (rep / 'phase6_bench.md').read_text())
        line = f'cd {self.w.site} && /venv/python -I tools/build_site.py --inputs {rep / "site/inputs.json"} --astro-assets {self.w.root / "portfolio/public/projects/nxremix/fe3h"} && cd {self.w.root / "portfolio"} && npm run build'
        self.assertIn(line, self.text()); self.assertIn(line, (rep / 'astro_sync.sh').read_text())
        self.assertEqual(self.w.names('build_site.py'), []); self.assertEqual([c for c in self.w.calls if c[0] == 'npm'], [])

    def test_bench_table_is_in_the_shape_the_site_builder_reads(self):
        self.ladder(); self.w.bringup('--step', '4').run_step(4)
        head = __import__('re').compile(r'^phase (\d+)(?:,| at)? (1440p|1800p|4k)(?: \+ metalfx)?$', __import__('re').I)       # build_site.py _HEAD
        cellre = __import__('re').compile(r'^([\d.]+)\s*(?:ms)?\s*(?:\((\d+(?:\.\d+)?)(?: fps)?\))?$')                           # build_site.py _CELL
        rows = [[c.strip() for c in ln.strip()[1:-1].split('|')] for ln in (self.w.root / 'report/phase6_bench.md').read_text().splitlines() if ln.startswith('|')]
        self.assertEqual(rows[0][0], 'scene'); self.assertTrue(all(head.match(c) for c in rows[0][1:]))
        self.assertTrue(all(cellre.match(c) for r in rows[2:] for c in r[1:]))

    def test_a_scene_that_failed_its_gate_falls_back_to_phase6_and_sync_runs_both_commands(self):
        for n in (1,): self.w.bringup('--step', str(n)).run_step(n)
        self.w.hud['p6b_p6fast_1800p_stable'] = 3
        self.w.bringup('--step', '3', '--no-battlefield', '--no-rollback').run_step(3)
        self.w.calls.clear()
        b = self.w.bringup('--step', '4', '--sync-astro')
        self.assertEqual(b.run_step(4), 'PASS', self.text())                                  # no scene has a verified fast capture: all five show phase6
        self.assertIn('Stable: Stock shaders against phase6 (p6b_p6_1800p_stable)', self.text())
        spec = json.loads((self.w.root / 'report/video_spec.json').read_text())
        self.assertIn('p6b_p6_1800p_stable', spec['scenes'][0]['after'])
        self.assertEqual(len(self.w.names('build_site.py')), 1)
        self.assertEqual([c for c in self.w.calls if c[0] == 'npm'], [['npm', 'run', 'build']])

    def test_nothing_verified_fails(self):
        self.assertEqual(self.w.bringup('--step', '4').run_step(4), 'FAIL'); self.assertIn('run steps 1 and 3 first', self.text())


class Rollback(Base):
    def test_returns_to_the_origin_once(self):
        for n in (1, 3): self.w.bringup('--step', str(n), '--no-battlefield', '--gate-ref', 'phase5').run_step(n)
        self.assertEqual(self.w.state['shaders'], 'phase6_fast')
        self.assertEqual(self.w.bringup('--rollback').rollback(), 0)
        self.assertEqual(self.w.state['shaders'], 'phase5_1800p')
        self.assertEqual(self.w.bringup('--rollback').rollback(), 1)

    def test_refused_while_a_host_runs(self):
        self.w.bringup('--step', '1', '--scenes', 'stable').run_step(1)
        self.w.ps = ' 5 /x/dmhost-ac039319bdb1\n'
        self.assertEqual(self.w.bringup('--rollback').rollback(), 1); self.assertEqual(self.w.state['shaders'], 'phase6_1800p')


class Pure(unittest.TestCase):
    def test_gpu_median_is_the_gpums_window(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / 'frames.tsv'
            vals = {i: (i * 37 % 100) / 10 + 10 for i in range(1000)}
            f.write_text('# kind\nframe\tname\tvalue\n' + ''.join(f'{i}\t@late_ms\t0.0\n{i}\t@gpu_ms\t{v}\n' for i, v in vals.items()) + '1007\t@args_reuse\t4.0\n')
            want = statistics.median([vals[i] for i in range(999 - 260, 999 - 20 + 1)])      # p4/bin/gpums.py: last-260 <= f <= last-20
            self.assertEqual(P.gpu_median(f), (want, 241))
            self.assertEqual(P.gpu_median(Path(t) / 'none.tsv'), (None, 0))
            f.write_text('frame\tname\tvalue\n1\t@frame_ms\t3\n'); self.assertEqual(P.gpu_median(f), (None, 0))

    def test_cells_and_fps_cap(self):
        self.assertEqual(P.cell(9.0), '9.0 ms (60 fps)'); self.assertEqual(P.cell(26.1), '26.1 ms (38 fps)'); self.assertEqual(P.cell(None), '-')

    def test_dmhost_processes_sees_the_pinned_name(self):
        ps = '    1 /sbin/launchd\n 23075 /Users/x/dev/nxnative/.claude/worktrees/nxremix-gbuf/dm/host/gen/T/dmhost\n 9 /x/dmhost-ac039319bdb1\n 10 /usr/bin/python3\n 11 /x/notdmhost\n'
        self.assertEqual([p for p, _ in P.dmhost_processes(ps)], [23075, 9])

    def test_markers(self):
        m = P.read_markers(LOG['ao'] + '[dm] DM_HALF_RES_SSGI=1: ignored (it needs DM_HALF_RES_AO=1)\n[dm] [RED] DM_CAMERA_BLOCK: no camera\n', ('ao', 'camera', 'bounce'))
        self.assertEqual(m, {'missing': ['camera', 'bounce'], 'ignored': ['DM_HALF_RES_SSGI'], 'red': 1})

    def test_sanity_verdicts(self):
        ok = {'pixels': 100, 'black_pct': 0.1, 'white_pct': 0.0, 'pure_pct': 0.0, 'spec_pct': 0.5, 'luma_mean': 40.0, 'sat_mean': 0.30}
        frame = lambda **k: {'frame': {**ok, **k.pop('frame', {})}, 'char': {**ok, **k}}        # noqa: E731
        self.assertEqual(P.sanity_verdict(frame(), frame()), ([], []))
        fails, _ = P.sanity_verdict(frame(black_pct=30.0), frame()); self.assertIn('exactly-black', fails[0])
        fails, _ = P.sanity_verdict(frame(frame={'pure_pct': 0.5}), frame()); self.assertIn('pure magenta', fails[0])
        fails, _ = P.sanity_verdict(frame(frame={'luma_mean': 0.4}), None); self.assertIn('is black', fails[0])
        fails, flags = P.sanity_verdict(frame(luma_mean=90.0, sat_mean=0.05, spec_pct=20.0), frame())      # chrome: bright, grey, glinting
        self.assertEqual(fails, []); self.assertEqual(len(flags), 3)
        self.assertEqual(P.sanity_verdict(frame(frame={'black_pct': 9.0}), None), ([], ['9.0% of the 3D picture is exactly black']))
        self.assertEqual(P.sanity_verdict(frame(luma_mean=44.0, sat_mean=0.27), frame()), ([], []))        # an ordinary regrade

    def test_output_inside_the_repository_or_the_real_saves_is_refused(self):
        for bad in (P.REPO / 'report', P.REAL_DATA / 'x'):
            with self.assertRaises(SystemExit): P.guard_out(bad)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()): P.parser().parse_args(['--step', '9'])

    def test_every_variant_names_a_set_and_a_host_the_recipe_has(self):
        cfg = json.loads((P.RECIPE / 'game.json').read_text()); own = cfg['shaders'].get('set_host', {})      # none on the one engine
        for v in P.VARIANTS.values():
            for t in ('1800p', '4k'):
                self.assertIn(v['sets'][t], cfg['shaders']['sets'])
                # the stock look is the control on whichever host the look beside it runs, whatever the recipe plays it on
                if v['sets'][t] != 'stock' and own: self.assertEqual(bool(v.get('pinned')), v['sets'][t] in own, v['label'])
        self.assertTrue(verify_sets.has_half_passes(own.get('phase6_fast') or cfg['host']))
        self.assertTrue((P.RECIPE / 'camera_uniforms.tsv').is_file())
        for s in ('phase6_fast', 'phase6g_fast'): self.assertEqual(cfg['shaders']['set_env'][s]['DM_HALF_RES_SSGI'], '1')
        # p6ht switches on, from the command line, exactly what phase6h lacks of the fast set's history switches
        self.assertEqual({k: cfg['shaders']['set_env']['phase6_fast'][k].replace('{recipe}', str(P.RECIPE)) for k in P.CAMERA_ENV}, P.CAMERA_ENV)
        self.assertFalse(set(P.CAMERA_ENV) & set(cfg['shaders']['set_env']['phase6h']))


@unittest.skipIf(np is None, 'needs numpy and Pillow (the work folder\'s venv)')
class Images(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        self.mask = self.d / 'mask.json'
        self.mask.write_text(json.dumps({'version': 1, 'units': 'norm', 'scenes': {'hud': {'boxes': [{'name': 'minimap', 'x': 0.8, 'y': 0.0, 'w': 0.2, 'h': 0.25}]}}}))

    def frame(self, name, hud=0, world=60, char=None):
        a = np.full((180, 320, 3), world, np.uint8); a[..., 1] = world // 2
        a[0:45, 256:320] = (10 + hud, 20, 30)
        if char is not None: a[76:154, 141:182] = char
        Image.fromarray(a).save(self.d / name); return self.d / name

    def test_pair_search_finds_the_matching_minimap_phase(self):
        for i in range(4): self.frame(f's_b{i:02d}.png', hud=i)
        for i in range(3): self.frame(f'c_b{i:02d}.png', hud=i + 2, world=90)      # the 3D picture differs everywhere, the HUD matches at one phase
        out = self.d / 'o/pair.json'
        self.assertEqual(P.main(['_pair', '--stock', str(self.d / 's_b*.png'), '--cand', str(self.d / 'c_b*.png'), '--mask', str(self.mask), '--scene', 'hud', '--json', str(out)]), 0)
        r = json.loads(out.read_text())
        self.assertEqual((Path(r['stock']).name, Path(r['candidate']).name, r['changed_pixels'], r['max_diff'], r['pixels']), ('s_b02.png', 'c_b00.png', 0, 0, 64 * 45))
        for f in self.d.glob('c_b*.png'): f.unlink()
        self.frame('c_b00.png', hud=9)
        P.main(['_pair', '--stock', str(self.d / 's_b*.png'), '--cand', str(self.d / 'c_b*.png'), '--mask', str(self.mask), '--scene', 'hud', '--json', str(out)])
        r = json.loads(out.read_text())
        self.assertEqual((r['changed_pixels'], r['max_diff'], r['tried']), (64 * 45, 6, 4))
        with self.assertRaises(SystemExit): P.main(['_pair', '--stock', str(self.d / 'none*.png'), '--cand', str(self.d / 'c_b*.png'), '--json', str(out)])

    def test_sanity_on_frames(self):
        ref = self.frame('ref.png', char=(40, 60, 90))
        run = lambda cand, *more: (P.main(['_sanity', '--cand', str(cand), '--mask', str(self.mask), '--scene', 'hud', '--json', str(self.d / 's.json'), *more]),   # noqa: E731
                                   json.loads((self.d / 's.json').read_text()))
        self.assertEqual(run(self.frame('same.png', hud=5, char=(44, 62, 92)), '--ref', str(ref))[0], 0)       # a HUD change is not its business
        rc, doc = run(self.frame('nan.png', char=(0, 0, 0)), '--ref', str(ref))
        self.assertEqual(rc, 1); self.assertEqual(doc['verdict'], 'FAIL'); self.assertIn('character box: exactly-black', doc['fails'][0])
        rc, doc = run(self.frame('chrome.png', char=(215, 215, 220)), '--ref', str(ref))
        self.assertEqual(rc, 3); self.assertEqual(doc['fails'], []); self.assertTrue(any('saturation' in x for x in doc['flags']))
        rc, doc = run(self.frame('magenta.png', world=60, char=(255, 0, 255)), '--ref', str(ref))
        self.assertEqual(rc, 1); self.assertTrue(any('pure magenta' in x for x in doc['fails']))
        rc, doc = run(self.frame('dark.png', world=0), '--no-char')
        self.assertEqual(rc, 1); self.assertIsNone(doc['candidate'].get('char')); self.assertIn('is black', doc['fails'][0])
        self.assertEqual(doc['candidate']['frame']['pixels'], 320 * 180 - 64 * 45)


if __name__ == '__main__':
    unittest.main()
