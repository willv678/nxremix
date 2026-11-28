#!/usr/bin/env python3
"""Patchers for core/shaders/env_water_p6.metal: the engine's river / pond water.

    water_surface   the water surface's G-buffer shader (KTGL SRIVER): analytic ripples added to the normal the
                    shader builds from its one normal map sample, and the gloss lowered by what the pixel filtered out
    water_light     the water's deferred lighting pass with refraction (KTGL PBDS-...Rr): Schlick Fresnel on the
                    probe reflection, absorption per channel, a soft shore edge and a GGX sun glitter

Both find their hooks by structure and only add lines. Importing this module registers them in
patchers.PATCHERS; nothing else in the repository names them yet (see docs/water_handoff.md).

Hooks of water_surface, in the translator's form:
    float2 s = <normal map>.sample(.., uv).yw;           one top-level sample
    float a = fma(s.c, 2.0, <vertex normal>.x|z);        the map's channel, doubled, on the vertex normal's x or z
    float b = a + (-1.0);                                the stock normal's x / z before it is normalized
Right after the later of the two `b`, both are replaced by nxr_water_ripple(); the gloss channel of colour
output 1 goes through nxr_water_gloss() before the body returns.

Hooks of water_light:
    the sun's N.L chain and the half-vector terms (env_light.find_sun_terms) give the world normal and view vector;
    N.V, its clamp and (1 - N.V)^5 as exp2(5 log2 |1 - N.V|); every top-level `fma(<that>, .., ..)` is a reflection
    weight and goes through nxr_water_fresnel();
    the refraction map's sample sits in a top-level branch that ends by assigning the three mixed channels
    (fma(refr.c - lit.c, extinction, lit.c)); extinction is min(exp2(e), 1) with e = -thickness / transparency.
    After the branch, where the three values are copied out, they are replaced by nxr_water_body(); the specular
    the game adds to each afterwards is found from those additions.

Command line: apply the recipe's water patches to a game's library and compile the result, warnings included.

  python3 -m core.shader_patcher.water --title <id> --extract <build>/extract/<version> --library <b-chain(.img)> \\
      --roles recipes/<game>/shader_roles.json [--patches recipes/<game>/water_p6_patches.json] [--base <dir>] [--out <dir>]

--base: a folder of already patched `<key>_b.metal` (a set's src/), so the water patches are checked on top of the
set the recipe ships. --out must be outside the repository (patched MSL is game-derived).
"""
import argparse, json, re, subprocess, sys, tempfile
from pathlib import Path

if __package__ in (None, ''): sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.shader_patcher import patchers                                # noqa: E402
from core.shader_patcher.env_light import _decls, _fetch, _row, find_sun_terms   # noqa: E402
from core.shader_patcher.msl import Msl, PatchError, SET                # noqa: E402

MODULE = 'env_water_p6.metal'
TOP = '    '


def _find(d, *exprs, top=True):
    """The variable declared with one of these exact expressions (top level only by default), or None."""
    for v, (_, ind, _, e) in d.items():
        if e in exprs and (not top or ind == TOP): return v
    return None


def _used_between(msl, var, first, last):
    return any(re.search(rf'\b{var}\b', msl.lines[i]) for i in range(first + 1, last + 1))


# ---- surface --------------------------------------------------------------------------------
def water_surface(msl, normal=None, gloss_channel='z', defines=None, **_):
    """normal: the argument-buffer member of the water's normal map. gloss_channel: the gloss in colour output 1."""
    if 1 not in msl.outputs: raise PatchError('no colour output 1: not a G-buffer shader')
    if not normal or normal not in msl.members: raise PatchError('no water normal map')
    ss = [s for s in msl.samples(normal) if s.ind == TOP and s.type == 'float2']
    if len(ss) != 1: raise PatchError('not exactly one top-level two-channel sample of the water normal map')
    s = ss[0]
    d = _decls(msl)
    axis = {}
    for i in range(2):
        comp = _find(d, f'{s.var}.{"xy"[i]}')
        if not comp: raise PatchError('the normal map sample is not split into scalars')
        for v, (line, ind, _, e) in d.items():
            m = re.fullmatch(rf'fma\({comp}, 2\.0, (_\d+)\)', e)
            if not m or ind != TOP or m[1] not in d: continue
            base = re.fullmatch(r'in\.(m_\d+)\.([xz])', d[m[1]][3])
            biased = _find(d, f'{v} + (-1.0)')
            if base and biased: axis[base[2]] = (biased, comp, d[biased][0])
    if set(axis) != {'x', 'z'}: raise PatchError('the normal map is not added to the vertex normal\'s x and z')
    (bx, cx, lx), (bz, cz, lz) = axis['x'], axis['z']
    hook = max(lx, lz)
    first, early = (lx, bx) if lx < lz else (lz, bz)
    if _used_between(msl, early, first, hook): raise PatchError('the normal is used before both of its components exist')
    cm = re.match(r'select\((_\d+), ', s.coord)
    uvn = cm[1] if cm else s.coord
    pure = msl.pure_expr(uvn) or ''
    im = re.fullmatch(r'\(*float2\(\(?in\.(m_\d+)\.z\)?, \(?in\.\1\.w\)?\)+', pure)
    uvs = f'in.{im[1]}.xy' if im else f'(float2(-{uvn}.y, {uvn}.x) * 1.37)'     # no second set: layer B on the first, turned a quarter
    out1 = f'out.{msl.outputs[1][1]}.{gloss_channel}'
    if not any(re.match(rf'^\s*{re.escape(out1)} = ', l) for _, l in msl.body()): raise PatchError(f'no write of {out1}')
    msl.add_module('env_water_p6', patchers.module_text(MODULE, defines))
    msl.insert_after(hook, [
        f'{TOP}nxr_water_rip nxr_wr = nxr_water_ripple({uvn}, {uvs}, float2({bx}, {bz}), float2({cx}, {cz}) * 2.0 - 1.0);',
        f'{TOP}{bx} = nxr_wr.xz.x;', f'{TOP}{bz} = nxr_wr.xz.y;'])
    msl.insert_before_return([f'{TOP}{out1} = nxr_water_gloss({out1}, nxr_wr.lost);'])
    return {'ripple': True, 'second_uv': bool(im)}


# ---- lighting -------------------------------------------------------------------------------
def find_nv(d, n, v):
    """The clamped N.V of the body: v.x * n.x, fma(v.y, n.y, ..), fma(v.z, n.z, ..), clamp → var or None."""
    a = _find(d, f'{v[0]} * {n[0]}', f'{n[0]} * {v[0]}')
    b = a and _find(d, f'fma({v[1]}, {n[1]}, {a})', f'fma({n[1]}, {v[1]}, {a})')
    c = b and _find(d, f'fma({v[2]}, {n[2]}, {b})', f'fma({n[2]}, {v[2]}, {b})')
    return c and _find(d, f'precise::clamp({c}, 0.0, 1.0)')


def find_fresnel(d, nv):
    """The top-level `fma((1 - nv)^5, .., ..)` declarations: [(var, line)]."""
    x = nv
    for form in ('-{}', '{} + 1.0', 'abs({})', 'log2({})', '{} * 5.0', 'exp2({})'):
        x = _find(d, form.format(x))
        if not x: return []
    return sorted(((v, line) for v, (line, ind, _, e) in d.items() if ind == TOP and re.fullmatch(rf'fma\({x}, _\d+, .+\)', e)), key=lambda t: t[1])


def find_refraction(msl, d, refr):
    """The refraction branch → {'sample', 'if_line', 'last_assign', 'exponent', 'phi': {c: var}, 'lit': {c: var},
    'spec': {c: var}, 'hook': line}. Raises PatchError when the branch does not have the stock shape."""
    ss = [s for s in msl.samples(refr) if s.ind == TOP * 2 and all(c in s.swizzle for c in 'xyz')]
    if len(ss) != 1: raise PatchError('not exactly one rgb sample of the refraction map inside a top-level branch')
    s = ss[0]
    try:
        close = next(i for i in range(s.line, msl.body_last) if msl.lines[i] == TOP + '}')
        opening = next(i for i in range(s.line, msl.body_first, -1) if msl.lines[i] == TOP + '{')
    except StopIteration: raise PatchError('the refraction sample is not inside a top-level branch')
    if not msl.lines[opening - 1].startswith(TOP + 'if ('): raise PatchError('the refraction branch is not an `if`')
    exponent = next((m[1] for i in range(s.line + 1, close) if (m := re.fullmatch(TOP * 2 + r'float _\d+ = exp2\((_\d+)\);', msl.lines[i]))), None)
    if not exponent: raise PatchError('no extinction (exp2) after the refraction sample')
    chan = {}
    for i in range(s.line + 1, close):
        m = re.fullmatch(TOP * 2 + r'(_\d+) = (_\d+);', msl.lines[i])
        if not m or m[2] not in d: continue
        mix = re.fullmatch(r'fma\((_\d+), (_\d+), (_\d+)\)', d[m[2]][3])
        diff = mix and mix[1] in d and re.fullmatch(r'(_\d+) \+ (_\d+)', d[mix[1]][3])
        if not diff: continue
        for t in diff.groups():
            c = t in d and re.fullmatch(rf'{s.var}\.([xyzw])', d[t][3])
            if c and 'xyzw'.index(c[1]) < len(s.swizzle): chan[s.swizzle['xyzw'.index(c[1])]] = (m[1], mix[3], i)     # the texture channel behind that component
    if set(chan) != set('xyz'): raise PatchError('the branch does not end by mixing three channels to the refraction')
    phi, hook = {}, 0
    for c, (target, _, _) in chan.items():
        hit = next(((v, line) for v, (line, ind, _, e) in d.items() if e == target and ind == TOP and line > close), None)
        if not hit: raise PatchError('a mixed channel is not copied out after the branch')
        phi[c] = hit[0]; hook = max(hook, hit[1])
    spec = {}
    for c, p in phi.items():
        for v, (line, ind, _, e) in d.items():
            m = re.fullmatch(r'(_\d+) \+ (_\d+)', e)
            if m and p in m.groups() and ind == TOP and line > hook:
                other = m[1] if m[2] == p else m[2]
                if other in d and d[other][0] < hook and d[other][1] == TOP: spec[c] = other
        if c not in spec: raise PatchError('no specular added to the water colour after the branch')
    for c, p in phi.items():
        if _used_between(msl, p, d[p][0], hook): raise PatchError('a water colour channel is used before all three exist')
    return {'sample': s, 'if_line': opening - 1, 'last_assign': max(t[2] for t in chan.values()), 'exponent': exponent,
            'phi': phi, 'lit': {c: t[1] for c, t in chan.items()}, 'spec': spec, 'hook': hook}


def water_light(msl, refr=None, gbuf1=None, gbuf2=None, uniforms=None, defines=None, **_):
    """refr: the refraction map's argument-buffer member. gbuf1: G-buffer target 1 (its z is the gloss). The sun glitter
    takes the pass's own specular power, exp2(fma(gloss, 10.0, 1.0)), where the body has it, makes it from the gloss
    otherwise, and keeps its floor roughness without either. gbuf2: G-buffer target 2 (its y is the water's transparency; without it the edge
    fade works on the optical depth alone)."""
    if 0 not in msl.outputs: raise PatchError('no colour output 0')
    if not refr or refr not in msl.members: raise PatchError('no refraction map')
    dir_row, col_row = _row(uniforms, 'litDir', 0), _row(uniforms, 'litCol', 3)
    t = find_sun_terms(msl, dir_row)
    d = _decls(msl)
    for e in t['n'] + t['v']:
        if not re.fullmatch(r'_\d+', e): raise PatchError('the sun terms are not plain locals')
    nv = find_nv(d, t['n'], t['v'])
    if not nv: raise PatchError('no clamped N.V')
    fres = find_fresnel(d, nv)
    if not fres: raise PatchError('no (1 - N.V)^5 reflection weight')
    r = find_refraction(msl, d, refr)
    if any(line > r['if_line'] for _, line in fres): raise PatchError('a reflection weight is made after the refraction branch')
    transp, gloss = _fetch(msl, gbuf2, 'y') or '1.0', _fetch(msl, gbuf1, 'z')
    power = next((v for v, (line, ind, _, e) in d.items() if ind == TOP and line < r['if_line'] and (m := re.fullmatch(r'exp2\((_\d+)\)', e))
                  and m[1] in d and re.fullmatch(r'fma\(_\d+, 10\.0, 1\.0\)', d[m[1]][3])), None)
    stock_power = bool(power)
    if not power: power = f'exp2(fma({gloss}, 10.0, 1.0))' if gloss else '1.0e9'
    c3 = f'(*{SET}.fp_c3)._m0'
    s = r['sample']
    rgb = patchers.comps(s.type, s.swizzle, s.var, 'xyz')
    v3 = lambda m: 'float3(' + ', '.join(m[c] for c in 'xyz') + ')'                              # noqa: E731
    msl.add_module('env_water_p6', patchers.module_text(MODULE, defines))
    msl.insert_after(d[nv][0], [f'{TOP}float nxr_w_f = nxr_water_schlick({nv});'])
    for var, line in fres: msl.insert_after(line, [f'{TOP}{var} = nxr_water_fresnel({var}, nxr_w_f);'])
    msl.insert_after(r['if_line'] - 1, [f'{TOP}float nxr_w_od = -1.0;', f'{TOP}float3 nxr_w_refr = float3(0.0);'])
    msl.insert_after(r['last_assign'], [f'{TOP * 2}nxr_w_od = precise::max(-{r["exponent"]}, 0.0);', f'{TOP * 2}nxr_w_refr = {rgb};'])
    msl.insert_after(r['hook'], [
        f'{TOP}float3 nxr_w = nxr_water_body({v3(r["phi"])}, {v3(r["lit"])}, nxr_w_refr, nxr_w_od, {transp}, {nv}, nxr_w_f, '
        f'dot(float3({", ".join(t["v"])}), -{c3}[{dir_row}].xyz), {t["ndl"]}, {c3}[{col_row}].xyz, {v3(r["spec"])}, {power});',
        *[f'{TOP}{r["phi"][c]} = nxr_w.{c};' for c in 'xyz']])
    return {'fresnel': len(fres), 'body': True, 'transparency': transp != '1.0', 'power': stock_power}


patchers.PATCHERS.update(water_surface=water_surface, water_light=water_light)


# ---- command line ---------------------------------------------------------------------------
def metal_log(text, min_os='26.0'):
    """Compile one shader's MSL with the flags of apply.metal_check → (return code, every warning / error line)."""
    from core.shader_patcher.apply import METAL
    with tempfile.TemporaryDirectory() as w:
        src = Path(w) / 'u.metal'; src.write_text(text)
        r = subprocess.run(['xcrun', '-sdk', 'macosx', 'metal', *METAL, f'-mmacosx-version-min={min_os}', str(src), '-o', str(Path(w) / 'u.air')], capture_output=True, text=True)
        return r.returncode, [l for l in r.stderr.splitlines() if 'warning' in l or 'error' in l]


def main():
    from core import nxn
    from core.shader_classify import ktgl_reflect
    from core.shader_patcher import apply as apply_mod
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for a in ('--title', '--extract', '--library', '--roles'): ap.add_argument(a, required=True)
    ap.add_argument('--patches'); ap.add_argument('--main-bin'); ap.add_argument('--base'); ap.add_argument('--out')
    a = ap.parse_args()
    roles = json.loads(Path(a.roles).read_text())
    patches = json.loads(Path(a.patches or Path(a.roles).parent / 'water_p6_patches.json').read_text())
    lib, src, smap = nxn.Library(a.library), ktgl_reflect.Sources(a.extract, a.main_bin), nxn.read_shader_map(a.title)
    out = Path(a.out).expanduser().resolve() if a.out else None
    if out and (apply_mod.REPO == out or apply_mod.REPO in out.parents): raise SystemExit(f'{out} is inside the repository: patched MSL is game-derived')
    bad = n = 0
    for patch in patches['patches']:
        sel = patch['select']
        for key, role in roles['shaders'].items():
            if not apply_mod.selected({k: v for k, v in sel.items() if 'samplers' not in k}, key, role, {}): continue
            desc = src.describe(smap[key]['source'])
            if not apply_mod.selected(sel, key, role, desc['samplers']) or not lib.has_msl(key): continue
            stock = lib.msl(key)
            based = Path(a.base) / f'{key}_b.metal' if a.base else None
            text = based.read_text() if based and based.exists() else stock
            try: new, rep = patchers.apply(text, patch['id'], patch['patcher'], defines=patch.get('defines'), uniforms=desc['uniforms'],
                                           **apply_mod.resolve(patch.get('members'), desc['samplers']), **patch.get('params', {}))
            except PatchError as e:
                print(f'{patch["id"]} {key}: NOT PATCHED: {e}'); bad += 1; continue
            n += 1
            (rc0, log0), (rc, log) = metal_log(text), metal_log(new)
            new_lines = len(log) - len(log0)
            print(f'{patch["id"]} {key} ({role.get("technique")}{", on " + str(based) if based and based.exists() else ""}): {rep}; '
                  f'compile {"ok" if rc == 0 else "FAILED"}, {len(log)} warning / error line(s) ({len(log0)} before the patch)')
            for l in log[:8] if rc or new_lines > 0 else []: print('    ' + l[:300])
            bad += bool(rc) or new_lines > 0
            if out: out.mkdir(parents=True, exist_ok=True); (out / f'{key}_b.metal').write_text(new)
    print(f'{n} shader(s) patched' + (f', written to {out}' if out else ', nothing written') + ('' if bad else '; all compile with no new warning'))
    return 1 if bad or not n else 0


if __name__ == '__main__':
    sys.exit(main())
