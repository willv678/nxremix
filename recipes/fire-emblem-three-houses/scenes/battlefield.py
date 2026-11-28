#!/usr/bin/env python3
"""Drive a started FE3H run from boot to the Remire Village battle-prep map view (a sunlit battlefield) and capture it.

Save-list presses are 0.08 s taps: 0.2 s holds auto-repeat (about three rows a press), and frame-counted presses did not
move this list at all. docs/phase5.md, Battlefield.

  battlefield.py <run> [--refs <dir>] [--row-ref save_row_file2.png] [--settle 240] [--burst N,STEP] [--thresh 12]

Scene (scenes/remire_prep_map.md): Will's File 2 (Part I, White Clouds 11/25, Ch. 8, Preparations), loaded from the
sandbox copy of the save (`nxr.py seed`). Never saved. Boot as stable.py (A held on the title until the save list shows),
then steps Up until the highlighted save row matches --row-ref (a crop of File 2's text panel; the list opens on a
varying row, scrolls and wraps), A, wait
for the battle-prep wheel (`battle_prep.png`, cursor on Units), Left, A: the map view (`prep_map.png`). Nothing is pressed
after that, so the camera is the one the game gives.

Shots in <run>/shots/: `title.png`, `savelist.png`, `prep.png`, `battlefield.png` (--settle frames after the map view
shows) and, with --burst, `battlefield_bNN.png` (frame-counted, needs a host with shotf).
References (game screenshots, work folder only, never committed): press_any.png, save_list_file3.png, battle_prep.png,
prep_map.png, save_row_file2.png.
"""
import argparse, shutil, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'tools'))
import nxr


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('run'); ap.add_argument('--refs', default=str(nxr.WORK / 'refs')); ap.add_argument('--thresh', type=float, default=12)
    ap.add_argument('--taps', type=int, default=0, help='Up taps to try when the list does not open on File 2 (unreliable)'); ap.add_argument('--row-ref', default='save_row_file2.png', help='crop of the save-list row to load (its text panel)'); ap.add_argument('--settle', type=int, default=240); ap.add_argument('--burst', default='')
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
    # The list opens on a row that varies, scrolls and wraps (AUTOSAVE <-> File 25), and screenshots can trail the last
    # press, so moves are not planned from one frame: press one key, wait, and check whether the row in the purple frame
    # is --row-ref (`Part I White Clouds 11/25 ... Preparations`), by the edges of its first text line (a selected panel
    # turns gold; the text edges stay). Up for a full lap, then Down.
    from PIL import Image
    import numpy as np
    TOPS = (68, 172, 276, 380)                                                   # slot tops at 960x540
    def edges(x):
        g = np.asarray(Image.fromarray(x.astype('uint8')).convert('L')).astype(float)
        return ((np.abs(np.diff(g, axis=1))[:-1, :] + np.abs(np.diff(g, axis=0))[:, :-1]) > 40).astype(float)
    ref = edges(np.asarray(Image.open(refs / a.row_ref).convert('RGB')).astype(int)[0:24, 40:400])
    def on_row(step):
        look('savelist_sel'); time.sleep(0.8)
        im = np.asarray(Image.open(look('savelist_sel')).convert('RGB').resize((960, 540))).astype(int)
        shutil.copy(d / 'shots/savelist_sel.png', d / f'shots/savelist_{step:02d}.png')
        pur = (im[..., 2] > 200) & (im[..., 0] > 90) & (im[..., 0] < 200) & (im[..., 1] < 120)
        ys = np.where(pur[:, 100:880].sum(1) > 50)[0]
        if len(ys) < 4: return False
        t = min(TOPS, key=lambda v: abs(v - int(ys.min()) - 3))
        score = min(float(np.abs(edges(im[t + dy:t + dy + 24, 200:560]) - ref).mean()) for dy in range(4, 14))
        print(f'save list step {step}: cursor slot {TOPS.index(t)}, row score {score:.3f}', flush=True)
        return score < 0.03
    # The list does not take injected presses reliably (a tap jumps rows, then nothing moves it), but it often opens
    # with File 2 selected: load only then; otherwise stop here and let the caller start another run (--taps tries).
    done = on_row(0)
    for step in range(1, a.taps + 1):
        if done: break
        press('Up~0.08', wait=2.0); done = on_row(step)
    if not done: sys.exit('the save list did not open on File 2')
    print(f'save row {a.row_ref} selected', flush=True)
    press('A~0.3', wait=3)
    wait_ref('battle_prep.png', 90, a.arrive_thresh); look('prep')
    print('battle prep', flush=True)
    press('mark', 'Left~f6', 'waitframes 40', 'A~f6', 'waitframes 10', wait=0.02); time.sleep(3.0)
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
