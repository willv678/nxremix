#!/usr/bin/env python3
"""Drive a started FE3H run from boot to the Remire Village battle-prep map view (a sunlit battlefield) and capture it.

  battlefield.py <run> [--refs <dir>] [--select Up] [--settle 240] [--burst N,STEP] [--thresh 12]

Scene (scenes/remire_prep_map.md): Will's File 2 (Part I, White Clouds 11/25, Ch. 8, Preparations), loaded from the
sandbox copy of the save (`nxr.py seed`). Never saved. Boot as stable.py (A held on the title until the save list shows),
then --select (comma-separated D-pad presses, default `Up`: the list opens on File 3, File 2 is above it), A, wait
for the battle-prep wheel (`battle_prep.png`, cursor on Units), Left, A: the map view (`prep_map.png`). Nothing is pressed
after that, so the camera is the one the game gives.

Shots in <run>/shots/: `title.png`, `savelist.png`, `prep.png`, `battlefield.png` (--settle frames after the map view
shows) and, with --burst, `battlefield_bNN.png` (frame-counted, needs a host with shotf).
References (game screenshots, work folder only, never committed): press_any.png, save_list_file3.png, battle_prep.png,
prep_map.png.
"""
import argparse, shutil, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'tools'))
import nxr


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('run'); ap.add_argument('--refs', default=str(nxr.WORK / 'refs')); ap.add_argument('--thresh', type=float, default=12)
    ap.add_argument('--select', default='Up'); ap.add_argument('--settle', type=int, default=240); ap.add_argument('--burst', default='')
    ap.add_argument('--arrive-thresh', type=float, default=25)
    a = ap.parse_args()
    d = nxr.run_dir(a.run); refs = Path(a.refs)

    def press(*keys, wait=2.0):
        for k in keys:
            with open(d / 'ctl', 'a') as f: f.write(k + '\n')
            time.sleep(wait)

    def look(name):
        nxr.cmd_shot(argparse.Namespace(run=a.run, name=name)); return d / 'shots' / f'{name}.png'

    def dist(ref):
        ta, tb = nxr.thumb(look('route')), nxr.thumb(refs / ref)
        return sum(abs(x - y) for x, y in zip(ta, tb)) / len(ta)

    def alive(): return nxr.alive(int((d / 'pid').read_text()))

    def frame():
        try:
            with open(d / 'frames.tsv', 'rb') as f:
                f.seek(0, 2); f.seek(max(0, f.tell() - 4096)); rows = f.read().decode(errors='replace').splitlines()
            return max(int(r.split('\t')[0]) for r in rows[1:] if r.split('\t')[0].isdigit())
        except (OSError, ValueError): return None

    def wait_ref(ref, limit, thresh):
        t = time.time()
        while dist(ref) > thresh:
            if not alive(): sys.exit('the host stopped during the route')
            if time.time() - t > limit: sys.exit(f'{ref} never showed')
            time.sleep(0.5)

    t0 = time.time(); at_list = False
    while not at_list and time.time() - t0 < 900:
        if not alive(): sys.exit('the host is not running')
        if dist('press_any.png') > a.thresh: time.sleep(1); continue
        shutil.copy(d / 'shots/route.png', d / 'shots/title.png')
        for _ in range(8):
            press('A~0.5', wait=2.5)
            x = dist('save_list_file3.png')
            if x <= a.thresh: at_list = True; shutil.copy(d / 'shots/route.png', d / 'shots/savelist.png'); break
            if x > 60 and dist('press_any.png') > 40: break
    if not at_list: sys.exit('never reached the save list')
    print(f'save list after {time.time() - t0:.0f}s', flush=True)
    for k in [k for k in a.select.split(',') if k]: press(f'{k}~0.2', wait=1.0)
    look('savelist_sel')
    press('A~0.3', wait=3)
    wait_ref('battle_prep.png', 90, a.arrive_thresh); look('prep')
    print('battle prep', flush=True)
    press('Left~0.2', wait=1.2); press('A~0.2', wait=1.0)
    wait_ref('prep_map.png', 30, a.arrive_thresh)
    f0 = frame(); t1 = time.time()
    while f0 is not None and frame() < f0 + a.settle:
        if time.time() - t1 > 120: sys.exit('the frame counter stopped')
        time.sleep(0.02)
    print(look('battlefield'), f'(map view at frame {f0}, shot asked at {frame()})', flush=True)
    if a.burst:
        n, step = (int(v) for v in a.burst.split(','))
        lines = ['mark'] + [l for i in range(n) for l in (f'shotf {d}/shots/battlefield_b{i:02d}.png', f'waitframes {step}')]
        with open(d / 'ctl', 'a') as f: f.write('\n'.join(lines) + '\n')
        t2 = time.time()
        while not (d / f'shots/battlefield_b{n - 1:02d}.png').exists() and time.time() - t2 < 60: time.sleep(0.2)


if __name__ == '__main__': main()
