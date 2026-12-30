#!/usr/bin/env python3
"""Drive a started FE3H run from boot through several Monastery fast-travel destinations in one boot.

  tour.py <run> [--dest NAME=KEYS ...] [--scout KEYS] [--settle 240] [--texdump] [--refs DIR]

Same save and boot as stable.py (Will's File 3, sandbox copy, never saved). From the spawn the map
is opened with R; KEYS is the cursor path on the map as comma-separated D-pad names
(`Right,Down,Down`), starting from where the cursor opens (the player's own position). A
destination is confirmed with A, Left ("Yes"), A, exactly as stable.py does.

--dest NAME=KEYS  (repeatable, in order) travel there, wait for the scene, count --settle frames in
                  the run's frames.tsv and take `<NAME>.png` in <run>/shots/. The cursor opens at the
                  player's position, so each destination's KEYS are from the previous destination.
                  With a reference `tour_<NAME>.png` in --refs the arrival is found by matching it
                  (like stable.py); without one, by waiting for the map to close and the screen to
                  settle, and the shot is then saved as that reference for later runs.
--walk KEYS       after the destinations: hold each stick key (LRight~2 walks right for 2 s, RLeft~0.5 turns the
                  camera) and take `walk_NN.png` after each; with --burst, a burst at the end too.
--scout KEYS      after the destinations: open the map, and after every key take `scout_<i>_<key>.png`
                  (the label of the point under the cursor), then close the map. Nothing is confirmed.
--texdump         send `texdump_scene` at each destination after its shot.
--burst N,STEP    after the shot: `mark`, then N `shotf` screenshots STEP frames apart (`<NAME>_bNN.png`),
                  frame-counted, so two runs can be compared on the same UI animation phase. Needs a
                  host with frame-counted DM_CTL lines (nxnative branch nxremix-ctl).
--passdump        send `passdump 1` at each destination after its shot.

Nothing is pressed between arrival and the shot, so the camera is the one the game gives on arrival.
"""
import argparse, shutil, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'tools'))
import nxr


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('run'); ap.add_argument('--refs', default=str(nxr.WORK / 'refs')); ap.add_argument('--thresh', type=float, default=12)
    ap.add_argument('--dest', action='append', default=[]); ap.add_argument('--scout', default='')
    ap.add_argument('--arrive-thresh', type=float, default=25); ap.add_argument('--settle', type=int, default=240)
    ap.add_argument('--texdump', action='store_true'); ap.add_argument('--passdump', action='store_true')
    ap.add_argument('--no-save-refs', action='store_true')
    ap.add_argument('--fpress', action='store_true', help='map navigation by frame-counted presses (needs a host with ~f presses)')
    ap.add_argument('--walk', default='', help='after the last destination: comma-separated holds such as LRight~2,RLeft~0.5, a shot after each')
    ap.add_argument('--burst', default='', help='N,STEP: after the shot, N frame-counted shots STEP frames apart (needs a host with shotf)')
    a = ap.parse_args()
    d = nxr.run_dir(a.run); refs = Path(a.refs)

    def press(*keys, wait=2.0):
        for k in keys:
            with open(d / 'ctl', 'a') as f: f.write(k + '\n')
            time.sleep(wait)

    def look(name):
        nxr.cmd_shot(argparse.Namespace(run=a.run, name=name)); return d / 'shots' / f'{name}.png'

    def dist_to(ref, name='route'):
        ta, tb = nxr.thumb(look(name)), nxr.thumb(ref)
        return sum(abs(x - y) for x, y in zip(ta, tb)) / len(ta)

    def alive(): return nxr.alive(int((d / 'pid').read_text()))

    def frame():
        try:
            with open(d / 'frames.tsv', 'rb') as f:
                f.seek(0, 2); f.seek(max(0, f.tell() - 4096)); rows = f.read().decode(errors='replace').splitlines()
            return max(int(r.split('\t')[0]) for r in rows[1:] if r.split('\t')[0].isdigit())
        except (OSError, ValueError): return None

    def wait_frames(n, limit=120):
        f0, t = frame(), time.time()
        if f0 is None: time.sleep(n / 60); return None
        while frame() < f0 + n:
            if time.time() - t > limit: sys.exit('the frame counter stopped')
            time.sleep(0.02)
        return f0

    def fpress(seq, hold=6):
        # [(key, frames after)] as frame-counted DM_CTL lines; returns once the frame counter has passed them
        lines, total = ['mark'], 0
        for k, after in seq: lines += [f'{k}~f{hold}', f'waitframes {after}']; total += hold + 1 + after
        f0 = frame(); press(*lines, wait=0.02)
        t = time.time()
        while f0 is not None and frame() < f0 + total + 4:
            if not alive(): sys.exit('the host stopped during the route')
            if time.time() - t > 120: sys.exit('frame-counted presses did not finish')
            time.sleep(0.05)

    # boot to the save list and load File 3 (as stable.py)
    t0 = time.time(); at_list = False
    while not at_list and time.time() - t0 < 900:
        if not alive(): sys.exit('the host is not running')
        if dist_to(refs / 'press_any.png') > a.thresh: time.sleep(1); continue
        for _ in range(8):
            press('A~0.5', wait=2.5)
            x = dist_to(refs / 'save_list_file3.png')
            if x <= a.thresh: at_list = True; break
            if x > 60 and dist_to(refs / 'press_any.png') > 40: break
    if not at_list: sys.exit('never reached the save list')
    print(f'save list after {time.time() - t0:.0f}s', flush=True)
    press('A~0.3', wait=16); look('spawn')
    # a slow load (new shader libraries, a busy GPU) still shows the loading card, which is a still field: wait for the
    # spawn room itself (its reference), so the map key is not sent into the load
    sp, t3 = refs / 'slot3_spawn.png', time.time()
    if sp.exists():
        while dist_to(sp, 'spawn') > a.arrive_thresh and time.time() - t3 < 180:
            if not alive(): sys.exit('the host stopped while loading')
            time.sleep(1.0)
        time.sleep(2.0)

    for spec in a.dest:
        name, _, keys = spec.partition('=')
        if a.fpress:
            # frame-counted: each press is held a fixed number of frames and followed by a fixed number of frames,
            # so a slow run cannot drop or merge inputs
            prev, t2 = None, time.time()            # the field must be still (loaded, no fade) before the map key
            while time.time() - t2 < 60:
                th = nxr.thumb(look('pre_map'))
                if prev is not None and sum(abs(x - y) for x, y in zip(th, prev)) / len(th) < 2: break
                prev = th; time.sleep(1.0)
            before = d / 'shots' / 'pre_map.png'
            for _ in range(4):                      # the map key can be missed while the field is still settling: retry
                fpress([('R', 150)])
                if dist_to(before) > 35: break      # the map fills the screen; a character turning does not
            else: sys.exit('the map never opened')
            fpress([(k, 75) for k in filter(None, keys.split(','))]); look(f'{name}_map'); fpress([('A', 120), ('Left', 50), ('A', 30)])
        else:
            press('R~0.3', wait=3)
            for k in filter(None, keys.split(',')): press(f'{k}~0.2', wait=1.5)
            look(f'{name}_map')
            press('A~0.2', wait=2.5); press('Left~0.2', wait=1); press('A~0.2', wait=1)
        ref = refs / f'tour_{name}.png'; t1 = time.time()
        if ref.exists() and not a.no_save_refs:             # a look being compared may differ from the reference more than two places do
            while dist_to(ref) > a.arrive_thresh:
                if not alive(): sys.exit('the host stopped during the route')
                if time.time() - t1 > 60: sys.exit(f'{name} never showed')
                time.sleep(0.1)
        else:
            # no reference yet: wait until the frame is not dark (the fade) and has stopped changing
            prev = None
            while True:
                if not alive(): sys.exit('the host stopped during the route')
                if time.time() - t1 > 60: print(f'{name}: the picture never holds still (it changes by {moves:.1f} from one to the next): flicker? see shots/route_a.png, route_b.png', flush=True); break
                p = look('route_a' if int(time.time() * 2) % 2 else 'route_b'); th = nxr.thumb(p); moves = sum(abs(x - y) for x, y in zip(th, prev)) / len(th) if prev is not None else 0.0
                bright = sum(th) / len(th)
                if prev is not None and bright > 25 and sum(abs(x - y) for x, y in zip(th, prev)) / len(th) < 3: break
                prev = th; time.sleep(0.5)
        f0 = wait_frames(a.settle)
        if not alive(): sys.exit('the host stopped during the route')
        shot = look(name)
        print(shot, f'(scene at frame {f0}, shot asked at {frame()})', flush=True)
        if not ref.exists() and not a.no_save_refs: shutil.copy(shot, ref)
        if a.burst:
            n, step = (int(x) for x in a.burst.split(','))
            lines = ['mark'] + [l for i in range(n) for l in (f'shotf {d}/shots/{name}_b{i:02d}.png', f'waitframes {step}')]
            press(*lines, wait=0.05); time.sleep(n * step / 30 + 3)
        if a.passdump: press('passdump 1', wait=3)
        if a.texdump: press('texdump_scene', wait=12)

    if a.walk:
        # free movement after the last destination (wall-clock holds), a screenshot after each step
        for i, k in enumerate(filter(None, a.walk.split(','))):
            hold = k.partition('~')[2] or '0.3'
            if hold.startswith('f'):                 # frame-counted hold (needs ~f presses): the same walk in every run
                fpress([(k.partition('~')[0], 30)], hold=int(hold[1:])); look(f'walk_{i:02d}')
            else:
                press(k, wait=float(hold) + 1.5); look(f'walk_{i:02d}')
        if a.burst:
            n, step = (int(x) for x in a.burst.split(','))
            press(*(['mark'] + [l for i in range(n) for l in (f'shotf {d}/shots/walk_b{i:02d}.png', f'waitframes {step}')]), wait=0.05)
            time.sleep(n * step / 30 + 3)

    if a.scout:
        press('R~0.3', wait=3)
        for i, k in enumerate(filter(None, a.scout.split(','))):
            press(f'{k}~0.2', wait=1.2); look(f'scout_{i:02d}_{k}')
        press('B~0.2', wait=2)


if __name__ == '__main__': main()
