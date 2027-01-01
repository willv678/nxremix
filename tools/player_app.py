#!/usr/bin/env python3
"""Games NXRemaster starts as one finished app, with the player's own save (game.json `player`), instead of a sandbox run.

The recipe's settings.json lists the choices (`options`). They are kept in the app's own preferences as `launcher.<env>`,
where the app's settings window keeps them too, so both places always agree. Nothing here writes a save or a game file.

The recipe's make_app.py makes the app. Adding the game runs it as the last step (`make`), and only when there is no app yet.
"""
from __future__ import annotations

import importlib.util
import json
import os
import plistlib
import signal
import subprocess
import sys
import time
from pathlib import Path


def spec(g) -> dict | None:
    """The recipe's `player` block, or None for a recipe that is run in the sandbox."""
    p = g.cfg.get('player')
    return p if isinstance(p, dict) else None


def bundle(g) -> Path: return Path(spec(g)['bundle']).expanduser()


def options(g) -> list[dict]:
    return json.loads((g.dir / spec(g)['settings']).read_text())['options']


def normalize(g, raw) -> dict[str, str]:
    """Every choice of the recipe, with the default where `raw` has none or one that is not offered."""
    raw = raw if isinstance(raw, dict) else {}
    return {o['env']: raw[o['env']] if raw.get(o['env']) in [v[0] for v in o['options']] else o['default'] for o in options(g)}


def original_look(g) -> dict[str, str]:
    """The recommended choices with every one that has an `Original` set to it."""
    return {o['env']: next((v for v, t in o['options'] if t == 'Original'), o['default']) for o in options(g)}


def modes(g) -> list[dict]:
    """The recipe's modes (settings.json `modes`: {"quality": {env: value}, ...}); Normal is the defaults."""
    import game_settings
    own = json.loads((g.dir / spec(g)['settings']).read_text()).get('modes') or {}
    keys = {k for v in own.values() for k in v}
    base = {k: v for k, v in normalize(g, {}).items() if k in keys}
    return game_settings.distinct({'normal': base, **{m: {**base, **v} for m, v in own.items()}})


def read_choices(g) -> dict[str, str]:
    """What the next start uses: the app's saved choices."""
    r = subprocess.run(['defaults', 'export', spec(g)['bundle_id'], '-'], capture_output=True)
    try: doc = plistlib.loads(r.stdout) if r.returncode == 0 and r.stdout else {}
    except Exception: doc = {}
    return normalize(g, {k[len('launcher.'):]: v for k, v in doc.items() if k.startswith('launcher.') and isinstance(v, str)})


def write_choices(g, want) -> dict[str, str]:
    have, new = read_choices(g), normalize(g, want)
    for env, value in new.items():
        if have[env] != value: subprocess.run(['defaults', 'write', spec(g)['bundle_id'], f'launcher.{env}', '-string', value], check=True)
    return new


def label(g, env, value) -> str:
    o = next(o for o in options(g) if o['env'] == env)
    return next(v[1] for v in o['options'] if v[0] == value)


def summary(g, choices) -> str:
    """One line for the header: the main choices, without the advanced ones."""
    return ' · '.join(label(g, o['env'], choices[o['env']]) if o['env'].endswith(('RES', 'SHAPE')) else f"{o['label']} {label(g, o['env'], choices[o['env']])}"
                      for o in options(g)[:3])


def processes() -> list[tuple[int, str]]:
    out = subprocess.run(['ps', '-axo', 'pid=,command='], capture_output=True, text=True).stdout
    return [(int(p), c) for p, _, c in (l.strip().partition(' ') for l in out.splitlines()) if p.isdigit()]


def running(g, procs=None) -> int | None:
    """The PID of the app's launcher or, once that is gone, of its host."""
    macos = str(bundle(g).resolve() / 'Contents/MacOS') + '/'
    hits = [(p, c) for p, c in (processes() if procs is None else procs) if c.startswith(macos)]
    first = [p for p, c in hits if c.startswith(macos + 'nxnative')]
    return (first or [p for p, _ in hits] or [None])[0]


def original_running(g, procs=None) -> bool:
    """The packed game itself opens the same save."""
    macos = str(g.app) + '/Contents/MacOS/'
    return any(c.startswith(macos) for _, c in (processes() if procs is None else procs))


def offered(g) -> list[dict]:
    """The settings the app on this Mac has. One made before a setting came is not broken: it plays on as it is, without that setting."""
    try: known = {s.get('env') for s in json.loads((bundle(g) / 'Contents/Resources/dm/launcher.json').read_text())['settings']}
    except (OSError, ValueError, KeyError, TypeError, AttributeError): return options(g)
    return [o for o in options(g) if o['env'] in known]


def sealed(b: Path) -> set[str]:
    """The files the app was made with, as its signature lists them (paths inside Contents)."""
    try: return set(plistlib.loads((b / 'Contents/_CodeSignature/CodeResources').read_bytes())['files2'])
    except (OSError, ValueError, KeyError, TypeError, plistlib.InvalidFileException): return set()


def missing(b: Path) -> list[str]:
    """Files a finished app cannot do without, as paths inside Contents. The texture pack only when the app was made with one: without it the game draws its own."""
    need = ['Info.plist', 'MacOS/nxnative', 'MacOS/dmhost', 'Resources/dm/main.patched.bin', 'Resources/dm/env.txt']
    return [f for f in need + sorted(f for f in sealed(b) if f.endswith('.nxtp')) if not (b / 'Contents' / f).is_file()]


def problems(g) -> list[str]:
    """Why the finished app cannot be started, for someone who works on it. The player reads launcher.why_not."""
    b = bundle(g)
    if not b.is_dir(): return [f'The remastered game is not built yet: {b} (add the game to NXRemaster again to make it)']
    if gone := missing(b): return [f'Not in {b}/Contents: {", ".join(gone)}. Run the recipe\'s make_app.py with --replace']
    table = b / 'Contents/Resources/dm/main.words.tsv'
    if not table.is_file() or table.read_bytes() != (g.dir / 'patches.tsv').read_bytes(): return ['The recipe has changed since this game was built: run its make_app.py with --replace']
    return []


def start(g) -> int:
    from nxremix import RemixError
    if not bundle(g).is_dir(): raise RemixError(problems(g)[0])
    procs = processes()
    if running(g, procs): raise RemixError('The game is already running.')
    if original_running(g, procs): raise RemixError(f'{g.app.name} is running and uses the same save: quit it first.')
    subprocess.run(['open', str(bundle(g)), '--args', '--no-launcher'], check=True)
    for _ in range(50):
        pid = running(g)
        if pid: return pid
        time.sleep(0.1)
    raise RemixError('macOS did not start the game.')


def stop(g) -> bool:
    pid = running(g)
    if not pid: return False
    os.kill(pid, signal.SIGTERM)          # the launcher passes it on to the host
    for _ in range(80):
        if not running(g): return True
        time.sleep(0.1)
    return False                          # never SIGKILL: this is the player's own save


# ---- making it, as the last step of adding the game (tools/nxremix.py import-nsp) --------------
STEP, KEPT, FAILED = 'last step: ', 'left as it is: ', 'not finished: '     # how those lines start: tools/launcher.py shows them in the app
WORDS = b'.words.tsv'                                                         # in every host that can write a recipe's words as the game starts


OTHER_NXNATIVE = 'It was made with a version of nxnative that this remaster cannot use.'


class NotMade(Exception):
    """Why there is no finished app, in one line for the player."""


def target(cfg: dict) -> Path | None:
    """Where the finished app goes, or None for a recipe that is run in the sandbox."""
    p = cfg.get('player')
    return Path(p['bundle']).expanduser() if isinstance(p, dict) else None


def kept(out: Path) -> str: return f'{out.stem} is already on this Mac, so nothing was changed: {out}'


def own_host(app: Path) -> Path:
    """The host inside a packed app: the one nxnative built together with the app's shader library."""
    return app / 'Contents/MacOS/dmhost'


def unfit(folder: Path, cfg: dict, app: Path) -> str | None:
    """Why the finished app cannot be made from this packed one, or None."""
    try: info, host = plistlib.loads((app / 'Contents/Info.plist').read_bytes()), own_host(app).read_bytes()
    except (OSError, ValueError, plistlib.InvalidFileException): return 'It is not a complete game app.'
    title = info.get('DMTitleID') or str(info.get('CFBundleIdentifier', '')).split('.')[-1]
    if title.upper() != cfg['title_id'].upper(): return 'It is another game.'
    libs = {f.name[2:].split('.')[0] for d in ('Contents/Resources/msl', 'Contents/PlugIns/*/Contents/Resources/msl') for f in app.glob(f'{d}/b-*')}
    if not any(b'\0' + v.encode() + b'\0' in host for v in libs): return 'Its player and its graphics do not belong together.'
    if WORDS not in host: return OTHER_NXNATIVE
    if ids := (cfg.get('player') or {}).get('passes'):
        from core import added_passes
        if added_passes.host_lacks(host, added_passes.steps_file(added_passes.load(folder / cfg['shaders']['passes']), ids)[0]): return OTHER_NXNATIVE
    from nxremix_init import main_build_id
    have = main_build_id(app)
    if cfg.get('build_id') and have != cfg['build_id']: return f'It is another version of the game: the remaster is made for {cfg.get("game_version") or "one version only"}.'
    return None


def make(folder: Path, cfg: dict, app: Path, nxn: Path) -> str:
    """Run the recipe's make_app.py on the app just packed, with that app's own host. It never replaces an app."""
    if why := unfit(folder, cfg, app):
        if why == OTHER_NXNATIVE: why += f' Put [{cfg["title_id"]}] in the name of the game file, so it is recognised before it is built, and add the game again.'
        raise NotMade(f'The game was packed, but the remaster was not made. {why}')
    from core import nxn as where
    where.NXN = Path(nxn)                                                     # make_app.py reads the game's files with nxnative's tools
    try:
        spec = importlib.util.spec_from_file_location('nxremix_make_app', folder / 'make_app.py')
        maker = importlib.util.module_from_spec(spec); spec.loader.exec_module(maker)
        return maker.build(app, own_host(app), target(cfg), replace=False)
    except (Exception, SystemExit) as e:                                      # make_app.py says what is wrong with SystemExit
        said = getattr(e, 'stderr', None)
        print(said.decode(errors='replace') if isinstance(said, bytes) else said or e, file=sys.stderr)
        why = f'{e.cmd[0]} did not work' if isinstance(e, subprocess.CalledProcessError) else str(e).strip().split('\n')[0].rstrip(':.') or type(e).__name__
        raise NotMade(f'The game was packed, but the remaster was not made: {why}. Add the game again to try this step again.') from e
