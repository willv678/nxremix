#!/usr/bin/env python3
"""bench: replay an NXRemix shader module offline, time it on the GPU, and sweep its parameters. No game is started.

    python3 tools/metal_replay/bench.py list
    python3 tools/metal_replay/bench.py params composite
    python3 tools/metal_replay/bench.py run   sun_post [--recipe fire-emblem-three-houses --set phase4]
    python3 tools/metal_replay/bench.py sweep composite --set phase5 --param ssr_strength=0,1,2 --param haze_start=1500,4500
    python3 tools/metal_replay/bench.py sweep gtao --param gtao_radius=0.06,0.12,0.2 --size 4k --tex 0=frame.exr

Each harness (harnesses.json) is one module, or a few, with a small fragment shader around them and default synthetic
inputs. `run` draws it at 1440p, 1800p and 4K and prints the GPU time of the pass at each. `sweep` does the same for one
variant per parameter value (one parameter at a time around the base values; --cross for every combination) and writes
a comparison grid: <out>/index.html, <out>/sheet_<size>.png, <out>/result.json, beside the variants' PNGs.

A parameter is a module #define by its full name (NXR_SUN_HAZE_START), by its name without NXR_ (sun_haze_start), by any
unambiguous tail of it (haze_start), or by a harness alias (sun_mult). `params` lists them with their values.
--recipe / --set start from a recipe's values for the patches of that set instead of the modules' defaults. The recipe
is only read. --define NAME=VALUE sets anything else.

Inputs: --tex SLOT=path[,srgb][,depth][,mips] or SLOT=synth:KIND replaces a default input (see replay.m).

--input-png FRAME.png (harnesses agx_hdr and sun_post) runs on a captured frame instead of the test card:
    bench.py sweep agx_hdr  --input-png <work>/captures/phase1/C1_4k_agx.png --param exposure=0.6,0.78,1.0 --size 4k
    bench.py sweep sun_post --input-png <frame> --set phase4 --param bloom_threshold=0.5,0.9 --input-depth plane
The frame is a finished 8-bit picture, so it is first taken back to scene-linear HDR by inverting AgX per channel
(--input-curve agx, the default: exact on greys, approximate in hue) with the look the frame was made with: the
recipe's agx_hdr values, or --input-look EXPOSURE/SLOPE/POWER. For a stock capture (the game's own curve) use
--input-curve linear: the sRGB-decoded picture is taken as the HDR, a look preview only. A capture has no depth:
--input-depth none (default: sun_post's haze and shafts are off, as with the host's stand-in), `plane` (a ground
plane and sky as the synthetic camera sees them: rough), or a depth image. The frame is only read. Its HUD goes
through the shader too (in the game the UI is drawn after the composite).

A frame that came from the game makes the outputs game-derived: the output folder is never inside the repository
(default ~/Library/Caches/nxremix/replay/<harness>), and never the capture's own folder.
--json prints the result (list, params, run, sweep) as JSON for another program; the studio uses the same data.

The native tool is built on first use (tools/metal_replay/build.sh, about 2 s). GPU time is
MTLCommandBuffer GPUEndTime - GPUStartTime of the one pass; each (variant, size) runs a few frames inside a wall-clock
budget (--budget-ms, default 400), so a sweep stays short next to a running game. Another GPU job inflates the
times: compare the minimum, and trust differences between variants more than absolute values.
"""
import argparse, html, itertools, json, os, re, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
import tunables                                                    # noqa: E402

SIZES = ('1440p', '1800p', '4k')
NAMED = {'720p': (1280, 720), '1080p': (1920, 1080), '1440p': (2560, 1440), '1800p': (3200, 1800), '4k': (3840, 2160)}


class BenchError(Exception):
    pass


def manifest():
    return json.loads((HERE / 'harnesses.json').read_text())['harnesses']


def harness(name):
    m = manifest()
    if name not in m: raise BenchError(f'no harness `{name}` (have: {", ".join(m)})')
    return m[name]


def binary(build_dir=None, rebuild=False) -> Path:
    """The native tool, built when it is missing or older than its source."""
    d = Path(build_dir or os.environ.get('NXREMIX_REPLAY_BUILD') or HERE / 'build')
    exe, src = d / 'metal_replay', HERE / 'replay.m'
    if rebuild or not exe.is_file() or exe.stat().st_mtime < src.stat().st_mtime:
        if sys.platform != 'darwin': raise BenchError('metal_replay needs macOS (Metal)')
        if (REPO.parent / 'bundle.json').is_file() or subprocess.run(['/usr/bin/xcode-select', '-p'], capture_output=True).returncode:      # asking for a compiler that is not there opens macOS's install window
            raise BenchError('metal_replay is built with Xcode, which is not on this Mac')
        r = subprocess.run(['/bin/sh', str(HERE / 'build.sh'), str(d)], capture_output=True, text=True)
        if r.returncode != 0 or not exe.is_file(): raise BenchError('metal_replay did not build:\n' + (r.stderr or r.stdout)[-2000:])
    return exe


def check_out(out) -> Path:
    out = Path(out).expanduser().resolve()
    if out == REPO or REPO in out.parents: raise BenchError(f'refusing to write inside the repository: {out}')
    return out


def default_out(name) -> Path:
    return Path(os.environ.get('NXREMIX_REPLAY_OUT') or Path.home() / 'Library/Caches/nxremix/replay') / name


def known_defines(h) -> dict:
    """{define name: {default, kind, value, comment, module}} of a harness's modules and of the harness file itself."""
    out = {}
    for m in h['modules']:
        for d in tunables.module_defines(REPO / m): out.setdefault(d['name'], {**d, 'module': Path(m).name})
    for d in tunables.module_defines(HERE / h['shader']): out.setdefault(d['name'], {**d, 'module': 'harness'})
    return out


def resolve_param(h, name) -> str:
    """A parameter as the user wrote it -> the define's name."""
    known, alias = known_defines(h), h.get('aliases', {})
    if name in known: return name
    if name.lower() in alias: return alias[name.lower()]
    up = name.upper()
    for cand in (up, 'NXR_' + up):
        if cand in known: return cand
    tails = [k for k in known if k.endswith('_' + up)]
    if len(tails) == 1: return tails[0]
    if re.fullmatch(r'(NXR|REPLAY)_[A-Z0-9_]+', name): return name          # a define the module reads without declaring a default
    raise BenchError(f'parameter `{name}`: ' + (f'ambiguous, one of {", ".join(sorted(tails))}' if tails else 'not a define of this harness (bench.py params <harness>)'))


def recipe_defines(h, game, shader_set=None, recipes=None) -> dict:
    """The defines a recipe gives this harness's modules: the patches of `shader_set` (default: the last set in game.json)
    whose patcher the harness lists. The recipe is only read."""
    d = Path(recipes or REPO / 'recipes') / game
    if not (d / 'game.json').is_file(): raise BenchError(f'no recipe `{game}` in {d.parent}')
    cfg = json.loads((d / 'game.json').read_text())
    sets = cfg['shaders']['sets']
    shader_set = shader_set or list(sets)[-1]
    if shader_set not in sets: raise BenchError(f'no shader set `{shader_set}` in {game} (have: {", ".join(sets)})')
    patches = {p['id']: p for p in json.loads((d / cfg['shaders']['patches']).read_text())['patches']}
    out = {}
    for pid in sets[shader_set]:
        p = patches.get(pid, {})
        if p.get('patcher') in h.get('patchers', []): out.update(tunables.patch_defines(p))
    out.pop('NXR_POM_VIEWPORT', None)                                         # the harness sets it from the target size
    return out


def split_values(text) -> list:
    """`0.1,float2(0.2, 0.4),3` -> its values: commas inside parentheses do not split."""
    out, depth, cur = [], 0, ''
    for c in text:
        if c == ',' and depth == 0: out.append(cur.strip()); cur = ''; continue
        depth += c == '('; depth -= c == ')'; cur += c
    out.append(cur.strip())
    return [v for v in out if v]


def variant_name(pairs) -> str:
    def short(k): return re.sub(r'^(NXR|REPLAY)_', '', k).lower()
    return re.sub(r'[^A-Za-z0-9_.+-]+', '-', '+'.join(f'{short(k)}-{v}' for k, v in pairs)).strip('-')[:80] or 'base'


def capture_inputs(h, name, path, curve='agx', look=None, depth='none') -> tuple:
    """--input-png for a harness -> ({slot: spec}, a note of what was assumed). look: (exposure, slope, power) of the frame."""
    cap = h.get('capture')
    if not cap: raise BenchError(f'`{name}` does not take a captured frame (--input-png works with: {", ".join(n for n, x in manifest().items() if x.get("capture"))})')
    f = Path(path).expanduser()
    if not f.is_file(): raise BenchError(f'no such frame: {f}')
    if f.suffix.lower() != '.png': raise BenchError(f'--input-png takes a PNG, got {f.name}')
    if curve not in ('agx', 'linear'): raise BenchError('--input-curve agx|linear')
    if curve == 'agx':
        try: e, s, p = (float(x) for x in look)
        except (TypeError, ValueError): raise BenchError('--input-look EXPOSURE/SLOPE/POWER')
        if min(e, s, p) <= 0: raise BenchError('--input-look: positive numbers')
        look = [e, s, p]
        opt, how = f'agxinv={e:g}/{s:g}/{p:g}', f'AgX inverted with exposure {e:g}, slope {s:g}, power {p:g}'
    else: opt, how = 'srgb', 'sRGB-decoded and taken as HDR (no curve inverted)'
    tex = {slot: f'{f},{opt}' for slot in cap['scene']}
    if cap.get('depth'):
        if depth == 'none': tex[cap['depth']] = 'synth:standin_depth'; how += '; no depth (haze and shafts off)'
        elif depth == 'plane': tex[cap['depth']] = 'synth:depth_plane'; how += '; depth: a ground plane and sky (rough)'
        else:
            d = Path(depth).expanduser()
            if not d.is_file(): raise BenchError(f'--input-depth none, plane or a depth image; no such file: {d}')
            tex[cap['depth']] = f'{d},depth'; how += f'; depth from {d.name}'
    return tex, {'png': str(f), 'curve': curve, 'look': look if curve == 'agx' else None, 'depth': depth, 'how': how}


def frame_look(base: dict, h) -> tuple:
    """The AgX look a captured frame is assumed to have: the base defines (the recipe's), else the module's defaults."""
    known = known_defines(h)
    return tuple(float(base.get(k, known.get(k, {}).get('default', d))) for k, d in (('NXR_AGX_EXPOSURE', 0.53), ('NXR_AGX_SLOPE', 1.0), ('NXR_AGX_POWER', 1.10)))


def replay(name, defines=None, variants=None, sizes=SIZES, out_dir=None, tex=None, frames=6, warmup=1, budget_ms=400,
           draws=1, exposure=1.0, extra=(), png=True, build_dir=None, timeout=120, capture=None) -> dict:
    """Runs a harness. variants: [(name, {define: value})] (default: one, `base`). -> the native tool's JSON, with
    `harness`, `out` and `wall_s` added. Raises BenchError with the compiler's message when a shader does not compile."""
    h = harness(name)
    cmd = [str(binary(build_dir)), 'run', '--json', '--shader', str(HERE / h['shader'])]
    for m in h['modules']: cmd += ['--module', str(REPO / m)]
    base = {**h.get('defines', {}), **(defines or {})}
    for k, v in sorted(base.items()): cmd += ['--define', f'{k}={v}']
    for vn, vd in variants or []:
        if ';' in vn or any(';' in str(x) for kv in vd.items() for x in kv): raise BenchError('`;` cannot be used in a variant')
        cmd += ['--variant', ';'.join([vn] + [f'{k}={v}' for k, v in vd.items()])]
    for s in sizes: cmd += ['--size', s]
    cap_tex, cap_info = capture_inputs(h, name, **capture) if capture else ({}, None)
    texes = {**h.get('tex', {}), **cap_tex, **{str(k): v for k, v in (tex or {}).items()}}
    for slot, spec in sorted(texes.items(), key=lambda kv: int(kv[0])): cmd += ['--tex', f'{slot}={spec}']
    cmd += ['--geometry', h.get('geometry', 'fullscreen'), '--frames', str(frames), '--warmup', str(warmup), '--budget-ms', str(budget_ms),
            '--draws', str(draws), '--exposure', str(exposure), *extra]
    out = None
    if png:
        out = check_out(out_dir or default_out(name))
        if capture:
            src = Path(capture['path']).expanduser().resolve().parent
            if out == src or src in out.parents: raise BenchError(f'refusing to write into the capture\'s folder: {out}')
        out.mkdir(parents=True, exist_ok=True)
        cmd += ['--out', str(out / name)]
    t0 = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0: raise BenchError(r.stderr.strip() or f'metal_replay exited with {r.returncode}')
    res = json.loads(r.stdout)
    res.update(harness=name, out=str(out) if out else None, wall_s=round(time.time() - t0, 3), base_defines=base, input=cap_info)
    return res


def table(res) -> str:
    sizes = list(dict.fromkeys((r['width'], r['height']) for r in res['results']))
    names = list(dict.fromkeys(r['variant'] for r in res['results']))
    by = {(r['variant'], r['width'], r['height']): r for r in res['results']}
    wn = max(len('variant'), *(len(n) for n in names))
    lines = [f'{res["harness"]} on {res["device"]}: GPU ms of the pass, min (median) over {res["results"][0]["frames"]} frame(s)',
             f'{"variant":<{wn}}  ' + '  '.join(f'{f"{w}x{h}":>16}' for w, h in sizes)]
    for n in names:
        cells = []
        for w, h in sizes:
            g = by[(n, w, h)]['gpu_ms']; cells.append(f'{g["min"]:7.3f} ({g["median"]:6.3f})')
        lines.append(f'{n:<{wn}}  ' + '  '.join(f'{c:>16}' for c in cells))
    return '\n'.join(lines)


def write_grid(res, out: Path, title) -> Path:
    """index.html (the variants side by side at each size, and the timing table) and one sheet PNG per size."""
    sizes = list(dict.fromkeys((r['width'], r['height']) for r in res['results']))
    names = list(dict.fromkeys(r['variant'] for r in res['results']))
    by = {(r['variant'], r['width'], r['height']): r for r in res['results']}
    exe = binary()
    for w, h in sizes:
        items = [f'{n}  {by[(n, w, h)]["gpu_ms"]["min"]:.2f} ms={by[(n, w, h)]["png"]}' for n in names if by[(n, w, h)].get('png')]
        if items:
            subprocess.run([str(exe), 'sheet', str(out / f'sheet_{w}x{h}.png'), '--cols', str(min(len(items), 3)), *items], capture_output=True, check=True)
    e = html.escape
    rows = ''.join('<tr><th>' + e(n) + '</th>' + ''.join(f'<td>{by[(n, w, h)]["gpu_ms"]["min"]:.3f}<small> / {by[(n, w, h)]["gpu_ms"]["median"]:.3f}</small></td>' for w, h in sizes) + '</tr>' for n in names)
    grids = ''.join(f'<h2>{w}x{h}</h2><div class="g">' + ''.join(
        f'<figure><a href="{e(Path(by[(n, w, h)]["png"]).name)}"><img loading="lazy" src="{e(Path(by[(n, w, h)]["png"]).name)}"></a>'
        f'<figcaption>{e(n)} <b>{by[(n, w, h)]["gpu_ms"]["min"]:.2f} ms</b></figcaption></figure>' for n in names if by[(n, w, h)].get('png')) + '</div>' for w, h in sizes)
    page = f'''<!doctype html><meta charset="utf-8"><title>{e(title)}</title>
<style>body{{background:#0e1014;color:#d8dde6;font:14px/1.45 -apple-system,system-ui,sans-serif;margin:24px}}h1{{font-size:18px}}h2{{font-size:14px;color:#8b95a7;margin:28px 0 8px}}
table{{border-collapse:collapse}}td,th{{padding:4px 12px;border-bottom:1px solid #232833;text-align:right;font-variant-numeric:tabular-nums}}th{{text-align:left;font-weight:500}}small{{color:#6b7486}}
.g{{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:10px}}figure{{margin:0;background:#161a21;border-radius:6px;overflow:hidden}}img{{width:100%;display:block}}
figcaption{{padding:6px 10px;font:12px ui-monospace,Menlo,monospace}}b{{color:#7fd1a8;float:right}}</style>
<h1>{e(title)}</h1><p>{e(res["device"])}. GPU ms of the one pass: min / median. Base defines: <code>{e(json.dumps(res.get("base_defines", {})))}</code></p>
<table><tr><th>variant</th>{''.join(f"<th>{w}x{h}</th>" for w, h in sizes)}</tr>{rows}</table>{grids}
'''
    (out / 'index.html').write_text(page)
    (out / 'result.json').write_text(json.dumps(res, indent=1, sort_keys=True) + '\n')
    return out / 'index.html'


def same_value(a, b) -> bool:
    if a is None: return False
    try: return float(a) == float(b)
    except (TypeError, ValueError): return str(a).replace(' ', '') == str(b).replace(' ', '')


def sweep_variants(h, params, base, cross=False) -> list:
    """params: [(define, [values])] -> [(variant name, {define: value})], the base first."""
    if cross:
        combos = [list(zip([k for k, _ in params], vals)) for vals in itertools.product(*[v for _, v in params])]
    else:
        combos = [[(k, v)] for k, vals in params for v in vals]
    out, seen, known = [('base', {})], {'base'}, known_defines(h)
    for pairs in combos:
        if all(same_value(base.get(k, known.get(k, {}).get('default')), v) for k, v in pairs): continue        # the base itself
        n = variant_name(pairs)
        if n not in seen: seen.add(n); out.append((n, dict(pairs)))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest='cmd', required=True)
    sp.add_parser('list').add_argument('--json', action='store_true')
    sp.add_parser('build')
    p = sp.add_parser('params'); p.add_argument('harness'); p.add_argument('--recipe'); p.add_argument('--set', dest='shader_set'); p.add_argument('--json', action='store_true')
    for name in ('run', 'sweep'):
        p = sp.add_parser(name); p.add_argument('harness')
        p.add_argument('--recipe', help='start from this recipe\'s defines (a folder name under recipes/)'); p.add_argument('--set', dest='shader_set', help='the recipe\'s shader set (default: its last)')
        p.add_argument('--define', action='append', default=[], metavar='NAME=VALUE'); p.add_argument('--size', action='append', default=[])
        p.add_argument('--tex', action='append', default=[], metavar='SLOT=SPEC'); p.add_argument('--out'); p.add_argument('--frames', type=int, default=6)
        p.add_argument('--budget-ms', type=int, default=400); p.add_argument('--draws', type=int, default=1); p.add_argument('--exposure', type=float, default=1.0)
        p.add_argument('--no-png', action='store_true'); p.add_argument('--json', action='store_true', help='print the result as JSON')
        p.add_argument('--input-png', metavar='FRAME', help='a captured frame as the scene (agx_hdr, sun_post); only read')
        p.add_argument('--input-curve', choices=('agx', 'linear'), default='agx'); p.add_argument('--input-look', metavar='E/S/P', help='the frame\'s AgX exposure/slope/power (default: the recipe\'s)')
        p.add_argument('--input-depth', default='none', metavar='none|plane|FILE')
        if name == 'sweep':
            p.add_argument('--param', action='append', default=[], metavar='NAME=V1,V2,...', required=True)
            p.add_argument('--cross', action='store_true', help='every combination of the parameters\' values instead of one parameter at a time')
            p.add_argument('--open', action='store_true', help='open the grid page when done')
    a = ap.parse_args(argv)
    try:
        if a.cmd == 'list':
            if a.json: print(json.dumps({n: {'what': h['what'], 'modules': h['modules'], 'patchers': h.get('patchers', []), 'capture': bool(h.get('capture')),
                                             'geometry': h.get('geometry', 'fullscreen'), 'tex': h.get('tex', {})} for n, h in manifest().items()}, indent=1))
            else:
                for n, h in manifest().items(): print(f'{n:<13} {h["what"]}' + ('   [--input-png]' if h.get('capture') else ''))
            return 0
        if a.cmd == 'build':
            print(binary(rebuild=True)); return 0
        h = harness(a.harness)
        only = sorted(p.parent.name for p in (REPO / 'recipes').glob('*/game.json') if a.shader_set in json.loads(p.read_text()).get('shaders', {}).get('sets', {}))   # the recipes that have it
        wants_look = bool(getattr(a, 'input_png', None)) and a.input_curve == 'agx' and not a.input_look and len(only) == 1      # the frame's look is the recipe's
        if a.recipe is None and (a.shader_set or wants_look): a.recipe = only[0] if only else None
        base = recipe_defines(h, a.recipe, a.shader_set) if a.recipe else {}
        if a.cmd == 'params':
            eff = {**h.get('defines', {}), **base}
            alias = {v: k for k, v in h.get('aliases', {}).items()}
            if a.json:
                print(json.dumps([{'define': k, 'value': eff.get(k, d['default']), 'default': d['default'], 'set': k in eff, 'module': d['module'], 'alias': alias.get(k),
                                   'kind': d['kind'], 'comment': d['comment']} for k, d in known_defines(h).items()], indent=1))
                return 0
            for k, d in known_defines(h).items():
                print(f'{k:<28} {eff.get(k, d["default"]):<22} {"*" if k in eff else " "} {d["module"]:<22} {("[" + alias[k] + "] ") if k in alias else ""}{d["comment"]}')
            print('\n* = set by the harness or the recipe; the rest are the module\'s defaults')
            return 0
        capture = None
        if getattr(a, 'input_png', None):
            look = a.input_look.split('/') if a.input_look else frame_look({**h.get('defines', {}), **base}, h)      # before --define: what the frame was made with
            capture = dict(path=a.input_png, curve=a.input_curve, look=look, depth=a.input_depth)
        for kv in a.define:
            k, sep, v = kv.partition('=')
            if not sep: raise BenchError(f'--define {kv}: use NAME=VALUE')
            base[resolve_param(h, k)] = v
        tex = {}
        for kv in a.tex:
            k, sep, v = kv.partition('=')
            if not sep or not k.isdigit(): raise BenchError(f'--tex {kv}: use SLOT=SPEC')
            tex[k] = v
        variants = None
        if a.cmd == 'sweep':
            params = []
            for kv in a.param:
                k, sep, v = kv.partition('=')
                if not sep: raise BenchError(f'--param {kv}: use NAME=V1,V2,...')
                params.append((resolve_param(h, k), split_values(v)))
            variants = sweep_variants(h, params, {**h.get('defines', {}), **base}, a.cross)
        res = replay(a.harness, base, variants, a.size or SIZES, a.out, tex, a.frames, 1, a.budget_ms, a.draws, a.exposure, png=not a.no_png, capture=capture)
        page = None
        if a.cmd == 'sweep' and res['out']:
            page = write_grid(res, Path(res['out']), f'{a.harness}: ' + ', '.join(a.param))
        if a.json: print(json.dumps(res, indent=1, sort_keys=True))
        else:
            print(table(res))
            if res.get('input'): print(f'input: {Path(res["input"]["png"]).name}, {res["input"]["how"]}')
            if res['out']: print(f'\n{res["wall_s"]} s. Output: {page or res["out"]}')
        if page and getattr(a, 'open', False): subprocess.run(['open', str(page)])
        return 0
    except BenchError as e:
        print(f'bench: {e}', file=sys.stderr); return 1


if __name__ == '__main__':
    sys.exit(main())
