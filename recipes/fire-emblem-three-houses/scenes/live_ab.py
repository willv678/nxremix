#!/usr/bin/env python3
"""Two looks of Fire Emblem in one run on the newer host: play to the monastery and a battle, switch old and new live, save pairs.

    python3 scenes/live_ab.py prepare --out DIR [--host-tree TREE] [--old SET] [--new SET]    no game is started
    python3 scenes/live_ab.py play --out DIR [--part monastery|battle] [--run NAME]           one game, about 5 to 10 minutes a part

prepare makes in DIR everything the newer host needs, and changes nothing else: the game's code rewritten by TREE with the sizes the
installed copy has now (1152p, shadows, distances), all shaders for TREE's chain, and the shaders of both sets in one library
(tools/ab_shaders.py). A step whose result is there is kept; --again makes all of it new. About 10 minutes, 1 GB.
play boots a copy of the seed save (nxr.py: the real save is never opened, nothing is saved in the game), and at each place takes
<place>_new.png, <place>_old.png (DM_CTL `env DM_CAMERA_BLOCK_AB=1`) and <place>_new2.png. new against new2 shows how much of a
difference is the game's own movement. Pairs side by side go to DIR/pairs. It stops only the game it started.
Everything written is game-derived: DIR stays outside the repository.
"""
import argparse, json, os, shutil, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent; REPO = HERE.parents[2]; RECIPE = HERE.parent
sys.path[:0] = [str(REPO), str(REPO / 'tools')]
import nxr  # noqa: E402
import nxremix  # noqa: E402

TITLE = '010055D009F78000'; MODULES = ('main', 'subsdk0', 'subsdk1', 'sdk')
TREE = Path.home() / 'dev/nxnative/.claude/worktrees/fe3h-host'
GAME = nxremix.Game(RECIPE.name); PY = GAME.work / 'venv/bin/python'                # Capstone, Pillow, NumPy
PLACES = ['stable=Right,Down,Down']                                                 # tour.py: fast travel, cursor path on the map


def run(cmd, log, **env):
    with open(log, 'w') as f: r = subprocess.run(['nice', '-n', '15', *map(str, cmd)], stdout=f, stderr=subprocess.STDOUT, env={**os.environ, **{k: str(v) for k, v in env.items()}})
    if r.returncode: sys.exit(f'{Path(cmd[1]).name} failed ({r.returncode}): {log}\n' + ''.join(open(log, errors="replace").readlines()[-12:]))


def make_code(tree, out):
    """The rewriter's code for this host, with the words the recipe changed in the copy in use."""
    dm = out / 'dm'; shutil.rmtree(dm, ignore_errors=True); shutil.copytree(GAME.binary.parent, dm)
    for f in dm.iterdir():
        if f.name.split('.')[0] in MODULES: f.unlink()
    exe = GAME.build / GAME.cfg['extract'] / 'ExeFS'
    for m in MODULES: run([PY, tree / 'dm/tools/patch_nso.py', exe / m, dm, m], out / f'rewrite_{m}.log', DM_GAME=TITLE, DM_REWRITE_J=4)
    stock, mine, new = (GAME.res / 'dm/main.patched.bin').read_bytes(), GAME.binary.read_bytes(), bytearray((dm / 'main.patched.bin').read_bytes())
    if len(stock) != len(mine): sys.exit('the copy in use is not the size of the app\'s own code: apply the recipe again')
    at = [i for i in range(0, len(stock), 4) if stock[i:i + 4] != mine[i:i + 4]]
    clash = [hex(i) for i in at if new[i:i + 4] != stock[i:i + 4]]
    if clash: sys.exit(f'the newer rewriter changes the same words as the recipe: {clash}')
    for i in at: new[i:i + 4] = mine[i:i + 4]
    (dm / 'main.patched.bin').write_bytes(new)
    print(f'code: {len(at)} words of the recipe carried over')


def make_shaders(tree, out, sets):
    prof = out / 'profile' / TITLE; shutil.rmtree(prof, ignore_errors=True); shutil.copytree(tree / 'dm/games' / TITLE, prof)
    app = GAME.res / 'dm'; own = Path.home() / 'dev/nxnative/dm/games' / TITLE        # tables the shader split writes, which git ignores
    for n in ('shader_map.tsv', 'shader_pairs.tsv', 'shader_facts.tsv'): shutil.copy(app / n if (app / n).is_file() else own / n, prof / n)
    for n in ('pso_pairs.tsv', 'geo_pairs.tsv'): shutil.copy(GAME.build / 'shader' / n, prof / n)
    run([sys.executable, tree / 'dm/gfx/tools/own_compilers.py', GAME.build / 'shader/pkg', out / 'lib'], out / 'shaders.log',
        DM_GAME=TITLE, DM_GAMES_DIR=out / 'profile', DM_GAMES_FIRST=1, J=4)
    chain = next((out / 'lib').glob('b-*.img')).stem
    for n in ('c1_full.tsv', 'cb_extent.tsv', 'shader_map.tsv', 'shader_pairs.tsv', 'pso_pairs.tsv'): shutil.copy(prof / n, out / 'dm' / n)
    ids = json.loads((RECIPE / 'game.json').read_text())['shaders']['sets']
    (out / 'patches.json').write_text(json.dumps(GAME.patches_for_viewport()))         # the parallax's view ray is made for the size the code renders at
    for name, s in zip(('old', 'new'), sets):
        shutil.rmtree(out / name, ignore_errors=True)
        run([sys.executable, '-m', 'core.shader_patcher.apply', '--title', TITLE, '--extract', GAME.build / GAME.cfg['extract'], '--library', out / 'lib' / chain,
             '--roles', RECIPE / 'shader_roles.json', '--patches', out / 'patches.json', *[x for i in ids[s] for x in ('--only', i)], '--out', out / name],
            out / f'patch_{name}.log', PYTHONPATH=REPO)
    shutil.rmtree(out / 'both', ignore_errors=True); run([sys.executable, REPO / 'tools/ab_shaders.py', out / 'old', out / 'new', out / 'both', out / 'lib' / chain], out / 'both.log')
    print((out / 'both.log').read_text().strip())
    lib = out / 'msl' / chain; shutil.rmtree(out / 'msl', ignore_errors=True); lib.mkdir(parents=True); (out / 'msl' / f'{chain}.img').symlink_to(out / 'lib' / f'{chain}.img')
    from concurrent.futures import ThreadPoolExecutor

    def one(f):
        key = f.name.removesuffix('_b.metal')
        r = subprocess.run(['nice', '-n', '15', sys.executable, str(REPO / 'tools/psrebuild.py'), key, str(f), str(lib), '--stock', str(out / 'lib' / chain)],
                           capture_output=True, text=True, env={**os.environ, 'NXNATIVE': str(tree), 'DM_GAME': TITLE})
        return '' if (lib / f'{key}_b.metallib').is_file() and 'did not build' not in r.stderr else f'{key}: {r.stderr[-300:]}'
    with ThreadPoolExecutor(4) as pool: bad = [x for x in pool.map(one, sorted((out / 'both').glob('*_b.metal'))) if x]
    if bad: sys.exit('shaders that did not build:\n' + '\n'.join(bad))
    print(f'shaders: {len(list(lib.glob("*_b.metallib")))} libraries for {chain}')


def prepare(a):
    out, tree = a.out, a.host_tree; sets = (a.old, a.new)
    if out == REPO or REPO in out.parents: sys.exit('--out is inside the repository: what is made here is game-derived')
    host = tree / f'dm/host/gen/{TITLE}/dmhost'
    if not host.is_file(): sys.exit(f'no host: nice make -C {tree}/dm/host GAME={TITLE} dmhost -j4')
    out.mkdir(parents=True, exist_ok=True); stamp = out / 'ready.json'; want = {'tree': str(tree), 'sets': list(sets)}
    if stamp.is_file() and json.loads(stamp.read_text()) == want and not a.again: print(f'ready: {out}'); return
    stamp.unlink(missing_ok=True); make_code(tree, out); make_shaders(tree, out, sets); stamp.write_text(json.dumps(want)); print(f'ready: {out}')


def ctl(run_name, *lines): nxr.cmd_ctl(argparse.Namespace(run=run_name, lines=lines))


def pair(a, name):
    """new, old, new again of one place, the camera left alone."""
    d = nxr.run_dir(a.run); made = {}
    for tag, ab in (('new', 0), ('old', 1), ('new2', 0)):
        ctl(a.run, f'env DM_CAMERA_BLOCK_AB={ab}'); time.sleep(2.0)                  # the occlusion's history and the exposure settle
        nxr.cmd_shot(argparse.Namespace(run=a.run, name=f'{name}_{tag}')); made[tag] = d / 'shots' / f'{name}_{tag}.png'
    (a.out / 'pairs').mkdir(exist_ok=True)
    for tag, f in made.items(): shutil.copy(f, a.out / 'pairs' / f'{f.name}')
    side = ('import sys\nfrom PIL import Image\nx, y = (Image.open(p).convert("RGB") for p in sys.argv[1:3])\n'
            'o = Image.new("RGB", (x.width * 2 + 8, x.height), "white"); o.paste(x, (0, 0)); o.paste(y, (x.width + 8, 0)); o.save(sys.argv[3])')
    subprocess.run([str(PY), '-c', side, str(made['old']), str(made['new']), str(a.out / 'pairs' / f'{name}_old_new.png')], check=True)
    print(f'{name}: old against new differs by {nxr.distance(made["old"], made["new"]):.1f}, new against new again by {nxr.distance(made["new"], made["new2"]):.1f}', flush=True)


def play(a):
    ready = json.loads((a.out / 'ready.json').read_text()) if (a.out / 'ready.json').is_file() else sys.exit('run prepare first')
    if subprocess.run(['pgrep', '-x', 'dmhost'], stdout=subprocess.DEVNULL).returncode == 0: sys.exit('a game is running: one at a time')
    cfg = json.loads((RECIPE / 'game.json').read_text()); env = {**cfg['env'], **cfg['shaders']['set_env'][ready['sets'][1]]}
    env = {k: v.replace('{recipe}', str(RECIPE)) for k, v in env.items()}
    env.update(DM_APP_POOL_MB='6144', DM_TEX_OVERRIDE_DIR=str(GAME.cache), DM_NVN_SHMAP=str(a.out / 'dm/shader_map.tsv'), DM_CAMERA_BLOCK_AB='0', DM_PSO_USER=str(a.out / 'pso_user.tsv'))
    parts = [a.part] if a.part else ['monastery', 'battle']
    for part in parts:
        a.run = f'{a.name}_{part}'
        subprocess.run([sys.executable, str(REPO / 'tools/nxr.py'), 'start', a.run, '--msl', str(a.out / 'msl'), '--host', f'{ready["tree"]}/dm/host/gen/{TITLE}/dmhost',
                        '--dm', str(a.out / 'dm'), *[x for k, v in env.items() for x in ('--env', f'{k}={v}')]], check=True)
        try:
            if part == 'monastery':
                # the first press of the route loads File 3 in the dorm; travel then goes to a sunlit yard
                r = subprocess.run([sys.executable, str(HERE / 'tour.py'), a.run, '--no-save-refs', *[x for p in PLACES for x in ('--dest', p)]])
                if r.returncode: sys.exit(f'the route stopped: see {nxr.run_dir(a.run)}/shots and log.txt')
                pair(a, 'monastery_yard')
                for i, (keys, wait) in enumerate((('RLeft~0.8', 3), ('RLeft~0.8', 3), ('LUp~2.0', 4))): ctl(a.run, keys); time.sleep(wait); pair(a, f'monastery_{i + 2}')
            else:
                steps = 'wait:12 L Left A wait:6 Right A wait:5'.split() + ['A'] * 25 + ('wait:3 B B menu:2 A~f1 wait:5 list:4 A~f3 wait:3 Left~f1 wait:1 A~f3 wait:8 '
                         'until:B~f3 wait:28 until:B~f6:2.5 wait:4').split()                        # battle_lake.sh's way: save prompts are answered with B
                r = subprocess.run([str(PY), str(HERE / 'steps.py'), a.run, *steps])
                if r.returncode: sys.exit(f'the route stopped: see {nxr.run_dir(a.run)}/shots and log.txt')
                ctl(a.run, 'Left~f1', 'waitframes 30', 'A~f3'); time.sleep(10)
                ctl(a.run, 'A~f3'); time.sleep(5)                                              # 'Replenish 5 battalions?' stands on No
                pair(a, 'battle_map')
                ctl(a.run, 'RDown~0.8'); time.sleep(3); pair(a, 'battle_map_low')
            red = [l.strip()[:200] for l in open(nxr.run_dir(a.run) / 'log.txt', errors='replace') if '[RED]' in l]
            print(f'{len(red)} red lines in the log' + ''.join(f'\n  {l}' for l in dict.fromkeys(red[:12])))
        finally: nxr.cmd_stop(argparse.Namespace(run=a.run)); time.sleep(2)
    print(f'pairs: {a.out}/pairs')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); sp = ap.add_subparsers(dest='cmd', required=True)
    s = sp.add_parser('prepare'); s.add_argument('--host-tree', type=lambda p: Path(p).expanduser().resolve(), default=TREE); s.add_argument('--old', default='phase6_fast_1440p')
    s.add_argument('--new', default='phase7_1440p'); s.add_argument('--again', action='store_true'); s.set_defaults(f=prepare)
    p = sp.add_parser('play'); p.add_argument('--part', choices=('monastery', 'battle')); p.add_argument('--run', dest='name', default='live_ab'); p.set_defaults(f=play)
    for x in (s, p): x.add_argument('--out', required=True, type=lambda p: Path(p).expanduser().resolve())
    a = ap.parse_args(); a.f(a)


if __name__ == '__main__': main()
