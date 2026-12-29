"""`nxremix.py compare --game X --a remastered --b remastered+my_patch`: is the change worth it?

Plays the same route with look A and look B, in turns, without a window. It leaves a page with every pair of pictures under
one slider, and says what B costs and whether that is more than two runs of the same look differ. The look, the save and the
settings the player has are not touched: both looks are built into folders of their own (cli/shaders/compare-a and -b).

A look is a set of the recipe (`remastered`), patches of the recipe (`totk_ground+totk_tone`), or a set with patches added
(`remastered+totk_tone`). The added passes of `passes.json` go by their id in the same way (`remastered+soft_light`), and `-id`
leaves one out (`remastered+-air_light`). The game's own look is `stock`.
"""
from __future__ import annotations

import copy
import html
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check
from core import added_passes


def parts_of(look: str) -> tuple[list[str], set[str]]:
    """`remastered+soft_light+-air_light` → what it takes in, and what it leaves out"""
    parts = [p.strip() for p in look.split('+') if p.strip()]
    return [p for p in parts if p[0] != '-'], {p[1:] for p in parts if p[0] == '-'}


def patches_of(sets: dict, known, look: str, passes=()) -> list[str]:
    """`remastered+totk_tone` as patch ids, each once and in that order. `passes`: names that are added passes, not patches"""
    out = []; take, leave = parts_of(look)
    for part in [*take, *leave]:
        if part not in passes and part not in known and (part in leave or part not in sets):
            raise ValueError(f'`{part}` is neither a look ({", ".join(sets)}) nor a patch ({", ".join(sorted(known))})' + (f' nor an added pass ({", ".join(sorted(passes))})' if passes else '') + ' of this recipe')
    for part in take: out += [i for i in (sets[part] if part in sets else [] if part in passes else [part]) if i not in out and i not in leave]
    return out


def passes_of(set_passes: dict, known, look: str) -> list[str]:
    """The added passes of a look: those of its sets, and those it names"""
    out = []; take, leave = parts_of(look)
    for part in take: out += [i for i in ([part] if part in known else set_passes.get(part, [])) if i not in out and i not in leave]
    return out


def with_defines(patches: dict, ids: list[str], values: dict[str, str], passes: dict | None = None, pass_ids=()) -> tuple[dict, dict | None]:
    """The recipe's patches and added passes with other numbers. `totk_tone:NXR_CT_BLACK=0.1` is for one of them, `NXR_CT_BLACK=0.1` for
    all in the look: a setting the look's added passes have goes to those, any other to its patches."""
    new, newp = copy.deepcopy(patches), copy.deepcopy(passes)
    has = {p['id']: added_passes.module_defines((added_passes.MODULES / p['module']).read_text()) for p in (newp or {'passes': []})['passes'] if p['id'] in pass_ids}
    for k, v in values.items():
        pid, _, name = k.rpartition(':')
        if pid and pid not in ids and pid not in has: raise ValueError(f'{k}: this look has no patch or added pass `{pid}`')
        to = [i for i in has if pid in ('', i) and (pid or name in has[i])]
        if pid in has and name not in has[pid]: raise ValueError(f'{k}: `{pid}` has no setting {name}')
        if not to and not ids: raise ValueError(f'{k}: nothing in this look has that setting')
        for p in newp['passes'] if to else new['patches']:
            if p['id'] in (to or ids) and pid in ('', p['id']): p['defines'] = {**p.get('defines', {}), name: v}
    return new, newp


def side(g, label: str, look: str, defines: dict[str, str]):
    """A copy of the game object that has this look and cannot change what the player has set"""
    s = copy.copy(g); s.sets = dict(g.sets); known = {p['id'] for p in g.patches['patches']}
    mine = getattr(g, 'passes', None); every = {p['id'] for p in mine['passes']} if mine else set()
    ids = patches_of(g.sets, known, look, every); name = f'compare-{label}'
    s.cfg = copy.deepcopy(g.cfg); first = look.split('+')[0].strip()                 # what the recipe sets for a look comes with it
    runs = passes_of(s.cfg['shaders'].get('set_passes', {}), every, look)
    s.sets[name] = ids; s.patches, s.passes = with_defines(g.patches, ids, defines, mine, runs)
    if runs: s.cfg['shaders'].setdefault('set_passes', {})[name] = runs
    for k in ('set_env', 'set_host'):
        if first in (s.cfg['shaders'].get(k) or {}): s.cfg['shaders'][k][name] = s.cfg['shaders'][k][first]
    for e in s.cfg.get('romfs_edits', []):
        if first in e.get('sets', []): e['sets'] = [*e['sets'], name]
    was = g.state(); s.save_state = lambda **_: None
    s.state = lambda: {**was, 'shaders': name, 'patches_file': None}
    return s


def seconds(rows: dict, start: float, shots: list[float], end: float) -> tuple[list[float], list[float]]:
    """Frame and GPU times from `start` to `end`, without the second around each screenshot, which costs frames of its own"""
    t = rows.get('@t_s', {}); keep = {f for f, x in t.items() if start <= x < end and not any(s - 0.3 <= x < s + 1.5 for s in shots)}
    return ([v for f, v in rows.get('@frame_ms', {}).items() if f in keep], [v for f, v in rows.get('@gpu_ms', {}).items() if f in keep])


def cost(a: list[float], b: list[float]) -> str:
    """What B costs, from the GPU time of each run, in a sentence that does not claim more than the runs show"""
    if not a or not b: return 'No GPU times came back, so the cost is not known.'
    d = statistics.mean(b) - statistics.mean(a)
    if len(a) < 2 or len(b) < 2: return f'B takes {d:+.1f} ms a frame, from one run each: run it with --rounds 2 before believing it.'
    noise = max(max(a) - min(a), max(b) - min(b), 0.1)
    if abs(d) <= noise: return f'No difference that shows: {d:+.1f} ms a frame, and runs of the same look differ by {noise:.1f}.'
    return f'B takes {abs(d):.1f} ms {"more" if d > 0 else "less"} a frame. Runs of the same look differ by {noise:.1f}.'


PAGE = """<!doctype html><meta charset="utf-8"><title>%(title)s</title>
<style>:root{color-scheme:dark}body{margin:0;background:#111;color:#eee;font:15px/1.5 -apple-system,sans-serif}main{max-width:1600px;margin:auto;padding:24px}
h1{font-size:20px;margin:0 0 4px}p{margin:0 0 4px;color:#bbb}figure{position:relative;margin:24px 0;overflow:hidden;border-radius:8px;--x:50%%}
img{display:block;width:100%%}.b{position:absolute;inset:0;clip-path:inset(0 0 0 var(--x))}figure:after{content:"";position:absolute;top:0;bottom:0;left:var(--x);width:2px;background:#fff}
input{position:absolute;inset:0;width:100%%;height:100%%;margin:0;opacity:0;cursor:ew-resize}figure:focus-within{outline:2px solid #6af}</style>
<main><h1>%(title)s</h1><p>Left A: %(a)s &nbsp; Right B: %(b)s</p>%(lines)s%(figures)s</main>
<script>document.querySelectorAll('input').forEach(i=>i.oninput=()=>i.parentNode.style.setProperty('--x',i.value+'%%'))</script>
"""


def page(title: str, a: str, b: str, lines: list[str], pairs: list[tuple[str, str, str]]) -> str:
    fig = ''.join(f'<figure><img src="{html.escape(x)}" alt="A at {t} s"><img class="b" src="{html.escape(y)}" alt="B at {t} s">'
                  f'<input type="range" min="0" max="100" step="0.1" value="50" aria-label="A or B at {t} s"></figure>' for t, x, y in pairs)
    return PAGE % {'title': html.escape(title), 'a': html.escape(a), 'b': html.escape(b), 'lines': ''.join(f'<p>{html.escape(l)}</p>' for l in lines), 'figures': fig}


def play(s, name: str, alive, secs: float, shots: list[float], env: list[str]) -> dict:
    d = s.run_dir(name); pid = s.run(name, window=False, mute=True, extra_env=env); t0 = time.time(); todo = sorted(shots)
    try:
        while time.time() - t0 < secs and alive(pid):
            if todo and time.time() - t0 >= todo[0]:
                with open(d / 'ctl', 'a') as f: f.write(f'shot {d}/shots/{todo.pop(0):g}.png\n')
            time.sleep(0.05)
        up = alive(pid)
    finally: s.stop(name)
    log = (d / 'log.txt').read_text(errors='replace')
    return {'up': up, 'rows': check.frame_times(d / 'frames.tsv'), 'red': check.red_lines(log), 'log': str(d / 'log.txt'), 'dir': d}


def run(g, alive, look_a: str, look_b: str, defines_a=None, defines_b=None, secs=60.0, shots=(), start=None, rounds=2, env=(), say=print) -> dict:
    others = check.games_running()
    if others: raise RuntimeError('another game is running, so the numbers would be wrong: ' + ', '.join(others))
    shots = sorted(shots) or [secs - 4]; start = shots[0] - 2 if start is None else start
    if shots[-1] > secs - 1: raise ValueError(f'the last picture is at {shots[-1]:g} s, but the run ends at {secs:g} s')
    sides = {'a': side(g, 'a', look_a, defines_a or {}), 'b': side(g, 'b', look_b, defines_b or {})}
    for k, s in sides.items():
        say(f'{k.upper()}: ' + (' + '.join([*s.sets[f'compare-{k}'], *s.cfg['shaders'].get('set_passes', {}).get(f'compare-{k}', [])]) or "the game's own look")); s.apply_shaders(f'compare-{k}')
    out = g.guard(g.work / 'ab'); out.mkdir(parents=True, exist_ok=True)
    for f in out.glob('[ab]-*.png'): f.unlink()
    res = {k: {'gpu': [], 'fps': [], 'red': 0, 'fell': False} for k in sides}
    for n in range(rounds):
        for k in ('a', 'b') if n % 2 == 0 else ('b', 'a'):                              # a Mac that warms up must not favour one side
            r = play(sides[k], f'compare-{k}', alive, secs, shots, list(env)); m = res[k]
            frame, gpu = seconds(r['rows'], start, shots, secs)
            if not r['up']: m['fell'] = True
            if frame: m['fps'].append(round(1000 / statistics.mean(frame), 1))
            if gpu: m['gpu'].append(round(statistics.median(gpu), 2))
            m['red'] = max(m['red'], sum(c for c, _ in r['red'])); m['log'] = r['log']
            say(f'round {n + 1} {k.upper()}: {m["fps"][-1] if frame else "no"} fps, GPU {m["gpu"][-1] if gpu else "?"} ms' + ('' if r['up'] else '  STOPPED BY ITSELF'))
            if n == 0:
                for t in shots:
                    f = r['dir'] / f'shots/{t:g}.png'
                    if f.is_file(): (out / f'{k}-{t:g}.png').write_bytes(f.read_bytes())
    lines = [cost(res['a']['gpu'], res['b']['gpu'])]
    for k, m in res.items():
        lines.append(f'{k.upper()}: {", ".join(f"{x:g}" for x in m["fps"]) or "no"} fps; GPU {", ".join(f"{x:g}" for x in m["gpu"]) or "?"} ms'
                     + (f'; {m["red"]} red lines in {m["log"]}' if m['red'] else '') + ('; stopped by itself' if m['fell'] else ''))
    pairs = [(f'{t:g}', f'a-{t:g}.png', f'b-{t:g}.png') for t in shots if (out / f'a-{t:g}.png').is_file() and (out / f'b-{t:g}.png').is_file()]
    name = lambda look, d: look + (' with ' + ', '.join(f'{k}={v}' for k, v in d.items()) if d else '')
    (out / 'index.html').write_text(page(g.cfg['name'], name(look_a, defines_a or {}), name(look_b, defines_b or {}), lines, pairs))
    return {'lines': lines, 'page': str(out / 'index.html'), 'pictures': [str(out / p) for _, *two in pairs for p in two], 'sides': res}


def main(g, a, alive) -> int:
    values = lambda l: dict(x.split('=', 1) for x in l)
    try: r = run(g, alive, a.a, a.b, values(a.define_a), values(a.define_b), a.secs, [float(x) for x in a.shots.split(',')] if a.shots else [], a.start, a.rounds,
                 [*a.env, *([f'DM_KEYS={a.keys}'] if a.keys else [])], say=(lambda *_: None) if a.json else print)
    except ValueError as e: print(f'nxremix compare: {e}'); return 1
    except RuntimeError as e: print(f'not compared: {e}'); return 2
    if a.json: print(json.dumps(r, indent=1))
    else: print('\n'.join(['', *r['lines'], '', f'page      {r["page"]}', *(f'picture   {p}' for p in r['pictures'])]))
    return 1 if any(m['fell'] for m in r['sides'].values()) else 0


def add_args(s) -> None:
    s.description = __doc__
    s.add_argument('--a', default='stock', help='the look to start from (default: the game\'s own)'); s.add_argument('--b', required=True, help='the look to judge')
    s.add_argument('--define-a', action='append', default=[], metavar='NAME=VALUE', help='another number for A\'s patches and added passes; ID:NAME=VALUE for one of them')
    s.add_argument('--define-b', action='append', default=[], metavar='NAME=VALUE')
    s.add_argument('--keys', help='buttons to the scene, as nxnative\'s DM_KEYS takes them, e.g. "20:A*6/4,43:RRight~0.7"')
    s.add_argument('--secs', type=float, default=60, help='how long each run lasts'); s.add_argument('--shots', help='seconds at which to take pictures, e.g. 41,47,53')
    s.add_argument('--start', type=float, help='measure the speed from this second on (default: 2 s before the first picture)')
    s.add_argument('--rounds', type=int, default=2, help='runs of each look (default 2: one run cannot tell a cost from chance)')
    s.add_argument('--env', action='append', default=[], help='KEY=VALUE for the host'); s.add_argument('--json', action='store_true')
