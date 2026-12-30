"""What a new game needs before its light can be worked on: `nxremix.py seed`, `nxremix.py dump` and `import-nsp --branch`.

seed   a test save in the work folder, from the player's own save or from a save made in a test run. Only copies are written.
dump   one frame of a scene with every shader's slots and number blocks and every picture it drew, kept in <work>/dumps/<name>,
       and what core/scanner/frame_inputs.py reads from it.
repoint  a recipe whose game was built a second time, with another branch of nxnative: the new build goes into game.json, the
       old build and app stay where they are.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import time
from pathlib import Path

NO_OWN_SAVE = ('this Mac has no save of this game ({own}). Make one in a test run, which has a save folder of its own:\n'
               '  python3 tools/nxremix.py run --game {name} --new-save      play to a good test place and save there\n'
               '  python3 tools/nxremix.py stop --game {name}\n'
               '  python3 tools/nxremix.py seed --game {name} --from-run nxremix')


def filled(d: Path) -> bool: return d.is_dir() and any(f.is_file() for f in d.rglob('*'))


def seed(g, own: Path, run: str | None = None, folder: Path | None = None, force=False, playing=lambda d: False) -> str:
    """Copy a save to <work>/seed/save, from where every test run starts. → what was done. Raises ValueError."""
    to = g.guard(g.work / 'seed/save'); src = folder or (g.run_dir(run) / 'save' if run else own)
    if run and playing(g.run_dir(run)): raise ValueError(f'run `{run}` is still playing: stop it first')
    if not filled(src): raise ValueError(f'no save in {src}' if run or folder else NO_OWN_SAVE.format(own=own, name=g.name))
    said = ''
    if to.exists():
        if not force: raise ValueError(f'{to} is there already. --force puts another one there and keeps the old one beside it')
        n = next(i for i in range(1, 10000) if not to.with_name(f'save.old{i}').exists())
        to.rename(to.with_name(f'save.old{n}')); said = f'\nthe one before is now {to.with_name(f"save.old{n}")}'
    part = g.guard(to.with_name('save.partial')); shutil.rmtree(part, ignore_errors=True)
    part.parent.mkdir(parents=True, exist_ok=True); shutil.copytree(src, part, symlinks=True); part.rename(to)
    return f'test save: {to}, a copy of {src}{said}'


# ---- dump --------------------------------------------------------------------------------------
def folder_of(g, name: str) -> Path:
    if not re.fullmatch(r'[A-Za-z0-9_-]+', name): raise ValueError(f'dump name `{name}`: letters, digits, - and _')
    return g.guard(g.work / 'dumps' / name)


def settled(size, wait: float, still=1.5, step=0.25) -> bool:
    """Wait until `size()` is above 0 and has not changed for a while"""
    end, was, since = time.time() + wait, -1, time.time()
    while time.time() < end:
        now = size()
        if now != was: was, since = now, time.time()
        elif now and time.time() - since >= still: return True
        time.sleep(step)
    return False


def dump(g, name: str, alive, at=60.0, env=(), wait=60.0, busy=lambda: [], say=print) -> Path:
    """Run to a scene without a window and keep one frame of it. → the folder. Raises ValueError or RuntimeError."""
    if g.cfg.get('backend', 'nvn') != 'nvn': raise ValueError(f'this game draws with {g.cfg["backend"]}: passes, slots and blocks can be dumped for NVN games only')
    d = folder_of(g, name)
    if d.exists(): raise ValueError(f'{d} is there already: read it again with --read, or take another --name')
    if others := busy(): raise RuntimeError('another game is running: ' + ', '.join(others))
    (d / 'cb').mkdir(parents=True); (d / 'tex').mkdir()                        # the host makes no folders. Not in the run folder: a start empties that
    run = g.run_dir('dump'); ok = False
    try:
        pid = g.run('dump', window=False, mute=True, extra_env=[*env, 'DM_NVN_PASSDUMP_ALL=1', f'DM_NVN_CBDUMP={d / "cb"}']); t0 = time.time()
        def tell(line):
            with open(run / 'ctl', 'a') as f: f.write(line + '\n')
        def passes():
            with open(run / 'log.txt', errors='replace') as f: return sum(l.startswith('[pass] F') for l in f)
        try:
            while time.time() - t0 < at and alive(pid): time.sleep(0.25)
            if not alive(pid): raise RuntimeError(f'the game stopped by itself before second {at:g}: {run}/log.txt')
            tell(f'shot {d}/shot.png'); time.sleep(2)
            say('writing down the passes'); tell('passdump 1')
            if not settled(passes, wait): raise RuntimeError(f'no pass came back in {wait:g} s: is this a scene that draws? {run}/log.txt')
            say('saving the pictures'); tell(f'texdump {d}/tex/%d.png')
            if not settled(lambda: len(list((d / 'tex').iterdir())), wait): say('no pictures came back; the numbers are there')
        finally: g.stop('dump')
        shutil.copyfile(run / 'log.txt', d / 'log.txt'); ok = True
    finally:
        if not ok: shutil.rmtree(d, ignore_errors=True)
    return d


def read(d: Path, dry=(), rows=6) -> list[str]:
    from core.scanner import frame_inputs as fi
    for x in (d, *dry):
        if not (x / 'log.txt').is_file(): raise ValueError(f'no dump in {x}')
    f = fi.Frame(d / 'log.txt')
    if dry: return fi.wet([(f, d / 'cb'), *((fi.Frame(x / 'log.txt'), x / 'cb') for x in dry)]) or ['no number is above 0 in rain only']
    return [*fi.tell(f, d / 'cb', rows), '', f'picture     {d}/shot.png', f'pictures    {d}/tex/<texdump number>.png']


# ---- another branch of nxnative ----------------------------------------------------------------
def accept_size(text: str, old: int, new: int) -> str | None:
    """A recipe's res_profile or shadow table that also takes a file of `new` bytes. None when it does not say `old` in a known way."""
    if re.search(rf'(?<!\w){new}(?!\w)', text): return text
    out, n = re.subn(rf'(?m)^(\s*file_size=|SIZE = |SIZES = )(?:\(([\d, ]*\b{old}\b[\d, ]*?),?\)|({old})\b)', lambda m: f'{m[1]}({m[2] or m[3]}, {new})', text)
    if n != 1: return None
    if re.search(r'(?m)^SIZE = \(', out): out = out.replace('len(data) != SIZE:', 'len(data) not in SIZE:')
    return out


def repoint(folder: Path, app: Path, build: Path, work: Path, nxn: Path, host: Path, branch: str, chain: str | None, build_id: str, local_keys) -> int:
    """The game of this recipe was built again with another branch: use that build from now on. The old one is only named, never touched."""
    gf, lf = folder / 'game.json', folder / 'local.json'
    cfg = json.loads(gf.read_text()); local = json.loads(lf.read_text()) if lf.is_file() else {}; was = {**cfg, **{k: local[k] for k in local_keys if k in local}}
    if cfg.get('build_id') and build_id != cfg['build_id']:
        print(f'nxremix import-nsp: this is build {build_id or "unknown"} of the game, the recipe is for {cfg["build_id"]}. The recipe is not changed.', file=sys.stderr); return 1
    home = str(Path.home()); tilde = lambda p: '~' + str(p)[len(home):] if str(p).startswith(home + '/') else str(p)
    paths = {'app': tilde(app), 'build': tilde(build), 'work': tilde(work), 'host': tilde(host), 'nxnative': tilde(nxn)}
    old_bin, new_bin = (Path(p).expanduser() / 'Contents/Resources/dm' / cfg['binary'] for p in (was['app'], app))
    todo, texts = [], {}
    if old_bin.is_file() and new_bin.is_file() and old_bin.stat().st_size != new_bin.stat().st_size:   # the rewriter's own code is longer; the game's stays where it was
        a, b = old_bin.stat().st_size, new_bin.stat().st_size
        for f in dict.fromkeys((cfg['res_profile'], cfg['shadows']['module'])):
            text = accept_size((folder / f).read_text(), a, b)
            if text is None: todo.append(f'{f}: let it take a file of {b} bytes too (now {a})')
            else: texts[folder / f] = text
    work.mkdir(parents=True, exist_ok=True)
    kept = work / 'game.before.json'
    if not kept.exists(): shutil.copyfile(gf, kept)
    old_seed, new_seed = Path(was['work']).expanduser() / 'seed/save', work / 'seed/save'
    if old_seed.is_dir() and not new_seed.exists(): shutil.copytree(old_seed, new_seed, symlinks=True)
    ref = {'repo': 'willv678/nxnative', 'branch': branch}
    if note := (cfg.get('host_ref') or {}).get('note'): ref['note_before'] = note
    cfg.update({'chain': chain or cfg['chain'], 'host_ref': ref})
    if local: lf.write_text(json.dumps({**local, **{k: str(Path(v).expanduser()) for k, v in paths.items()}}, indent=1) + '\n')
    else: cfg.update(paths)
    for f, text in texts.items(): f.write_text(text)
    gf.write_text(json.dumps(cfg, indent=1, ensure_ascii=gf.read_text().isascii()) + '\n')
    print(f'\nrecipes/{folder.name} now uses {branch}, chain {cfg["chain"]}.\n'
          f'  new app   {app}\n  old app   {was["app"]}, not touched. game.json as it was: {kept}\n'
          + ''.join(f'  TO DO     {t}\n' for t in todo)
          + f'\nNext:\n  python3 tools/nxremix.py status --game {folder.name}      no PROBLEM line: the recipe\'s stock words are where they were\n'
          '  apply the size and the look again: the working copy is new\n'
          '  then `check` on the route used before, and compare its picture with the old one')
    return 0


# ---- commands ----------------------------------------------------------------------------------
def cmd_seed(g, a, own: Path, playing) -> int:
    try: print(seed(g, own, a.from_run, Path(a.source).expanduser() if a.source else None, a.force, playing)); return 0
    except ValueError as e: print(f'nxremix seed: {e}', file=sys.stderr); return 1


def cmd_dump(g, a, alive, busy) -> int:
    env = [*a.env, *([f'DM_KEYS={a.keys}'] if a.keys else [])]
    try:
        d = folder_of(g, a.name)
        if a.dry_run:
            print(f'dry run: would start {g.name} without a window from a copy of its test save, wait {a.at:g} s, then keep in {d}:\n'
                  '  shot.png, log.txt (passes and slots), cb/ (number blocks), tex/ (every picture the frame drew)\n  env ' + ' '.join([*env, 'DM_NVN_PASSDUMP_ALL=1', f'DM_NVN_CBDUMP={d}/cb'])); return 0
        if not (a.read or a.dry): dump(g, a.name, alive, a.at, env, busy=busy)
        print('\n'.join(read(d, [folder_of(g, n) for n in a.dry], a.rows)))
        if not a.dry: print(f'next        draft-light --game {g.name} --name {a.name}: a first passes.json from this dump')
        return 0
    except (ValueError, RuntimeError) as e: print(f'nxremix dump: {e}', file=sys.stderr); return 1


def add_seed_args(s) -> None:
    s.description = 'Copy a save to <work>/seed/save. run, check, compare and dump start from copies of it. The player\'s own save is only read'
    s.add_argument('--from-run', metavar='NAME', help='the save a test run made (`run` calls its runs nxremix)'); s.add_argument('--from', dest='source', metavar='FOLDER', help='a save folder')
    s.add_argument('--force', action='store_true', help='replace the test save that is there; the old one is kept beside it')


def add_dump_args(s) -> None:
    s.description = 'One frame of a 3D scene, with what the added passes need to know about it (docs/added_passes.md). NVN games only'
    s.add_argument('--name', default='scene', help='what to call it: noon, rain, cave'); s.add_argument('--at', type=float, default=60, help='take it this many seconds after the start')
    s.add_argument('--keys', help='buttons to the scene, as for compare'); s.add_argument('--env', action='append', default=[], help='KEY=VALUE for the host')
    s.add_argument('--read', action='store_true', help='do not start the game: say again what is in the dump of this name'); s.add_argument('--rows', type=int, default=6)
    s.add_argument('--dry', action='append', default=[], metavar='NAME', help='with a dump in rain: dumps of dry places. Lists the numbers only rain has')
    s.add_argument('--dry-run', action='store_true')
