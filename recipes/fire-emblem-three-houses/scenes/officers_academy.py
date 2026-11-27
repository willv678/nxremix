#!/usr/bin/env python3
"""Drive a started FE3H run from boot to the Officers Academy arrival frame and capture it.

  officers_academy.py <run> [--refs <dir>] [--quarter] [--thresh 12] [--passdump] [--no-turn]

Scene: Will's File 3 (Part I, White Clouds 12/7, Ch. 9, Base of Operations), loaded from the
sandbox copy of the save (`nxr.py seed`). Never saved. The file loads in the personal quarters;
the route fast-travels to the Officers Academy (R, Right, A, Left, A), which puts the camera on a
fixed arrival frame beside the courtyard.

Shots, in <run>/shots/: `title.png`, `savelist.png`, `spawn.png` (the screens on the way), `arrive.png` (the arrival frame: nothing has been pressed since the
load, so the camera is the same in every run that takes this route) and, unless --no-turn,
`corridor.png` after `RRight~1.2` (the colonnade and the character's front; the hold is wall
time, so this view moves a few degrees from run to run and is for looking at, not for metrics).

References (screenshots of the game, kept in the work folder, never committed), in --refs:
`press_any.png`, `save_list_file3.png`. Use the work folder's `refs/` for 1080p runs and
`refs4k/` with --quarter for 4K runs (at 4K the 2D screens draw in the top-left quarter).

The title only takes a press for part of its time on screen, and a tap can be missed, so A is
held for 0.5 s every 2.5 s until the save list shows. No press is sent during the attract loop.
"""
import argparse, shutil, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'tools'))
import nxr


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('run'); ap.add_argument('--refs', default=str(nxr.WORK / 'refs')); ap.add_argument('--thresh', type=float, default=12)
    ap.add_argument('--passdump', action='store_true'); ap.add_argument('--quarter', action='store_true'); ap.add_argument('--no-turn', action='store_true')
    a = ap.parse_args()
    d = nxr.run_dir(a.run); refs = Path(a.refs)

    def press(*keys, wait=2.0):
        for k in keys:
            with open(d / 'ctl', 'a') as f: f.write(k + '\n')
            time.sleep(wait)

    def look(name):
        nxr.cmd_shot(argparse.Namespace(run=a.run, name=name)); return d / 'shots' / f'{name}.png'

    def dist(ref):
        # --quarter: compare the top-left quarter of the 32x18 thumbnails only. At 4K the 2D screens draw there and
        # the rest is black, so a whole-frame distance also matches any dark frame (a fade, a dark movie shot)
        ta, tb = nxr.thumb(look('route')), nxr.thumb(refs / ref)
        cells = [y * 32 + x for y in range(9 if a.quarter else 18) for x in range(16 if a.quarter else 32)]
        return sum(abs(ta[i] - tb[i]) for i in cells) / len(cells)

    def alive(): return nxr.alive(int((d / 'pid').read_text()))

    t0 = time.time(); at_list = False
    while not at_list and time.time() - t0 < 900:
        if not alive(): sys.exit('the host is not running')
        if dist('press_any.png') > a.thresh: time.sleep(1); continue
        shutil.copy(d / 'shots/route.png', d / 'shots/title.png')
        for _ in range(8):
            press('A~0.5', wait=2.5)
            x = dist('save_list_file3.png')
            if x <= a.thresh: at_list = True; shutil.copy(d / 'shots/route.png', d / 'shots/savelist.png'); break
            if x > 60 and dist('press_any.png') > 40: break          # the attract loop started: wait for the title again
    if not at_list: sys.exit('never reached the save list')
    print(f'save list after {time.time() - t0:.0f}s', flush=True)
    press('A~0.3', wait=16); look('spawn')
    press('R~0.3', wait=3); press('Right~0.2', wait=1.5); press('A~0.2', wait=2.5); look('confirm')
    press('Left~0.2', wait=1); press('A~0.2', wait=10)
    if not alive(): sys.exit('the host stopped during the route')
    print(look('arrive'), flush=True)
    if a.passdump: press('passdump 1', wait=3)
    if not a.no_turn: press('RRight~1.2', wait=3); print(look('corridor'))


if __name__ == '__main__': main()
