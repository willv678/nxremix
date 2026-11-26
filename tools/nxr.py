#!/usr/bin/env python3
"""Run FE3H's installed nxnative app in a sandbox and drive it.

The app's own launcher (Contents/MacOS/nxnative) creates folders in
~/Library/Application Support/nxnative/<id>/ and syncs the save when it exits, so this
starts the host (Contents/MacOS/dmhost) directly, with every writable path in a run folder
under the game's work folder. The real save is never written: a run starts from a copy of
the seed save (itself a copy of the real one), and cloud saves are off.

  nxr.py seed                       copy the real save to the seed save (read-only on the source)
  nxr.py start <run> [--msl DIR] [--host DMHOST] [--keys STEPS|@file] [--shot F,..] [--window] [--env K=V ...]
  nxr.py ctl <run> <line> [...]     append lines to the run's DM_CTL file
  nxr.py shot <run> <name>          screenshot of the next frame → <run>/shots/<name>.png, waits for it
  nxr.py stop <run>                 stop the host
  nxr.py diff <a.png> <b.png>       pixel comparison
"""
import argparse, os, shutil, signal, subprocess, sys, time
from pathlib import Path

TITLE = '010055D009F78000'
APP = Path('/Applications/Fire Emblem Three Houses.app/Contents')
RES = APP / 'Resources'
REAL_SAVE = Path.home() / 'Library/Application Support/nxnative' / TITLE / 'save'
WORK = Path.home() / 'games/FE3H-nxnative' / f'{TITLE}-work' / 'nxremix'
SEED = WORK / 'seed/save'
RUNS = WORK / 'runs'
FRAME_NS = 16_666_667   # one 60 Hz frame per present under DM_DETCLOCK


def run_dir(name): return RUNS / name


def guard(path: Path):
    """Refuse any write target inside the real nxnative data folder."""
    real = (Path.home() / 'Library/Application Support/nxnative').resolve()
    p = path.resolve()
    if p == real or real in p.parents:
        sys.exit(f'refusing to write under {real}')


def cmd_seed(a):
    if SEED.exists() and not a.force: sys.exit(f'{SEED} exists (--force to replace)')
    guard(SEED)
    if SEED.exists(): shutil.rmtree(SEED)
    SEED.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(REAL_SAVE, SEED, symlinks=True)
    print(f'seed save: {SEED}')


def cmd_start(a):
    d = run_dir(a.run); guard(d)
    if (d / 'pid').exists() and alive(int((d / 'pid').read_text())): sys.exit(f'{a.run} is running')
    shutil.rmtree(d, ignore_errors=True)
    for sub in ('temp', 'album', 'system', 'shots'): (d / sub).mkdir(parents=True)
    if a.new_save: (d / 'save').mkdir()
    else:
        if not SEED.is_dir(): sys.exit('no seed save: run `nxr.py seed` first')
        shutil.copytree(SEED, d / 'save', symlinks=True)
    (d / 'ctl').touch()
    env = dict(os.environ,
               DM_ROOT=str(d), DM_SAVE=str(d / 'save'), DM_TEMP=str(d / 'temp'), DM_ALBUM_DIR=str(d / 'album'),
               DM_SYSTEM_DIR=str(d / 'system'), DM_NVN_MISSING_KEYS=str(d / 'shader_missing.txt'),
               DM_ROMFS=str(RES / 'romfs.img'), DM_MSL_DIR=str(a.msl or RES / 'msl'), DM_FONT_DIR=str(RES / 'dm/font'),
               DM_NVN_SHMAP=str(RES / 'dm/shader_map.tsv'), DM_AOC_DIR=str(RES / 'aoc'), DM_PSO_BUNDLE=str(RES / 'pso'),
               DM_LANG='en-US', DM_AUDIO='0', DM_CTL=str(d / 'ctl'), DM_SAVE_SYNC='0',
               DM_NVN_TSV=str(d / 'frames.tsv'), DM_NVN_TSV_CALLS='0')
    env.pop('DM_SAVE_SYNC_CHOICE', None)
    if not a.wallclock: env.update(DM_DETCLOCK=str(FRAME_NS), DM_DETCLOCK_PACE='1')
    if a.window: env.update(DM_WINDOW='1', DM_FOCUS_KEEP='1')
    if a.keys: env['DM_KEYS'] = a.keys
    if a.shot: env['DM_NVN_SHOT'] = f'{a.shot}:{d}/shots/f%d.png'
    for kv in a.env: k, _, v = kv.partition('='); env[k] = v
    for k in ('DM_SAVE', 'DM_ROOT', 'DM_TEMP', 'DM_SYSTEM_DIR', 'DM_ALBUM_DIR'): guard(Path(env[k]))
    (d / 'env.txt').write_text(''.join(f'{k}={v}\n' for k, v in sorted(env.items()) if k.startswith('DM_')))
    log = open(d / 'log.txt', 'w')
    host = Path(a.host) if a.host else APP / 'MacOS/dmhost'   # another build of the host (an nxnative worktree), with the app's resources
    (d / 'host.txt').write_text(f'{host}\n')
    dm = Path(a.dm) if a.dm else RES / 'dm'   # another copy of the app's dm folder (patched game code)
    p = subprocess.Popen([str(host), str(dm)], cwd=d, env=env, stdout=log, stderr=subprocess.STDOUT,
                         start_new_session=True)
    (d / 'pid').write_text(str(p.pid))
    print(f'{a.run}: pid {p.pid}, log {d}/log.txt')


def alive(pid):
    try: os.kill(pid, 0); return True
    except OSError: return False


def cmd_ctl(a):
    with open(run_dir(a.run) / 'ctl', 'a') as f:
        for line in a.lines: f.write(line + '\n')


def cmd_shot(a):
    d = run_dir(a.run); out = d / 'shots' / f'{a.name}.png'
    out.unlink(missing_ok=True)
    with open(d / 'ctl', 'a') as f: f.write(f'shot {out}\n')
    for _ in range(300):
        if out.exists() and out.stat().st_size: time.sleep(0.3); print(out); return
        time.sleep(0.1)
    sys.exit('no screenshot after 30 s')


def cmd_step(a):
    """Presses (each followed by --wait seconds), then a screenshot and a small JPEG preview."""
    d = run_dir(a.run)
    for k in a.keys:
        with open(d / 'ctl', 'a') as f: f.write(k + '\n')
        time.sleep(a.wait)
    a.name = a.name or f'step{int(time.time())}'
    cmd_shot(a)
    png = d / 'shots' / f'{a.name}.png'
    subprocess.run(['sips', '-Z', str(a.size), str(png), '--out', str(png.with_suffix('.jpg')), '-s', 'format', 'jpeg'],
                   stdout=subprocess.DEVNULL, check=True)
    print(png.with_suffix('.jpg'))


def thumb(png: Path):
    """A 32x18 greyscale thumbnail of a screenshot (sips to BMP, parsed here: no Pillow needed)."""
    bmp = png.with_suffix('.thumb.bmp')
    subprocess.run(['sips', '-z', '18', '32', '-s', 'format', 'bmp', str(png), '--out', str(bmp)], stdout=subprocess.DEVNULL, check=True)
    b = bmp.read_bytes(); bmp.unlink()
    off, w, h, bpp = int.from_bytes(b[10:14], 'little'), int.from_bytes(b[18:22], 'little', signed=True), int.from_bytes(b[22:26], 'little', signed=True), int.from_bytes(b[28:30], 'little')
    step, row = bpp // 8, ((bpp // 8) * abs(w) + 3) & ~3
    return [sum(b[off + y * row + x * step:off + y * row + x * step + 3]) / 3 for y in range(abs(h)) for x in range(abs(w))]


def distance(a: Path, b: Path):
    ta, tb = thumb(a), thumb(b)
    return sum(abs(x - y) for x, y in zip(ta, tb)) / len(ta)


def cmd_waitfor(a):
    """Screenshot until the picture is within --thresh (mean grey difference of 32x18 thumbnails) of a reference."""
    d = run_dir(a.run); ref = Path(a.ref); t0 = time.time(); last_press = 0
    while time.time() - t0 < a.timeout:
        if a.press and time.time() - last_press >= a.every:
            with open(d / 'ctl', 'a') as f: f.write(a.press + '\n')
            last_press = time.time(); time.sleep(0.5)
        a.name = 'waitfor'; cmd_shot(argparse.Namespace(run=a.run, name='waitfor'))
        dist = distance(d / 'shots/waitfor.png', ref)
        if a.verbose: print(f'  {time.time() - t0:5.1f}s distance {dist:.1f}')
        if dist <= a.thresh: print(f'matched {ref.name} (distance {dist:.1f}) after {time.time() - t0:.1f}s'); return 0
        time.sleep(a.interval)
    print(f'no match for {ref.name} after {a.timeout}s (last distance {dist:.1f})'); return 1


def cmd_stop(a):
    d = run_dir(a.run)
    pid = int((d / 'pid').read_text())
    if alive(pid):
        os.killpg(pid, signal.SIGTERM)
        for _ in range(50):
            if not alive(pid): break
            time.sleep(0.1)
        else: os.killpg(pid, signal.SIGKILL)
    print(f'{a.run}: stopped')


def cmd_diff(a):
    from PIL import Image, ImageChops
    x, y = Image.open(a.a).convert('RGB'), Image.open(a.b).convert('RGB')
    if x.size != y.size: print(f'sizes differ: {x.size} {y.size}'); return 1
    diff = ImageChops.difference(x, y)
    px = sum(1 for p in diff.getdata() if p != (0, 0, 0))
    print(f'{px} of {x.size[0] * x.size[1]} pixels differ; bbox {diff.getbbox()}')
    if a.out and px: diff.point(lambda v: min(255, v * 8)).save(a.out)
    return 0 if px == 0 else 2


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest='cmd', required=True)
    s = sp.add_parser('seed'); s.add_argument('--force', action='store_true'); s.set_defaults(f=cmd_seed)
    s = sp.add_parser('start'); s.add_argument('run'); s.add_argument('--msl'); s.add_argument('--host'); s.add_argument('--dm'); s.add_argument('--keys'); s.add_argument('--shot')
    s.add_argument('--window', action='store_true'); s.add_argument('--wallclock', action='store_true'); s.add_argument('--new-save', action='store_true')
    s.add_argument('--env', action='append', default=[]); s.set_defaults(f=cmd_start)
    s = sp.add_parser('ctl'); s.add_argument('run'); s.add_argument('lines', nargs='+'); s.set_defaults(f=cmd_ctl)
    s = sp.add_parser('shot'); s.add_argument('run'); s.add_argument('name'); s.set_defaults(f=cmd_shot)
    s = sp.add_parser('step'); s.add_argument('run'); s.add_argument('keys', nargs='*'); s.add_argument('--wait', type=float, default=2)
    s.add_argument('--name'); s.add_argument('--size', type=int, default=480); s.set_defaults(f=cmd_step)
    s = sp.add_parser('waitfor'); s.add_argument('run'); s.add_argument('ref'); s.add_argument('--thresh', type=float, default=12)
    s.add_argument('--timeout', type=float, default=120); s.add_argument('--interval', type=float, default=1); s.add_argument('--press')
    s.add_argument('--every', type=float, default=4); s.add_argument('-v', '--verbose', action='store_true'); s.set_defaults(f=cmd_waitfor)
    s = sp.add_parser('stop'); s.add_argument('run'); s.set_defaults(f=cmd_stop)
    s = sp.add_parser('diff'); s.add_argument('a'); s.add_argument('b'); s.add_argument('--out'); s.set_defaults(f=cmd_diff)
    a = ap.parse_args()
    sys.exit(a.f(a) or 0)


if __name__ == '__main__':
    main()
