"""`nxremix.py check --game X`: start a game for a minute without a window, and say in plain words whether it is fine.

It looks at five things: the game starts and stays up, its frame rate, the host's red lines (something missing or wrong), a
screenshot that is not blank, and that the player's real save was not touched. The run uses a copy of the recipe's seed save.
"""
from __future__ import annotations

import collections
import hashlib
import re
import statistics
import subprocess
import time
from pathlib import Path


def frame_times(tsv: Path) -> dict[str, dict[int, float]]:
    """frames.tsv (nxnative's DM_NVN_TSV): {probe: {frame: value}} for the @ rows"""
    out: dict[str, dict[int, float]] = collections.defaultdict(dict)
    if not tsv.is_file(): return out
    with open(tsv, errors='replace') as f:
        for line in f:
            p = line.rstrip('\n').split('\t')
            if len(p) == 3 and p[1][:1] == '@':
                try: out[p[1]][int(p[0])] = float(p[2])
                except ValueError: pass                                  # the line being written
    return out


def speed(rows: dict, last_s: float) -> dict | None:
    """Frames per second over the last `last_s` seconds, second by second, with the GPU time of the same frames"""
    t = rows.get('@t_s') or {}
    if len(t) < 3: return None
    end = max(t.values()); keep = {f: x for f, x in t.items() if x > end - last_s}
    first = min(keep.values()); whole = int(end - first)
    if whole < 1: return None
    per = collections.Counter(int(x - first) for x in keep.values())
    gpu = [v for f, v in rows.get('@gpu_ms', {}).items() if f in keep]
    return {'fps': round((len(keep) - 1) / (end - first), 1), 'seconds': [per.get(i, 0) for i in range(whole)],
            'gpu_ms': round(statistics.median(gpu), 1) if gpu else None}


def speed_from_log(log: str, last_s: float) -> dict | None:
    """The same from the log, for Vulkan and OpenGL games: the host writes `frame N: X fps, GPU time Y ms` once in 60 frames there"""
    m = re.findall(r'frame \d+: ([\d.]+) fps, GPU time ([\d.]+) ms', log)
    keep, t = [], 0.0
    for fps, gpu in reversed(m):
        if t >= last_s or float(fps) <= 0: break
        keep.append((float(fps), float(gpu))); t += 60 / float(fps)
    if not keep: return None
    return {'fps': round(60 * len(keep) / t, 1), 'seconds': [round(f) for f, _ in reversed(keep)], 'gpu_ms': round(statistics.median(g for _, g in keep), 1)}


def red_lines(log: str) -> list[tuple[int, str]]:
    """The host's [RED] lines with how often each came. Numbers are left out of the comparison: the same fault at two addresses is one"""
    n, text = collections.Counter(), {}
    for l in log.splitlines():
        i = l.find('[RED]')
        if i < 0: continue
        k = re.sub(r'0x[0-9a-fA-F]+|\d+', '#', l[i:]); n[k] += 1; text.setdefault(k, l[i:])
    return [(c, text[k]) for k, c in n.most_common()]


def folder_mark(d: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(p for p in d.rglob('*') if p.is_file()) if d.is_dir() else ():
        h.update(str(f.relative_to(d)).encode()); h.update(f.read_bytes())
    return h.hexdigest()


def blank(png: Path) -> bool | None:
    """A picture of one colour, told by its size: such a PNG packs to almost nothing. None when it is not a PNG"""
    b = png.read_bytes()
    if b[:8] != b'\x89PNG\r\n\x1a\n': return None
    return len(b) * 400 < int.from_bytes(b[16:20], 'big') * int.from_bytes(b[20:24], 'big')


QUIET = 200          # draws a frame; a 3D scene has several hundred
HANG = ('The graphics chip hung. With DM_TARGET_SCALE above 1 the usual reason is a shader that counts in screen pixels (lamp lists per screen tile): '
        'see `pixel_scale` in recipes/astral-chain. Without DM_TARGET_SCALE it is another fault')


def verdict(r: dict, target: float) -> list[tuple[str, str]]:
    """[(ok / look / bad, sentence)] from what the run left"""
    out = []
    if not r['stayed_up']: out.append(('bad', f'The game stopped by itself after {r["ran_s"]:.0f} s. The end of its log: {r["tail"]}'))
    else: out.append(('ok', f'Started and stayed up for {r["ran_s"]:.0f} s'))
    s = r['speed']
    if not s: out.append(('bad', 'It drew no frames'))
    else:
        slow = sum(1 for x in s['seconds'] if x < 0.9 * target); n = len(s['seconds'])
        gpu = f', GPU {s["gpu_ms"]} ms a frame' if s['gpu_ms'] is not None else ''
        out.append(('ok' if slow <= n * 0.05 else 'look', f'{s["fps"]:g} frames a second over the last {n} s{gpu}' + (f'; {slow} of them under {0.9 * target:.0f}' if slow else '')))
    if r.get('draws') is not None and r['draws'] < QUIET:
        out.append(('look', f'Only {r["draws"]:.0f} things drawn a frame: this is a menu, a movie or an empty place, so the speed says nothing yet. Press on into the game with DM_KEYS, then measure a fight or a crowd too'))
    if r.get('hang'): out.append(('bad', HANG))
    if r['red']: out.append(('look', f'{sum(c for c, _ in r["red"])} red line(s) in the log, {len(r["red"])} kind(s)'))
    else: out.append(('ok', 'No red lines'))
    if not r['shot']: out.append(('look' if s else 'bad', 'No screenshot came back'))
    elif r['blank']: out.append(('bad', f'The screenshot is blank: {r["shot"]}'))
    else: out.append(('ok', f'Screenshot: {r["shot"]}'))
    out.append(('ok', 'The real save was not touched') if r['save_same'] else ('bad', 'The real save changed during the check'))
    return out


def games_running() -> list[str]:
    ps = subprocess.run(['ps', '-axo', 'pid=,comm='], capture_output=True, text=True).stdout
    return [l.strip() for l in ps.splitlines() if re.search(r'/dmhost[^/]*$', l.strip())]


def run(g, real_save: Path, alive, secs=60, over=20, target=60.0, name='check', **kw) -> dict:
    others = games_running()
    if others: raise RuntimeError('another game is running, so the numbers would be wrong: ' + ', '.join(others))
    before = folder_mark(real_save); d = g.run_dir(name)
    pid = g.run(name, **kw); t0 = time.time()
    try:
        while time.time() - t0 < secs and alive(pid): time.sleep(0.5)
        up = alive(pid); ran = time.time() - t0
        rows, so_far = frame_times(d / 'frames.tsv'), (d / 'log.txt').read_text(errors='replace')
        if up:                                                          # after the numbers: a screenshot costs a frame
            with open(d / 'ctl', 'a') as f: f.write(f'shot {d}/shots/check.png\n')
            for _ in range(20):
                if (d / 'shots/check.png').is_file(): time.sleep(0.5); break
                time.sleep(0.25)
    finally: g.stop(name)
    log = (d / 'log.txt').read_text(errors='replace'); shot = d / 'shots/check.png'
    r = {'ran_s': ran, 'stayed_up': up, 'speed': speed(rows, over) or speed_from_log(so_far, over), 'red': red_lines(log), 'shot': str(shot) if shot.is_file() else None,
         'blank': blank(shot) if shot.is_file() else None, 'save_same': folder_mark(real_save) == before,
         'tail': ' / '.join(log.strip().splitlines()[-2:])[-400:], 'log': str(d / 'log.txt')}
    t = rows.get('@t_s') or {}; draws = [v for f, v in (rows.get('@draws') or {}).items() if f in t and t[f] > max(t.values()) - over]
    r['draws'] = statistics.median(draws) if draws else None
    r['hang'] = 'GPU Hang' in log
    r['verdict'] = verdict(r, target)
    return r
