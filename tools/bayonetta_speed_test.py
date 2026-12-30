#!/usr/bin/env python3
"""Does Bayonetta run at the same speed at 120 fps as at 60? Every place in the chapter list, played by a script at both.

  python3 tools/bayonetta_speed_test.py                 all 18 places, about 110 minutes, no window, no sound
  python3 tools/bayonetta_speed_test.py --only 1 14     Chapter I and the missile ride, about 12 minutes
  python3 tools/bayonetta_speed_test.py --again         compare the files of the last run once more, starts nothing

It stops by itself when another game is started, and never opens the real save: each run starts from a copy of the test save.
Exit code 0 = passed, 1 = a chapter failed or could not be measured, 2 = not started or stopped.

How it judges: the values are read from the game's memory while the same buttons are pressed at the same moments. What a fault
looks like is known: something runs at double speed, a ratio of 2. Clocks and Bayonetta's own moves repeat closely, so they
have narrow limits. Hits and the number of enemies change from run to run, because a fight never goes the same way twice, so
they fail only past the middle between right and double (1.41). A chapter with a failure is played once more, and what fails
both times counts.

Her moves are made four times each. A move during which she was hit is thrown away, and a move is judged only where at least
three attempts agree within 10 percent, at 60 and at 120. In a fight they do not (she is hit, or runs into somebody), so that
part comes from the places that open without enemies: 1, 5, 6, 9, 12 and 15. A move that no place alone settles is judged from
the attempts in these six together: enemies get in her way in the others. What could not be measured is shown as "-".
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import signal
import statistics
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import host_profile                          # noqa: E402
OLD = Path('~/games/010076F0049A2000-work/fps/w').expanduser()          # the test save and the prepared shaders of earlier runs
WORK = Path('~/games/010076F0049A2000-work/speed-test').expanduser()
PLACES = range(-1, 17)                      # rows of the chapter list, counted from where the cursor starts

TO_LIST = 'PLUS:4 PLUS:4 A:3 UP:1.5 A:3 A:4 LEFT:1.5 A:4 LEFT:1.5 R:2 A:2.5'
START = 'A:3 A:9 PLUS:2 DOWN:1 A:1.5 LEFT:1 A:9'                            # start the chapter, skip its first scene
STILL, FIGHT = 12.0, 30.0                                                    # seconds hands off, seconds fighting
CALM = (1, 5, 6, 9, 12, 15)                 # places that open without enemies
ROUNDS = 4                                  # up and down in turn, so that she stays where she is
MOVES = (('jump', 'B~.2', 'B~.2', 2.2), ('run', 'LUp~1.1', 'LDown~1.1', 2.2), ('punch', 'X~.1', 'X~.1', 2.0), ('dodge', 'ZR~.1', 'ZR~.1', 1.8))
MOVES_SECS = ROUNDS * sum(m[-1] for m in MOVES)
PRESSES = ('LUp~1:1.1 X:.35 X:.35 Y:.5 ZR:.5 LUp~.6:.7 A:.4 A:.5 X:.4 Y:.7 LRight~.6:.7 ZR:.4 RRight~.4:.5 Y:.4 Y:.7 B:.3 LLeft~.6:.7 '
           'L~.5:.7 X~1:1.1').split()

# what `track` samples, in this order: one line per frame of the game
TRACK = ('104fc98>4', '104fc98>0', 'f00360', '104e818>10>a0', '104e818>10>7b0', '104e818>10>4e0', '31ac1d8')
RECORDS, RECORD, COUNT = 0x104ffa8, 0x60, 512                                # speed records: +0 group, +8 in use

# not here: the whole number at 0x2109300. It counts frames, 120 a second is right, and the game reads it only to add 1 (findings.json frame-counters)
LIMITS = {'game clock': (.97, 1.03), 'countdown': (.95, 1.05), 'animation': (.95, 1.05),
          'jump height': (.88, 1.12), 'jump time': (.88, 1.12), 'run': (.88, 1.12), 'punch': (.90, 1.10), 'dodge': (.88, 1.12),
          'health lost': (.71, 1.41), 'enemies': (.71, 1.41)}
MOVED = ('jump height', 'jump time', 'run', 'punch', 'dodge')
FPS_WANTED = 110


# ---- reading ---------------------------------------------------------------------------------
def read(path: Path) -> list[dict]:
    """The lines of a `track` file as the values this test uses."""
    rows = []
    for line in path.read_text().splitlines():
        cells = line.split('\t')
        if len(cells) != len(TRACK) + 1: continue                            # the last line can be cut off
        v = [c.split() for c in cells[1:]]
        if any(len(c) != 8 for c in v): continue
        word = lambda i, k=0: int(v[i][4 + k], 16)
        rows.append({'t': float(cells[0]), 'frame': word(0), 'clock': float(v[1][2]), 'speed': float(v[2][0]),
                     'at': tuple(float(x) for x in v[3][:3]), 'player': any(word(3, k) for k in range(3)),
                     'health': word(4), 'pose': float(v[5][0]), 'countdown': word(6)})
    return rows


def rate(rows, key, down=False, most=8) -> float | None:
    """Change per second, adding small steps only: a counter set anew (a new scene) is not a speed, nor is the wait before it."""
    if len(rows) < 60: return None
    total = 0.0; secs = 0.0; held = 0.0
    for a, b in zip(rows, rows[1:]):
        d = (a[key] - b[key]) if down else (b[key] - a[key])
        if 0 <= d <= most: total += d; secs += b['t'] - a['t']; held = held + b['t'] - a['t'] if d == 0 else 0.0
        elif d < 0: secs -= held if held > .1 else 0.0; held = 0.0           # it stood still until it was set anew: a scene being loaded
    return total / secs if total and secs > 3 else None


def lost(rows) -> tuple[float, int]:
    """Health lost, and by how many hits."""
    down = [a['health'] - b['health'] for a, b in zip(rows, rows[1:]) if 0 < a['health'] - b['health'] < 5000 and b['player']]
    return float(sum(down)), len(down)


def fps(rows) -> float:
    return (rows[-1]['frame'] - rows[0]['frame']) / (rows[-1]['t'] - rows[0]['t']) if len(rows) > 1 else 0.0


def pose_rate(rows) -> float | None:
    """Frames of her animation shown per second. The middle step: hits hold her still for a moment, a new move starts at 0."""
    if len(rows) < 20: return None
    steps = [d for a, b in zip(rows, rows[1:]) if 0 < (d := b['pose'] - a['pose']) < 8]
    return statistics.median(steps) * fps(rows) if len(steps) > len(rows) / 2 else None


def fastest(rows, secs=.25) -> float:
    """The highest speed over the ground that she kept for that long: the same whichever way she goes and wherever she stops."""
    best = 0.0; j = 0
    for i, r in enumerate(rows):
        while r['t'] - rows[j]['t'] > secs: j += 1
        dt = r['t'] - rows[j]['t']; a, b = rows[j]['at'], r['at']
        if dt > secs * .9: best = max(best, math.hypot(b[0] - a[0], b[2] - a[2]) / dt)
    return best


def attempt(name, rows, t0, t1) -> dict:
    """One press at t0. Nothing when she was hit, or was not at rest before: that does not measure the move."""
    before = [r for r in rows if t0 - .15 <= r['t'] < t0]; w = [r for r in rows if t0 <= r['t'] < t1]
    near = [r for r in rows if t0 - .5 <= r['t'] < t1]
    if len(before) < 5 or len(w) < 60 or not all(r['player'] for r in near) or lost(near)[1]: return {}
    if math.dist(before[0]['at'], before[-1]['at']) > .1: return {}
    if name == 'jump':
        base = w[0]['at'][1]; top = max(r['at'][1] - base for r in w)
        if top < 1: return {}
        reach = lambda part: next(r['t'] for r in w if r['at'][1] - base >= part * top)
        return {'jump height': top, 'jump time': reach(.9) - reach(.1)}
    if name == 'punch': v = pose_rate([r for r in w if r['t'] < t0 + .8]); return {'punch': v} if v else {}
    v = fastest(w); return {name: v} if v > 1 else {}


def settled(values: list[float]) -> float | None:
    """The middle value, when at least three attempts lie within 10 percent of each other and at most one does not."""
    if len(values) < 3: return None
    v = sorted(values)
    for part in ([v] if len(v) == 3 else [v, v[1:], v[:-1]]):
        if part[-1] <= 1.1 * part[0]: return statistics.median(part)
    return None


def pooled(values: list[float]) -> float | None:
    """The middle of the attempts from the calm places, when there are five and seven in ten lie within 10 percent of it."""
    if len(values) < 5: return None
    m = statistics.median(values); return m if sum(abs(v - m) <= .1 * m for v in values) >= .7 * len(values) else None


def measure(d: Path) -> dict:
    """The values of one run. A missing key could not be measured."""
    m = json.loads((d / 'speed_marks.json').read_text()); out: dict = {}
    still, moves, fight = (read(d / f'{n}.tsv') if (d / f'{n}.tsv').is_file() else [] for n in ('still', 'moves', 'fight'))
    for name, key, kw in (('game clock', 'clock', {}), ('countdown', 'countdown', {'down': True})):
        v = rate(still, key, **kw)
        if v: out[name] = v
    if v := pose_rate(fight): out['animation'] = v
    tries: dict = {}
    for name, t0, t1 in m['moves']:
        for k, v in attempt(name, moves, t0, t1).items(): tries.setdefault(k, []).append(v)
    out.update({k: v for k, got in tries.items() if (v := settled(got))}); out['_tries'] = tries
    n = [lost(r) for r in (still, fight)]; hits = sum(k for _, k in n)
    if hits: out['health lost'] = sum(v for v, _ in n)
    out['_hits'] = hits
    if m.get('enemies'): out['enemies'] = statistics.fmean(m['enemies'])
    whole = [r for r in (still, moves, fight) if len(r) > 1]
    out['_fps'] = sum(r[-1]['frame'] - r[0]['frame'] for r in whole) / sum(r[-1]['t'] - r[0]['t'] for r in whole) if whole else 0.0
    out['_bad'] = m['bad']; out['_up'] = m['up']
    return out


# ---- judging ---------------------------------------------------------------------------------
def compare(a: dict, b: dict) -> dict:
    """a at 60, b at 120: {measure: (ratio, 'ok' | 'FAIL' | 'few')} plus '_problems', a list of words."""
    out: dict = {}; problems = []
    for name, (lo, hi) in LIMITS.items():
        if name not in a and name not in b: continue
        if name not in a or name not in b:
            out[name] = (None, 'few'); continue                              # seen at one speed only: says nothing about the speed
        r = b[name] / a[name] if a[name] else math.inf
        few = (name == 'health lost' and min(a['_hits'], b['_hits']) < 5) or (name == 'enemies' and max(a[name], b[name]) < 4)
        out[name] = (r, 'few' if few else 'ok' if lo <= r <= hi else 'FAIL')
    for what, r in (('60', a), ('120', b)):
        if not r['_up']: problems.append(f'the game closed at {what}')
        if r['_bad']: problems.append(f'{r["_bad"]} error lines at {what}')
    if a.get('game clock') and not .97 <= a['game clock'] / 60 <= 1.03: problems.append('already wrong at 60: the run itself is not good')
    if b['_fps'] < 90: problems.append(f'only {b["_fps"]:.0f} fps at 120: mostly not a test of 120')
    judged = {k for k, v in out.items() if v[1] != 'few'}
    if 'game clock' not in judged or len(judged) < 2: problems.append('too little could be measured')
    out['_problems'] = problems
    return out


def failures(c: dict) -> set[str]:
    return {k for k, v in c.items() if not k.startswith('_') and v[1] == 'FAIL'} | set(c['_problems'])


def verdict(tries: list[dict]) -> set[str]:
    """What failed in every try. Error lines and a closed game count even once."""
    each = [failures(c) for c in tries]
    kind = lambda s: re.sub(r'[\d.]+', '#', s)
    both = {f for f in each[-1] if all(kind(f) in {kind(g) for g in e} for e in each)}
    return both | {f for e in each for f in e if 'closed' in f or 'error lines' in f}


def table(results: dict[int, list[tuple[dict, dict]]]) -> tuple[str, bool]:
    """{place: [(at 60, at 120), ..one per try]} as text, and whether everything passed."""
    names = list(LIMITS); lines = ['ratio 120 : 60 (1.00 = same speed, 2.00 = double speed; ~ = too few to judge; - = not measured)', '',
                                   f'{"place":>5}  ' + ' '.join(f'{n[:11]:>11}' for n in names) + f' {"fps":>5}  result']
    good = bool(results)
    for place, pairs in sorted(results.items()):
        tries = [compare(a, b) for a, b in pairs]; bad = verdict(tries); good &= not bad
        for i, (c, (_, b)) in enumerate(zip(tries, pairs)):
            cell = lambda n: '-' if n not in c else '~' if c[n][0] is None else f'{c[n][0]:.2f}' + {'ok': '', 'few': '~', 'FAIL': '!'}[c[n][1]]
            last = i == len(tries) - 1
            lines.append(f'{place if not i else "again":>5}  ' + ' '.join(f'{cell(n):>11}' for n in names) + f' {b["_fps"]:5.0f}  '
                         + (('FAIL: ' + ', '.join(sorted(bad)) if bad else 'pass') if last else 'played again') + (' (holds 60 in part)' if last and 90 <= b['_fps'] < FPS_WANTED else ''))
    seen = {k for pairs in results.values() for p in pairs for k, v in compare(*p).items() if k in MOVED and v[1] != 'few'}
    missing = []
    for k in (k for k in MOVED if k not in seen):                            # one place alone gave too few: a move is the same in every place without enemies
        got = [[v for place, pairs in results.items() if place in CALM for p in pairs for v in p[i].get('_tries', {}).get(k, [])] for i in (0, 1)]; a, b = map(pooled, got)
        if a is None or b is None: missing.append(k); continue
        r = b / a; ok = LIMITS[k][0] <= r <= LIMITS[k][1]; good &= ok
        lines += ['', f'{k}, calm places together: {r:.2f} ({len(got[0])} and {len(got[1])} attempts)' + ('' if ok else ' FAIL')]
    if missing:
        lines += ['', 'her moves, not judged in any place: ' + ', '.join(missing)]
        if set(results) & set(CALM): good = False                            # they had to be measured there
    return '\n'.join(lines), good


# ---- playing ---------------------------------------------------------------------------------
class Stop(Exception): pass


def other_game(own: Path) -> str | None:
    """A running game that this test did not start."""
    for line in subprocess.run(['ps', '-axo', 'pid=,comm='], capture_output=True, text=True).stdout.splitlines():
        pid, _, comm = line.strip().partition(' '); comm = comm.strip(); app = comm.split('/Contents/MacOS/')[0]
        if not ('dmhost' in comm or ('/Contents/MacOS/' in comm and (Path(app) / 'Contents/Resources/dm').is_dir())): continue
        cwd = subprocess.run(['lsof', '-a', '-p', pid, '-d', 'cwd', '-Fn'], capture_output=True, text=True).stdout
        if f'n{own}/'.lower() not in cwd.lower(): return f'{comm} (pid {pid})'       # lsof can say Games for games
    return None


def tool(*args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HERE / 'nxremix.py'), *map(str, args)], capture_output=True, text=True, stdin=subprocess.DEVNULL)


def prepare(work: Path, old: Path, res: str) -> None:
    """A work folder of its own: test save and prepared shaders copied from the earlier runs, the recipe's patches applied anew."""
    work.mkdir(parents=True, exist_ok=True)
    if not (work / 'seed/save').is_dir():
        if not (old / 'seed/save').is_dir(): raise Stop(f'no test save in {old}')
        shutil.copytree(old / 'seed', work / 'seed', symlinks=True)
    if not (work / 'pipelines').is_dir() and (old / 'pipelines').is_dir(): shutil.copytree(old / 'pipelines', work / 'pipelines', symlinks=True)
    if (work / 'cli/state.json').is_file(): tool('revert', '--game', 'bayonetta', '--work', work, '--binary')     # an earlier version of the patch
    p = tool('apply', '--game', 'bayonetta', '--work', work, '--res', res, '--fps', '120', '--shaders', 'remastered')
    if p.returncode: raise Stop('the patches do not apply: ' + (p.stderr or p.stdout).strip()[-400:])


def host_of(host: str | None) -> Path:
    return Path(host or json.loads((HERE.parent / 'recipes/bayonetta/game.json').read_text())['host']).expanduser()


REFUSED = ('this host does not run Bayonetta at 120: it was built without the recipe\'s profile (fps_max 120), and stays at 60. '
           'Build it again: python3 tools/nxremix.py build-host --game bayonetta --recipe-profile. Or name another with --host')


def check_host(host: Path) -> None:
    if not host.is_file(): raise Stop(f'no host at {host}')
    if host_profile.refuses_120({'profile': {'fps_max': '120'}}, host): raise Stop(f'{REFUSED}: {host}')


class Run:
    def __init__(self, work: Path, name: str, fps_: int, scale: float, host: str | None):
        self.work, self.name, self.d = work, name, work / 'runs' / name
        if other := other_game(work): raise Stop(f'a game is running: {other}')
        p = tool('run', '--game', 'bayonetta', '--work', work, '--name', name, '--headless', '--mute', *(['--host', host] if host else []),
                 '--env', f'DM_FPS_TARGET={fps_}', '--env', 'DM_PRESENT_LINK=2', '--env', f'DM_TARGET_SCALE={scale:g}')
        if p.returncode: raise Stop('not started: ' + (p.stderr or p.stdout).strip()[-400:])

    def wait(self, secs: float) -> None:
        end = time.time() + secs
        while (left := end - time.time()) > 0:
            time.sleep(min(left, 1.0))
            if left > 1 and (other := other_game(self.work)): raise Stop(f'another game was started: {other}')

    def ctl(self, line: str) -> None:
        with open(self.d / 'ctl', 'a') as f: f.write(line + '\n')

    def press(self, keys: str) -> None:
        for k in keys.split(): name, secs = k.split(':'); self.ctl(name); self.wait(float(secs))

    def log(self) -> str: return (self.d / 'log.txt').read_text(errors='replace')

    def enemies(self) -> int | None:
        """How many things run on the enemies' clock (speed group 1), Bayonetta among them."""
        base = re.search(r'main: base (0x\w+)', self.log())
        if not base: return None
        self.ctl(f'peek {int(base[1], 16) + RECORDS:x} 4'); time.sleep(.4)
        got = re.findall(r'peek 0x\w+:.*\((\w+) (\w+) \w+ \w+\)', self.log())
        if not got: return None
        f = self.d / 'records.bin'; f.unlink(missing_ok=True)
        self.ctl(f'memdump {int(got[-1][1] + got[-1][0], 16):x} {RECORD * COUNT} {f}'); time.sleep(.4)
        if not f.is_file() or f.stat().st_size != RECORD * COUNT: return None
        return count_records(f.read_bytes())

    def stop(self) -> None: tool('stop', '--game', 'bayonetta', '--work', self.work, '--name', self.name)


def count_records(data: bytes) -> int:
    return sum(struct.unpack_from('<I', data, i)[0] == 1 and struct.unpack_from('<I', data, i + 8)[0] != 0 for i in range(0, RECORD * COUNT, RECORD))


def play(work: Path, name: str, place: int, fps_: int, scale: float, host: str | None) -> Path:
    r = Run(work, name, fps_, scale, host)
    try:
        r.wait(16)
        if 'speed at 120 fps is not checked' in r.log(): raise Stop(REFUSED)
        r.press(TO_LIST); r.press(' '.join(['DOWN:1.2' if place > 0 else 'UP:1.2'] * abs(place))); r.press(START)
        track = lambda what, secs: r.ctl(f'track {secs} {r.d}/{what}.tsv ' + ' '.join(TRACK))
        n = [r.enemies()]
        track('still', STILL); r.wait(STILL + .3)
        marks = []; track('moves', MOVES_SECS + 2); t0 = time.time(); r.wait(1)
        for i in range(ROUNDS):
            for what, up, down, secs in MOVES:
                at = time.time() - t0; r.ctl(down if i % 2 else up); r.wait(secs); marks.append((what, at, at + secs - .1))
        r.wait(1.5); track('fight', FIGHT); end = time.time() + FIGHT; i = 0
        while time.time() < end:
            r.press(PRESSES[i % len(PRESSES)]); i += 1
            if i % 12 == 0: n.append(r.enemies())
        r.ctl('shot shots/end.png'); r.wait(1.5); log = r.log()
        up = tool('stop', '--game', 'bayonetta', '--work', work, '--name', name).stdout.strip().endswith(': stopped')
        (r.d / 'speed_marks.json').write_text(json.dumps({'version': 2, 'moves': marks, 'enemies': [x for x in n if x is not None], 'up': up,
                                                          'bad': sum('[RED]' in l or 'CRASH' in l for l in log.splitlines())}))
    finally: r.stop()
    return r.d


def secs_per_run(place: int) -> float:
    wait = lambda s: sum(float(k.split(':')[1]) for k in s.split())
    return 16 + wait(TO_LIST) + 1.2 * abs(place) + wait(START) + STILL + MOVES_SECS + 3 + FIGHT + 6


def usable(d: Path) -> bool:
    f = d / 'speed_marks.json'; return f.is_file() and json.loads(f.read_text()).get('version') == 2


def pair(work, place, i): return tuple(work / 'runs' / f'speed_{place}_{f}_{i}' for f in (60, 120))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--only', nargs='+', type=int, choices=PLACES, metavar='N', help='places in the chapter list, -1 to 16 (2 = Chapter II, 14 = the missile ride)')
    ap.add_argument('--res', choices=('720p', '1080p', '1440p'), default='1440p')
    ap.add_argument('--again', action='store_true', help='only compare the files of the last run')
    ap.add_argument('--work', type=Path, default=WORK); ap.add_argument('--from', dest='old', type=Path, default=OLD, help='where the test save is copied from')
    ap.add_argument('--host', help='another host program than the recipe names')
    a = ap.parse_args(argv); places = a.only or list(PLACES); work = a.work.expanduser().resolve(); results: dict = {}
    scale = {'720p': 1, '1080p': 1.5, '1440p': 2}[a.res]; code = 0
    if a.again:
        for p in places:
            got = [tuple(measure(d) for d in pair(work, p, i)) for i in (1, 2) if all(usable(d) for d in pair(work, p, i))]
            if got: results[p] = got
    else:
        signal.signal(signal.SIGTERM, signal.default_int_handler)               # so that the game is stopped too
        print(f'about {sum(2 * secs_per_run(p) for p in places) / 60:.0f} minutes, more if a chapter has to be played again', flush=True)
        awake = subprocess.Popen(['caffeinate', '-s', '-i', '-m']) if sys.platform == 'darwin' else None
        try:
            if other := other_game(work): raise Stop(f'a game is running: {other}')
            check_host(host_of(a.host)); prepare(work, a.old.expanduser(), a.res)
            for p in places:
                for i in (1, 2):
                    for d in pair(work, p, i): shutil.rmtree(d, ignore_errors=True)
                results[p] = []
                for i in (1, 2):
                    results[p].append(tuple(measure(play(work, d.name, p, f, scale, a.host)) for f, d in zip((60, 120), pair(work, p, i))))
                    if not failures(compare(*results[p][-1])): break
                print(table({p: results[p]})[0].split('\n', 3)[3], flush=True)
        except (Stop, KeyboardInterrupt) as e:
            print(f'stopped: {e or "asked to"}', file=sys.stderr); code = 2
        finally:
            if awake: awake.terminate()
        results = {p: r for p, r in results.items() if r}
    text, good = table(results); missing = [p for p in places if p not in results]
    print('\n' + text + '\n\n' + ('PASSED' if good and not missing and not code else 'NOT PASSED' + (f': not played: {missing}' if missing else '')))
    if work.is_dir(): (work / 'speed_test.txt').write_text(text + '\n')
    return code or (0 if good and not missing else 1)


if __name__ == '__main__': sys.exit(main())
