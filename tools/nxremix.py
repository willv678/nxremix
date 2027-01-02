#!/usr/bin/env python3
"""nxremix: apply a game's recipe to a copy of its app's game code, and start it.

  nxremix.py setup  [--check]                                             (what this Mac still needs; asks before it installs)
  nxremix.py check  --game <recipe> [--target 60]                         (run it for a minute and say whether it is fine)
  nxremix.py compare --game <recipe> --b <look> [--a <look>] ...          (is a change worth it: pictures and cost of two looks)
  nxremix.py apply  --game <recipe> [--res 1080p|1152p|1440p|1800p|4k] [--shadows 1024|2048|4096] [--draw-dist stock|far]
                                    [--shaders stock|agx|phase1|phase2|...] [--patches FILE] [--dry-run]
  nxremix.py run    --game <recipe> [--dry-run] [--name RUN] [--host DMHOST] [--cache DIR] [--env K=V]...
  nxremix.py status --game <recipe> [--json]
  nxremix.py revert --game <recipe> [--binary] [--shaders] [--purge]
  nxremix.py stop   --game <recipe> [--name RUN]
  nxremix.py lookup <title ID | build ID | name | engine>                 (tools/report.py: what is already known)
  nxremix.py import-nsp <.nsp | .xci | .nup | folder> [--name NAME]       (build with nxnative, then use or start a recipe)
  nxremix.py new-game --title <id> --app <.app> --shaders <library> ...   (tools/nxremix_init.py: a starter recipe)
  nxremix.py auto --game <recipe> --passdump <run log> ...                (a first grade on the composite the dump shows)
  nxremix.py upscale-char --game <recipe> [--max-size 2048] [--dry-run]   (tools/upscale_anime_char.py)
  nxremix.py export-prompts --game <recipe> --out <pack dir>              (tools/texture_pack.py)
  nxremix.py import-pack  --game <recipe> --pack <pack dir>               (tools/texture_pack.py)

<recipe> is a folder name under recipes/ (fire-emblem-three-houses). Everything game-specific comes
from that folder's game.json: where the app, nxnative's build and the work folder are, which recipe
files patch the binary and the shaders, and what the host is started with.

What is touched. The installed app and nxnative's build folder are only ever read. `apply` works on
a copy of the app's `Resources/dm` in the work folder (<work>/cli/dm), made on the first apply, with
the stock binary kept beside it (<work>/cli/stock/, written once, never again). Patched shader
source and the libraries built from it go to <work>/cli/shaders/<set>/. `run` starts the host on
that copy, in a run folder (<work>/runs/<name>) that holds every path the host writes, with a copy
of the seed save: the real save under ~/Library/Application Support/nxnative is never opened for
writing. Nothing game-derived is written inside this repository.

apply   binary: all or nothing. Every site must hold its stock word or a word these patchers
        write, or nothing changes. Applying the same thing twice writes nothing the second time;
        going from one tier to another gives the same bytes as going there from stock.
          --res      render size, pools, 2D layer and movie scale (core/res_scaler, the recipe's profile)
          --shadows  shadow map size with its viewport and scissor (the recipe's binary patcher)
        shaders: a named set of the recipe's Metal shader patches (game.json `shaders.sets`),
        applied to the stock MSL and built into libraries with tools/psrebuild.py, one shader at a
        time. Only shaders whose patched source changed are rebuilt.
          --patches  with --shaders: take the patches from FILE instead of the recipe's shader_patches.json
                     (a Studio preset, <work>/studio/presets/<name>/shader_patches.json). The recipe's file is
                     not touched; the set is built in its usual folder, so the next apply without --patches
                     rebuilds what differs. status names the file while it is in use.
run     starts the host with DM_APP_POOL_MB matching the binary's render size (read from the bytes,
        not from a note of what was applied), the recipe's switches (FE3H: DM_NVN_ANISO=16,
        DM_EXPOSE_SCENE_DEPTH=1), DM_MSL_DIR for the active shader set, and DM_TEX_OVERRIDE_DIR when
        a texture cache exists (left unset when it does not). --dry-run prints the command and the
        environment and does nothing else: no folder, no file, no process.
status  what the binary holds now, the active shader set, the cache, and what `run` would start.
revert  puts the stock binary back (byte for byte, from the kept copy) and switches the shader set
        to stock. --purge also deletes the built shader sets.
"""
from __future__ import annotations
import argparse, concurrent.futures, hashlib, importlib.util, json, os, plistlib, re, shlex, shutil, signal, subprocess, sys, time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if sys.version_info < (3, 12) and __name__ == '__main__':              # a new Mac has 3.9: only `setup` runs on that, and it gets a newer one
    sys.path.insert(0, str(REPO / 'tools')); import setup_mac
    sys.exit(setup_mac.on_old_python(str(Path(__file__).resolve()), sys.argv[1:]))
sys.path.insert(0, str(REPO))
from core.res_scaler import patcher as res_patcher                     # noqa: E402
from core.res_scaler.tiers import NAMED, is_tall, parse_resolution, tall as tall_size              # noqa: E402
sys.path.insert(0, str(REPO / 'tools')); import nxremix_init          # noqa: E402
from core import added_passes                                          # noqa: E402
from core.res_scaler import tiers as res_tiers                          # noqa: E402
import host_profile                                                    # noqa: E402
import player_app                                                      # noqa: E402
import report                                                          # noqa: E402
import setup_mac                                                       # noqa: E402
import stoppable                                                       # noqa: E402

LOCAL_KEYS = ('app', 'build', 'work', 'host', 'nxnative')
OWN_ANGLES = {'ssgi_bounce': {'NXR_SSGI_TAN_HALF_FOV_Y': '0.36397'}, 'sun_post': {'NXR_PL_TAN_HALF_FOV_Y': '0.36397'}}      # a module's own default, by patcher
RES_CHOICES = ('1080p', '1152p', '1440p', '1800p', '4k')
REAL_DATA = Path.home() / 'Library/Application Support/nxnative'       # real saves: never a write target


class RemixError(Exception):
    """Something is not in a state this tool will act on. Nothing was changed."""


def load_module(path: Path):
    spec = importlib.util.spec_from_file_location(f'nxremix_recipe_{path.stem}', path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''): h.update(block)
    return h.hexdigest()


def write_atomic(path: Path, data: bytes):
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_bytes(data); os.replace(tmp, path)


def alive(pid: int) -> bool:
    try:
        if os.waitpid(pid, os.WNOHANG)[0] == pid: return False         # our own child, ended: until it is collected it looks alive
    except (ChildProcessError, OSError): pass                          # not a child of this process
    try: os.kill(pid, 0); return True
    except OSError: return False


def run_pid(d: Path) -> int | None:
    """The process a run folder's `pid` names while it runs. After a restart of the Mac that number can belong to another
    program: one that began after the file was written is not the game, and must not be called that or stopped."""
    f = d / 'pid'
    try: pid, written = int(f.read_text()), f.stat().st_mtime
    except (OSError, ValueError): return None
    if pid <= 0 or not alive(pid): return None
    said = subprocess.run(['/bin/ps', '-o', 'lstart=', '-p', str(pid)], capture_output=True, text=True, env={'LC_ALL': 'C'}).stdout.strip()
    try: began = time.mktime(time.strptime(said, '%a %b %d %H:%M:%S %Y'))
    except ValueError: return pid
    return pid if began <= written + 5 else None


class Game:
    """One recipe folder plus the places on this machine it points at."""

    def __init__(self, name, recipes=None, work=None, app=None, host=None, cache=None, patches=None):
        self.name = name
        self.dir = Path(recipes or REPO / 'recipes') / name
        if not (self.dir / 'game.json').is_file():
            have = sorted(p.parent.name for p in (Path(recipes or REPO / 'recipes')).glob('*/game.json'))
            raise RemixError(f'no recipe `{name}` (no {self.dir}/game.json); have: {", ".join(have) or "none"}')
        c = self.cfg = json.loads((self.dir / 'game.json').read_text())
        # local.json (git ignores it): this machine's app, build, work, host and nxnative paths, written by import-nsp when
        # the recipe's own paths are not there
        local = self.dir / 'local.json'
        if local.is_file():
            over = json.loads(local.read_text())
            c.update({k: over[k] for k in LOCAL_KEYS if k in over})
            if 'host' in over: c['shaders'].pop('set_host', None)       # those paths are the author's too
        if setup_mac.bundle(): c['nxnative'] = str(setup_mac.nxnative_dir())       # the app brought one for every game; the recipe names its author's
        self.title, self.chain = c['title_id'], c['chain']
        self.app = Path(app or c['app']).expanduser()
        self.res = self.app / 'Contents/Resources'
        self.work = Path(work or os.environ.get('NXREMIX_WORK') or c['work']).expanduser()
        self.build = Path(c['build']).expanduser()
        self.host = Path(host or c['host']).expanduser()
        self.host_given = bool(host)
        self.app_host = self.app / 'Contents/MacOS/dmhost'
        self.cache = Path(cache).expanduser() if cache else self.work / c.get('pbr_cache', 'pbr-cache')
        self.cli = self.work / 'cli'
        self.clone = self.cli / 'dm'
        self.binary = self.clone / c['binary']
        self.backup = self.cli / 'stock' / c['binary']
        self.state_path = self.cli / 'state.json'
        self.profile = load_module(self.dir / c['res_profile']).PROFILE
        self.shadow_mod = load_module(self.dir / c['shadows']['module'])
        self.shadow_table = self.shadow_mod.GROUPS[c['shadows']['group']]
        self.sets = c['shaders']['sets']
        self.patches = json.loads((self.dir / c['shaders']['patches']).read_text())
        self.passes = added_passes.load(self.dir / c['shaders']['passes']) if c['shaders'].get('passes') else None    # effects with passes of their own
        self.patches_file = None    # apply --patches: another file with the same shape (a Studio preset)
        if patches: self.use_patches(patches)
        # hooks a test (or another build path) can replace
        self.patch_shaders = self._patch_shaders
        self.build_shader = self._build_shader
        self.grass_keys = []        # the shaders the last patch_shaders gave the shell-grass hook

    def use_patches(self, path):
        """Take the shader patches from `path` instead of the recipe's file (same shape). The recipe is not written."""
        f = Path(path).expanduser().resolve()
        if not f.is_file(): raise RemixError(f'--patches {path}: no such file')
        try: doc = json.loads(f.read_text())
        except ValueError as e: raise RemixError(f'--patches {f}: not JSON ({e})')
        ps = doc.get('patches') if isinstance(doc, dict) else None
        if not isinstance(ps, list) or not all(isinstance(p, dict) and p.get('id') and p.get('patcher') for p in ps):
            raise RemixError(f'--patches {f}: no `patches` list of objects with `id` and `patcher` (the shape of shader_patches.json)')
        ids = [p['id'] for p in ps]
        twice = sorted({i for i in ids if ids.count(i) > 1})
        if twice: raise RemixError(f'--patches {f}: patch id(s) listed twice: {", ".join(twice)}')
        self.patches, self.patches_file = doc, f

    def set_host(self, name) -> Path:
        """The host a shader set starts on: --host when given, else game.json `shaders.set_host[<set>]`, else `host`."""
        h = None if self.host_given else self.cfg['shaders'].get('set_host', {}).get(name)
        return Path(h).expanduser() if h else self.host

    def host_wrong(self, name=None) -> list[str]:
        """In plain words: the host does not have the recipe's own numbers (tools/host_profile.py), and what to do. Empty when all is well."""
        return host_profile.words(self.cfg, self.set_host(name or self.state()['shaders']), self.name)

    def set_env(self, name) -> dict:
        """Host switches one shader set adds to game.json `env` (game.json `shaders.set_env[<set>]`). `{recipe}` in a value
        is this recipe's folder (a table the host reads, such as camera_uniforms.tsv)."""
        return {k: str(v).replace('{recipe}', str(self.dir)) for k, v in self.cfg['shaders'].get('set_env', {}).get(name, {}).items()}

    # ---- guards ----------------------------------------------------------------------------
    def guard(self, path: Path) -> Path:
        """Refuse a write target inside the app, nxnative's build, the real save folder or this repository."""
        p = Path(path).expanduser().resolve()
        for bad, why in ((self.app.resolve(), 'the installed app'), (self.build.resolve(), "nxnative's build folder"),
                         (REAL_DATA.resolve(), 'the real save folder'), (REPO, 'this repository (game-derived files stay out of git)')):
            if p == bad or bad in p.parents: raise RemixError(f'refusing to write {p}: inside {why}')
        return p

    # ---- state -----------------------------------------------------------------------------
    def state(self) -> dict:
        s = json.loads(self.state_path.read_text()) if self.state_path.is_file() else {}
        return {'shaders': 'stock', **s}

    def save_state(self, **changes):
        s = {k: v for k, v in {**self.state(), **changes}.items() if v is not None}    # None removes a key
        self.guard(self.state_path).parent.mkdir(parents=True, exist_ok=True)
        write_atomic(self.state_path, (json.dumps(s, indent=1, sort_keys=True) + '\n').encode())
        return s

    # ---- what a recipe update leaves behind --------------------------------------------------
    def binary_mark(self) -> str:
        """Changes when the recipe's patches of the game code do. Kept in state.json by apply: another mark there means the copy is an older recipe's."""
        text = repr([sorted((k, repr(v)) for k, v in vars(s).items()) if hasattr(s, '__dict__') else repr(s) for s in self.profile.sites]) + repr(self.shadow_mod.GROUPS)
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    def shader_mark(self, name) -> str:
        """The same for a look: its patches, and the shader code they put in."""
        h = hashlib.sha256(json.dumps([self.patch_by_id(i) for i in self.sets.get(name, [])], sort_keys=True).encode())
        for f in [*sorted((REPO / 'core/shaders').glob('*.metal')), *sorted((REPO / 'core/shader_patcher').glob('*.py'))]: h.update(f.name.encode() + f.read_bytes())
        if self.set_passes(name): h.update(repr(self.passes_files(name)).encode())
        return h.hexdigest()[:16]

    def set_passes(self, name) -> list:
        """The added passes of a look (game.json `shaders.set_passes`, core/added_passes.py)."""
        return self.cfg['shaders'].get('set_passes', {}).get(name, []) if self.passes else []

    def shader_map(self) -> dict:
        """Which program of the game each shader is from (read once: it is a large file)."""
        if not hasattr(self, '_shader_map'):
            from core import nxn
            f = self.res / 'dm/shader_map.tsv'; self._shader_map = nxn.read_shader_map(self.title, path=f) if f.is_file() else {}
        return self._shader_map

    def passes_files(self, name) -> dict:
        """{file name: text}: what the host needs for a look's added passes. Our own code and shader keys, nothing of the game's."""
        ids = self.set_passes(name); out = {}
        try:
            for h in [0, *added_passes.heights(self.passes, ids)]:           # one list for each height of the picture from which the passes are others; run_env takes the one that fits
                steps, files = added_passes.steps_file(self.passes, added_passes.at_height(self.passes, ids, h), self.patches['patches'], self.shader_map)
                out.update({f'steps.{h}.txt' if h else 'steps.txt': steps, **files})
        except added_passes.PassError as e: raise RemixError(f'{self.name}/passes.json: {e}')
        return out

    def write_passes(self, name):
        d = self.set_dir(name) / 'passes'; files = self.passes_files(name) if self.set_passes(name) else {}
        if d.exists(): shutil.rmtree(self.guard(d))
        for f, text in files.items(): self.guard(d).mkdir(parents=True, exist_ok=True); write_atomic(d / f, text.encode())

    def own_look(self, name) -> bool:
        """Whether a look changes anything: it patches shaders, adds passes, or both."""
        return bool(self.sets.get(name) or self.set_passes(name))

    def outdated(self) -> dict[str, bool]:
        """What was made by another version of the recipe: {'binary', 'shaders'}. `apply` makes both again."""
        st = self.state()
        return {'binary': self.binary.is_file() and self.backup.is_file() and st.get('binary_mark') != self.binary_mark(), 'code': self.code_outdated(),
                'shaders': self.own_look(st['shaders']) and st.get('shader_mark') != self.shader_mark(st['shaders'])}

    # ---- the game's code, rewritten by a newer nxnative ----------------------------------------
    def code_outdated(self) -> bool:
        """The game was built before nxnative learned something this recipe uses (game.json `needs_cut`: words of that rule's line in main.cuts.tsv)."""
        need, src = self.cfg.get('needs_cut'), self.binary_source()
        cuts = src.with_name(src.name.replace('.patched.bin', '.cuts.tsv'))
        return bool(need) and cuts.is_file() and need not in cuts.read_text()

    def code_source(self) -> Path | None:
        """The game's own code file, kept by the build, of exactly the version this recipe is for."""
        stem = self.cfg['binary'].replace('.patched.bin', '')
        for f in sorted((self.build / self.cfg['extract']).glob(f'*/ExeFS/{stem}'), reverse=True):
            with open(f, 'rb') as fh: head = fh.read(0x60)
            if head[:4] == b'NSO0' and head[0x40:0x60].hex().startswith(self.cfg['build_id'].lower()): return f
        return None

    def update_code(self) -> bool:
        """Rewrite the game's code again with today's nxnative, in place of adding the game again. The copy is stock afterwards: apply the settings next.
        The installed app is not touched. → False when the build no longer has the game's own code."""
        src = self.code_source()
        if not src: return False
        self.ensure_clone()
        nxn, stem = Path(self.cfg['nxnative']).expanduser(), src.name
        py = next((p for p in (setup_mac.venv_python(nxn), setup_mac.venv_python(setup_mac.nxnative_dir())) if p.is_file()), Path(sys.executable))
        out = self.guard(self.cli / 'rewrite'); shutil.rmtree(out, ignore_errors=True); out.mkdir(parents=True)
        r = subprocess.run([str(py), 'dm/tools/patch_nso.py', str(src), str(out), stem], cwd=nxn, env={**os.environ, 'DM_GAME': f'dm/games/{self.title}'},
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        new, need = out / self.cfg['binary'], self.cfg.get('needs_cut', '')
        if r.returncode or not new.is_file() or need not in (out / f'{stem}.cuts.tsv').read_text():
            raise RemixError('the game could not be updated: ' + ((r.stdout or '').strip().splitlines() or ['no output'])[-1])
        state = self.binary_state(new.read_bytes())
        if state['problems'] or any(v != 'stock' for v in state['groups'].values()): raise RemixError('the game could not be updated: ' + '; '.join(state['problems'] or ['its code is not as expected']))
        for f in sorted(out.glob(f'{stem}.*')):                             # the tables first, the code last: a stop in between leaves `needs_cut` unmet or the old code
            if f.name != self.cfg['binary'] and (self.clone / f.name).is_file() and not f.name.endswith('.cuts.tsv'): write_atomic(self.guard(self.clone / f.name), f.read_bytes())
        write_atomic(self.guard(self.backup), new.read_bytes()); write_atomic(self.guard(self.binary), new.read_bytes())
        write_atomic(self.guard(self.clone / f'{stem}.cuts.tsv'), (out / f'{stem}.cuts.tsv').read_bytes())
        self.save_state(stock_sha256=sha256(self.backup), binary_mark=self.binary_mark())
        shutil.rmtree(out, ignore_errors=True)
        return True

    # ---- binary ----------------------------------------------------------------------------
    def binary_source(self) -> Path:
        """The file `run` would use: the work-folder copy once it exists, the app's own before that."""
        return self.binary if self.binary.is_file() else self.res / 'dm' / self.cfg['binary']

    def binary_state(self, data=None) -> dict:
        """What the bytes hold: {'groups': {group: stock | WxH | patched | mixed | unknown}, 'res': (w, h) | None,
        'shadows': size | None, 'app_pool_mb': int | None, 'problems': [...]}."""
        unread = {'groups': {}, 'res': None, 'shadows': None, 'clouds': None, 'grass_dist': None, 'draw_dist': None, 'fps': None, 'app_pool_mb': None}
        if data is None:
            src = self.binary_source()
            if not src.is_file(): return {**unread, 'problems': [f'no game code at {src}: is the app installed?']}
            data = src.read_bytes()
        prof, problems = self.profile, []
        if len(data) not in res_patcher.sizes(prof.file_size):
            return {**unread, 'problems': [f'the binary is {len(data)} bytes, the recipe was written for {" or ".join(map(str, res_patcher.sizes(prof.file_size)))}']}
        groups = res_patcher.summary(prof, data)
        g = groups.get('res', 'unknown')
        res = prof.memory.base if g == 'stock' else tuple(int(v) for v in g.split('x')) if re.fullmatch(r'\d+x\d+', g) else None
        if res is None: problems.append(f'render size sites are {g}: not one resolution')
        for name in prof.default_groups:
            if name != 'res' and res and groups[name] in ('mixed', 'unknown'): problems.append(f'group `{name}` is {groups[name]}')
        stock_res = res == prof.memory.base
        if prof.shape_group and res and (groups[prof.shape_group] != 'stock') != is_tall(*res): problems.append(f'the 16:10 parts are {groups[prof.shape_group]} while the render size is {res[0]}x{res[1]}: apply --res again')
        for name in prof.default_groups:
            if res and name != 'res' and (groups[name] == 'stock') != stock_res:
                problems.append(f'group `{name}` is {groups[name]} while the render size is {res[0]}x{res[1]}: apply --res again')
        sh = set(self.shadow_mod.state(data, self.shadow_table).values())
        shadows = self.cfg['shadows']['stock'] if sh == {'stock'} else int(next(iter(sh))) if len(sh) == 1 and None not in sh else None
        if shadows is None: problems.append('shadow map sites do not hold one size')
        clouds = None
        if 'clouds' in self.shadow_mod.GROUPS:
            ct = self.shadow_mod.GROUPS['clouds']
            if all(any(data[o:o + len(s) // 2]) for o, (_, s, _) in ct.items()):
                cs = set(self.shadow_mod.state(data, ct).values())
                clouds = 768 if cs == {'stock'} else int(next(iter(cs))) if len(cs) == 1 and None not in cs else None
        grass_dist = None
        if 'grass' in self.shadow_mod.GROUPS:
            gt = self.shadow_mod.GROUPS['grass']
            if all(any(data[o:o + len(s) // 2]) for o, (_, s, _) in gt.items()):
                gs = set(self.shadow_mod.state(data, gt).values())
                grass_dist = next(iter(gs)) if len(gs) == 1 and None not in gs else None
        draw_dist = grass_dist
        if 'draw' in self.shadow_mod.GROUPS:
            ds = set(self.shadow_mod.state(data, self.shadow_mod.GROUPS['draw']).values())
            draw_dist = next(iter(ds)) if len(ds) == 1 else None
            if draw_dist is None: problems.append('draw distance sites do not hold one setting')
        fps = None
        if 'fps' in self.shadow_mod.GROUPS:
            fs = set(self.shadow_mod.state(data, self.shadow_mod.GROUPS['fps']).values())
            fps = next(iter(fs)) if len(fs) == 1 else None
            if fps is None: problems.append('frame rate sites do not hold one setting')
        pool = res_patcher.target_for(prof, *res).memory.app_pool_mb if res else None
        extra_sh = (getattr(self.shadow_mod, 'POOL_HEADROOM', {}) or {}).get(str(shadows) if shadows is not None else '')
        if extra_sh and res and res != prof.memory.base:
            from core.res_scaler.tiers import MB
            t_mp = res_patcher.target_for(prof, *res).memory
            if 'os_heap' in t_mp.sizes:
                need_mb = (t_mp.sizes['os_heap'] + extra_sh.get('os_heap', 0) + max(extra_sh.values())) // MB + prof.memory.app_pool_headroom_mb
                stp_mb = prof.memory.app_pool_step_mb
                pool = max(pool or 0, ((need_mb + stp_mb - 1) // stp_mb) * stp_mb)
        return {'groups': groups, 'res': res, 'shadows': shadows, 'clouds': clouds, 'grass_dist': grass_dist, 'draw_dist': draw_dist, 'fps': fps,
                'app_pool_mb': pool, 'problems': problems}

    def ensure_clone(self):
        """Copy the app's dm folder into the work folder (once) and keep the stock binary beside it (once).
        When the game was added again and its app holds other code than the one the copy was made from, the copy is made again, from stock."""
        src = self.res / 'dm'; own = src / self.cfg['binary']; now = sha256(own) if own.is_file() else None
        if now and self.binary.is_file() and self.backup.is_file():
            was = self.state().get('app_sha256')
            # a copy from before this was written down: another code in the app, and newer than the kept one
            if now != was if was else now != sha256(self.backup) and own.stat().st_mtime > self.backup.stat().st_mtime:
                shutil.rmtree(self.guard(self.clone)); self.guard(self.backup).unlink()
        if not self.binary.is_file():
            if not (src / self.cfg['binary']).is_file(): raise RemixError(f'no {self.cfg["binary"]} in {src}: is the app installed?')
            self.guard(self.clone)
            if self.clone.exists(): shutil.rmtree(self.clone)           # a half-made copy without the binary
            self.clone.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, self.clone, symlinks=True)
            self.save_state(binary_mark=self.binary_mark())
        if not self.backup.is_file():
            self.guard(self.backup).parent.mkdir(parents=True, exist_ok=True)
            # The stock file is the app's own. A copy that was patched before this tool kept a backup is never used as one.
            shutil.copyfile(src / self.cfg['binary'], self.backup)
            self.save_state(stock_sha256=sha256(self.backup))
        if now and self.state().get('app_sha256') != now: self.save_state(app_sha256=now)

    def plan_binary(self, data, res=None, shadows=None, clouds=None, grass_dist=None, draw_dist=None, fps=None, tall=None):
        """→ (res writes, shadow/binary writes, problems) for a bytearray; nothing is written.
        `tall`: draw 16:10, as wide as `res` (or as now). None keeps the shape the copy has."""
        rw, sw, problems = [], [], []
        if tall and not self.profile.shape_group: problems.append('this recipe has no 16:10 patch')
        elif self.profile.shape_group and (res is not None or tall is not None):
            now = self.binary_state(data)['res'] or self.profile.memory.base
            w, h = (parse_resolution(res) if isinstance(res, str) else res) if res is not None else now
            if is_tall(w, h): tall = tall is not False
            res = tall_size(w, h) if (is_tall(*now) if tall is None else tall) else (w, w * 9 // 16)
        # Resolve effective shadow size so shadow_mod.POOL_HEADROOM can bump resolution pools when needed.
        eff_sh = None
        if shadows is not None:
            c = self.cfg['shadows']
            eff_sh = 'stock' if int(shadows) == c['stock'] else str(int(shadows))
        elif self.shadow_table:
            st_sh = set(self.shadow_mod.state(data, self.shadow_table).values())
            if len(st_sh) == 1 and None not in st_sh:
                eff_sh = next(iter(st_sh))
        pool_headroom = getattr(self.shadow_mod, 'POOL_HEADROOM', {}) or {}
        if res is None and shadows is not None and pool_headroom and getattr(self.profile, 'sites', ()):
            g_res = res_patcher.summary(self.profile, data).get('res', '')
            if 'x' in g_res:
                res = tuple(int(v) for v in g_res.split('x'))
        if res is not None:
            w, h = parse_resolution(res) if isinstance(res, str) else res
            try: target = None if (w, h) == self.profile.memory.base else res_patcher.target_for(self.profile, w, h)
            except ValueError as e: return rw, sw, [str(e)]
            extra = pool_headroom.get(eff_sh or '')
            if target is not None and extra:
                from core.res_scaler.tiers import MB, MemoryPlan
                sizes = dict(target.memory.sizes)
                for k, add_b in extra.items():
                    if k in sizes: sizes[k] += add_b
                step = self.profile.memory.step
                growth_add = max(extra.values())
                for cont, members in self.profile.memory.containers.items():
                    if cont in sizes and any(m in extra for m in members):
                        # Grow each container by the largest pool bump it holds (dyn_tex sits inside agl_heap).
                        sizes[cont] = self.profile.memory.stock[cont] + ((sizes[cont] - self.profile.memory.stock[cont] + growth_add + step - 1) // step) * step
                app_mb = target.memory.app_pool_mb
                floor_mb = target.memory.app_pool_floor_mb
                if 'os_heap' in sizes:
                    need_mb = sizes['os_heap'] // MB + self.profile.memory.app_pool_headroom_mb
                    stp_mb = self.profile.memory.app_pool_step_mb
                    floor_mb = max(floor_mb or 0, ((need_mb + stp_mb - 1) // stp_mb) * stp_mb)
                    if app_mb is None or app_mb < floor_mb: app_mb = floor_mb
                mp = MemoryPlan(sizes=sizes, growth_mb=target.memory.growth_mb + growth_add // MB,
                                app_pool_mb=app_mb, app_pool_floor_mb=floor_mb, app_pool_verified=target.memory.app_pool_verified)
                target = res_patcher.Target(w, h, mp)
            original = self.backup.read_bytes() if self.profile.shape_group and self.backup.is_file() else None
            rw, p = res_patcher.plan(self.profile, data, target, self.profile.default_groups, original); problems += p
        wanted = {}
        if shadows is not None:
            c = self.cfg['shadows']
            if int(shadows) not in c['sizes']: problems.append(f'shadow map size {shadows}: one of {c["sizes"]}')
            else: wanted[c['group']] = 'stock' if int(shadows) == c['stock'] else str(int(shadows))
        if clouds is not None:
            if 'clouds' not in self.shadow_mod.GROUPS: problems.append('cloud RT patch not defined for this recipe')
            elif int(clouds) not in (768, 2048): problems.append(f'cloud RT size {clouds}: one of (768, 2048)')
            else: wanted['clouds'] = 'stock' if int(clouds) == 768 else str(int(clouds))
        if fps is not None:
            if 'fps' in self.shadow_mod.GROUPS: wanted['fps'] = fps
            else: problems.append('this recipe has no patch for 120 fps')
        if draw_dist is not None:
            if 'draw' in self.shadow_mod.GROUPS: wanted['draw'] = draw_dist
            elif 'grass' in self.shadow_mod.GROUPS: grass_dist = draw_dist           # FE3H: people and grass are its two draw distances
            else: problems.append('no draw distance site is known for this recipe (core/scanner/cull_probe.py finds candidates)')
        if grass_dist is not None:
            if 'grass' not in self.shadow_mod.GROUPS: problems.append('grass draw-distance patch not defined for this recipe')
            elif grass_dist not in ('stock', 'far'): problems.append(f'grass draw distance {grass_dist}: one of (stock, far)')
            else: wanted['grass'] = grass_dist
        if 'npc' in self.shadow_mod.GROUPS and (res is not None or grass_dist is not None):
            nt = self.shadow_mod.GROUPS['npc']
            if len(data) >= max(nt) + 4 and all(any(data[o:o + len(s) // 2]) for o, (_, s, _) in nt.items()):
                wanted['npc'] = 'stock' if grass_dist == 'stock' and res is None else 'far'
        if wanted:
            w2, p = self.shadow_mod.plan(data, wanted); sw += w2; problems += p
        return rw, sw, problems

    def apply_binary(self, res=None, shadows=None, dry_run=False, clouds=None, grass_dist=None, draw_dist=None, fps=None, tall=None) -> int:
        if dry_run and not self.binary.is_file(): data = bytearray(self.binary_source().read_bytes())
        else:
            self.ensure_clone(); data = bytearray(self.binary.read_bytes())
        if self.outdated()['binary'] and self.binary_state(data)['problems'] and not self.binary_state(self.backup.read_bytes())['problems']:
            data = bytearray(self.backup.read_bytes())                          # words of an older recipe this one cannot read: start from the kept original
        stray = self.undo_strays(data)
        rw, sw, problems = self.plan_binary(data, res, shadows, clouds=clouds, grass_dist=grass_dist, draw_dist=draw_dist, fps=fps, tall=tall)
        if problems: raise RemixError('binary not changed:\n  ' + '\n  '.join(problems))
        if (rw or sw or stray or self.outdated()['binary']) and not dry_run:
            res_patcher.apply_to(data, rw)
            for off, new in sw: data[off:off + len(new)] = new
            if bytes(data) != self.binary.read_bytes(): write_atomic(self.guard(self.binary), bytes(data))
        if not dry_run: self.save_state(binary_mark=self.binary_mark())
        return len(rw) + len(sw) + stray

    def undo_strays(self, data) -> int:
        """Put back every word that is neither stock nor one of the recipe's sites (a hand-made experiment left in the copy).
        → how many. Without this they stay under every later `apply`, and the copy is not what `status` says it is."""
        if not self.backup.is_file(): return 0
        stock = self.backup.read_bytes()
        if len(stock) != len(data): return 0
        ours = {o for s in self.profile.sites for o in range(s.offset & ~3, s.offset + s.width, 4)}
        for table in self.shadow_mod.GROUPS.values():
            for off, (_, was, _c) in table.items(): ours.update(range(off & ~3, off + len(was) // 2, 4))
        n, step = 0, 1 << 16
        for a in range(0, len(data), step):
            if data[a:a + step] == stock[a:a + step]: continue
            for o in range(a, min(a + step, len(data)), 4):
                if data[o:o + 4] != stock[o:o + 4] and o not in ours: data[o:o + 4] = stock[o:o + 4]; n += 1
        return n

    def good_source(self) -> Path | None:
        """Game code this recipe can read: the copy, else the original kept beside it, else the app's own."""
        own = self.res / 'dm' / self.cfg['binary']
        return next((f for f in ((self.binary, self.backup, own) if self.binary.is_file() else (own,)) if f.is_file() and not self.binary_state(f.read_bytes())['problems']), None)

    def repair(self) -> bool:
        """Replace a copy this recipe cannot read (damaged, or of another version of the game) by a good original. The next apply sets it up. → whether it did."""
        if not self.binary.is_file() or (src := self.good_source()) in (None, self.binary): return False
        if src == self.backup: write_atomic(self.guard(self.binary), src.read_bytes()); return True
        shutil.rmtree(self.guard(self.clone)); self.guard(self.backup).unlink(missing_ok=True)
        self.ensure_clone(); return True

    def revert_binary(self) -> bool:
        """Put the kept stock binary back. → True when the file changed."""
        if not self.binary.is_file(): return False
        if not self.backup.is_file(): raise RemixError(f'no stock copy at {self.backup}: cannot revert (delete {self.clone} to start over from the app)')
        want = sha256(self.backup)
        if self.state().get('stock_sha256') not in (None, want): raise RemixError(f'{self.backup} is not the file that was kept as stock: not using it')
        if sha256(self.binary) == want: return False
        tmp = self.guard(self.binary).with_name(self.binary.name + '.tmp')
        shutil.copyfile(self.backup, tmp); os.replace(tmp, self.binary)
        if sha256(self.binary) != want: raise RemixError('the restored binary does not match the stock copy')
        return True

    # ---- shaders ---------------------------------------------------------------------------
    def set_dir(self, name) -> Path: return self.cli / 'shaders' / name

    def asset(self, name: str) -> Path:
        """One of the app's big folders or files: in Resources (older apps link them there), else in its data bundle"""
        bundle = {'romfs.img': 'GameData', 'msl': 'ShaderLibraries', 'pso': 'PipelineArchive', 'aoc': 'AddOnContent'}[name]
        f = self.app / f'Contents/PlugIns/{bundle}.bundle/Contents/Resources' / name
        return f if f.exists() and not (self.res / name).exists() else self.res / name

    def msl_dir(self, name=None) -> Path:
        """What DM_MSL_DIR points at for a set: the app's own libraries for `stock`."""
        name = name or self.state()['shaders']
        return self.asset('msl') if not self.sets.get(name) else self.set_dir(name) / 'msl'

    def needs_hooks(self, name) -> list:
        """Patch ids of a set that only run on a host with nxnative's hook switches (the recipe marks them `needs_host`)."""
        by_id = {p['id']: p for p in self.patches['patches']}
        return [i for i in self.sets.get(name, []) if by_id.get(i, {}).get('needs_host')]

    def _tool_env(self):
        return dict(os.environ, NXNATIVE=str(Path(self.cfg['nxnative']).expanduser()), DM_GAME=self.title)

    def patches_for_viewport(self, res=None) -> dict:
        """The recipe's patches with every `viewport` parameter (the G-buffer size a parallax view ray is rebuilt for) set to
        the render size `res` (default: what the binary renders at, when it reads as one resolution)."""
        res = res or self.binary_state()['res']
        if not res: return self.patches
        out = json.loads(json.dumps(self.patches))
        for p in out['patches']:
            if 'viewport' in p.get('params', {}): p['params']['viewport'] = [int(res[0]), int(res[1])]
            if k := self.taller(res):                                        # the camera sees that much more above and below
                d = p.setdefault('defines', {})
                for name, was in {**OWN_ANGLES.get(p['patcher'], {}), **{n: v for n, v in d.items() if n.endswith('_TAN_HALF_FOV_Y')}}.items(): d[name] = f'{float(was) * k:.5f}'
        return out

    def taller(self, res) -> float | None:
        """How much more than at 16:9 the camera sees up and down in a 16:10 picture this recipe draws; None at 16:9."""
        return (16 / 9) / (res[0] / res[1]) if self.profile.shape_group and res and is_tall(*res) else None

    def set_viewport(self, name):
        """The render size a built set's parallax was made for (its viewport.json), or None."""
        f = self.set_dir(name) / 'viewport.json'
        try: return tuple(json.loads(f.read_text()))
        except (OSError, ValueError): return None

    def _patch_shaders(self, ids, out: Path) -> dict:
        """Apply the recipe's patches `ids` to the stock MSL → {key: patched text}, written to `out` as <key>_b.metal."""
        os.environ.setdefault('NXNATIVE', str(Path(self.cfg['nxnative']).expanduser())); os.environ.setdefault('DM_GAME', self.title)
        from core.shader_patcher import apply as shader_apply
        roles = json.loads((self.dir / self.cfg['shaders']['roles']).read_text())
        app_smap = self.res / 'dm/shader_map.tsv'
        smap_arg = app_smap if app_smap.is_file() else None
        report, texts = shader_apply.run(self.title, self.build / self.cfg['extract'], self.build / f'shader/cache/b-{self.chain}',
                                         roles, self.patches_for_viewport(), only=list(ids), out=out, shader_map=smap_arg)
        for pid, r in report.items():
            print(f'  {pid}: {r["patched"]} of {r["selected"]} shader(s)' + ''.join(f'; {n} with {why}' for why, n in r['notes'].most_common()))
            if r['skipped']: raise RemixError(f'patch `{pid}` skipped shaders: {dict(r["skipped"])}')
        self.grass_keys = sorted({k for r in report.values() for k in r.get('grass_keys', [])})
        return texts

    # ---- shell grass -----------------------------------------------------------------------
    def set_has_grass(self, name) -> bool:
        return any(self.patch_by_id(i).get('params', {}).get('grass') for i in self.sets.get(name, []))

    def grass_hashes(self) -> list:
        """The texture hashes the recipe's rules tag as grass (game.json `grass`: the rules file and the tag)."""
        c = self.cfg.get('grass', {})
        f = self.dir / c.get('rules', 'texture_rules.yaml')
        if not f.is_file(): return []
        tag = re.escape(c.get('tag', 'ENV_GRASS'))
        return sorted({m[1] for m in re.finditer(r'^\s*"([0-9a-f]{16})":\s*\{[^}\n]*\btag:\s*' + tag + r'\b[^}\n]*\}', f.read_text(), re.M)})

    def grass_params(self, name=None) -> dict:
        """game.json `grass.params`, with `grass.set_params[<set>]` over them for that shader set."""
        c = self.cfg.get('grass', {})
        return {**c.get('params', {}), **c.get('set_params', {}).get(name, {})}

    def grass_tsv(self, keys, name=None) -> str:
        """The host's grass.tsv (nxnative docs/nxremix_hooks_proposal.md, Shell grass): the tagged textures, the recipe's
        values, and one `fs` row for each shader that has the hook. The `fs` rows matter: without any the host takes
        every fragment shader to call nxr_grass, and a shader that does not draws its ground again, moved up."""
        rows = ['# written by tools/nxremix.py apply; change the values in the recipe (game.json `grass`), not here']
        rows += self.grass_hashes()
        rows += [f'{k} {v}' for k, v in self.grass_params(name).items()]
        rows += [f'fs {k}' for k in keys]
        return '\n'.join(rows) + '\n'

    def _build_shader(self, key, msl: Path, out: Path):
        r = subprocess.run([sys.executable, str(REPO / 'tools/psrebuild.py'), key, str(msl), str(out),
                            '--stock', str(self.build / f'shader/cache/b-{self.chain}')], env=self._tool_env(), capture_output=True, text=True)
        if r.returncode not in (0, 2) or not (out / f'{key}_b.metallib').is_file():     # 2 = built, differs from stock (it should)
            raise RemixError(f'shader {key} did not build:\n{(r.stderr or r.stdout)[-800:]}')

    def apply_shaders(self, name, dry_run=False, progress_cb=None) -> dict:
        if name not in self.sets: raise RemixError(f'no shader set `{name}` in {self.dir.name}/game.json (have: {", ".join(self.sets)})')
        ids = self.sets[name]
        have = {p['id'] for p in self.patches['patches']}
        missing = [i for i in ids if i not in have]
        if missing: raise RemixError(f'shader set `{name}` names patch(es) that {self.patches_file or "the recipe"} does not have: {", ".join(missing)}')
        if not ids:
            if not dry_run:
                if progress_cb: progress_cb(f'Preparing the new look…' if self.set_passes(name) else f'Restoring stock shaders (`{name}`)…', 1.0)
                self.write_passes(name)                                  # a look may be added passes and nothing else: the game's own shaders stay
                self.save_state(shaders=name, patches_file=None, shader_mark=self.shader_mark(name) if self.set_passes(name) else None)
            return {'set': name, 'patches': [], 'shaders': 0, 'built': 0}
        if dry_run: return {'set': name, 'patches': ids, 'shaders': None, 'built': None}
        d = self.guard(self.set_dir(name)); src, lib = d / 'src', d / 'msl' / f'b-{self.chain}'
        src.mkdir(parents=True, exist_ok=True); lib.mkdir(parents=True, exist_ok=True)
        self.grass_keys = []
        if progress_cb: progress_cb(f'Patching shader sources for `{name}`…', None)
        texts = self.patch_shaders(ids, src)
        if not texts: raise RemixError(f'shader set `{name}` patched no shader')
        if self.set_has_grass(name) and self.grass_keys and self.grass_hashes(): write_atomic(d / 'grass.tsv', self.grass_tsv(self.grass_keys, name).encode())
        else: (d / 'grass.tsv').unlink(missing_ok=True)
        stamp = d / 'built.json'
        done = json.loads(stamp.read_text()) if stamp.is_file() else {}
        built = 0
        for key in [k for k in done if k not in texts]:                 # a shader the set no longer patches: back to the stock library
            for f in lib.glob(f'{key}_b*.metallib'): f.unlink()
            del done[key]
        digests = {key: hashlib.sha256(texts[key].encode()).hexdigest() for key in sorted(texts)}
        to_build = [key for key in sorted(texts) if not (done.get(key) == digests[key] and (lib / f'{key}_b.metallib').is_file())]
        total = len(to_build)
        if total:
            with concurrent.futures.ThreadPoolExecutor(max(1, (os.cpu_count() or 4) - 2)) as pool:        # each is a process of its own
                jobs = {pool.submit(self.build_shader, key, src / f'{key}_b.metal', lib): key for key in to_build}
                try:
                    for job in concurrent.futures.as_completed(jobs):
                        job.result(); key = jobs[job]
                        done[key] = digests[key]; built += 1
                        write_atomic(stamp, (json.dumps(done, indent=1, sort_keys=True) + '\n').encode())
                        if progress_cb: progress_cb(f'Preparing the new look: {built} of {total}…', built / total)
                except BaseException:
                    pool.shutdown(cancel_futures=True); raise
            if progress_cb: progress_cb(f'Compiled {total}/{total} Metal shaders — activating…', 1.0)
        elif progress_cb:
            progress_cb(f'Shaders `{name}` already cached ({len(texts)} ready)…', 1.0)
        write_atomic(stamp, (json.dumps(done, indent=1, sort_keys=True) + '\n').encode())
        half = next((p for p in self.patches['patches'] if p['id'] in ids and 'half_slot' in p.get('params', {})), None)
        if half:                                                                # the compute kernel the host runs for it (our code)
            from core.shader_patcher.half_kernel import kernel_text
            write_atomic(d / 'half_kernel.metal', kernel_text(half.get('defines')).encode())
        else: (d / 'half_kernel.metal').unlink(missing_ok=True)
        self.write_passes(name)
        vp = next((p['params']['viewport'] for p in self.patches_for_viewport()['patches'] if p['id'] in ids and 'viewport' in p.get('params', {})), None)
        if vp: write_atomic(d / 'viewport.json', (json.dumps(vp) + '\n').encode())
        elif (d / 'viewport.json').exists(): (d / 'viewport.json').unlink()
        # The host reads each library from the folder first and the rest from the stock image beside it.
        img, stock_img = d / 'msl' / f'b-{self.chain}.img', self.asset('msl') / f'b-{self.chain}.img'
        if not stock_img.exists():
            alt_img = self.build / 'shader/cache' / f'b-{self.chain}.img'
            if alt_img.exists(): stock_img = alt_img
        if not img.exists():
            if img.is_symlink(): img.unlink()
            img.symlink_to(stock_img.resolve())
        self.save_state(shaders=name, patches_file=str(self.patches_file) if self.patches_file else None, shader_mark=self.shader_mark(name))
        return {'set': name, 'patches': ids, 'shaders': len(texts), 'built': built}

    # ---- cache -----------------------------------------------------------------------------
    def cache_state(self) -> dict:
        d = self.cache
        counts = {r: len(list(d.glob(f'*_{r}.ktx2'))) for r in ('albedo', 'normal', 'rough')} if d.is_dir() else {}
        return {'dir': str(d), 'exists': bool(counts.get('albedo') or counts.get('normal') or counts.get('rough')), 'files': counts}

    # ---- run -------------------------------------------------------------------------------
    def run_dir(self, name) -> Path: return self.work / 'runs' / name

    def pipelines(self, shaders) -> Path: return self.work / 'pipelines' / shaders

    def learn_pipelines(self, shaders) -> int:
        """Give the player's list of pipelines to build at the start what the recipe's testers met (`pipelines.tsv`: shader keys and render states, as the host
        writes them), so a first spell does not stop the game while the Mac compiles. → lines added"""
        src, mine = self.dir / 'pipelines.tsv', self.pipelines(shaders) / 'pso_user.tsv'
        if not src.is_file(): return 0
        have = mine.read_text().splitlines() if mine.is_file() else []
        new = sorted(set(src.read_text().splitlines()) - set(have) - {''})
        if new: write_atomic(self.guard(mine), ('\n'.join(have + new) + '\n').encode())
        return len(new)

    def patch_by_id(self, pid) -> dict:
        return next((p for p in self.patches['patches'] if p['id'] == pid), {})

    def run_plan(self, name='nxremix', extra_env=(), window=True, detclock=False, mute=False, grass=False, fps=False) -> dict:
        """→ {'cmd', 'cwd', 'env' (the DM_* variables set for the host), 'notes', 'problems'}. Reads only."""
        notes, problems = [], []
        st, b = self.state(), self.binary_state()
        problems += b['problems']
        d, res = self.run_dir(name), self.res
        dm = self.clone if self.binary.is_file() else res / 'dm'
        if dm != self.clone: notes.append('no patched copy yet (apply has not run): starting the app\'s own stock game code')
        shaders = st['shaders']
        msl = self.msl_dir(shaders)
        if self.sets.get(shaders) and not (msl / f'b-{self.chain}').is_dir():
            problems.append(f'shader set `{shaders}` is active but {msl} has no b-{self.chain} folder: run apply --shaders {shaders} again')
        vp = self.set_viewport(shaders) if self.sets.get(shaders) else None
        if vp and b['res'] and tuple(vp) != tuple(b['res']):
            problems.append(f'shader set `{shaders}` was built for a {vp[0]}x{vp[1]} G-buffer (parallax view ray) but the binary renders '
                            f'{b["res"][0]}x{b["res"][1]}: run apply --shaders {shaders} again')
        cache, hooks = self.cache_state(), self.needs_hooks(shaders)
        wants_hooks = bool(hooks or b['app_pool_mb'] or cache['exists'])
        host = self.set_host(shaders)
        if host != self.host: notes.append(f'shader set `{shaders}` starts on its own host (game.json shaders.set_host): {host}')
        if not host.is_file():
            if wants_hooks: problems.append(f'host {host} not found, and this setup needs its switches ({", ".join(hooks) or "DM_APP_POOL_MB / DM_TEX_OVERRIDE_DIR"})')
            else: host = self.app_host; notes.append(f'recipe host not found: using the app\'s own {host} (stock setup, the extra switches are ignored there)')
        notes += host_profile.words(self.cfg, host, self.name)
        env = {'DM_ROOT': d, 'DM_SAVE': d / 'save', 'DM_TEMP': d / 'temp', 'DM_ALBUM_DIR': d / 'album', 'DM_SYSTEM_DIR': d / 'system',
               'DM_NVN_MISSING_KEYS': d / 'shader_missing.txt', 'DM_ROMFS': self.asset('romfs.img'), 'DM_MSL_DIR': msl, 'DM_FONT_DIR': res / 'dm/font',
               'DM_NVN_SHMAP': res / 'dm/shader_map.tsv', 'DM_AOC_DIR': self.asset('aoc'), 'DM_PSO_BUNDLE': self.asset('pso'), 'DM_LANG': 'en-US',
               # the pipelines this Mac had to build while playing: kept, so the next start builds them before the first frame.
               # In the run folder, as the host does by default, they were lost at every start. One place per look.
               'DM_PSO_USER': self.pipelines(shaders) / 'pso_user.tsv',
               'DM_CTL': d / 'ctl', 'DM_SAVE_SYNC': '0', 'DM_NVN_TSV': d / 'frames.tsv', 'DM_NVN_TSV_CALLS': '0'}
        if (res / 'game_profile.tsv').is_file(): env['DM_GAME_PROFILE'] = res / 'game_profile.tsv'      # a host built for every game reads it
        env.update(self.cfg.get('env', {}))
        if self.cfg.get('backend') == 'vulkan' and b['res'] and tuple(b['res']) != tuple(self.profile.memory.base):
            env['DM_VK_RES'] = f'{b["res"][0]}x{b["res"][1]}'           # the window surface must match the patched targets
        profile = None
        if host_profile.wanted(self.cfg) and 'DM_GAME_PROFILE' in env and not self.code_outdated():      # nxnative's numbers for this game, with the recipe's own in it
            profile = host_profile.merge(Path(env['DM_GAME_PROFILE']).read_text(), host_profile.wanted(self.cfg)); env['DM_GAME_PROFILE'] = d / 'game_profile.tsv'
        overlays, edits = [], []
        base = tuple(self.profile.memory.base)
        shape = next((float(kv.partition('=')[2]) for kv in extra_env if kv.startswith('DM_SCREEN_ASPECT=')), None)               # a screen that is not 16:9
        wanted = [e for e in self.cfg.get('romfs_edits', []) if shaders in e.get('sets', [shaders])       # `sets`: part of a look
                  and (b['res'] and tuple(b['res']) != base if '{w}' in json.dumps(e.get('set', '')) + e.get('sized', '') else b['res'] or 'to' not in e)
                  and (shape or 'layouts' not in e)]
        if wanted:                                                               # a file of the game's, served with other numbers in it
            overlays.append(d / 'overlay'); w, h = b['res'] or base
            if shape: h = round(w / shape / 8) * 8
            words = {'w': w, 'h': h, 'gc_scale': res_patcher.gc_scale(w)}
            room = (getattr(self.shadow_mod, 'POOL_HEADROOM', {}) or {}).get(str(b['shadows']), {})       # for larger shadow maps
            mem = self.profile.memory
            for k, v in res_tiers.memory_plan(mem, w, h, allow_aspect=True).sizes.items():
                words[f'{k}_kb'] = (v + room.get(k, 0) + sum(room.get(p, 0) for p in mem.containers.get(k, ()))) // 1024
            fill = lambda v: re.sub(r'\{(\w+)\}', lambda m: str(words[m[1]]) if m[1] in words else m[0], v) if isinstance(v, str) else v
            wanted = [{**e, 'shape': shape} if 'layouts' in e else e for e in wanted]
            edits = [{**e, 'to': fill(e['to'])} if 'to' in e else {**e, 'set': {k: fill(v) for k, v in e['set'].items()}} if 'set' in e else e for e in wanted]
            notes.append('game files served changed: ' + ', '.join('{} ({})'.format(e['file'], e['to'] if 'to' in e else 'menus for this screen' if 'layouts' in e else f'{len(e.get("set") or e["rules"])} settings') for e in edits))
        tex = self.work / self.cfg['texture_overlay'] if self.cfg.get('texture_overlay') else None
        if tex and tex.is_dir(): overlays.append(tex); notes.append(f'remade textures: {tex} (move the folder away to see the original ones)')
        pack = self.work / self.cfg['texture_pack'] if self.cfg.get('texture_pack') else None      # made on this Mac from the player's own game (playbooks/remake_textures.md)
        if pack and pack.is_file() and self.sets.get(shaders): env['DM_NVN_TEXPACK'] = pack; notes.append(f'redrawn textures: {pack} (move the file away to see the original ones)')
        if self.set_env(shaders):
            env.update(self.set_env(shaders))
            if (k := self.taller(b['res'])) and 'fov=' in env.get('DM_HALF_RES_AO_TUNE', ''):
                env['DM_HALF_RES_AO_TUNE'] = re.sub(r'(?<=\bfov=)[\d.]+', lambda m: f'{float(m[0]) * k:.5f}', env['DM_HALF_RES_AO_TUNE'])
            notes.append(f'shader set `{shaders}` adds ' + ' '.join(f'{k}={v}' for k, v in self.set_env(shaders).items()) + ' (game.json shaders.set_env)')
        if self.set_passes(shaders):
            f = self.set_dir(shaders) / 'passes/steps.txt'
            for h in sorted(int(x.name.split('.')[1]) for x in f.parent.glob('steps.[0-9]*.txt')):
                if b['res'] and b['res'][1] >= h: f = f.with_name(f'steps.{h}.txt')
            env['DM_NVN_STEPS'] = f
            if not f.is_file(): problems.append(f'shader set `{shaders}` has added passes that are not built: apply it again')
            elif host.is_file():                                           # an older nxnative drops the whole file over one word it does not know
                steps = f.read_text(); fit, lacks = added_passes.for_host(host.read_bytes(), steps)
                if lacks: problems.append(f'this game was built with an nxnative that is too old for the new light ({", ".join(lacks)}): add the game again')
                elif fit != steps: f = f.with_name('steps.fit.txt'); f.write_text(fit); env['DM_NVN_STEPS'] = f
        for k, v in self.cfg['shaders'].get('set_env', {}).get(shaders, {}).items():
            f = Path(str(v).replace('{recipe}', str(self.dir)))
            if '{recipe}' in str(v) and not f.is_file(): problems.append(f'shader set `{shaders}`: {k} names {f}, which is not there')
        if st.get('patches_file'): notes.append(f'shader set `{shaders}` was built from {st["patches_file"]} (apply --patches), not the recipe\'s patches')
        if self.taller(b['res']): env['DM_SCREEN_ASPECT'] = '1.6'                   # the host shows a picture of this shape as it is; without it, squashed to 16:9
        if b['app_pool_mb']: env['DM_APP_POOL_MB'] = b['app_pool_mb']
        elif b['res']: notes.append('stock render size: DM_APP_POOL_MB not set')
        if cache['exists']: env['DM_TEX_OVERRIDE_DIR'] = cache['dir']
        else: notes.append(f'no texture cache in {cache["dir"]}: DM_TEX_OVERRIDE_DIR not set (replacement maps off, the game\'s own textures)')
        if grass:
            # experimental shell grass (docs/phase3.md): the host repeats grass draws as shells, the set's G-buffer shaders
            # must carry the grass hook (a patch with params.grass), and the cache folder needs its grass.tsv
            # The set's grass.tsv (written by apply: the tagged textures and the hooked shaders) is copied into the cache folder by run.
            if not self.set_has_grass(shaders):
                problems.append(f'--experimental-grass: shader set `{shaders}` has no grass hook (apply --shaders phase3g)')
            elif not (self.set_dir(shaders) / 'grass.tsv').is_file():
                problems.append(f'--experimental-grass: no {self.set_dir(shaders) / "grass.tsv"} (apply --shaders {shaders} writes it; it needs tagged textures in the recipe\'s rules and a shader that took the hook)')
            if not cache['exists']: problems.append(f'--experimental-grass: no texture cache in {cache["dir"]} (the host reads grass.tsv from DM_TEX_OVERRIDE_DIR)')
            env['DM_SHELL_GRASS'] = '1'
            notes.append(f'shell grass on: run copies {self.set_dir(shaders) / "grass.tsv"} to {Path(cache["dir"]) / "grass.tsv"}; needs a host with the shell depth bias and the register mask (nxnative nxremix-grass2)')
        hk = self.set_dir(shaders) / 'half_kernel.metal' if self.sets.get(shaders) else None
        if hk and hk.is_file():
            env['DM_NXR_HALF_KERNEL'] = hk                                      # the set's half-size pass (gtao_half), slot 5
            notes.append(f'half-size pass: {hk} (nxnative DM_NXR_HALF_KERNEL)')
        if window: env.update(DM_WINDOW='1', DM_FOCUS_KEEP='1')
        if detclock: env.update(DM_DETCLOCK='16666667', DM_DETCLOCK_PACE='1')
        if mute: env['DM_AUDIO'] = '0'
        elif window: env['DM_AUDIO'] = '1'
        if fps: env.update(DM_METAL_HUD='1', MTL_HUD_ENABLED='1')
        for kv in extra_env:
            k, sep, v = kv.partition('=')
            if not sep or not k: problems.append(f'--env {kv}: use KEY=VALUE'); continue
            if k == 'DM_ROMFS_OVERLAY': overlays = [d / 'overlay'] * bool(edits) + [v]; continue     # in place of the recipe's textures
            env[k] = v
        env = {k: str(v) for k, v in env.items()}
        for k in ('DM_ROOT', 'DM_SAVE', 'DM_TEMP', 'DM_SYSTEM_DIR', 'DM_ALBUM_DIR'):
            try: self.guard(Path(env[k]))
            except RemixError as e: problems.append(str(e))
        if overlays: env['DM_ROMFS_OVERLAY'] = ':'.join(map(str, overlays))
        return {'cmd': [str(host), str(dm)], 'cwd': str(d), 'env': dict(sorted(env.items())), 'romfs_edits': edits, 'profile': profile, 'notes': notes, 'problems': problems,
                'res': b['res'], 'shadows': b['shadows'], 'shaders': shaders}

    def _runtime_bundle_cmd(self, d: Path, cmd: list[str]) -> list[str]:
        """Wrap windowed dmhost inside a run-local .app bundle with the game's real title, icon, and Game Mode keys."""
        if sys.platform != 'darwin':
            return cmd
        host = Path(cmd[0])
        if not host.is_file():
            return cmd
        display_name = str(self.cfg.get('name') or self.name).strip() or 'NXRemaster Game'
        safe_name = re.sub(r'[/:\\]+', ' ', display_name).strip() or 'NXRemaster Game'
        bundle = d / f'{safe_name}.app'
        macos = bundle / 'Contents' / 'MacOS'
        resources = bundle / 'Contents' / 'Resources'
        macos.mkdir(parents=True, exist_ok=True)
        resources.mkdir(parents=True, exist_ok=True)

        # Copy the real .icns from the installed source app so macOS Dock/Cmd-Tab show real artwork.
        icon_name = None
        src_info = self.app / 'Contents' / 'Info.plist'
        src_res = self.app / 'Contents' / 'Resources'
        if src_info.is_file():
            try:
                with open(src_info, 'rb') as f:
                    src_plist = plistlib.load(f)
                cand = src_plist.get('CFBundleIconFile')
                if isinstance(cand, str) and cand:
                    if not cand.endswith('.icns'):
                        cand += '.icns'
                    if (src_res / cand).is_file():
                        icon_name = cand
            except Exception:
                icon_name = None
        if not icon_name and src_res.is_dir():
            first_icns = next(iter(sorted(src_res.glob('*.icns'))), None)
            if first_icns:
                icon_name = first_icns.name
        if icon_name:
            dst_icon = resources / icon_name
            dst_icon.unlink(missing_ok=True)
            try:
                os.link(src_res / icon_name, dst_icon)
            except OSError:
                shutil.copy2(src_res / icon_name, dst_icon)

        plist = {
            'CFBundleDevelopmentRegion': 'en',
            'CFBundleExecutable': host.name,
            'CFBundleIdentifier': f'com.nxremaster.game.{self.title.lower()}',
            'CFBundleInfoDictionaryVersion': '6.0',
            'CFBundleName': display_name,
            'CFBundleDisplayName': display_name,
            'CFBundlePackageType': 'APPL',
            'CFBundleShortVersionString': str(self.cfg.get('game_version') or '1.0'),
            'CFBundleVersion': '1',
            'LSApplicationCategoryType': 'public.app-category.games',
            'LSSupportsGameMode': True,
            'NSHighResolutionCapable': True,
        }
        if icon_name:
            plist['CFBundleIconFile'] = icon_name
        with open(bundle / 'Contents' / 'Info.plist', 'wb') as f:
            plistlib.dump(plist, f)
        exe = macos / host.name
        exe.unlink(missing_ok=True)
        try:
            os.link(host, exe)
        except OSError:
            shutil.copy2(host, exe)
        return [str(exe), *cmd[1:]]

    def write_layouts(self, e, read, index, out: Path) -> None:
        """The game's menus and HUD for a screen of another shape: {file: what it is, layouts: pattern of the archives, dic, leave, also}
        (core/assets/layout.py). Kept in the work folder: they take some seconds to make"""
        from core.assets import byml, layout
        names = [n for n in index if re.search(e['layouts'], n)]
        if not names: raise RemixError(f'{e["file"]}: no layout archive fits `{e["layouts"]}`')
        key = hashlib.sha256(json.dumps([e, [index[n] for n in names]], sort_keys=True).encode() + Path(layout.__file__).read_bytes()).hexdigest()[:16]
        kept = self.guard(self.work / 'layouts' / key)
        if not kept.is_dir():
            try:
                z = byml.Zstd(read(e['dic']) if e.get('dic') else None)
                new, _ = layout.reshape({n: read(n) for n in names}, e['shape'], z, e.get('leave', ()), e.get('also', ()))
            except (KeyError, ValueError, RuntimeError) as x: raise RemixError(f'{e["file"]}: {x.args[0] if x.args else x}') from None
            part = kept.with_name(key + '.partial'); shutil.rmtree(part, ignore_errors=True)
            for n, d in new.items(): f = part / n; f.parent.mkdir(parents=True, exist_ok=True); f.write_bytes(d)
            part.rename(kept)
        for n in names: f = out / n; f.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(kept / n, f)

    @staticmethod
    def write_settings(e, read, out: Path) -> None:
        """A settings file (BYML or AAMP, in a pack or not) with the recipe's values: {file, member, dic, set: {path: value}}, or
        a pack with rules for many members: {file, where, dic, count, rules: {path: 'x * 1.5'}} (core/assets/byml.py `work_out`).
        A table takes {file, dic, count, most: {field: highest value}, names: {field: pattern}, rules: {field: rule}}: every record up to those values
        whose text fields fit the patterns.
        An AAMP member with numbered groups takes {file, member, groups: [name, first, last], count, rules, size_table} (core/assets/aamp.py
        `edit_groups`): it may grow, and the game's size table is then raised with it.
        Two entries may name one file: the second starts from the first one's copy"""
        from core.assets import byml
        f = out / e['file']; f.parent.mkdir(parents=True, exist_ok=True)
        try:
            z = byml.Zstd(read(e['dic']) if e.get('dic') else None); raw = f.read_bytes() if f.is_file() else read(e['file'])
            if 'groups' in e:
                from core.assets import aamp, rstb
                name, first, last = e['groups']; pack = byml.Sarc(z.open(raw)); was = pack.files()[e['member']]
                new, n = aamp.edit_groups(was, [f'{name}{i}' for i in range(first, last + 1)], e['rules'])
                if n != e['count']: raise ValueError(f'the rules fit {n} groups, not {e["count"]}: another version of the game?')
                size = len(pack.data); pack.put(e['member'], new, grow=True); new = z.close(bytes(pack.data), raw)
                if len(pack.data) > size:
                    s = out / e['size_table']; s.parent.mkdir(parents=True, exist_ok=True)
                    s.write_bytes(rstb.grow(s.read_bytes() if s.is_file() else read(e['size_table']), {e['member']: max(len(pack.files()[e['member']]) - len(was), 0), e['file']: len(pack.data) - size}, (e['file'],)))
            elif 'rules' in e:
                rows = 'most' in e
                new, n = byml.edit_rows(raw, e['most'], e['rules'], z, e.get('names')) if rows else byml.edit_where(raw, e['where'], e['rules'], z)
                if n != e['count']: raise ValueError(f'the rules fit {n} {"records" if rows else "members"}, not {e["count"]}: another version of the game?')
            else: new = byml.edit(raw, e['set'], z, e.get('member'))
            f.write_bytes(new)
        except (KeyError, ValueError, RuntimeError) as x: raise RemixError(f'{e["file"]}: {x.args[0] if x.args else x}') from None

    def write_romfs_edits(self, edits, out: Path) -> None:
        """Copies of the game's own text files with the recipe's change in them, for DM_ROMFS_OVERLAY."""
        spec = importlib.util.spec_from_file_location('romfs_image', Path(self.cfg['nxnative']).expanduser() / 'dm/tools/romfs_image.py')
        tool = importlib.util.module_from_spec(spec); spec.loader.exec_module(tool)
        img = self.asset('romfs.img').resolve(); index = tool.read_index(img)
        def read(name):
            with open(img, 'rb') as f: f.seek(index[name][1]); return f.read(index[name][2])
        for e in edits:
            if 'layouts' in e: self.write_layouts(e, read, index, out); continue
            if e['file'] not in index: raise RemixError(f'{e["file"]} is not in the game\'s files')
            if 'to' not in e: self.write_settings(e, read, out); continue
            _, at, size = index[e['file']]
            with open(img, 'rb') as f: f.seek(at); text = f.read(size).decode()
            text, n = re.subn(e['find'], lambda _: e['to'], text)
            if n != e['count']: raise RemixError(f'{e["file"]}: `{e["find"]}` found {n} times, not {e["count"]}: another version of the game?')
            f = out / e['file']; f.parent.mkdir(parents=True, exist_ok=True); f.write_text(text)

    def run(self, name='nxremix', new_save=False, keep_save=False, **kw) -> int:
        """keep_save (NXRemaster's Play): go on from the save the last such run left, not from the seed. The copy it goes on
        from stays beside the run folder as <name>.save until the next start."""
        plan = self.run_plan(name, **kw)
        if plan['problems']: raise RemixError('not started:\n  ' + '\n  '.join(plan['problems']))
        d = self.guard(self.run_dir(name))
        if run_pid(d): raise RemixError(f'run `{name}` is already running (nxremix.py stop)')
        seed = self.work / 'seed/save'
        kept = self.guard(d.with_name(name + '.save'))
        if (d / 'save').is_dir() and (d / 'played').is_file():          # left by Play: kept whatever kind of run comes next
            part = self.guard(d.with_name(name + '.save.partial')); shutil.rmtree(part, ignore_errors=True)
            shutil.copytree(d / 'save', part, symlinks=True)
            shutil.rmtree(kept, ignore_errors=True); part.rename(kept)
        if keep_save and kept.is_dir(): seed = kept
        elif keep_save and not seed.is_dir():                           # the first Play on this Mac: a copy of the player's own save, if there is one
            own = REAL_DATA / self.title / 'save'
            if own.is_dir() and any(own.iterdir()): seed = own
            else: new_save = True
        if not new_save and not seed.is_dir(): raise RemixError(f'no seed save at {seed}: make one first (nxremix.py seed --game {self.name}), or pass --new-save')
        shutil.rmtree(d, ignore_errors=True)
        for sub in ('temp', 'album', 'system', 'shots'): (d / sub).mkdir(parents=True)
        if new_save: (d / 'save').mkdir()
        else: shutil.copytree(seed, d / 'save', symlinks=True)
        if keep_save: (d / 'played').touch()
        if kw.get('grass'): shutil.copyfile(self.set_dir(plan['shaders']) / 'grass.tsv', self.guard(self.cache / 'grass.tsv'))
        if plan['romfs_edits']: self.write_romfs_edits(plan['romfs_edits'], d / 'overlay')
        if plan['profile']: (d / 'game_profile.tsv').write_text(plan['profile'])
        (d / 'ctl').touch()
        self.guard(self.pipelines(plan['shaders'])).mkdir(parents=True, exist_ok=True)
        self.learn_pipelines(plan['shaders'])
        cmd = self._runtime_bundle_cmd(d, list(plan['cmd'])) if kw.get('window', True) else list(plan['cmd'])
        (d / 'env.txt').write_text(''.join(f'{k}={v}\n' for k, v in plan['env'].items()))
        (d / 'host.txt').write_text(plan['cmd'][0] + '\n')
        env = dict(os.environ, **plan['env']); env.pop('DM_SAVE_SYNC_CHOICE', None)
        with open(d / 'log.txt', 'w') as log:
            p = subprocess.Popen(cmd, cwd=d, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        (d / 'pid').write_text(str(p.pid))
        return p.pid

    def prepare_pipelines(self, progress=None) -> bool:
        """Build now what the first start of the look in use would build before its first frame (nxnative's DM_PSO_PREBUILD=tool: the host makes it and ends, no game runs).
        It goes where that start looks for it. progress(fraction). → whether it is all there"""
        plan = self.run_plan('prepare', window=False)
        if plan['problems']: return False
        d = self.guard(self.run_dir('prepare')); shutil.rmtree(d, ignore_errors=True)
        for sub in ('temp', 'album', 'system', 'save'): (d / sub).mkdir(parents=True)
        if plan['profile']: (d / 'game_profile.tsv').write_text(plan['profile'])
        self.guard(self.pipelines(plan['shaders'])).mkdir(parents=True, exist_ok=True); self.learn_pipelines(plan['shaders'])
        f = self.res / 'game_profile.tsv'; own = f.read_text() if f.is_file() else ''        # the game's own, when the recipe adds nothing to it
        env = dict(os.environ, **{**plan['env'], 'DM_PSO_PREBUILD': 'tool'}); env.pop('DM_SAVE_SYNC_CHOICE', None)
        if re.search(r'^depth_mode\tzero', plan['profile'] or own, re.M): env['DM_PSO_PREBUILD_DEPTH'] = 'zero'
        mine: list[subprocess.Popen] = []
        try:
            with open(d / 'log.txt', 'w') as log:
                p = stoppable.start(list(plan['cmd']), mine, cwd=d, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace', start_new_session=True)
                for line in p.stdout:
                    log.write(line)
                    if progress and (m := re.search(r'pipeline prebuild: (\d+) of (\d+) (pairs|prewarm lines)', line)):   # the shader pairs, then the lists: about even on the games seen
                        progress((int(m[1]) / max(1, int(m[2])) + (m[3] != 'pairs')) / 2)
            return p.wait() == 0
        except BaseException:
            if mine: stoppable.stop(mine[0])
            raise

    def stop(self, name='nxremix') -> bool:
        pid = run_pid(self.run_dir(name))
        if not pid: return False
        os.killpg(pid, signal.SIGTERM)
        for _ in range(50):
            if not alive(pid): return True
            time.sleep(0.1)
        os.killpg(pid, signal.SIGKILL)
        return True

    # ---- status ----------------------------------------------------------------------------
    def status(self) -> dict:
        b, st, cache = self.binary_state(), self.state(), self.cache_state()
        plan = self.run_plan()
        built = self.set_dir(st['shaders']) / 'built.json'
        stock = None
        if self.binary.is_file() and self.backup.is_file(): stock = sha256(self.binary) == sha256(self.backup)
        return {'game': f'{self.cfg["name"]} ({self.title})', 'recipe': str(self.dir), 'app': str(self.app), 'app_found': (self.res / 'dm').is_dir(),
                'clone': str(self.clone), 'clone_made': self.binary.is_file(), 'backup': str(self.backup), 'backup_kept': self.backup.is_file(),
                'binary_is_stock': stock if stock is not None else (all(v == 'stock' for v in b['groups'].values()) and b['shadows'] == self.cfg['shadows']['stock']),
                'res': b['res'], 'groups': b['groups'], 'shadows': b['shadows'], 'clouds': b['clouds'], 'grass_dist': b['grass_dist'], 'draw_dist': b['draw_dist'], 'fps': b['fps'],
                'app_pool_mb': b['app_pool_mb'],
                'shaders': st['shaders'], 'shader_patches': self.sets.get(st['shaders'], []), 'patches_file': st.get('patches_file'),
                'passes_built': not self.set_passes(st['shaders']) or (self.set_dir(st['shaders']) / 'passes/steps.txt').is_file(),
                'shaders_built': len(json.loads(built.read_text())) if built.is_file() else 0,
                'needs_hooks_host': self.needs_hooks(st['shaders']), 'cache': cache, 'host': plan['cmd'][0], 'host_found': Path(plan['cmd'][0]).is_file(),
                'host_wrong': host_profile.words(self.cfg, Path(plan['cmd'][0]), self.name), 'run': plan, 'problems': b['problems'], 'outdated': self.outdated()}


# ---- command line ------------------------------------------------------------------------------
def tier_name(res) -> str:
    if not res: return 'unknown'
    name = next((n + (' wide, 16:10' if is_tall(*res) else '') for n, v in NAMED.items() if v[0] == res[0] and tuple(res) in (v, tall_size(*v)) and n != '2160p'), None)
    return f'{res[0]}x{res[1]}' + (f' ({name})' if name else '')


def print_plan(plan, dry=True):
    if dry: print('dry run: nothing started, nothing written')
    print(f'cwd  {plan["cwd"]}')
    print('cmd  ' + ' '.join(f"'{c}'" if ' ' in c else c for c in plan['cmd']))
    for i, (k, v) in enumerate(plan['env'].items()): print(f'{"env " if i == 0 else "    "} {k}={v}')
    for n in plan['notes']: print(f'note {n}')
    for p in plan['problems']: print(f'PROBLEM {p}')


def cmd_apply(g, a) -> int:
    clouds = getattr(a, 'clouds', None)
    grass_dist = getattr(a, 'grass_dist', None)
    draw_dist = getattr(a, 'draw_dist', None); fps = getattr(a, 'fps', None); shape = {'16:10': True, '16:9': False}.get(getattr(a, 'shape', None))
    if a.res is None and a.shadows is None and a.shaders is None and clouds is None and grass_dist is None and draw_dist is None and fps is None and shape is None:
        raise RemixError('nothing to apply: give --res, --shape, --shadows, --draw-dist, --fps, --clouds, --grass-dist and / or --shaders')
    if a.res is not None and g.cfg.get('target_scale'):
        scale = g.cfg['target_scale'].get(a.res)
        raise RemixError(f'--res changes nothing in {g.name}: the host makes its picture larger while it runs. '
                         + (f'Use: run --game {g.name} --env DM_TARGET_SCALE={scale:g}' if scale else f'Its sizes: {", ".join(g.cfg["target_scale"])}') + ', or choose the size in the app')
    verb = 'would write' if a.dry_run else 'wrote'
    if a.res is not None or a.shadows is not None or clouds is not None or grass_dist is not None or draw_dist is not None or fps is not None or shape is not None:
        made = g.binary.is_file()
        n = g.apply_binary(a.res, a.shadows, a.dry_run, clouds=clouds, grass_dist=grass_dist, draw_dist=draw_dist, fps=fps, tall=shape)
        if not made: print(f'{"would copy" if a.dry_run else "copied"} {g.res / "dm"} → {g.clone}; stock binary kept at {g.backup}')
        print(f'binary: {verb} {n} word(s)' if n else 'binary: already in that state, nothing written')
    if a.patches and a.shaders is None: raise RemixError('--patches goes with --shaders (the set to build from that file)')
    if a.shaders is not None:
        if a.patches: print(f'shaders: patches from {g.patches_file} (the recipe\'s shader_patches.json is not used and not changed)')
        r = g.apply_shaders(a.shaders, a.dry_run)
        if a.dry_run: print(f'shaders: would switch to `{r["set"]}`' + (f' (patches {", ".join(r["patches"])}; built into {g.set_dir(r["set"])})' if r['patches'] else ''))
        else: print(f'shaders: `{r["set"]}`' + (f', {r["shaders"]} shader(s), {r["built"]} built' if r['patches'] else ' (the app\'s own libraries)'))
    if not a.dry_run:
        b = g.binary_state()
        print(f'now: {tier_name(b["res"])}, shadow map {b["shadows"]}, shaders `{g.state()["shaders"]}`' + (f', draw distance {b["draw_dist"]}' if b['draw_dist'] else '')
              + (f'; run sets DM_APP_POOL_MB={b["app_pool_mb"]}' if b['app_pool_mb'] else ''))
    return 0


def cmd_run(g, a) -> int:
    kw = dict(extra_env=a.env, window=not a.headless, detclock=a.detclock, mute=a.mute, grass=a.experimental_grass, fps=a.fps)
    plan = g.run_plan(a.name, **kw)
    if a.dry_run:
        print_plan(plan); return 1 if plan['problems'] else 0
    pid = g.run(a.name, new_save=a.new_save, **kw)
    print_plan(plan, dry=False)
    print(f'started: pid {pid}, log {plan["cwd"]}/log.txt. Stop it with: nxremix.py stop --game {g.name}' + (f' --name {a.name}' if a.name != 'nxremix' else ''))
    return 0


def cmd_status(g, a) -> int:
    s = g.status()
    if a.json:
        print(json.dumps(s, indent=1, default=str)); return 0
    print(f'game     {s["game"]}')
    print(f'app      {s["app"]}' + ('' if s['app_found'] else '  (not found)'))
    print(f'copy     {s["clone"]}' + ('' if s['clone_made'] else '  (not made yet: apply makes it)'))
    print(f'stock    {s["backup"]}' + ('' if s['backup_kept'] else '  (not kept yet)'))
    print(f'binary   {"stock" if s["binary_is_stock"] else "patched"}: {tier_name(s["res"])}, shadow map {s["shadows"]}' + (f', draw distance {s["draw_dist"]}' if s['draw_dist'] else ''))
    print('         ' + ', '.join(f'{k}={v}' for k, v in s['groups'].items()))
    print(f'shaders  {s["shaders"]}' + (f': {", ".join(s["shader_patches"])} ({s["shaders_built"]} built)' if s['shader_patches'] else ' (the app\'s own libraries)'))
    if s.get('patches_file'): print(f'         built from {s["patches_file"]} (apply --patches)')
    c = s['cache']
    print(f'cache    {c["dir"]}: ' + (', '.join(f'{n} {r}' for r, n in c['files'].items()) if c['exists'] else 'none'))
    print(f'host     {s["host"]}' + ('' if s['host_found'] else '  (not found)'))
    e = s['run']['env']
    print('run      ' + ' '.join(f'{k}={e[k]}' for k in ('DM_APP_POOL_MB', 'DM_NVN_ANISO', 'DM_EXPOSE_SCENE_DEPTH', 'DM_TEX_OVERRIDE_DIR', 'DM_MSL_DIR') if k in e))
    for w in s['host_wrong']: print(f'WRONG    {w}')
    for n in s['run']['notes']:
        if n not in s['host_wrong']: print(f'note     {n}')
    for p in dict.fromkeys(s['problems'] + s['run']['problems']): print(f'PROBLEM  {p}')
    return 0


def cmd_revert(g, a) -> int:
    both = not (a.binary or a.shaders)
    if both or a.binary:
        print('binary: stock restored from ' + str(g.backup) if g.revert_binary() else 'binary: already stock, nothing written')
    if both or a.shaders:
        was = g.state()['shaders']
        if g.state_path.is_file() or was != 'stock': g.save_state(shaders='stock', patches_file=None)
        print(f'shaders: `{was}` → stock (the app\'s own libraries)' if was != 'stock' else 'shaders: already stock')
        if a.purge and (g.cli / 'shaders').is_dir():
            shutil.rmtree(g.guard(g.cli / 'shaders')); print(f'deleted {g.cli / "shaders"}')
    return 0


def cmd_stop(g, a) -> int:
    print(f'{a.name}: stopped' if g.stop(a.name) else f'{a.name}: not running'); return 0


def cmd_check(g, a) -> int:
    import check
    try: r = check.run(g, REAL_DATA / g.title / 'save', alive, secs=a.secs, over=min(a.over, a.secs), target=a.target, name=a.name,
                       extra_env=a.env, window=a.window, mute=True, new_save=a.new_save)
    except RuntimeError as e: print(f'not checked: {e}', file=sys.stderr); return 2
    if r['shot'] and r['stayed_up'] and not r['blank'] and not (g.work / 'hero.jpg').is_file():      # the launcher has no picture of this game yet
        import launcher
        try: launcher.set_picture(g, Path(r['shot']))
        except (RemixError, launcher.nxremix.RemixError) as e: print(f'no launcher picture: {e}', file=sys.stderr)
    if a.json: print(json.dumps(r, indent=1))
    else:
        for k, s in r['verdict']: print(f'{k:<5}{s}')
        for n, l in r['red'][:8]: print(f'       {n:>5} x {l[:200]}')
        print(f'log  {r["log"]}')
    return 1 if any(k == 'bad' for k, _ in r['verdict']) else 0


def cmd_seed(g, a) -> int:
    import bring_up
    return bring_up.cmd_seed(g, a, REAL_DATA / g.title / 'save', run_pid)


def cmd_add_sky(g, a) -> int:
    import add_sky
    return add_sky.cmd(g, a)


def cmd_draft_light(g, a) -> int:
    import draft_light
    return draft_light.cmd(g, a)


def cmd_dump(g, a) -> int:
    import bring_up, check
    return bring_up.cmd_dump(g, a, alive, check.games_running)


def cmd_compare(g, a) -> int:
    import compare
    return compare.main(g, a, alive)


def cmd_ui(a) -> int:
    import launcher
    return launcher.run_gui(a.game)


def cmd_upscale_char(g, a) -> int:
    import upscale_anime_char
    py = str(upscale_anime_char.VENV_PYTHON) if upscale_anime_char.VENV_PYTHON.is_file() else sys.executable
    cmd = [py, str(REPO / 'tools/upscale_anime_char.py'), '--game', g.name, '--work', str(g.work), '--cache', str(g.cache),
           '--max-size', str(a.max_size), '--model', a.model, '--alpha-filter', a.alpha_filter]
    if a.limit is not None: cmd += ['--limit', str(a.limit)]
    if a.force: cmd.append('--force')
    if a.dry_run: cmd.append('--dry-run')
    if a.setup_only: cmd.append('--setup-only')
    if a.json: cmd.append('--json')
    return subprocess.run(cmd).returncode


def cmd_export_prompts(g, a) -> int:
    import upscale_anime_char
    py = str(upscale_anime_char.VENV_PYTHON) if upscale_anime_char.VENV_PYTHON.is_file() else sys.executable
    cmd = [py, str(REPO / 'tools/texture_pack.py'), 'export', '--game', g.name, '--work', str(g.work),
           '--out', str(a.out), '--classes', a.classes]
    if a.limit is not None: cmd += ['--limit', str(a.limit)]
    if a.json: cmd.append('--json')
    return subprocess.run(cmd).returncode


def cmd_import_pack(g, a) -> int:
    import upscale_anime_char
    py = str(upscale_anime_char.VENV_PYTHON) if upscale_anime_char.VENV_PYTHON.is_file() else sys.executable
    cmd = [py, str(REPO / 'tools/texture_pack.py'), 'import', '--game', g.name, '--work', str(g.work),
           '--cache', str(g.cache), '--pack', str(a.pack), '--max-size', str(a.max_size), '--pbr-mode', a.pbr_mode]
    if a.no_qa: cmd.append('--no-qa')
    if a.dry_run: cmd.append('--dry-run')
    if a.json: cmd.append('--json')
    return subprocess.run(cmd).returncode


def plan_build_host(g: Game, app_pool_mb: int = 6144, mem_reserve_mb: int | None = None) -> dict:
    """Compute the profile override and make command for rebuilding a higher-memory dmhost."""
    if app_pool_mb < 1024 or app_pool_mb > 16384:
        raise RemixError(f'app-pool-mb {app_pool_mb} out of range (1024..16384)')
    reserve_mb = mem_reserve_mb or max(app_pool_mb + 2048, 8192)
    if reserve_mb <= app_pool_mb:
        raise RemixError(f'mem-reserve-mb ({reserve_mb}) must exceed app-pool-mb ({app_pool_mb})')
    nxn = Path(g.cfg['nxnative']).expanduser()
    src_prof = host_profile.source_of(g.cfg, g.build, nxn)
    if not src_prof:
        raise RemixError(f'no nxnative game.tsv found for {g.title} under {nxn / "dm/games"} or {g.build / "profile"}')
    prof_root = g.work / 'host' / f'profile-{app_pool_mb}mb'
    out_prof = prof_root / g.title
    host_out = nxn / 'dm/host/gen' / g.title / 'dmhost'
    cmd, env = host_profile.make_host(nxn, g.title, prof_root)
    return {'src_profile': src_prof, 'override_dir': out_prof, 'prof_root': prof_root,
            'app_pool_mb': app_pool_mb, 'mem_reserve_mb': reserve_mb,
            'backup': g.work / 'host/dmhost-stock', 'host': host_out, 'cmd': cmd, 'env': env}


def _rewrite_tsv_pool(text: str, app_pool_mb: int, mem_reserve_mb: int) -> str:
    app_hex = f'{app_pool_mb * (1 << 20):#x}'
    res_hex = f'{mem_reserve_mb * (1 << 20):#x}'
    out, seen_app, seen_res = [], False, False
    for line in text.splitlines():
        if line.startswith('app_pool\t'):
            parts = line.split('\t')
            parts[1] = app_hex
            out.append('\t'.join(parts)); seen_app = True
        elif line.startswith('mem_reserve\t'):
            parts = line.split('\t')
            parts[1] = res_hex
            out.append('\t'.join(parts)); seen_res = True
        else:
            out.append(line)
    if not seen_app: out.append(f'app_pool\t{app_hex}')
    if not seen_res: out.append(f'mem_reserve\t{res_hex}')
    return '\n'.join(out) + '\n'


NO_BUILD = 'the program that runs the games is built with Xcode, from a checkout of NXRemaster. The one the app brought needs no building: add the game again to use it'


def rebuild_host(g: Game, shaders: str | None = None, dry_run: bool = False) -> int:
    """Build the host this game starts on again, with the recipe's own numbers in its profile."""
    host = g.set_host(shaders or g.state()['shaders']); want = host_profile.wanted(g.cfg)
    if not want: print('this recipe sets no numbers of its own: nothing to build'); return 0
    if host.is_file() and host_profile.reads_profile(host): print('this host reads the recipe\'s numbers at every start: nothing to build'); return 0
    if setup_mac.bundle(): raise RemixError(NO_BUILD)
    tree = host_profile.tree_of(host, g.title)
    source = tree and host_profile.source_of(g.cfg, g.build, tree)
    if not source: raise RemixError(f'{host} cannot be built again from here. Add the game again (import-nsp)')
    root = g.guard(g.work / 'host/profile-recipe'); cmd, env = host_profile.make_host(tree, g.title, root)
    shown = f'DM_GAMES_DIR={shlex.quote(str(root))} DM_GAMES_FIRST=1 {shlex.join(cmd)}'
    if dry_run: print(f'dry run: would copy {source} to {root / g.title}, set {", ".join(f"{k}={v}" for k, v in want.items())}, and run\n  {shown}'); return 0
    host_profile.write_copy(source, root, g.title, want)
    print('building the program that runs this game, with this recipe\'s settings…', flush=True)
    if rc := stoppable.run(cmd, env=env, stdout=subprocess.DEVNULL).returncode: return rc
    if wrong := host_profile.differences(g.cfg, host): raise RemixError(f'built, but {host} still differs: {wrong}')
    return 0


def cmd_build_host(g: Game, a) -> int:
    if a.recipe_profile: return rebuild_host(g, dry_run=a.dry_run)
    if setup_mac.bundle(): raise RemixError(NO_BUILD)
    plan = plan_build_host(g, app_pool_mb=a.app_pool_mb, mem_reserve_mb=a.mem_reserve_mb)
    if a.dry_run:
        print(f'dry run: would copy {plan["src_profile"]} -> {plan["override_dir"]}')
        print(f'         set app_pool={plan["app_pool_mb"]} MiB, mem_reserve={plan["mem_reserve_mb"]} MiB')
        print(f'         run: DM_GAMES_DIR={shlex.quote(str(plan["prof_root"]))} DM_GAMES_FIRST=1 {shlex.join(plan["cmd"])}')
        return 0
    if plan['override_dir'].exists():
        shutil.rmtree(plan['override_dir'])
    plan['override_dir'].parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(plan['src_profile'], plan['override_dir'])
    tsv = plan['override_dir'] / 'game.tsv'
    tsv.write_text(_rewrite_tsv_pool(host_profile.merge(tsv.read_text(), host_profile.wanted(g.cfg)), plan['app_pool_mb'], plan['mem_reserve_mb']))
    if plan['host'].is_file() and not plan['backup'].is_file():
        plan['backup'].parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(plan['host'], plan['backup'])
        print(f'backed up stock dmhost -> {plan["backup"]}')
    print(f'building {plan["app_pool_mb"]} MiB dmhost (mem_reserve {plan["mem_reserve_mb"]} MiB)...')
    return subprocess.run(plan['cmd'], env=plan['env']).returncode


def _find_built_shaders(build_dir: Path) -> Path | None:
    cache_dir = build_dir / 'shader/cache'
    if cache_dir.is_dir():
        imgs = sorted(cache_dir.glob('b-*.img'))
        if imgs: return imgs[0]
        dirs = sorted(p for p in cache_dir.glob('b-*') if p.is_dir())
        if dirs: return dirs[0]
    vk_dir = build_dir / 'shader/vk'
    if vk_dir.is_dir() and ((vk_dir / 'vk_shaders.tsv').is_file() or (vk_dir / 'vk_shaders.metallib').is_file()):
        return vk_dir
    gl_dir = build_dir / 'shader/gl'
    if (gl_dir / 'gl_shaders.tsv').is_file(): return gl_dir
    return None


def cmd_lookup(a) -> int:
    r = report.print_lookup(' '.join(a.query), nxnative=a.nxnative)
    return 0 if r['exact'] or r['engine'] or r['known_as'] else 1


def cmd_auto(g: Game, a) -> int:
    """Write the generic grade (`auto` set) for the composites a pass dump shows being drawn."""
    if g.cfg.get('backend', 'nvn') != 'nvn': raise RemixError('the shader patchers read NVN shaders only; this game draws with ' + g.cfg['backend'])
    os.environ.setdefault('NXNATIVE', str(Path(g.cfg['nxnative']).expanduser())); os.environ.setdefault('DM_GAME', g.title)
    import auto_remaster
    from core import nxn
    from core.shader_classify import passdump
    dumps = [passdump.parse(Path(p).expanduser()) for p in a.passdump]
    if not any(p.draws for d in dumps for p in d.values()):
        raise RemixError('no draws in the pass dump: write `passdump 1` to the run\'s ctl file in a 3D scene, then pass that run\'s log.txt')
    lib = nxn.Library(g.build / f'shader/cache/b-{g.chain}')
    roles = json.loads((g.dir / g.cfg['shaders']['roles']).read_text())['shaders']
    found = auto_remaster.live_composites(lambda k: lib.msl(k) if lib.has_msl(k) else None, roles, dumps)
    if not found: raise RemixError('the dump draws no shader that looks like a composite: find it by hand (playbooks/shader_classification.md)')
    patches = auto_remaster.build_universal_patches(found, prefix='auto')
    print(f'composite: {", ".join(c["key"] for c in found)}\npatches:   {", ".join(p["id"] for p in patches)}')
    if a.dry_run: print('dry run: nothing written'); return 0
    pf, gf = g.dir / g.cfg['shaders']['patches'], g.dir / 'game.json'
    doc = json.loads(pf.read_text())
    doc['patches'] = [p for p in doc['patches'] if not p['id'].startswith('auto_')] + patches
    cfg = json.loads(gf.read_text())                                    # the file, not g.cfg: that one may carry local.json
    cfg['shaders']['sets']['auto'] = [p['id'] for p in patches]
    for f, d in ((pf, doc), (gf, cfg)): write_atomic(f, (json.dumps(d, indent=1, ensure_ascii=f.read_text().isascii()) + '\n').encode())
    print(f'wrote set `auto`. Build it:  python3 tools/nxremix.py apply --game {g.name} --shaders auto\n'
          'It is a starting point: compare it with stock and tune the values before calling it done.')
    return 0


def _checklist(slug: str, backend: str = 'nvn', branch: str = '') -> str:
    n = 'python3 tools/nxremix.py'
    steps = [f'{n} status --game {slug}      no PROBLEM line', f'{n} seed --game {slug}      a test save, or how to make one',
             f'{n} check --game {slug} --env "DM_KEYS=..."      a route to a wide outdoor view']
    if backend == 'nvn':
        steps.append(f'{n} dump --game {slug} --keys "..." --at <seconds> --name noon      where the game keeps its light')
        steps.append(f'{n} draft-light --game {slug} --name noon      a first passes.json for added light, and how to prove it')
        steps.append(f'{n} auto --game {slug} --passdump <work>/dumps/noon/log.txt      a first colour grade')
    else: steps.append(f'this game draws with {backend}: no dump, no shader patches, no added passes. Size, distances, shadows and textures are open')
    steps += ['work down playbooks/remaster_ladder.md, one row at a time', f'write findings.json as you go, dead ends too, then: python3 tools/report.py --game {slug}']
    return f'\nNext, for recipes/{slug}/ (the whole way: skills/nxremaster/SKILL.md):\n' + '\n'.join(f'  {i}. {t}' for i, t in enumerate(steps, 1))


def set_profile(game_tsv: Path, values: dict) -> bool:
    """Put a recipe's values into the game profile nxnative guessed for a game it has none for. → whether anything changed."""
    old = game_tsv.read_text(); lines = [l for l in old.splitlines() if l.split('\t')[0] not in values]
    new = '\n'.join(lines + [f'{k}\t{v}' for k, v in values.items()]) + '\n'
    if sorted(new.split('\n')) == sorted(old.split('\n')): return False
    game_tsv.write_text(new); return True


def finish_host(cfg: dict, build: Path, nxn: Path) -> None:
    """Build the game's host again when its recipe sets profile values (game.json `profile`, such as the highest frame rate) or
    runs on another branch's host (game.json `own_host`: branch, make arguments, the file it makes), kept as build/tools/dmhost-player."""
    if setup_mac.bundle(): return                                            # the player the app brought reads the recipe's values at every start, and there is no compiler
    root = build / 'profile'; tsv = root / cfg['title_id'] / 'game.tsv'
    if player := cfg.get('own_host'):
        print('building this game\'s own player…', flush=True)
        tree = setup_mac.host_tree(cfg, nxn, branch=player['branch'])
        cmd, env = host_profile.make_host(tree, cfg['title_id'], root if tsv.is_file() else None, player.get('make', []))
        stoppable.run(cmd, env=env, check=True, stdout=subprocess.DEVNULL)
        (build / 'tools').mkdir(parents=True, exist_ok=True)
        part = build / 'tools/dmhost-player.partial'
        shutil.copy2(tree / 'dm/host/gen' / cfg['title_id'] / player['file'], part); part.replace(build / 'tools/dmhost-player')
        return
    host = nxn / 'dm/host/gen' / cfg['title_id'] / 'dmhost'
    if not cfg.get('profile') or not tsv.is_file(): return
    used = host if host.is_file() else build / 'tools/dmhost'
    if used.is_file() and host_profile.reads_profile(used): return            # it reads the recipe's values at every start
    # the profile can hold the values already while the host does not: something else built it in between
    if not set_profile(tsv, cfg['profile']) and host.is_file() and not host_profile.differences(cfg, host): return
    print('building the player with this recipe\'s settings…')
    cmd, env = host_profile.make_host(nxn, cfg['title_id'], root)
    stoppable.run(cmd, env=env, check=True, stdout=subprocess.DEVNULL)


def use_existing(slug: str, app: Path, build: Path, work: Path, nxn: Path, build_id: str | None, recipes: Path | None = None) -> int:
    """A recipe for the imported title exists: point it at this machine's files if needed, and say how to use it."""
    folder = Path(recipes or REPO / 'recipes') / slug
    cfg, _ = report.load(folder)
    print(f'\nA recipe for this game exists: no new one is made.\n' + '\n'.join(report.brief(folder)))
    std = nxn / 'dm/host/gen' / cfg['title_id'] / 'dmhost'
    host = build / 'tools/dmhost-player' if cfg.get('own_host') and not setup_mac.bundle() else std if std.is_file() else build / 'tools/dmhost'
    if not (Path(cfg['app']).expanduser() / 'Contents/Resources/dm').is_dir() or not (Path(cfg['build']).expanduser() / 'shader').is_dir():
        write_atomic(folder / 'local.json', (json.dumps({'app': str(app), 'build': str(build), 'work': str(work), 'host': str(host), 'nxnative': str(nxn)}, indent=1) + '\n').encode())
        print(f'  paths     this machine\'s, in {folder / "local.json"} (git ignores it)')
    elif cfg.get('host') and not Path(cfg['host']).expanduser().is_file() and host.is_file():      # its host is gone: the one just built takes its place
        f = folder / 'local.json'; mine = json.loads(f.read_text()) if f.is_file() else {}
        write_atomic(f, (json.dumps({**mine, 'host': str(host)}, indent=1) + '\n').encode())
        print(f'  paths     the host just built, in {f} (git ignores it)')
    elif Path(cfg['app']).expanduser() != app:
        print(f'  paths     the recipe still uses {cfg["app"]}, not the app just built ({app})')
    if cfg.get('build_id') and build_id and cfg['build_id'] != build_id:
        print(f'\nWARNING: this game is build {build_id}, the recipe was made on {cfg["build_id"]}.\n'
              'Its offsets do not apply. `apply` refuses a binary it does not know; use the report as a guide and find the sites again.')
        return 0
    if report.apply_command(slug, cfg): print(f'\nUse it:  {report.apply_command(slug, cfg)}')
    return 0


def finish_app(slug: str, app: Path, nxn: Path) -> int:
    """The last step for a recipe whose game is one finished app (game.json `player`): make it from the app just packed."""
    folder = REPO / 'recipes' / slug
    cfg, _ = report.load(folder)
    out = player_app.target(cfg)
    if not out: return 0
    if os.path.lexists(out): print(player_app.KEPT + player_app.kept(out)); return 0
    print(f'{player_app.STEP}making {out.stem}…', flush=True)
    try: print(player_app.make(folder, cfg, app, nxn))
    except player_app.NotMade as e:
        sys.stdout.flush(); print(f'{player_app.FAILED}{e}', file=sys.stderr); return 1
    except (stoppable.Stopped, KeyboardInterrupt): tidy(out, True); raise
    print(f'Made {out}. Open NXRemaster and press Play. macOS checks an app this large before its first start: that takes some minutes, once.')
    return 0


def _built_title(app: Path, build: Path) -> str | None:
    """The title ID of a game nxnative just built: from its profile, or the app's bundle ID."""
    names = [p.name for p in (build / 'profile').glob('0*')]
    try: names.append(plistlib.loads((app / 'Contents/Info.plist').read_bytes())['CFBundleIdentifier'].split('.')[-1].upper())
    except (OSError, KeyError, plistlib.InvalidFileException): pass
    return next((n for n in names if re.fullmatch(r'0[0-9A-F]{15}', n)), None)


def tidy(app: Path, was_there: bool) -> None:
    """After a stop: no half-made app beside this path, and none at it that was not there before. The build folder stays, so adding the game again goes on from there."""
    beside = lambda end: app.with_name(app.name + end)
    for name in (app.name, f'.nxnative-{app.name}'):                       # nxnative's name for it, by version (dm/mac/pack_app.py staging_path)
        old, part = app.with_name(name + '.old'), app.with_name(name + '.partial')
        if not os.path.lexists(app) and old.is_dir(): old.rename(app)      # nxnative was putting the new app in the old one's place
        shutil.rmtree(part, ignore_errors=True)
    if was_there or not os.path.lexists(app): return
    shutil.rmtree(app, ignore_errors=True)
    for end in ('.key', '.key.replaced'): beside(end).unlink(missing_ok=True)


def link_packages(folder: Path, links: dict[str, Path]) -> None:
    """The game's files under these names in a folder for nxnative, in place of those of an earlier try: a file may have moved since."""
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():
        if old.is_symlink(): old.unlink()
    for name, f in links.items():
        if not (folder / name).exists(): (folder / name).symlink_to(f)


def cmd_import_nsp(a) -> int:
    """Add a game. Asked to stop (NXRemaster's Cancel, Ctrl-C), it ends everything it started and leaves no app behind."""
    made: dict[Path, bool] = {}                                            # the app this makes, and whether there was one before
    with stoppable.catching():
        try: return import_nsp(a, made)
        except (stoppable.Stopped, KeyboardInterrupt):
            for app, was_there in made.items(): tidy(app, was_there)
            print('stopped', file=sys.stderr); return 143


def import_nsp(a, made: dict) -> int:
    src = Path(a.source).expanduser().resolve()
    if not src.exists():
        print(f'nxremix import-nsp: not found: {src}', file=sys.stderr); return 1
    if src.is_dir() and setup_mac.no_game_in(src):
        print(f'nxremix import-nsp: no game file in {src}', file=sys.stderr); return 1
    keys = Path(a.keys).expanduser() if a.keys else setup_mac.keys_file()
    main_nxn = nxn = Path(a.nxnative).expanduser()
    known_file = setup_mac.recipe_for(src, a.title_id)                    # which game it is, before building: its recipe may need another nxnative
    finished = player_app.target(known_file[1]) if known_file else None    # a game that ends as one finished app: one that is there is never replaced
    if finished and os.path.lexists(finished):
        print(player_app.KEPT + player_app.kept(finished)); return 0
    if not keys.is_file() and not a.dry_run and setup_mac.needs_keys(src):     # before anything is downloaded for it
        print(f'nxremix import-nsp: this game needs prod.keys from your own Switch, at {setup_mac.keys_file()} (or --keys)', file=sys.stderr); return 1
    branch, move = getattr(a, 'branch', None), False
    if branch and known_file:                                             # a recipe that is there, on another nxnative: a second build beside the first
        c = known_file[1]; move = branch != ((c.get('host_ref') or {}).get('branch') or setup_mac.NXN_BRANCH)
        if move and (finished or c.get('own_host')): print(f'nxremix import-nsp: {c["name"]} names its own player, so its branch is changed by hand', file=sys.stderr); return 1
        if move: known_file = (known_file[0], {**c, 'host_ref': {'branch': branch}})
    if known_file:
        a.slug = a.slug or known_file[0]
        a.name = a.name or known_file[1]['name']
        if nxn.is_dir():
            try: nxn = setup_mac.host_tree(known_file[1], nxn, make=not a.dry_run)
            except subprocess.CalledProcessError: print(f'nxremix import-nsp: could not fetch the nxnative this game needs ({(known_file[1].get("host_ref") or {}).get("branch") or setup_mac.NXN_BRANCH})', file=sys.stderr); return 1
    elif nxn.is_dir() and (branch or setup_mac.branch_of(nxn)):
        try: nxn = setup_mac.host_tree({'host_ref': {'branch': branch or setup_mac.NXN_BRANCH}}, nxn, make=not a.dry_run)
        except subprocess.CalledProcessError: print(f'nxremix import-nsp: could not fetch the nxnative branch {branch or setup_mac.NXN_BRANCH}', file=sys.stderr); return 1
    script = nxn / 'scripts/build_ipa_from_nsp.py'
    venv_py = setup_mac.venv_python(main_nxn)
    py = str(venv_py) if venv_py.is_file() else sys.executable
    if not script.is_file() and not a.dry_run:
        print(f'nxremix import-nsp: nxnative is not at {nxn}. Run: python3 tools/nxremix.py setup', file=sys.stderr); return 1
    slug = a.slug or nxremix_init.slugify(a.name or src.stem)
    work_dir = Path(a.work_dir).expanduser() if a.work_dir else Path.home() / 'games' / (f'{slug}-{branch}' if move else f'{slug}-nxnative')
    app_out = Path(a.app_out).expanduser() if a.app_out else setup_mac.apps_folder() / (Path(known_file[1]['app']).stem + f' ({branch}).app' if move else Path(known_file[1]['app']).name if known_file else f'{a.name or src.stem}.app')
    build_dir = work_dir / 'build'                                       # beside the recipe's work folder, not around it: that one is written to
    if move:
        local = REPO / 'recipes' / known_file[0] / 'local.json'; now = {**known_file[1], **(json.loads(local.read_text()) if local.is_file() else {})}
        if any(Path(now[k]).expanduser().resolve() == p.resolve() for k, p in (('build', build_dir), ('app', app_out))):
            print(f'nxremix import-nsp: {build_dir} or {app_out} is the build the recipe uses now. Give another --work-dir and --app-out', file=sys.stderr); return 1
    if finished and os.path.lexists(app_out):                            # packed before, by hand or by an import whose last step failed
        if why := player_app.unfit(REPO / 'recipes' / known_file[0], known_file[1], app_out):
            print(f'{player_app.FAILED}{app_out} is already there and is not replaced. {why} Move it to another folder, then add the game again.', file=sys.stderr); return 1
        print(f'{app_out} is packed already: using it')
        if a.dry_run: print(f'dry run: would make {finished} from it'); return 0
        if (build_dir / 'shader').is_dir(): use_existing(known_file[0], app_out, build_dir, work_dir / 'work', nxn, nxremix_init.main_build_id(app_out))
        return finish_app(known_file[0], app_out, nxn)
    nsp_arg = src
    if src.is_file() and src.suffix.lower() in ('.nsp', '.nsz', '.xci', '.xcz'):
        nsp_dir = work_dir / 'nsp'
        nsp_arg = nsp_dir
        files = {f'base{src.suffix.lower()}': src}
        if known_file and not setup_mac.without_update(known_file[1].get('game_version')):      # the recipe is for an updated game: its update, when it lies beside the file
            files.update({f'update{i}{f.suffix.lower()}': f for i, f in enumerate(setup_mac.updates_beside(src, known_file[1]['title_id']))})
        if not a.dry_run: link_packages(nsp_dir, files)
    elif src.is_dir():
        files = setup_mac.packages_in(src, known_file[1]['title_id'] if known_file else None)
        if any(f.parent != src for f in files):                            # sorted into base / update / dlc folders: nxnative reads one flat folder
            nsp_arg = work_dir / 'nsp'
            if not a.dry_run: link_packages(nsp_arg, {f.name: f for f in files})
    cmd = [py, str(script), str(nsp_arg), '--platform', 'mac-app', '--keep-extracted',
           '--allow-other-metal',                                         # Apple's current Xcode is often newer than the one nxnative was tested with
           '--progress', 'lines', '--work-dir', str(build_dir), '-o', str(app_out)]
    if known_file and known_file[1].get('provisional'): cmd.append('--provisional')     # the recipe was made on guessed settings; otherwise nxnative's own, tested ones where it has them
    if a.title_id: cmd += ['--title-id', a.title_id]
    if a.name: cmd += ['--app-name', a.name]
    if keys.is_file(): cmd += ['-k', str(keys)]
    if a.dry_run:
        print(f'dry run: would build {src} -> {app_out}')
        print(f'         work-dir: {work_dir}')
        print(f'         run: {" ".join(shlex.quote(c) for c in cmd)}')
        named = a.title_id or next(iter(re.findall(r'\b(0[0-9A-Fa-f]{15})\b', src.name)), None)     # dumps are often named by title ID
        known = report.lookup(named, nxnative=nxn)['exact'] if named else []
        if move: print(f'         then point recipes/{known_file[0]}/game.json at it (chain, app, build, work, host, host_ref). The build it uses now stays')
        elif known: print(f'         then use the recipe that exists for {named}: recipes/{known[0]}/')
        else: print(f'         then look the title ID up, and scaffold recipes/{slug}/ via nxremix_init.py new-game if no recipe has it')
        if finished: print(f'         then make {finished} from it')
        return 0
    if shutil.which('caffeinate'): cmd = ['caffeinate', '-i', *cmd]        # a Mac that falls asleep stops the build
    # nxnative's own app offers its pipeline lists to nxnative's author when opened directly. Off here: nothing leaves this Mac unasked
    made[app_out] = os.path.lexists(app_out)
    app_out.parent.mkdir(parents=True, exist_ok=True)
    rc = stoppable.run(cmd, env={'DM_PREWARM_UPLOAD_URL': '', **os.environ}).returncode
    if rc != 0:
        return rc
    title = a.title_id or (known_file[1]['title_id'] if known_file else None) or _built_title(app_out, build_dir)
    if not title or not (build_dir / 'shader').is_dir():
        print(f'nxremix import-nsp: the build finished, but {build_dir} does not hold it', file=sys.stderr); return 1
    work = work_dir / 'work'
    build_id = nxremix_init.main_build_id(app_out)
    known = report.lookup(title, nxnative=nxn)
    if known['exact']:
        try: finish_host(report.load(REPO / 'recipes' / known['exact'][0])[0], build_dir, nxn)
        except subprocess.CalledProcessError: print('nxremix import-nsp: the game was built, but not its player with the recipe\'s settings', file=sys.stderr); return 1
        if move:
            import bring_up
            std = nxn / 'dm/host/gen' / title / 'dmhost'
            return bring_up.repoint(REPO / 'recipes' / known['exact'][0], app_out, build_dir, work, nxn, std if std.is_file() else build_dir / 'tools/dmhost', branch,
                                    nxremix_init.chain_of(_find_built_shaders(build_dir) or Path('none')), build_id, LOCAL_KEYS)
        rc = use_existing(known['exact'][0], app_out, build_dir, work, nxn, build_id)
        return rc or finish_app(known['exact'][0], app_out, nxn)
    shaders = _find_built_shaders(build_dir)
    if shaders is None:
        print(f'nxremix import-nsp: no shader cache found under {build_dir / "shader"}', file=sys.stderr); return 1
    init_cmd = [sys.executable, str(REPO / 'tools/nxremix_init.py'), 'new-game',
                '--title', title, '--app', str(app_out), '--shaders', str(shaders),
                '--build', str(build_dir), '--work', str(work),
                '--nxnative', str(nxn), '--slug', slug, '--branch', branch or setup_mac.NXN_BRANCH]
    if a.name: init_cmd += ['--name', a.name]
    if known['known_as']: init_cmd += ['--engine', known['known_as']['engine']]
    try: rc = stoppable.run(init_cmd).returncode
    except (stoppable.Stopped, KeyboardInterrupt): shutil.rmtree(REPO / 'recipes' / f'.{slug}.new', ignore_errors=True); raise       # nxremix_init.new_game's half-written recipe
    if rc: return rc
    print(); report.print_lookup(title, nxnative=nxn)
    print(_checklist(slug, {'vk': 'Vulkan', 'gl': 'OpenGL'}.get(shaders.name, 'nvn'), branch or ''))
    return 0


def main(argv=None) -> int:
    setup_mac.add_brew_to_path()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest='cmd', required=True)
    nxremix_init.add_subcommand(sp)

    def sub(name, f, help):
        s = sp.add_parser(name, help=help); s.set_defaults(f=f)
        s.add_argument('--game', required=True, help='recipe folder name under recipes/')
        s.add_argument('--work', help='work folder (default: game.json `work`, or $NXREMIX_WORK)')
        s.add_argument('--app', help='the installed .app (default: game.json `app`)')
        s.add_argument('--host', help='dmhost to start (default: game.json `host`)')
        s.add_argument('--cache', help='texture override cache folder (default: <work>/<game.json pbr_cache>)')
        return s
    s = sub('apply', cmd_apply, 'set resolution, shadows and look on the working copy')
    s.add_argument('--res', choices=RES_CHOICES); s.add_argument('--shadows', type=int, choices=(1024, 2048, 4096))
    s.add_argument('--clouds', type=int, choices=(768, 2048)); s.add_argument('--grass-dist', choices=('stock', 'far'))
    s.add_argument('--shape', choices=('16:9', '16:10'), help='16:10 fills a MacBook screen; for a recipe with that patch')
    s.add_argument('--fps', choices=('stock', '120'), help='the patch that keeps the game at its speed at 120 fps')
    s.add_argument('--draw-dist', choices=('stock', 'far'), help='how far away things are drawn and keep their detail')
    s.add_argument('--shaders'); s.add_argument('--dry-run', action='store_true')
    s.add_argument('--patches', help='with --shaders: a shader_patches.json to use instead of the recipe\'s (a Studio preset); the recipe is not changed')
    s = sub('run', cmd_run, 'start the game from a copy of the save')
    s.add_argument('--dry-run', action='store_true'); s.add_argument('--name', default='nxremix'); s.add_argument('--env', action='append', default=[])
    s.add_argument('--new-save', action='store_true', help='start with an empty save instead of a copy of the seed save')
    s.add_argument('--headless', action='store_true'); s.add_argument('--detclock', action='store_true'); s.add_argument('--mute', action='store_true')
    s.add_argument('--fps', action='store_true', help='show live FPS and GPU frame time overlay (DM_METAL_HUD=1, MTL_HUD_ENABLED=1)')
    s.add_argument('--grass', '--experimental-grass', dest='experimental_grass', action='store_true', help='shell grass (DM_SHELL_GRASS=1): painted 3D blades on lawns, about 4 ms at 4K; needs shader set phase3g (docs/phase3.md)')
    s = sub('status', cmd_status, 'what is applied now, and what `run` would start'); s.add_argument('--json', action='store_true')
    s = sub('revert', cmd_revert, 'go back to the original game code and look')
    s.add_argument('--binary', action='store_true'); s.add_argument('--shaders', action='store_true'); s.add_argument('--purge', action='store_true')
    s = sub('stop', cmd_stop, 'stop a game that `run` started'); s.add_argument('--name', default='nxremix')
    s = sub('check', cmd_check, 'run the game for a minute and say whether it is fine'); s.description = 'Start the game for a minute from a copy of its test save and say whether it is fine: stays up, frame rate, errors, screenshot, real save untouched'
    s.add_argument('--secs', type=float, default=60, help='how long to run'); s.add_argument('--over', type=float, default=20, help='measure the last this many seconds')
    s.add_argument('--target', type=float, default=60, help='the frame rate it should hold'); s.add_argument('--window', action='store_true', help='in a window, as when playing (default: without one)')
    s.add_argument('--env', action='append', default=[], help='KEY=VALUE for the host, e.g. DM_KEYS="20:A*6/4" to press buttons'); s.add_argument('--name', default='check')
    s.add_argument('--new-save', action='store_true'); s.add_argument('--json', action='store_true')
    import bring_up
    bring_up.add_seed_args(sub('seed', cmd_seed, 'make the test save every run starts from a copy of'))
    bring_up.add_dump_args(sub('dump', cmd_dump, 'one frame of a scene, and where the game keeps its camera, sun and light'))
    import add_sky
    add_sky.add_args(sub('add-sky', cmd_add_sky, 'clouds, sky and glow of the showcase look for a recipe that names its camera, sun, distance and scene'))
    import draft_light
    draft_light.add_args(sub('draft-light', cmd_draft_light, 'a first passes.json for added light, worked out from a dump'))
    import compare
    compare.add_args(sub('compare', cmd_compare, 'play the same route with two looks: pictures and cost'))
    u = sp.add_parser('ui', help='the older launcher window; the app is built with app/mac/build.sh')
    u.set_defaults(f=cmd_ui)
    u.add_argument('--game', default='fire-emblem-three-houses')
    import upscale_anime_char
    uc = sub('upscale-char', cmd_upscale_char, 'enlarge character textures with Real-ESRGAN')
    upscale_anime_char.add_args(uc)
    ep = sub('export-prompts', cmd_export_prompts, 'write textures and prompts for repainting them')
    ep.add_argument('--out', type=Path, required=True, help='output folder for source PNGs, replacements/, and prompts.md (outside repo)')
    ep.add_argument('--classes', default='ENV_PBR,ANIME_CHAR', help='comma-separated texture classes to export')
    ep.add_argument('--limit', type=int, help='export at most N textures')
    ep.add_argument('--json', action='store_true')
    ip = sub('import-pack', cmd_import_pack, 'check repainted textures and put them in the game')
    ip.add_argument('--pack', type=Path, required=True, help='pack folder containing manifest.json and replacements/')
    ip.add_argument('--max-size', type=int, default=2048)
    ip.add_argument('--pbr-mode', choices=('sobel', 'learned'), default='sobel')
    ip.add_argument('--no-qa', action='store_true')
    ip.add_argument('--dry-run', action='store_true')
    ip.add_argument('--json', action='store_true')
    bh = sub('build-host', cmd_build_host, 'build a player with more memory')
    bh.add_argument('--app-pool-mb', type=int, default=6144, help='guest application pool size in MiB (default 6144)')
    bh.add_argument('--mem-reserve-mb', type=int, help='guest memory reserve in MiB (default max(app_pool + 2048, 8192))')
    bh.add_argument('--recipe-profile', action='store_true', help='only put the recipe\'s own numbers in (game.json `profile`), such as the highest frame rate')
    bh.add_argument('--dry-run', action='store_true')
    au = sub('auto', cmd_auto, 'a first colour grade, from a pass dump')
    au.add_argument('--passdump', action='append', required=True, help='log.txt of a run that took a pass dump in a 3D scene (repeat for more scenes)')
    au.add_argument('--dry-run', action='store_true')
    setup_mac.add_parser(sp)
    lk = sp.add_parser('lookup', help='what the recipes already know about a title ID, build ID, name or engine')
    lk.set_defaults(f=cmd_lookup)
    lk.add_argument('query', nargs='+'); lk.add_argument('--nxnative', default=str(setup_mac.nxnative_dir()))
    imp = sp.add_parser('import-nsp', help='build an .nsp/.xci/.nup/dump via nxnative, then use the game\'s recipe or scaffold a draft one')
    imp.set_defaults(f=cmd_import_nsp)
    imp.add_argument('source', help='path to .nsp, .xci, .nup file, or dump/NSP directory')
    imp.add_argument('--name', help='display name for the app and recipe')
    imp.add_argument('--slug', help='recipe directory name under recipes/')
    imp.add_argument('--title-id', help='16-hex-digit title ID when a folder holds several games')
    imp.add_argument('--keys', help='path to prod.keys (not needed for .nup or dump folder)')
    imp.add_argument('--work-dir', help='nxnative build directory (default ~/games/<slug>-nxnative)')
    imp.add_argument('--app-out', help='installed .app output path (default /Applications/<name>.app)')
    imp.add_argument('--branch', help='build with this branch of nxnative instead of the usual one. With a recipe that uses another one, a second build beside the first')
    imp.add_argument('--nxnative', default=str(setup_mac.nxnative_dir()))
    imp.add_argument('--dry-run', action='store_true')
    a = ap.parse_args(argv)
    if a.cmd == 'new-game': return a.f(a)
    if a.cmd == 'ui': return a.f(a)
    if a.cmd == 'setup': return setup_mac.main(a)
    if a.cmd in ('import-nsp', 'lookup'): return a.f(a)
    try:
        g = Game(a.game, work=a.work, app=a.app, host=a.host, cache=a.cache, patches=getattr(a, 'patches', None))
        return a.f(g, a)
    except RemixError as e:
        print(f'nxremix: {e}', file=sys.stderr); return 1


if __name__ == '__main__':
    sys.exit(main())
