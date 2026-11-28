#!/usr/bin/env python3
"""steps.py <run> STEP [STEP ...]   boot as tour.py (File 3, spawn), then run each STEP and shoot `<run>/shots/xNN.png`.

Steps (the Lake Teutates battlefield route is battle_lake.sh beside this file):
  KEY            a frame-counted press (`L`, `A`, `Left`; 6 frames); `KEY~fN` presses N frames. FE3H's menus repeat after
                 one or two frames of a held direction, so menu moves use `~f1` and the closed-loop steps below
  wait:S         sleep S seconds (times EXPLORE_SLOW, for a slower game such as one with shell grass)
  menu:R         move the Sunday activity menu's cursor (the purple frame, read from screenshots) to row R (2 = Battle)
  list:R         the same in the Battlefield list (rows 0..4)
  until:KEY[:T]  press KEY until the screen changes by more than T (default 20; a prompt that is slow to listen)
  ctl:LINE       send a raw DM_CTL line (texdump_scene)
  burst:N,STEP   N frame-counted screenshots STEP frames apart, `bf_bNN.png`
Never saves: save prompts are answered with B (cancel), never with a direction and A. Needs the work venv (Pillow).
Game screenshots stay in the work folder; nothing here comes from the game."""
import argparse, sys, time, shutil
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'tools'))
import nxr

ap = argparse.ArgumentParser(); ap.add_argument('run'); ap.add_argument('steps', nargs='+')
import os
SLOW = float(os.environ.get('EXPLORE_SLOW', '1'))   # a slower game (shell grass): every wait and settle is stretched
a = ap.parse_args(); d = nxr.run_dir(a.run); refs = nxr.WORK / 'refs'

def press(*keys, wait=2.0):
    for k in keys:
        with open(d / 'ctl', 'a') as f: f.write(k + '\n')
        time.sleep(wait)
def look(name): nxr.cmd_shot(argparse.Namespace(run=a.run, name=name)); return d / 'shots' / f'{name}.png'
def dist(ref):
    ta, tb = nxr.thumb(look('route')), nxr.thumb(refs / ref)
    return sum(abs(x - y) for x, y in zip(ta, tb)) / len(ta)
def alive(): return nxr.alive(int((d / 'pid').read_text()))

t0 = time.time(); at_list = False
while not at_list and time.time() - t0 < 900:
    if not alive(): sys.exit('host stopped')
    if dist('press_any.png') > 12: time.sleep(1); continue
    for _ in range(8):
        press('A~0.5', wait=2.5)
        x = dist('save_list_file3.png')
        if x <= 12: at_list = True; break
        if x > 60 and dist('press_any.png') > 40: break
if not at_list: sys.exit('no save list')
print(f'save list after {time.time() - t0:.0f}s', flush=True)
press('A~0.3', wait=16 * SLOW); look('spawn')
if dist('slot3_spawn.png') > 25: print('warning: spawn does not match File 3', flush=True)
ROWS = (0.25, 0.343, 0.435, 0.528, 0.62, 0.713, 0.806)          # Sunday activity menu rows, fraction of frame height
LAYOUT = {'menu': (ROWS, 0.06, 0.26), 'list': ((0.211, 0.259, 0.307, 0.356, 0.404), 0.56, 0.97)}   # Battle list rows
def menu_row(kind='menu'):
    rows, x0, x1 = LAYOUT[kind]
    from PIL import Image
    import numpy as np
    im = np.asarray(Image.open(look('menu')).convert('RGB')).astype(int); H, W = im.shape[:2]
    band = im[:, int(W * x0):int(W * x1)]
    pur = (band[..., 2] > 200) & (band[..., 0] > 90) & (band[..., 0] < 200) & (band[..., 1] < 120)
    ys = np.where(pur.sum(1) > band.shape[1] * 0.3)[0]
    if len(ys) == 0: return None
    y = (ys.min() + ys.max()) / 2 / H
    return min(range(len(rows)), key=lambda i: abs(rows[i] - y))
for i, s in enumerate(a.steps):
    if s.startswith('wait:'): time.sleep(float(s[5:]) * SLOW)
    elif s.startswith('until:'):                                   # press until the screen changes (a prompt that is slow to listen)
        key, _, th = s[6:].partition(':'); th = float(th or 20); ref = nxr.thumb(look('until_ref'))
        for k in range(8):
            press('mark', key, 'waitframes 30', wait=0.02); time.sleep(3.0 * SLOW)
            now = nxr.thumb(look('until_now'))
            diff = sum(abs(x - y) for x, y in zip(now, ref)) / len(ref)
            print(f'until {key}: try {k} diff {diff:.1f}', flush=True)
            if diff > th: break
    elif s.startswith('ctl:'):                                     # a raw DM_CTL line (texdump_scene, ...)
        press(s[4:].replace('_', ' ') if s.startswith('ctl:env') else s[4:], wait=10.0)
    elif s.startswith('burst:'):
        n, step = (int(v) for v in s[6:].split(','))
        lines = ['mark'] + [l for k in range(n) for l in (f'shotf {d}/shots/bf_b{k:02d}.png', f'waitframes {step}')]
        press(*lines, wait=0.02); t2 = time.time()
        while not (d / f'shots/bf_b{n - 1:02d}.png').exists() and time.time() - t2 < 60: time.sleep(0.2)
    elif s.startswith('menu:') or s.startswith('list:'):
        kind, want = s.split(':'); want = int(want)
        for _ in range(20):
            r = menu_row(kind); print(f'{kind} row {r}', flush=True)
            if r == want: break
            if r is None: time.sleep(1); continue
            press('mark', 'Down~f1' if r < want else 'Up~f1', 'waitframes 30', wait=0.02); time.sleep(2.0 * SLOW)
    else: press('mark', s if '~' in s else f'{s}~f6', 'waitframes 30', wait=0.02); time.sleep(2.5 * SLOW)
    print(look(f'x{i:02d}'), s, flush=True)
