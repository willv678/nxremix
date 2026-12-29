#!/usr/bin/env python3
"""Games NXRemaster starts as one finished app, with the player's own save (game.json `player`), instead of a sandbox run.

The recipe's settings.json lists the choices (`options`). They are kept in the app's own preferences as `launcher.<env>`,
where the app's settings window keeps them too, so both places always agree. Nothing here writes a save or a game file.
"""
from __future__ import annotations

import json
import os
import plistlib
import signal
import subprocess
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


def added_files(g) -> dict[str, str]:
    """{file name: text} of the added passes the app holds (game.json `player.passes`, core/added_passes.py)."""
    if not spec(g).get('passes'): return {}
    from core import added_passes
    text, files = added_passes.steps_file(g.passes, spec(g)['passes'], g.patches['patches'], g.shader_map)
    return {'steps.txt': text, **files}


def problems(g) -> list[str]:
    b = bundle(g)
    if not (b / 'Contents/Info.plist').is_file(): return [f'The remastered game is not built yet: {b} (see the recipe\'s README)']
    table = b / 'Contents/Resources/dm/main.words.tsv'
    if not table.is_file() or table.read_bytes() != (g.dir / 'patches.tsv').read_bytes(): return ['The recipe has changed since this game was built: run its make_app.py with --replace']
    try: known = {s.get('env') for s in json.loads((b / 'Contents/Resources/dm/launcher.json').read_text())['settings']}
    except (OSError, ValueError, KeyError): known = set()
    new = [o['label'] for o in options(g) if o['env'] not in known]
    if new: return [f"This build does not have {', '.join(new)} yet: run the recipe's make_app.py with --replace"]
    for n, want in added_files(g).items():
        f = b / 'Contents/Resources/dm' / n
        if not f.is_file() or f.read_text() != want: return ['The recipe has changed since this game was built: run its make_app.py with --replace']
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
