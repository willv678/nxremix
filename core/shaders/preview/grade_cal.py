#!/usr/bin/env python3
"""Run core/shaders/adaptive_grade.metal over a recipe's captured frames (core/shaders/preview/grade_cal.m does the work).

    python3 core/shaders/preview/grade_cal.py --scenes recipes/<game>/grade_cal_scenes.json --work <game work folder> \\
        [--out /tmp/nxr_grade_cal] [--only NAME]... [--define NAME=VALUE]... [--time N] [--force e,i,s,d] [--arg key=value]... [--tag TAG]

Builds the harness into <out>/bin, runs it once per scene with the recipe's HUD boxes, and writes per scene
<out>/<name>[_<tag>]_strip.png (before | after at half size), _crop.png (1:1) and _after.png, then <out>/summary[_<tag>].json
and a table on stdout: the key and sky share, the weights the shader chose, tone statistics before and after, and the gates
(clip_pct == 0, crush_pct < 0.4). Exit status 1 when a scene fails a gate.

Nothing is launched: the frames are read where they are. <out> must be outside the repository (frames are game-derived).
Standard library only.
"""
import argparse, json, math, subprocess, sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SHADERS = REPO / 'core/shaders'
GATES = {'clip_pct': ('==', 0.0), 'crush_pct': ('<', 0.4)}


def build(out):
    exe = out / 'bin/grade_cal'; exe.parent.mkdir(parents=True, exist_ok=True)
    src = SHADERS / 'preview/grade_cal.m'
    if not exe.exists() or exe.stat().st_mtime < src.stat().st_mtime:
        subprocess.run(['clang', '-O1', '-fobjc-arc', '-o', str(exe), str(src), '-framework', 'Metal', '-framework', 'Foundation',
                        '-framework', 'ImageIO', '-framework', 'CoreGraphics'], check=True)
    return exe


def boxes(mask_file, scene, size=(3840, 2160)):
    """A UI mask scene's boxes as pixel rectangles (x, y, w, h), rounded outward as core/critic/compare.py does."""
    doc = json.loads(Path(mask_file).read_text()); sc = doc['scenes'][scene]
    w, h = size
    if sc.get('units', doc.get('units', 'norm')) == 'px':
        ref = sc.get('ref_size', doc.get('ref_size', [w, h])); sx, sy = w / ref[0], h / ref[1]
    else: sx, sy = w, h
    out = []
    for b in sc.get('boxes', []):
        x0, y0 = math.floor(b['x'] * sx + 1e-9), math.floor(b['y'] * sy + 1e-9)
        x1, y1 = math.ceil((b['x'] + b['w']) * sx - 1e-9), math.ceil((b['y'] + b['h']) * sy - 1e-9)
        out.append((x0, y0, x1 - x0, y1 - y0))
    return out


def png_size(path):
    with open(path, 'rb') as f: head = f.read(24)
    return int.from_bytes(head[16:20], 'big'), int.from_bytes(head[20:24], 'big')


def run_scene(exe, spec, sc, work, out, defines=(), time=0, force=None, tag='', extra=()):
    frame = Path(work) / sc['frame']
    if not frame.exists(): return {'name': sc['name'], 'missing': str(frame)}
    prefix = out / (sc['name'] + (f'_{tag}' if tag else ''))
    cmd = [str(exe), str(SHADERS / 'adaptive_grade.metal'), str(SHADERS / 'agx_hdr.metal'), str(SHADERS / 'bloom_bright.metal'), str(frame), str(prefix)]
    for k, v in {**spec.get('agx', {}), **spec.get('defines', {}), **dict(d.split('=', 1) for d in defines)}.items(): cmd.append(f'define={k}={v}')
    if sc.get('bloom', True) is False: cmd.append('bloom=0')
    else: cmd.append(f'base_bloom={sc.get("base_bloom", 0.5)}')
    if 'crop' in sc: cmd.append(f'crop={sc["crop"][0]},{sc["crop"][1]}')
    m = spec.get('mask')
    if m:
        for b in boxes(Path(spec['_dir']) / m['file'], m['scene'], png_size(frame)): cmd.append('mask=%d,%d,%d,%d' % b)
    if time: cmd.append(f'time={time}')
    if force: cmd.append(f'force={force}')
    cmd += list(extra)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode: return {'name': sc['name'], 'error': (r.stderr or r.stdout)[-800:]}
    res = json.loads(r.stdout); res.update(name=sc['name'], expect=sc.get('expect', ''), set=sc.get('set', ''), strip=f'{prefix}_strip.png', crop=f'{prefix}_crop.png')
    a = res['after']
    res['gates'] = {k: (a[k] == lim if op == '==' else a[k] < lim) for k, (op, lim) in GATES.items()}
    return res


def table(results):
    rows = [f'{"scene":12} {"key":>6} {"sky":>5} | {"ext":>5} {"int":>5} {"shd":>5} {"dark":>5} | '
            f'{"p01":>7} {"p05":>7} {"p50":>9} {"p95":>9} | {"clip %":>15} {"crush %":>15} | gates']
    for r in results:
        if 'after' not in r: rows.append(f'{r["name"]:12} {r.get("missing") or r.get("error")}'); continue
        m, w, b, a = r['measured'], r['weights'], r['before'], r['after']
        rows.append(f'{r["name"]:12} {m["key"]:6.2f} {m["sky"]:5.2f} | {w["exterior"]:5.2f} {w["interior"]:5.2f} {w["shaded"]:5.2f} {w["dark"]:5.2f} | '
                    + ' '.join(f'{b[k]:3d}>{a[k]:<3d}' if k in ('p01', 'p05') else f'{b[k]:4d}>{a[k]:<4d}' for k in ('p01', 'p05', 'p50', 'p95'))
                    + f' | {b["clip_pct"]:6.3f} >{a["clip_pct"]:7.4f} {b["crush_pct"]:6.3f} >{a["crush_pct"]:7.4f} | ' + ('pass' if all(r['gates'].values()) else 'FAIL'))
    return '\n'.join(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--scenes', required=True); ap.add_argument('--work', required=True); ap.add_argument('--out', default='/tmp/nxr_grade_cal')
    ap.add_argument('--only', action='append'); ap.add_argument('--define', action='append', default=[]); ap.add_argument('--time', type=int, default=0)
    ap.add_argument('--force'); ap.add_argument('--tag', default=''); ap.add_argument('--arg', action='append', default=[], help='key=value passed to the harness as is (key=, sky=, relay=0, far=)')
    a = ap.parse_args()
    out = Path(a.out).expanduser().resolve()
    if out == REPO or REPO in out.parents: raise SystemExit(f'{out} is inside the repository: graded frames are game-derived and stay outside git')
    out.mkdir(parents=True, exist_ok=True)
    spec = json.loads(Path(a.scenes).read_text()); spec['_dir'] = str(Path(a.scenes).resolve().parent)
    exe = build(out)
    results = [run_scene(exe, spec, sc, Path(a.work).expanduser(), out, a.define, a.time, a.force, a.tag, a.arg) for sc in spec['scenes'] if not a.only or sc['name'] in a.only]
    print(table(results))
    for r in results:
        if 'gpu_ms' in r:
            g = r['gpu_ms']
            print(f'{r["name"]:12} GPU {g["device"]}, {g["loops"]} loops: tonemap alone {g["fastest"]["tonemap_alone"]:.3f} ms; module +{g["fastest"]["module"]:.3f} ms fastest, +{g["median"]["module"]:.3f} median; '
                  f'with bloom taps +{g["fastest"]["module_and_bloom"]:.3f} fastest, +{g["median"]["module_and_bloom"]:.3f} median')
    summary = out / f'summary{"_" + a.tag if a.tag else ""}.json'
    summary.write_text(json.dumps({'defines': a.define, 'force': a.force, 'scenes': results}, indent=1))
    print(f'written: {summary} and the strips beside it')
    return 0 if all('after' in r and all(r['gates'].values()) for r in results) else 1


if __name__ == '__main__':
    sys.exit(main())
