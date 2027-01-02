#!/usr/bin/env python3
"""phase6_bringup: the Phase 6 live bring-up as one command, with a dry run, a HUD gate and rollback.

  phase6_bringup.py --all [--dry-run]                 steps 0 to 4 in order, stopping at the first failure
  phase6_bringup.py --step N [--step M ...]           0 preflight, 1 phase6 on the default host, 2 phase6h on the
                                                      pinned host, 3 the fast sets, 4 showcase and site inputs
  phase6_bringup.py --report                          the tables from what has been captured so far
  phase6_bringup.py --rollback                        put back what was live before the first step ran

It starts nothing by itself: every action is a command of the existing tools (tools/nxremix.py, the recipe's
scenes/tour.py and scenes/battlefield.py, core/critic/compare.py, core/shader_patcher/verify_sets,
tools/video_showcase.py), run with a time limit, its output kept in <out>/logs/. --dry-run prints each command with
its time limit and the paths it writes, runs none of them and reads nothing from the work folder.

Captures. A capture is one boot: `nxremix.py apply` when the size or the shader set changes, `nxremix.py run --name
p6b_<variant>_<tier>_<scene> --headless --detclock --mute` (the way the Phase 5 runs were made), tour.py to the scene
with a frame-counted burst, `nxremix.py stop`. It refuses to start while any dmhost process exists and never stops a
process it did not start. A finished capture is kept: a second invocation skips it (--force takes it again).

  variant   shader set (1800p / 4K)        host                what it is
  stock     stock                          recipe host         the game's own shaders at this size (HUD gate reference)
  p5        phase5_1800p / phase5          recipe host         the Phase 5 baseline
  p6        phase6_1800p / phase6          recipe host         step 1
  p6h       phase6h                        pinned p6 host      step 2: half-size AO only, as the recipe defines the set
  p6ht      phase6h + DM_CAMERA_BLOCK=1,   pinned p6 host      step 2: the same shaders with the camera block and the
            DM_HALF_RES_TEMPORAL=1                             history switched on from the command line
  p6fast    phase6_fast                    pinned p6 host      step 3: + half-size bounce (DM_HALF_RES_SSGI, slot 7)
  p6gfast   phase6g_fast (shell grass)     pinned p6 host      step 3

Checks on every Phase 6 capture:
  host     <run>/host.txt is the host the variant needs, <run>/env.txt keeps the save inside the run folder.
  HUD      the best frame pair over the two bursts (the minimap pulses), then core/critic/compare.py --strict-ui
           --ui-tol 0 on that pair; its exit status is the verdict. Any changed HUD pixel fails the step at once:
           the run is stopped and the state the step found is applied again.
  GPU      the median of @gpu_ms over frames last-260 to last-20 of frames.tsv (the window of the work folder's
           p4/bin/gpums.py, so the numbers compare with docs/phase5.md).
  markers  the pinned host's own log lines that say a pass ran (DM_HALF_RES_AO: run #, DM_CAMERA_BLOCK: block #,
           DM_HALF_RES_TEMPORAL: two, DM_HALF_RES_SSGI: the lit scene is). A missing one is flagged: the frame time is
           then the fallback's, not the feature's.
  sanity   step 3 only: black, white and pure-colour blocks and the brightness and saturation of the box where the
           player character stands, against the Phase 5 frame of the same scene. The limits (SANITY below) are
           guesses made offline: a hit means "look at the sheet", it is not a measurement of image quality.

Outcome of a step: PASS, FLAG (finished, something to look at) or FAIL (stopped, rolled back). Exit status 0, 2, 1.
Everything it writes goes to <work>/report/p6_bringup (or --out), never into this repository.
"""
import argparse, glob, hashlib, json, os, re, shlex, shutil, statistics, subprocess, sys, time
from collections import namedtuple
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GAME = 'fire-emblem-three-houses'
RECIPE = REPO / 'recipes' / GAME
REAL_DATA = Path.home() / 'Library/Application Support/nxnative'
TIERS = {'1080p': (1920, 1080), '1440p': (2560, 1440), '1800p': (3200, 1800), '4k': (3840, 2160)}
SITE_RES = {'1440p': '1440p', '1800p': '1800p', '4k': '4K'}
# tour name: (the name the site and the showcase use, the map cursor path from the spawn; one scene a boot, as p5run.sh)
SCENES = {
    'stable': ('Stable', 'Right,Down,Down'),
    'marketplace': ('Marketplace', 'Down,Down,Down,Down,Down'),
    'greenhouse': ('Greenhouse', 'Down,Down,Down,Down'),
    'academy': ('Officers Academy', 'Right'),
    'cathedral': ('Cathedral', 'Down,Down,Down,Down,Down,Up,Up,Up,Up,Up,Up'),
}
BATTLEFIELD = 'battlefield'
CAMERA_ENV = {'DM_CAMERA_BLOCK': '1', 'DM_CAMERA_BLOCK_TABLE': str(RECIPE / 'camera_uniforms.tsv'), 'DM_HALF_RES_TEMPORAL': '1'}
VARIANTS = {
    'stock': {'label': 'Stock shaders', 'sets': {t: 'stock' for t in TIERS}},
    'p5': {'label': 'Phase 5', 'sets': {'1440p': 'phase5_1440p', '1800p': 'phase5_1800p', '4k': 'phase5'}},
    'p6': {'label': 'phase6', 'sets': {'1440p': 'phase6_1440p', '1800p': 'phase6_1800p', '4k': 'phase6'}},
    'p6h': {'label': 'phase6h', 'sets': {t: 'phase6h' for t in TIERS}, 'pinned': True, 'markers': ('ao',)},
    'p6ht': {'label': 'phase6h + camera + history', 'sets': {t: 'phase6h' for t in TIERS}, 'pinned': True, 'env': CAMERA_ENV,
             'markers': ('ao', 'camera', 'history')},
    'p6fast': {'label': 'phase6_fast', 'sets': {t: 'phase6_fast' for t in TIERS}, 'pinned': True,
               'markers': ('ao', 'camera', 'history', 'bounce')},
    'p6gfast': {'label': 'phase6g_fast', 'sets': {t: 'phase6g_fast' for t in TIERS}, 'pinned': True, 'grass': True,
                'markers': ('ao', 'camera', 'history', 'bounce')},
}
MARKERS = {'ao': 'DM_HALF_RES_AO: run #', 'camera': 'DM_CAMERA_BLOCK: block #', 'history': 'DM_HALF_RES_TEMPORAL: two ',
           'bounce': 'DM_HALF_RES_SSGI: the lit scene is'}
HOST_STRINGS = (b'DM_HALF_RES_AO', b'DM_CAMERA_BLOCK', b'DM_HALF_RES_TEMPORAL', b'DM_HALF_RES_SSGI', b'shotf')
PREFLIGHT_SETS = ('phase6_1800p', 'phase6h', 'phase6_fast', 'phase6g_fast')
PINNED_COMMIT = '48b3fabc'
BOOT_SECONDS = 220          # one capture, measured on the p5F runs (env.txt to the last frames.tsv write: 3 min 38 s)
ASSUMED = {'tier': '1800p', 'shadows': 4096, 'shaders': 'phase5_1800p', 'patches_file': None}   # docs/phase6_staging_ready.md, section 6
# The box the player character fills on an arrival frame (fractions of the frame; read off the Stable and Cathedral frames).
CHAR_BOX = (0.44, 0.42, 0.57, 0.86)
# Offline guesses, never checked against a broken live frame. pp = percentage points over the reference frame.
# Set so that the stock-shader to Phase 5 change (a larger change of look than Phase 5 to 6) passes on all five scenes of the
# p5F captures: there the character box gains at most 3.3 pp of exactly-black pixels (a black cloak in the dark Cathedral) and
# the 3D picture 3.2 pp; a first set of limits at 2 pp and 1 pp failed that frame.
SANITY = {
    'frame_min_luma': 3.0,      # FAIL: the whole 3D picture is black
    'pure_pct': 0.05,           # FAIL: pure magenta or pure green pixels (a shader writing garbage), % of the 3D picture
    'char_black_pp': 15.0,      # FAIL: new exactly-black pixels in the character box
    'char_white_pp': 10.0,      # FAIL: new exactly-white pixels in the character box
    'char_luma_lo': 0.5,        # FLAG: character box mean brightness under this times the reference
    'char_luma_hi': 1.8,        # FLAG: ... or over this (a mirror character reflects the bright scene)
    'char_sat_ratio': 0.5,      # FLAG: character box saturation under this times the reference (chrome is grey)
    'char_spec_pp': 5.0,        # FLAG: new near-white (luma 240+) pixels in the character box
    'frame_black_pp': 6.0,      # FLAG: new exactly-black pixels in the 3D picture
    'frame_white_pp': 3.0,      # FLAG: new exactly-white pixels in the 3D picture
    'abs_block_pct': 5.0,       # FLAG, no reference frame (battlefield): exactly-black or exactly-white share
}

Result = namedtuple('Result', 'rc out')


class StepFail(Exception):
    """The step cannot go on. The run is stopped and the state the step found is applied again."""


class CaptureError(Exception):
    """One boot did not give a usable capture. Tried again up to --retries times."""


def real_runner(argv, timeout, cwd) -> Result:
    try:
        p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, errors='replace', timeout=timeout)
        return Result(p.returncode, (p.stdout or '') + (p.stderr or ''))
    except subprocess.TimeoutExpired as e:
        got = ''.join(x.decode(errors='replace') if isinstance(x, bytes) else (x or '') for x in (e.stdout, e.stderr))
        return Result(124, got + f'\n[phase6_bringup] time limit of {timeout} s reached')
    except OSError as e:
        return Result(127, str(e))


def guard_out(path) -> Path:
    p = Path(path).expanduser().resolve()
    for bad, why in ((REPO, 'this repository (captures and reports are game-derived)'), (REAL_DATA.resolve(), 'the real save folder')):
        if p == bad or bad in p.parents: raise SystemExit(f'refusing to write {p}: inside {why}')
    return p


def gpu_median(frames_tsv):
    """(median @gpu_ms, frames used) over frames last-260 .. last-20: the window of the work folder's p4/bin/gpums.py."""
    rows = {}
    try:
        with open(frames_tsv, errors='replace') as f:
            for line in f:
                p = line.rstrip('\n').split('\t')
                if len(p) >= 3 and p[1] == '@gpu_ms':
                    try: rows[int(p[0])] = float(p[2])
                    except ValueError: pass
    except OSError:
        return None, 0
    if not rows: return None, 0
    last = max(rows)
    win = [v for f, v in rows.items() if last - 260 <= f <= last - 20]
    return (statistics.median(win), len(win)) if win else (None, 0)


def fps_of(ms) -> float: return 1000 / max(ms, 16.67)


def cell(ms) -> str: return '-' if ms is None else f'{ms:.1f} ms ({fps_of(ms):.0f} fps)'


def read_markers(log_text, want) -> dict:
    return {'missing': [k for k in want if MARKERS[k] not in log_text],
            'ignored': sorted(set(re.findall(r'(DM_[A-Z_]+)=\S*: ignored', log_text))),
            'red': sum('[RED]' in line for line in log_text.splitlines())}


def dmhost_processes(ps_text) -> list:
    """(pid, path) of every process whose executable is named dmhost*: the pinned host is dmhost-<chain>, which
    `pgrep -x dmhost` does not see."""
    out = []
    for line in ps_text.splitlines():
        pid, _, comm = line.strip().partition(' ')
        if pid.isdigit() and Path(comm.strip()).name.startswith('dmhost'): out.append((int(pid), comm.strip()))
    return out


def tree_digest(root: Path) -> str:
    """One hash over the relative paths, sizes and contents of a folder (the seed save). Reads only."""
    h = hashlib.sha256()
    for p in sorted(x for x in root.rglob('*') if x.is_file()):
        h.update(f'{p.relative_to(root)}\0{p.stat().st_size}\0'.encode()); h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def sanity_verdict(cand: dict, ref=None, limits=SANITY) -> tuple:
    """(fails, flags) from the statistics frame_stats gives for the candidate frame and, when there is one, the reference."""
    fails, flags, L = [], [], limits
    f, c = cand['frame'], cand.get('char')
    if f['luma_mean'] < L['frame_min_luma']: fails.append(f'the 3D picture is black (mean luma {f["luma_mean"]:.1f})')
    if f['pure_pct'] > L['pure_pct']: fails.append(f'{f["pure_pct"]:.3f}% pure magenta or green pixels')
    if ref is None:
        for k in ('black_pct', 'white_pct'):
            if f[k] > L['abs_block_pct']: flags.append(f'{f[k]:.1f}% of the 3D picture is exactly {k[:5]}')
        return fails, flags
    rf, rc = ref['frame'], ref.get('char')
    for k, lim in (('black_pct', 'frame_black_pp'), ('white_pct', 'frame_white_pp')):
        if f[k] - rf[k] > L[lim]: flags.append(f'exactly-{k[:5]} pixels in the 3D picture: {rf[k]:.2f}% to {f[k]:.2f}%')
    if c and rc and c['pixels'] and rc['pixels']:
        for k, lim in (('black_pct', 'char_black_pp'), ('white_pct', 'char_white_pp')):
            if c[k] - rc[k] > L[lim]: fails.append(f'character box: exactly-{k[:5]} pixels {rc[k]:.2f}% to {c[k]:.2f}%')
        ratio = c['luma_mean'] / max(rc['luma_mean'], 1e-6)
        if not L['char_luma_lo'] <= ratio <= L['char_luma_hi']: flags.append(f'character box brightness is {ratio:.2f} times the reference')
        sat = c['sat_mean'] / max(rc['sat_mean'], 1e-6)
        if sat < L['char_sat_ratio']: flags.append(f'character box saturation is {sat:.2f} times the reference')
        if c['spec_pct'] - rc['spec_pct'] > L['char_spec_pp']: flags.append(f'character box near-white pixels: {rc["spec_pct"]:.2f}% to {c["spec_pct"]:.2f}%')
    return fails, flags


# ---- image work: run by the work folder's venv (numpy, Pillow) as `phase6_bringup.py _pair | _sanity` -------------------

def _critic():
    sys.path.insert(0, str(REPO))
    import numpy as np
    from core.critic import compare
    return np, compare


def best_pair(stocks, cands, mask, scene):
    """The (stock, candidate) frames of two bursts whose HUD boxes differ least; stops at the first pair with none."""
    np, C = _critic()

    def crops(p):
        a = C.load_rgb(Path(p)); h, w = a.shape[:2]
        return (w, h), [a[y0:y1, x0:x1].astype(np.int16) for x0, y0, x1, y1 in (b['rect'] for b in C.load_mask(Path(mask), scene, (w, h))['boxes'])]
    S = [(p, *crops(p)) for p in stocks]
    best, tried = None, 0
    for cp in cands:
        csize, cc = crops(cp)
        for sp, ssize, sc in S:
            if ssize != csize: raise SystemExit(f'sizes differ: {sp} is {ssize}, {cp} is {csize}')
            tried += 1
            d = [np.abs(x - y).max(axis=2) for x, y in zip(sc, cc)]
            got = (sum(int((x > 0).sum()) for x in d), max([int(x.max()) for x in d if x.size] or [0]))
            if best is None or got < best[0]: best = (got, sp, cp, sum(x.shape[0] * x.shape[1] for x in d), csize)
            if got[0] == 0: break
        if best and best[0][0] == 0: break
    if best is None: raise SystemExit('no frame pair to compare')
    return {'stock': str(best[1]), 'candidate': str(best[2]), 'changed_pixels': best[0][0], 'max_diff': best[0][1],
            'pixels': best[3], 'size': list(best[4]), 'tried': tried, 'stock_frames': len(stocks), 'candidate_frames': len(cands)}


def frame_stats(path, mask=None, scene=None, char_box=CHAR_BOX) -> dict:
    np, C = _critic()
    a = C.load_rgb(Path(path)); h, w = a.shape[:2]
    world = np.ones((h, w), bool)
    if mask:
        for x0, y0, x1, y1 in (b['rect'] for b in C.load_mask(Path(mask), scene, (w, h))['boxes']): world[y0:y1, x0:x1] = False

    def stats(m):
        n = int(m.sum())
        if not n: return {'pixels': 0}
        px = a[m].astype(np.float64); mx, mn = px.max(axis=1), px.min(axis=1)
        y = px @ np.array([0.2126, 0.7152, 0.0722])
        pure = ((px[:, 0] >= 250) & (px[:, 2] >= 250) & (px[:, 1] <= 5)) | ((px[:, 1] >= 250) & (px[:, 0] <= 5) & (px[:, 2] <= 5))
        pc = lambda b: round(float(b.mean()) * 100, 4)                                          # noqa: E731
        return {'pixels': n, 'black_pct': pc(mx == 0), 'white_pct': pc(mn == 255), 'pure_pct': pc(pure), 'spec_pct': pc(y >= 240),
                'luma_mean': round(float(y.mean()), 3), 'sat_mean': round(float(((mx - mn) / np.maximum(mx, 1)).mean()), 4)}
    out = {'file': str(path), 'size': [w, h], 'frame': stats(world)}
    if char_box:
        box = np.zeros((h, w), bool)
        box[int(char_box[1] * h):int(char_box[3] * h), int(char_box[0] * w):int(char_box[2] * w)] = True
        out['char'] = stats(box & world)
    return out


def tool_main(argv) -> int:
    ap = argparse.ArgumentParser(prog='phase6_bringup.py ' + argv[0])
    ap.add_argument('--mask'); ap.add_argument('--scene'); ap.add_argument('--json', required=True)
    if argv[0] == '_pair':
        ap.add_argument('--stock', required=True, help='glob'); ap.add_argument('--cand', required=True, help='glob')
        a = ap.parse_args(argv[1:])
        stocks, cands = sorted(glob.glob(a.stock)), sorted(glob.glob(a.cand))
        if not stocks or not cands: raise SystemExit(f'no frames: {len(stocks)} match {a.stock}, {len(cands)} match {a.cand}')
        out, rc = best_pair(stocks, cands, a.mask, a.scene), 0
    else:
        ap.add_argument('--cand', required=True); ap.add_argument('--ref'); ap.add_argument('--no-char', action='store_true')
        a = ap.parse_args(argv[1:])
        box = None if a.no_char else CHAR_BOX
        cand = frame_stats(a.cand, a.mask, a.scene, box)
        ref = frame_stats(a.ref, a.mask, a.scene, box) if a.ref else None
        fails, flags = sanity_verdict(cand, ref)
        out = {'verdict': 'FAIL' if fails else 'FLAG' if flags else 'PASS', 'fails': fails, 'flags': flags, 'candidate': cand,
               'reference': ref, 'limits': SANITY, 'char_box': box}
        rc = 1 if fails else 3 if flags else 0
    guard_out(a.json).parent.mkdir(parents=True, exist_ok=True)
    Path(a.json).write_text(json.dumps(out, indent=1) + '\n')
    return rc


# ---- the ladder -------------------------------------------------------------------------------------------------------

class Bringup:
    def __init__(self, a, runner=real_runner, say=print):
        self.a, self.runner, self.say, self.dry = a, runner, say, a.dry_run
        self.cfg = cfg = json.loads((RECIPE / 'game.json').read_text())
        self.work = Path(a.work or os.environ.get('NXREMIX_WORK') or cfg['work']).expanduser()
        self.host = Path(cfg['host']).expanduser()
        self.pinned = Path(a.pinned_host or cfg['shaders'].get('set_host', {}).get('phase6_fast', cfg['host'])).expanduser()
        self.out = guard_out(a.out or self.work / 'report/p6_bringup')
        self.vpy = self.work / 'venv/bin/python'
        self.mask = RECIPE / 'ui_masks.json'
        self.scenes = self._names(a.scenes, SCENES, '--scenes')
        self.profile_scenes = self._names(a.profile_scenes, SCENES, '--profile-scenes')
        self.tiers = self._names(a.tiers, {t: 0 for t in VARIANTS['p5']['sets']}, '--tiers')
        try: self.burst = tuple(int(x) for x in a.burst.split(','))
        except ValueError: self.burst = ()
        if len(self.burst) != 2 or min(self.burst) < 1: raise SystemExit(f'--burst {a.burst}: use N,STEP (20,3)')
        for v in VARIANTS.values():
            for s in set(v['sets'].values()):
                if s not in cfg['shaders']['sets']: raise SystemExit(f'the recipe has no shader set `{s}`: is this checkout the Phase 6 staging branch?')
        self.session_path = self.out / 'session.json'
        self.s = {'captures': {}, 'gates': {}, 'sanity': {}, 'deltas': {}, 'steps': {}}
        if not self.dry and self.session_path.is_file(): self.s.update(json.loads(self.session_path.read_text()))
        self.live = None            # (tier, shader set) the work copy holds, as far as this process knows
        self.entry = None
        self.planned, self.fresh = set(), set()
        self.n_cmd = self.n_capture = self.n_apply = 0

    @staticmethod
    def _names(text, known, flag):
        got = [x for x in text.split(',') if x]
        bad = [x for x in got if x not in known]
        if bad or not got: raise SystemExit(f'{flag} {text}: choose from {", ".join(known)}')
        return got

    # ---- plumbing ---------------------------------------------------------------------------------------------------
    def save(self):
        if self.dry: return
        self.out.mkdir(parents=True, exist_ok=True)
        tmp = self.session_path.with_name('session.json.tmp')
        tmp.write_text(json.dumps(self.s, indent=1, sort_keys=True) + '\n'); os.replace(tmp, self.session_path)

    def cmd(self, tag, argv, timeout, writes=(), cwd=None) -> Result:
        """Run one command with a time limit (dry run: print it). Its output goes to <out>/logs/NNN_<tag>.log."""
        argv = [str(x) for x in argv]
        self.n_cmd += 1
        if self.dry:
            self.say(f'  $ {shlex.join(argv)}')
            self.say(f'      time limit {timeout} s' + (f'; in {cwd}' if cwd else ''))
            for w in writes: self.say(f'      writes {w}')
            return Result(0, '')
        t0 = time.time()
        r = self.runner(argv, timeout=timeout, cwd=str(cwd or REPO))
        logs = self.out / 'logs'; logs.mkdir(parents=True, exist_ok=True)
        (logs / f'{self.n_cmd:03d}_{tag}.log').write_text(f'$ {shlex.join(argv)}\n# exit {r.rc}, {time.time() - t0:.1f} s, limit {timeout} s\n{r.out}')
        return r

    def nxremix(self, *args):
        return [sys.executable, REPO / 'tools/nxremix.py', args[0], '--game', GAME, *(['--work', self.work] if self.a.work else []), *args[1:]]

    def run_dir(self, name) -> Path: return self.work / 'runs' / name

    @staticmethod
    def run_name(v, tier, scene) -> str: return f'p6b_{v}_{tier}_{scene}'

    def cap(self, v, tier, scene):
        c = self.s['captures'].get(self.run_name(v, tier, scene))
        return c if c and c.get('ok') else None

    def have(self, name) -> bool:
        if self.dry: return name in self.planned
        if self.a.force and name not in self.fresh: return False
        c = self.s['captures'].get(name)
        return bool(c and c.get('ok') and Path(c['shot']).is_file())

    # ---- state ------------------------------------------------------------------------------------------------------
    def status(self) -> dict:
        r = self.cmd('status', self.nxremix('status', '--json'), 120)
        if r.rc: raise StepFail(f'nxremix.py status failed: {r.out.strip()[-400:]}')
        try: return json.loads(r.out[r.out.index('{'):])
        except ValueError: raise StepFail('nxremix.py status --json did not print JSON') from None

    def enter(self) -> dict:
        """What the work copy holds now. The first one seen is kept as the origin --rollback returns to."""
        if self.dry:
            st = dict(ASSUMED)
            if self.live is None:
                self.say(f'  assumed live state (a dry run reads nothing): {st["tier"]}, shadow map {st["shadows"]}, shaders {st["shaders"]}')
                self.live = (st['tier'], st['shaders'])
            return {**st, 'tier': self.live[0], 'shaders': self.live[1]}
        s = self.status()
        tier = next((t for t, wh in TIERS.items() if s.get('res') and tuple(s['res']) == wh), None)
        if tier is None: raise StepFail(f'the binary does not hold one known render size ({s.get("res")}): fix that first (nxremix.py status)')
        st = {'tier': tier, 'shadows': s.get('shadows'), 'shaders': s['shaders'], 'patches_file': s.get('patches_file')}
        self.live = (tier, s['shaders'])
        if 'origin' not in self.s: self.s['origin'] = st; self.save()
        return st

    def switch(self, tier, shaders):
        if self.live == (tier, shaders): return
        self.n_apply += 1
        self.say(f'apply {tier}, shaders {shaders}')
        r = self.cmd(f'apply_{shaders}_{tier}', self.nxremix('apply', '--res', tier, '--shaders', shaders), self.a.build_timeout,
                     writes=[self.work / 'cli/dm', self.work / 'cli/shaders' / shaders] if shaders != 'stock' else [self.work / 'cli/dm'])
        if r.rc: raise StepFail(f'apply --res {tier} --shaders {shaders} failed: {r.out.strip()[-600:]}')
        self.live = (tier, shaders)

    def restore(self, st, why):
        if self.live == (st['tier'], st['shaders']): return
        self.say(f'{why}: back to {st["tier"]}, shadow map {st["shadows"]}, shaders {st["shaders"]}')
        argv = self.nxremix('apply', '--res', st['tier'], '--shaders', st['shaders'])
        if st.get('shadows'): argv += ['--shadows', st['shadows']]
        if st.get('patches_file'): argv += ['--patches', st['patches_file']]
        r = self.cmd(f'restore_{st["shaders"]}', argv, self.a.build_timeout, writes=[self.work / 'cli'])
        if r.rc: raise StepFail(f'ROLLBACK FAILED, the work copy is in an unknown state: {r.out.strip()[-600:]}')
        self.live = (st['tier'], st['shaders'])

    def no_dmhost(self):
        r = self.cmd('ps', ['ps', '-axww', '-o', 'pid=,comm='], 20)
        if self.dry: return []
        if r.rc: raise StepFail(f'ps failed: {r.out.strip()[-200:]}')
        return dmhost_processes(r.out)

    # ---- capture ----------------------------------------------------------------------------------------------------
    def capture(self, v, tier, scene, optional=False):
        """One boot of `v` at `tier` to `scene`. → the run name, or None when an optional capture did not work."""
        V, name = VARIANTS[v], self.run_name(v, tier, scene)
        if self.have(name):
            if not self.dry: self.say(f'capture {name}: kept from before ({cell(self.s["captures"][name]["gpu_ms"])})')
            return name
        self.switch(tier, V['sets'][tier])
        self.say(f'capture {name}: {V["label"]}, {tier}, {scene}')
        last = None
        for attempt in range(1 if optional else self.a.retries + 1):
            try:
                self._capture_once(v, tier, scene, name); break
            except CaptureError as e:
                last = e; self.say(f'  attempt {attempt + 1} failed: {e}')
        else:
            self.s['captures'][name] = {'ok': False, 'variant': v, 'tier': tier, 'scene': scene, 'error': str(last)}; self.save()
            if optional: return None
            raise StepFail(f'{name}: no capture after {self.a.retries + 1} attempt(s): {last}')
        self.fresh.add(name); self.planned.add(name); self.n_capture += 1
        return name

    def _capture_once(self, v, tier, scene, name):
        V, d = VARIANTS[v], self.run_dir(name)
        host = self.pinned if V.get('pinned') else self.host
        busy = self.no_dmhost()
        if busy: raise StepFail('a dmhost is already running (' + ', '.join(f'pid {p} {c}' for p, c in busy) + '): quit it first; this tool never stops a process it did not start')
        extra = {'DM_NVN_GPUPROF': 'every:300', **V.get('env', {})}
        start = self.nxremix('run', '--name', name, '--headless', '--detclock', '--mute', *(x for k, val in extra.items() for x in ('--env', f'{k}={val}')),
                             *(['--experimental-grass'] if V.get('grass') else []))
        n, step = self.burst
        if scene == BATTLEFIELD:
            route = [sys.executable, RECIPE / 'scenes/battlefield.py', name, '--settle', self.a.settle, '--burst', f'{n},{step}']
        else:
            route = [sys.executable, RECIPE / 'scenes/tour.py', name, '--fpress', '--no-save-refs', '--dest', f'{scene}={SCENES[scene][1]}',
                     '--settle', self.a.settle, '--burst', f'{n},{step}']
        if self.dry:
            self.say(f'  host {host}')
            self.say('  host switches from the recipe: ' + ' '.join(f'{k}={val}' for k, val in {**self.cfg.get('env', {}), **self.cfg['shaders'].get('set_env', {}).get(V['sets'][tier], {})}.items()))
        t0 = time.time()
        r = self.cmd(f'start_{name}', start, 90, writes=[d, d / 'log.txt', d / 'frames.tsv', d / 'save (a copy of the seed save)'])
        try:
            if r.rc: raise CaptureError(f'the host was not started: {r.out.strip()[-500:]}')
            if not self.dry: self._check_run(d, host, extra)
            r = self.cmd(f'route_{name}', route, self.a.capture_timeout, writes=[d / 'shots' / f'{scene}.png', d / 'shots' / f'{scene}_b00..b{n - 1:02d}.png'])
            if r.rc: raise CaptureError(f'the route to {scene} failed (exit {r.rc}): {r.out.strip()[-300:]}')
            if not self.dry:                                     # the last burst shot is written a few frames after the route returns
                for _ in range(40):
                    if len(list((d / 'shots').glob(f'{scene}_b[0-9]*.png'))) >= n: time.sleep(0.5); break
                    time.sleep(0.25)
        finally:
            self.cmd(f'stop_{name}', self.nxremix('stop', '--name', name), 60)
        if self.dry: return
        shot, bursts = d / 'shots' / f'{scene}.png', sorted((d / 'shots').glob(f'{scene}_b[0-9]*.png'))
        if not shot.is_file() or not shot.stat().st_size: raise CaptureError(f'no {shot.name} in {d / "shots"}')
        if len(bursts) < n - 1: raise CaptureError(f'{len(bursts)} of {n} burst frames (frame-counted shots need a host with shotf)')
        ms, frames = gpu_median(d / 'frames.tsv')
        if ms is None or frames < 120: raise CaptureError(f'{frames} @gpu_ms frames in the timing window of {d / "frames.tsv"}: the run ended too early')
        log = (d / 'log.txt').read_text(errors='replace') if (d / 'log.txt').is_file() else ''
        self.s['captures'][name] = {'ok': True, 'variant': v, 'tier': tier, 'scene': scene, 'set': V['sets'][tier], 'host': str(host),
                                    'gpu_ms': round(ms, 3), 'gpu_frames': frames, 'shot': str(shot), 'bursts': len(bursts),
                                    'burst_glob': str(d / 'shots' / f'{scene}_b[0-9]*.png'), 'log': str(d / 'log.txt'),
                                    'gpuprof': '[gpuprof] frame' in log, 'markers': read_markers(log, V.get('markers', ())),
                                    'seconds': round(time.time() - t0), 'when': time.strftime('%Y-%m-%d %H:%M:%S')}
        self.save()
        self.say(f'  GPU median {ms:.1f} ms ({fps_of(ms):.0f} fps) over {frames} frames')

    def _check_run(self, d, host, extra):
        """The started run is the one that was asked for: its host, its switches, and a save that stays in the run folder."""
        got = (d / 'host.txt').read_text().strip() if (d / 'host.txt').is_file() else ''
        if not got or Path(got).resolve() != host.resolve(): raise StepFail(f'{d.name} was started on {got or "an unknown host"}, not on {host}')
        env = dict(line.split('=', 1) for line in (d / 'env.txt').read_text().splitlines() if '=' in line) if (d / 'env.txt').is_file() else {}
        save = Path(env.get('DM_SAVE', '/')).resolve()
        if d.resolve() not in save.parents or env.get('DM_SAVE_SYNC') != '0': raise StepFail(f'{d.name}: the save is not sandboxed (DM_SAVE={env.get("DM_SAVE")}, DM_SAVE_SYNC={env.get("DM_SAVE_SYNC")})')
        wrong = [k for k, val in extra.items() if env.get(k) != str(val)]
        if wrong: raise StepFail(f'{d.name}: switch(es) not in the host environment: {", ".join(wrong)}')

    # ---- checks -----------------------------------------------------------------------------------------------------
    def gate_ref(self, tier, scene):
        """The reference a HUD gate compares with: this session's stock-shader capture, else its Phase 5 capture."""
        for v in (['stock'] if self.a.gate_ref == 'stock' else []) + ['p5']:
            if self.have(self.run_name(v, tier, scene)): return v
        return None

    def gate(self, v, tier, scene, ref=None):
        """Strict HUD gate of capture `v` against the reference. → {'verdict': PASS | FAIL, ...} or None with no reference."""
        ref = ref or self.gate_ref(tier, scene)
        if ref is None or ref == v:
            self.say(f'  HUD gate: no reference capture for {scene} at {tier}, not gated'); return None
        cand, refn = self.run_name(v, tier, scene), self.run_name(ref, tier, scene)
        old = self.s['gates'].get(cand)
        if not self.dry and old and old['ref'] == refn and not {cand, refn} & self.fresh: return old
        g = self.out / 'gate'
        pj, mj, sheet = g / f'{cand}.pair.json', g / f'{cand}.json', g / f'{cand}.png'
        globs = [str(self.run_dir(n) / 'shots' / f'{scene}_b[0-9]*.png') for n in (refn, cand)]
        common = ['--mask', self.mask, '--scene', self.a.mask_scene]
        r = self.cmd(f'pair_{cand}', [self.vpy, '-I', Path(__file__).resolve(), '_pair', '--stock', globs[0], '--cand', globs[1], *common, '--json', pj], 900, writes=[pj])
        best = {'stock': '<best reference frame>', 'candidate': '<best candidate frame>'}
        if not self.dry:
            if r.rc: raise StepFail(f'HUD pair search failed for {cand}: {r.out.strip()[-400:]}')
            best = json.loads(pj.read_text())
        r = self.cmd(f'gate_{cand}', [self.vpy, '-I', REPO / 'core/critic/compare.py', best['stock'], best['candidate'], *common,
                                      '--strict-ui', '--ui-tol', '0', '--json', mj, '--sheet', sheet], 300, writes=[mj, sheet])
        if self.dry: return {'verdict': 'PASS', 'ref': refn}
        if r.rc not in (0, 1): raise StepFail(f'compare.py could not judge {cand} (exit {r.rc}): {r.out.strip()[-400:]}')
        verdict = 'PASS' if r.rc == 0 else 'FAIL'
        if (verdict == 'PASS') != (best['changed_pixels'] == 0):
            raise StepFail(f'{cand}: the pair search counted {best["changed_pixels"]} changed HUD pixel(s) but compare.py says {verdict}: not trusting either')
        out = {'verdict': verdict, 'ref': refn, 'changed_pixels': best['changed_pixels'], 'max_diff': best['max_diff'], 'pixels': best['pixels'],
               'stock_frame': best['stock'], 'candidate_frame': best['candidate'], 'tried': best['tried'], 'json': str(mj), 'sheet': str(sheet)}
        self.s['gates'][cand] = out; self.save()
        self.say(f'  HUD gate against {refn}: {verdict}, {out["changed_pixels"]} of {out["pixels"]} pixels changed, max difference {out["max_diff"]} ({out["tried"]} pair(s) tried)')
        return out

    def gate_or_fail(self, v, tier, scene):
        g = self.gate(v, tier, scene)
        if g and g['verdict'] == 'FAIL':
            raise StepFail(f'HUD regression in {self.run_name(v, tier, scene)}: {g["changed_pixels"]} of {g["pixels"]} HUD pixels changed against {g["ref"]} '
                           f'(max difference {g["max_diff"]}); sheet {g["sheet"]}')
        return g

    def sanity(self, v, tier, scene, ref='p5'):
        cand = self.run_name(v, tier, scene)                                     # two frames, a second or two: never reused, so a changed limit counts
        j = self.out / 'sanity' / f'{cand}.json'
        argv = [self.vpy, '-I', Path(__file__).resolve(), '_sanity', '--cand', self.run_dir(cand) / 'shots' / f'{scene}.png', '--json', j]
        refn = self.run_name(ref, tier, scene) if ref else None
        if scene == BATTLEFIELD: argv += ['--no-char']                                   # the map view: no player in the middle, no HUD mask
        else: argv += ['--mask', self.mask, '--scene', self.a.mask_scene]
        if refn and self.have(refn): argv += ['--ref', self.run_dir(refn) / 'shots' / f'{scene}.png']
        r = self.cmd(f'sanity_{cand}', argv, 300, writes=[j])
        if self.dry: return {'verdict': 'PASS'}
        if r.rc not in (0, 1, 3) or not j.is_file(): raise StepFail(f'the sanity check could not read {cand} (exit {r.rc}): {r.out.strip()[-400:]}')
        doc = json.loads(j.read_text())
        out = {'verdict': doc['verdict'], 'fails': doc['fails'], 'flags': doc['flags'], 'json': str(j)}
        self.s['sanity'][cand] = out; self.save()
        self.say(f'  sanity: {out["verdict"]}' + ''.join(f'\n    {x}' for x in out['fails'] + out['flags']))
        return out

    def marker_flags(self, name) -> list:
        if self.dry: return []
        m = self.s['captures'][name]['markers']
        out = [f'{name}: the host log has no "{MARKERS[k]}" line: that pass did not run, the frame time is the fallback\'s' for k in m['missing']]
        out += [f'{name}: the host ignored {k}' for k in m['ignored']]
        if m['red']: out.append(f'{name}: {m["red"]} [RED] line(s) in {self.s["captures"][name]["log"]}')
        return out

    def delta(self, v, tier, scene, base='p5'):
        """Frame-time change of `v` against `base` on one scene, logged and kept. → a flag when it is not a drop."""
        c, b = self.cap(v, tier, scene), self.cap(base, tier, scene)
        if not c or not b: return None
        d = c['gpu_ms'] - b['gpu_ms']
        line = (f'{SCENES[scene][0]} {tier}: {VARIANTS[base]["label"]} {b["gpu_ms"]:.1f} ms -> {VARIANTS[v]["label"]} {c["gpu_ms"]:.1f} ms: '
                f'{d:+.2f} ms ({d / b["gpu_ms"] * 100:+.1f}%)')
        self.s['deltas'][f'{v}|{base}|{tier}|{scene}'] = {'variant': v, 'base': base, 'tier': tier, 'scene': scene, 'ms': round(d, 3),
                                                        'pct': round(d / b['gpu_ms'] * 100, 2), 'line': line}
        self.save(); self.say('  delta ' + line)
        return None if d < 0 else f'no frame-time drop: {line}'

    # ---- steps ------------------------------------------------------------------------------------------------------
    def step0(self):
        """Preflight: reads only."""
        rows = []                                               # (PASS | WARN | FAIL, what, detail)

        def add(ok, what, detail='', warn=False): rows.append(('PASS' if ok else 'WARN' if warn else 'FAIL', what, detail))
        sets = [s for s in PREFLIGHT_SETS]
        compile_cmd = [sys.executable, '-m', 'core.shader_patcher.verify_sets', '--game', GAME, '--sets', *sets, '--res', self.tiers[0], '--jobs', self.a.jobs]
        if self.dry:
            for what in (f'pinned host exists, is executable and carries its switches: {self.pinned}', f'pinned host worktree is at {self.a.host_commit}',
                         f'recipe host exists: {self.host}', 'no dmhost process (any executable named dmhost*)', f'seed save present and unchanged: {self.work / "seed/save"}',
                         'work copy: one render size, shadow map 4096, no problems', 'venv has numpy and Pillow', 'route references, camera table, texture cache, free disk space',
                         'ffmpeg, the site checkout and the portfolio worktree (step 4; warnings only)', f'shader sets build: {", ".join(sets)}'):
                self.say(f'  check: {what}')
            self.cmd('git_host', ['git', '-C', self.pinned.parents[4], 'rev-parse', '--short=8', 'HEAD'], 20)
            self.no_dmhost(); self.cmd('status', self.nxremix('status', '--json'), 120)
            self.cmd('venv', [self.vpy, '-I', '-c', 'import numpy, PIL'], 60)
            if not self.a.skip_compile: self.cmd('verify_sets', compile_cmd, 1200)
            return 'PASS', []
        for h, name, strings in ((self.pinned, 'pinned host', HOST_STRINGS), (self.host, 'recipe host', (b'shotf', b'DM_EXPOSE_SCENE_GBUF'))):
            ok = h.is_file() and os.access(h, os.X_OK)
            add(ok, f'{name} exists', str(h))
            if ok:
                data = h.read_bytes(); missing = [s.decode() for s in strings if s not in data]
                add(not missing, f'{name} carries its switches', 'missing: ' + ', '.join(missing) if missing else ', '.join(s.decode() for s in strings))
        r = self.cmd('git_host', ['git', '-C', self.pinned.parents[4], 'rev-parse', '--short=8', 'HEAD'], 20)
        head = r.out.strip().splitlines()[-1] if r.rc == 0 and r.out.strip() else None
        add(head == self.a.host_commit, f'pinned host worktree is at {self.a.host_commit}', head or 'could not ask git', warn=head is None)
        busy = self.no_dmhost()
        add(not busy, 'no dmhost process', ', '.join(f'pid {p} {c}' for p, c in busy) or 'none')
        seed = self.work / 'seed/save'
        if seed.is_dir() and any(p.is_file() for p in seed.rglob('*')):
            dg = tree_digest(seed)
            if self.a.accept_seed or 'seed' not in self.s: self.s['seed'] = dg; self.save()
            add(self.s['seed'] == dg, 'seed save present and unchanged', dg[:16] if self.s['seed'] == dg else
                f'it changed since the first preflight ({self.s["seed"][:16]} then, {dg[:16]} now); --accept-seed if that was on purpose')
        else: add(False, 'seed save present', f'{seed} is missing or empty (tools/nxr.py seed)')
        try:
            s = self.status()
            add(not s.get('problems') and not s['run']['problems'], 'work copy has no problems', '; '.join(s.get('problems', []) + s['run']['problems']) or f'{s.get("res")}, shaders {s["shaders"]}')
            add(s.get('shadows') == 4096, 'shadow map is 4096', f'{s.get("shadows")} (pcss assumes 4096: nxremix.py apply --shadows 4096)')
            add(bool(s.get('res')) and tuple(s['res']) == TIERS[self.tiers[0]], f'render size is {self.tiers[0]}', f'{s.get("res")} (the first apply changes it)', warn=True)
            add(not s.get('patches_file'), 'shaders are the recipe\'s, not a Studio preset', str(s.get('patches_file') or ''), warn=True)
        except StepFail as e: add(False, 'nxremix.py status', str(e))
        add(self.cmd('venv', [self.vpy, '-I', '-c', 'import numpy, PIL'], 60).rc == 0, 'venv has numpy and Pillow', str(self.vpy))
        refs = self.work / 'refs'
        missing = [n for n in ('press_any.png', 'save_list_file3.png', 'slot3_spawn.png') if not (refs / n).is_file()]
        add(not missing, 'boot references', ', '.join(missing) or str(refs))
        missing = [f'tour_{n}.png' for n in self.scenes if not (refs / f'tour_{n}.png').is_file()]
        add(not missing, 'arrival references', ', '.join(missing) + ' (tour.py then waits for a still screen instead)' if missing else '', warn=True)
        add((RECIPE / 'camera_uniforms.tsv').is_file(), 'camera table', str(RECIPE / 'camera_uniforms.tsv'))
        cache = self.work / self.cfg.get('pbr_cache', 'pbr-cache')
        add(cache.is_dir(), 'texture cache', str(cache))
        free = shutil.disk_usage(self.work).free / 1e9 if self.work.is_dir() else 0
        add(free >= 15, 'free disk space', f'{free:.0f} GB (a 4K capture is about 0.4 GB of PNG)'); add(free >= 40, 'free disk space for the whole ladder', f'{free:.0f} GB', warn=True)
        add(bool(shutil.which('ffmpeg') and shutil.which('ffprobe')), 'ffmpeg and ffprobe (step 4)', '', warn=True)
        site = Path(self.a.site_repo).expanduser()
        add((site / 'tools/build_site.py').is_file() and (site / 'site/inputs.json').is_file(), 'site checkout (step 4)', str(site), warn=True)
        add(Path(self.a.astro_assets).expanduser().parent.is_dir(), 'portfolio worktree (step 4)', self.a.astro_assets, warn=True)
        if self.a.skip_compile: add(False, 'shader sets build', 'skipped (--skip-compile)', warn=True)
        elif busy: add(False, 'shader sets build', 'not run while a dmhost is running (it may be a timed run)')
        else:
            r = self.cmd('verify_sets', compile_cmd, 1200)
            m = re.search(r'(\d+) set\(s\), (\d+) problem\(s\)', r.out)
            add(r.rc == 0 and bool(m) and m[2] == '0' and int(m[1]) == len(sets), 'shader sets build', m[0] if m else r.out.strip()[-300:])
        for level, what, detail in rows: self.say(f'  {level:4}  {what}' + (f': {detail}' if detail else ''))
        fails = [f'{w}: {d}' for lv, w, d in rows if lv == 'FAIL']
        if fails: raise StepFail('preflight: ' + '; '.join(fails))
        warns = [f'{w}: {d}' for lv, w, d in rows if lv == 'WARN']
        return ('FLAG' if warns else 'PASS'), warns

    def step1(self):
        """phase6 on the recipe's host at the first tier: references, then each scene captured and gated at once."""
        tier, flags = self.tiers[0], []
        for scenes in ([self.scenes[0]], self.scenes[1:]):      # the first scene end to end first: a broken set shows in minutes
            if self.a.gate_ref == 'stock':
                for sc in scenes: self.capture('stock', tier, sc)
            for sc in scenes:
                self.capture('p5', tier, sc)
                g = self.gate('p5', tier, sc) if self.a.gate_ref == 'stock' else None
                if g and g['verdict'] == 'FAIL':
                    raise StepFail(f'control failed before any Phase 6 frame: Phase 5 against stock shaders at {tier} in {sc} changes {g["changed_pixels"]} HUD pixel(s) '
                                   f'(max difference {g["max_diff"]}). The mask or the reference does not hold at this size; sheet {g["sheet"]}. '
                                   'To gate Phase 6 against Phase 5 instead: --gate-ref phase5')
            for sc in scenes:
                name = self.capture('p6', tier, sc)
                self.gate_or_fail('p6', tier, sc)
                flags += self.marker_flags(name)
                self.delta('p6', tier, sc)
        self.report(tier)
        return ('FLAG' if flags else 'PASS'), flags             # phase6 at the first tier stays applied

    def step2(self):
        """phase6h on the pinned host: half-size AO alone, then with the camera block and the history. A measurement:
        the state the step found is applied again at the end."""
        flags = []
        for tier in self.tiers:
            for sc in self.profile_scenes: self.capture('p5', tier, sc)
            for v in ([] if self.a.skip_ao_only else ['p6h']) + ['p6ht']:
                for sc in self.profile_scenes:
                    name = self.capture(v, tier, sc)
                    self.gate_or_fail(v, tier, sc)
                    flags += self.marker_flags(name)
                    f = self.delta(v, tier, sc)
                    if f: flags.append(f)
                    self.delta(v, tier, sc, base='p6')           # like for like where step 1 measured phase6
            self.report(tier)
        self.restore(self.entry, 'step 2 measured, nothing promoted')
        return ('FLAG' if flags else 'PASS'), flags

    def step3(self):
        """The fast sets: captured, gated, checked for broken shading, tabled. phase6_fast stays applied when all of it holds."""
        tier, flags = self.tiers[0], []
        for sc in self.scenes: self.capture('p5', tier, sc)      # the sanity reference and the table's baseline (kept from step 1)
        for v in self.a.fast_variants.split(','):
            for sc in self.scenes:
                name = self.capture(v, tier, sc)
                self.gate_or_fail(v, tier, sc)
                flags += self.marker_flags(name)
                s = self.sanity(v, tier, sc)
                if s['verdict'] == 'FAIL': raise StepFail(f'{name}: broken shading: ' + '; '.join(s['fails']) + f' (numbers in {s["json"]})')
                flags += [f'{name}: {x}' for x in s.get('flags', [])]
                self.delta(v, tier, sc)
            if not self.a.no_battlefield:
                name = self.capture(v, tier, BATTLEFIELD, optional=True)
                if name is None: flags.append(f'battlefield not reached with {VARIANTS[v]["label"]} (the route is known to be unreliable): not captured')
                else:
                    s = self.sanity(v, tier, BATTLEFIELD, ref=None)
                    flags += [f'{name}: {x}' for x in s.get('fails', []) + s.get('flags', [])] + self.marker_flags(name)
        self.report(tier)
        self.switch(tier, VARIANTS['p6fast']['sets'][tier])
        return ('FLAG' if flags else 'PASS'), flags

    def best_variant(self, tier, scene):
        """The Phase 6 capture of a scene to show: the first in --showcase-variants that was captured, passed the HUD
        gate and was not failed by the sanity check."""
        for v in self.a.showcase_variants.split(','):
            name = self.run_name(v, tier, scene)
            if self.dry: return v
            if self.cap(v, tier, scene) and self.s['gates'].get(name, {}).get('verdict') == 'PASS' and self.s['sanity'].get(name, {}).get('verdict') != 'FAIL': return v
        return None

    def step4(self):
        """Clips from the bursts (video_showcase.py), a staged copy of the site's inputs.json, and the sync command."""
        tier, (n, step), flags = self.tiers[0], self.burst, []
        picks = {}
        for sc in self.scenes:
            v = self.best_variant(tier, sc)
            before = next((b for b in ('stock', 'p5') if self.dry or self.cap(b, tier, sc)), None)
            if v and before:
                picks[sc] = (before, v)
                if not self.dry: self.say(f'  {SCENES[sc][0]}: {VARIANTS[before]["label"]} against {VARIANTS[v]["label"]} ({self.run_name(v, tier, sc)})')
            else: flags.append(f'{SCENES[sc][0]}: no verified Phase 6 capture with a reference at {tier}: left out of the showcase')
        if not picks: raise StepFail('no scene has a verified Phase 6 capture: run steps 1 and 3 first')
        if self.dry: self.say(f'  (assumed for the dry run: every scene shows {self.a.showcase_variants.split(",")[0]} against stock; the real choice is the best verified capture)')
        labels = {b: f'{VARIANTS[b]["label"]}, {tier}' for b in ('stock', 'p5')}
        vdir, spec_path = self.out / 'video', self.out / 'video_spec.json'
        spec = {'title': 'NXRemix Phase 6', 'subtitle': f'Fire Emblem: Three Houses, {tier}, frame-counted bursts ({n} frames, every {step}th frame)',
                'fps': 60 // step if 60 % step == 0 else f'60/{step}', 'height': 1440, 'crf': 23, 'fragment': True,
                'scenes': [{'name': SCENES[sc][0], 'note': f'{VARIANTS[v]["sets"][tier]} (run {self.run_name(v, tier, sc)})',
                            'before': str(self.run_dir(self.run_name(b, tier, sc)) / 'shots' / f'{sc}_b[0-9]*.png'),
                            'after': str(self.run_dir(self.run_name(v, tier, sc)) / 'shots' / f'{sc}_b[0-9]*.png'),
                            'before_label': labels[b], 'after_label': f'Phase 6 ({VARIANTS[v]["label"]}), {tier}'} for sc, (b, v) in picks.items()]}
        staged, bench = self.out / 'site/inputs.json', self.out / 'phase6_bench.md'
        if not self.dry:
            self.out.mkdir(parents=True, exist_ok=True)
            spec_path.write_text(json.dumps(spec, indent=1) + '\n')
        else: self.say(f'  writes {spec_path}')
        r = self.cmd('video_showcase', [sys.executable, '-I', REPO / 'tools/video_showcase.py', spec_path, '--out', vdir], 1800,
                     writes=[vdir / 'index.html', vdir / 'manifest.json', vdir / 'video'])
        if r.rc or (not self.dry and not (vdir / 'manifest.json').is_file()): raise StepFail(f'video_showcase.py failed: {r.out.strip()[-600:]}')
        site = Path(self.a.site_repo).expanduser()
        src = Path(self.a.site_inputs).expanduser() if self.a.site_inputs else site / 'site/inputs.json'
        if self.dry: self.say(f'  reads {src}'); self.say(f'  writes {staged}'); self.say(f'  writes {bench}')
        elif not src.is_file(): raise StepFail(f'no site inputs at {src} (--site-inputs): the clips are in {vdir}, nothing staged')
        else:
            bench.write_text(self.bench_md(tier, picks))
            staged.parent.mkdir(parents=True, exist_ok=True)
            staged.write_text(json.dumps(self.stage_inputs(json.loads(src.read_text()), tier, picks, vdir, bench), indent=1) + '\n')
            self.say(f'  staged {staged} (the site checkout\'s own inputs.json is not changed)')
        assets = Path(self.a.astro_assets).expanduser()
        portfolio = next((p.parent for p in [assets, *assets.parents] if p.name == 'public'), assets.parent)
        build = [Path(self.a.site_python).expanduser(), '-I', 'tools/build_site.py', '--inputs', staged, '--astro-assets', assets]
        line = f'cd {shlex.quote(str(site))} && {shlex.join(str(x) for x in build)} && cd {shlex.quote(str(portfolio))} && npm run build'
        if not self.dry: (self.out / 'astro_sync.sh').write_text('#!/bin/sh\nset -e\n' + line + '\n')
        if self.a.sync_astro:
            r = self.cmd('build_site', build, 1800, cwd=site, writes=[assets, portfolio / 'src/data/nxremix-fe3h.json'])
            if r.rc: raise StepFail(f'build_site.py failed: {r.out.strip()[-600:]}')
            r = self.cmd('npm_build', ['npm', 'run', 'build'], 900, cwd=portfolio, writes=[portfolio / 'dist'])
            if r.rc: raise StepFail(f'npm run build failed in {portfolio}: {r.out.strip()[-600:]}')
            self.say('  synced. Nothing was committed or pushed in the portfolio.')
        else:
            self.say('  to sync the Astro page (or run this step again with --sync-astro):'); self.say('    ' + line)
        self.say('  note: the still sliders of scenes without a clip, and the page\'s stats strip, still come from the Phase 5 report named in `showcase` '
                 '(tools/showcase.py was not run)')
        return ('FLAG' if flags else 'PASS'), flags

    def stage_inputs(self, inputs, tier, picks, vdir, bench) -> dict:
        """The site's inputs.json pointed at this session: clips, HUD gate pairs, Phase 6 profiles and frame times.
        Nothing is removed: Phase 4 and 5 profiles and benchmarks stay, and `showcase` (the stills) is left as it is."""
        out = json.loads(json.dumps(inputs))
        out['videos'] = [str(vdir)]
        out.setdefault('astro', {})['clips'] = True
        out['gate'] = {**out.get('gate', {}), 'mask_scene': self.a.mask_scene,
                       'pairs': [{'scene': SCENES[sc][0], 'stock': self.s['captures'][self.run_name(b, tier, sc)]['burst_glob'],
                                  'candidate': self.s['captures'][self.run_name(v, tier, sc)]['burst_glob']} for sc, (b, v) in picks.items()]}
        profiles = [p for p in out.get('profiles', []) if p.get('phase') != 6]
        for sc, (_, v) in picks.items():
            c = self.s['captures'][self.run_name(v, tier, sc)]
            if c.get('gpuprof'): profiles.append({'phase': 6, 'scene': SCENES[sc][0], 'res': SITE_RES[tier], 'log': c['log'], 'note': f'Shader set {c["set"]}.'})
        out['profiles'] = profiles
        out['bench'] = [{'file': str(bench), 'label': f'Phase 6 bring-up, {time.strftime("%Y-%m-%d")}'}] + [b for b in out.get('bench', []) if b.get('file') != str(bench)]
        out['bringup'] = {'note': 'Staged by tools/phase6_bringup.py step 4. Paths only.', 'session': str(self.session_path), 'tier': tier,
                          'scenes': {SCENES[sc][0]: {'before': self.run_name(b, tier, sc), 'after': self.run_name(v, tier, sc)} for sc, (b, v) in picks.items()}}
        return out

    def bench_md(self, tier, picks) -> str:
        """Frame times in the table shape tools/build_site.py reads (`scene | Phase N, SIZE`)."""
        size = SITE_RES[tier]
        rows = [f'| scene | Phase 5, {size} | Phase 6, {size} |', '|---|---|---|']
        for sc, (_, v) in picks.items():
            p5, c = self.cap('p5', tier, sc), self.cap(v, tier, sc)
            rows.append(f'| {SCENES[sc][0]} | {cell(p5 and p5["gpu_ms"])} | {cell(c["gpu_ms"])} |')
        sets = sorted({VARIANTS[v]['sets'][tier] for _, v in picks.values()})
        return (f'# Phase 6 bring-up frame times ({time.strftime("%Y-%m-%d")})\n\nGPU median over the 240 frames before the end of each run, measured in one session '
                f'by tools/phase6_bringup.py. Phase 6 is shader set {", ".join(sets)}.\n\n' + '\n'.join(rows) + '\n')

    # ---- report -----------------------------------------------------------------------------------------------------
    def table(self, tier) -> str:
        caps = [c for c in self.s['captures'].values() if c.get('ok') and c['tier'] == tier]
        cols = [v for v in VARIANTS if any(c['variant'] == v for c in caps)]
        if not cols: return ''
        scenes = [s for s in [*SCENES, BATTLEFIELD] if any(c['scene'] == s for c in caps)]
        lines = [f'### Frame time at {tier} (GPU median, ms; fps capped at 60)', '',
                 '| scene | ' + ' | '.join(VARIANTS[v]['label'] for v in cols) + ' | phase6_fast vs Phase 5 |', '|---' * (len(cols) + 2) + '|']
        for sc in scenes:
            got = {v: self.cap(v, tier, sc) for v in cols}
            d = self.s['deltas'].get(f'p6fast|p5|{tier}|{sc}')
            lines.append(f'| {SCENES.get(sc, ("Battlefield",))[0]} | ' + ' | '.join(cell(got[v] and got[v]['gpu_ms']) for v in cols)
                         + f' | {f"{d["ms"]:+.1f} ms ({d["pct"]:+.1f}%)" if d else "-"} |')
        lines += ['', f'### Checks at {tier}', '', '| run | HUD gate | sanity | host passes |', '|---|---|---|---|']
        for c in sorted(caps, key=lambda c: (list(VARIANTS).index(c['variant']), scenes.index(c['scene']))):
            if c['variant'] in ('stock', 'p5') and c['scene'] != BATTLEFIELD and self.run_name(c['variant'], tier, c['scene']) not in self.s['gates']: continue
            name = self.run_name(c['variant'], tier, c['scene'])
            g, s, m = self.s['gates'].get(name), self.s['sanity'].get(name), c.get('markers', {})
            gate = f'{g["verdict"]}: {g["changed_pixels"]} of {g["pixels"]} px, max {g["max_diff"]}' if g else '-'
            want = VARIANTS[c['variant']].get('markers', ())
            marks = '-' if not want else 'all ran' if not m.get('missing') and not m.get('ignored') else 'MISSING ' + ', '.join(m.get('missing', []) + m.get('ignored', []))
            lines.append(f'| {name} | {gate} | {s["verdict"] if s else "-"} | {marks}{", [RED] x" + str(m["red"]) if m.get("red") else ""} |')
        return '\n'.join(lines) + '\n'

    def report(self, tier=None):
        if self.dry:
            self.say(f'  writes {self.out / "phase6_table.md"}'); return
        text = '\n'.join(t for t in (self.table(x) for x in ([tier] if tier else TIERS)) if t)
        if not text: self.say('nothing captured yet'); return
        self.say('\n' + text)
        full = '\n'.join(t for t in (self.table(x) for x in TIERS) if t)
        deltas = ''.join(f'- {d["line"]}\n' for d in self.s['deltas'].values())
        self.out.mkdir(parents=True, exist_ok=True)
        (self.out / 'phase6_table.md').write_text(f'# Phase 6 bring-up ({time.strftime("%Y-%m-%d %H:%M")})\n\n{full}\n### Frame-time changes\n\n{deltas}')

    # ---- driver -----------------------------------------------------------------------------------------------------
    TITLES = {0: 'preflight', 1: 'phase6 on the recipe host', 2: 'phase6h on the pinned host', 3: 'phase6_fast and phase6g_fast', 4: 'showcase and site inputs'}

    def run_step(self, n) -> str:
        self.say(f'\n== step {n}: {self.TITLES[n]} ==')
        self.entry, t0 = None, time.time()
        try:
            if n in (1, 2, 3): self.entry = self.enter()
            outcome, notes = getattr(self, f'step{n}')()
        except StepFail as e:
            outcome, notes = 'FAIL', [str(e)]
            if self.entry and not self.a.no_rollback and self.live != (self.entry['tier'], self.entry['shaders']):
                try: self.restore(self.entry, 'ROLLBACK')
                except StepFail as e2: notes.append(str(e2))
            elif self.entry and self.a.no_rollback: notes.append(f'--no-rollback: the work copy is left at {self.live}')
        except KeyboardInterrupt:
            outcome, notes = 'FAIL', [f'interrupted; the work copy holds {self.live}. Nothing was rolled back: phase6_bringup.py --rollback']
        self.say(f'step {n}: {outcome}' + ''.join(f'\n  - {x}' for x in notes))
        if not self.dry:
            self.s['steps'][str(n)] = {'outcome': outcome, 'notes': notes, 'seconds': round(time.time() - t0), 'when': time.strftime('%Y-%m-%d %H:%M:%S'),
                                       'live': list(self.live) if self.live else None}
            self.save()
            if self.live: self.say(f'  applied now: {self.live[0]}, shaders {self.live[1]}')
        return outcome

    def rollback(self) -> int:
        st = self.s.get('origin') if not self.dry else dict(ASSUMED)
        if not st: self.say(f'no origin recorded in {self.session_path}: nothing to roll back'); return 1
        if not self.dry and self.no_dmhost(): self.say('a dmhost is running: quit it first'); return 1
        try: self.restore(st, 'rollback to the state before the first step')
        except StepFail as e: self.say(str(e)); return 1
        if not self.dry: self.s.pop('origin'); self.save()
        return 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--step', type=int, action='append', choices=range(5), default=[]); ap.add_argument('--all', action='store_true')
    ap.add_argument('--report', action='store_true'); ap.add_argument('--rollback', action='store_true')
    ap.add_argument('--dry-run', action='store_true', help='print every command, time limit and output path; run nothing, read nothing from the work folder')
    ap.add_argument('--out', help='reports, logs and the session file (default <work>/report/p6_bringup)')
    ap.add_argument('--work', help='work folder for nxremix.py; the scene scripts always use the real one (tests only)')
    ap.add_argument('--scenes', default=','.join(SCENES)); ap.add_argument('--profile-scenes', default='cathedral,academy', help='step 2 (default cathedral,academy)')
    ap.add_argument('--tiers', default='1800p,4k', help='the first is the home tier of steps 1, 3 and 4; step 2 measures at each (default 1800p,4k)')
    ap.add_argument('--burst', default='20,3', help='N,STEP frame-counted shots after arrival, for the HUD gate and the clips (default 20,3)')
    ap.add_argument('--settle', default='240'); ap.add_argument('--mask-scene', default='explore_hud')
    ap.add_argument('--gate-ref', choices=('stock', 'phase5'), default='stock', help='phase5: no stock-shader captures, the HUD is gated against Phase 5')
    ap.add_argument('--force', action='store_true', help='take captures again that a previous invocation finished')
    ap.add_argument('--retries', type=int, default=1); ap.add_argument('--capture-timeout', type=int, default=420)
    ap.add_argument('--build-timeout', type=int, default=3600, help='time limit of one nxremix.py apply (a first build is 264 libraries)')
    ap.add_argument('--no-rollback', action='store_true', help='on a failed step leave the work copy as it is')
    ap.add_argument('--skip-compile', action='store_true', help='step 0: do not compile the sets'); ap.add_argument('--jobs', default='3')
    ap.add_argument('--accept-seed', action='store_true', help='step 0: the seed save was replaced on purpose')
    ap.add_argument('--skip-ao-only', action='store_true', help='step 2: only phase6h with the camera block and the history')
    ap.add_argument('--fast-variants', default='p6fast,p6gfast', help='step 3: which fast sets to capture (p6fast, p6gfast, also p6h or p6ht)')
    ap.add_argument('--no-battlefield', action='store_true')
    ap.add_argument('--pinned-host'); ap.add_argument('--host-commit', default=PINNED_COMMIT)
    ap.add_argument('--showcase-variants', default='p6fast,p6', help='step 4: preference order of the Phase 6 capture shown')
    ap.add_argument('--site-repo', default='~/dev/nx-remix-site'); ap.add_argument('--site-inputs')
    ap.add_argument('--site-python', default='~/dev/nx-remix/core/assets/.venv/bin/python')
    ap.add_argument('--astro-assets', default='~/dev/portfolio-nxremix-fe3h/public/projects/nxremix/fe3h')
    ap.add_argument('--sync-astro', action='store_true', help='step 4: run build_site.py --astro-assets and npm run build')
    return ap


def main(argv=None, runner=real_runner) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] in ('_pair', '_sanity'): return tool_main(argv)
    ap = parser()
    a = ap.parse_args(argv)
    if sum((bool(a.step), a.all, a.report, a.rollback)) != 1: ap.error('give --step N (repeatable), --all, --report or --rollback')
    bad = [v for v in a.showcase_variants.split(',') if v not in VARIANTS]
    if bad: ap.error(f'--showcase-variants: unknown {", ".join(bad)}')
    b = Bringup(a, runner=runner)
    if a.dry_run: print('dry run: nothing is started, written or read from the work folder')
    if a.report: b.report(); return 0
    if a.rollback: return b.rollback()
    outcomes = {}
    for n in (range(5) if a.all else sorted(set(a.step))):
        outcomes[n] = b.run_step(n)
        if outcomes[n] == 'FAIL': break
    print('\n== summary ==')
    for n, o in outcomes.items(): print(f'step {n} ({b.TITLES[n]}): {o}')
    if a.dry_run:
        print(f'{b.n_capture} capture(s) at about {BOOT_SECONDS} s each: {b.n_capture * BOOT_SECONDS / 60:.0f} min; with every time limit reached '
              f'{b.n_capture * (a.capture_timeout + 150) / 60:.0f} min. {b.n_apply} apply command(s): the first build of a set is 264 shader libraries '
              'and a set is rebuilt in part when the render size changes; that time was not measured offline.')
    else:
        print(f'session {b.session_path}; logs {b.out / "logs"}')
        if b.s.get('origin'): print(f'before the first step: {b.s["origin"]["tier"]}, shaders {b.s["origin"]["shaders"]} (phase6_bringup.py --rollback returns to it)')
    return 1 if 'FAIL' in outcomes.values() else 2 if 'FLAG' in outcomes.values() else 0


if __name__ == '__main__':
    sys.exit(main())
