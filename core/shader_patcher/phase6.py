#!/usr/bin/env python3
"""Phase 6 patchers: clouds in the procedural sky pass, the backlit character rim, light wrap in the composite.

    sky_clouds     sky pass (KTGL SKYPLN): the colour it computed goes through core/shaders/env_sky_clouds.metal, with the
                   shader's own view vector and the sun direction / colour uniforms (litDir, litCol)
    char_npr_p6    character lighting: patchers.char_npr (warm ramp, depth rim, key rim, bounce) and then
                   core/shaders/char_backlit_rim.metal from the shader's own shading normal, view vector and sun
    backlit_wrap   composite pass: core/shaders/char_backlit_post.metal on the HDR value the tonemap takes (beside sun_post)

Importing this module registers the three in patchers.PATCHERS (`register()`); nothing else in the repository imports
it yet, so the recipe's shader_patches.json cannot name them until patchers.py does (docs/phase6_sky_handoff.md has the
two lines). Until then this file is also the command that applies and compile-checks them:

    python3 -m core.shader_patcher.phase6 [--only <patch id>]... [--compile] [--strict] [--out <dir outside the repo>]
        [--recipe recipes/fire-emblem-three-houses] [--patches <json>] [--chain]

Each patch is applied in a run of its own (several are alternatives for the same shaders); --out gets one folder a patch.

It reads <recipe>/game.json for the title, the build folder and the chain, and <recipe>/shader_patches_p6.json for the
patches. --chain first applies the Phase 5 patches of shader_patches.json that share a shader with a Phase 6 patch
(char_npr_p6 replaces char_npr_p5 and is not chained on it), so the check covers the text the game would run.
--strict compiles the stock and the patched text with -Wall -Wextra (-Wno-unused-function, as apply.py: a module is a
set of helpers and a shader uses some): a shader passes only if the patched text gives no warning the stock text lacks.
"""
import argparse, json, re, subprocess, sys, tempfile
from pathlib import Path

if __package__ in (None, ''): sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.shader_patcher import patchers                        # noqa: E402
from core.shader_patcher.msl import PatchError, SET             # noqa: E402

SKY, RIM, WRAP = 'env_sky_clouds.metal', 'char_backlit_rim.metal', 'char_backlit_post.metal'
_ROW = r'\(\*' + SET + r'\.{buf}\)\._m0\[{row}\]'


def _row(msl, uniforms, name, buf, index=0, must_read=True):
    """The float4 row of element `index` of uniform `name` (reflection: block 0 is the argument buffer's `buf`) → its
    expression without a swizzle. must_read: the shader's body has to read that row itself, which is the proof that the
    reflection's block is that buffer."""
    u = (uniforms or {}).get(name)
    if not u: raise PatchError(f'no uniform `{name}`')
    block, offset, _, count = u
    if block != 0 or offset < 0 or offset % 16 or index >= max(count, 1): raise PatchError(f'`{name}` is not a row of block 0')
    row = msl.uniform(buf, offset + 16 * index).removesuffix('.xyzw')
    if must_read and row + '.' not in '\n'.join(l for _, l in msl.body()): raise PatchError(f'the shader does not read `{name}` at {row}')
    return row


def _out0(msl):
    if 0 not in msl.outputs or msl.outputs[0][0] != 'float4': raise PatchError('no float4 colour output 0')
    return f'out.{msl.outputs[0][1]}'


def _prefixed(defines, *prefixes):
    return {k: v for k, v in (defines or {}).items() if k.startswith(prefixes)}


# ---- sky -------------------------------------------------------------------------------------------
def view_input(msl):
    """The stage input a sky shader normalises as its view vector: the only `in.m_N` whose x, y and z are all read at
    the body's top level → 'in.m_N', or None."""
    seen = {}
    for _, l in msl.body():
        m = re.match(r'^    float _\d+ = (in\.m_\w+)\.([xyzw]);$', l)
        if m: seen.setdefault(m[1], set()).add(m[2])
    full = [k for k, v in seen.items() if {'x', 'y', 'z'} <= v]
    return full[0] if len(full) == 1 else None


def sky_clouds(msl, uniforms=None, lit_dir='litDir', lit_col='litCol', buf='fp_c3', quad=False, defines=None, **_):
    """uniforms: the shader's reflection. lit_dir: the uniform with the direction the sun's light travels; the shader
    must read it (its own scattering does). lit_col: the sun's colour; a sky shader usually does not read it, so the row
    is taken on the reflection's word (the module treats 0 as unknown), and the report says so.

    quad: NXR_SKY_QUAD (true or 1: two noise evaluations a pixel; 2: one, without the finest carve noise and the cirrus),
    the noise split over each 2x2 pixel quad and shared. It needs gl_FragCoord and the whole quad
    at the hook, so the body must be straight-line code (no branch, loop or discard); a body that is not gets the
    per-pixel module and the report says why (`quad_off`). The define follows this parameter, never the recipe's
    `defines`: the call and the module must agree."""
    view = view_input(msl)
    if not view: raise PatchError('no view vector: not one stage input with x, y and z read')
    o = _out0(msl)
    ld = _row(msl, uniforms, lit_dir, buf)
    report = {'clouds': True}
    try:
        lc = _row(msl, uniforms, lit_col, buf, must_read=False) + '.xyz'
        report['lit_col'] = f'{lit_col}, on the reflection\'s word (the stock shader does not read it)' \
            if lc.removesuffix('.xyz') + '.' not in '\n'.join(l for _, l in msl.body()) else lit_col
    except PatchError:
        lc = 'float3(0.0)'; report['lit_col'] = 'none: the sun is taken as white, the scene as day'
    pixel = 'float2(0.0)'
    if quad:
        bent = next((l.strip() for _, l in msl.body() if l.strip() and (not l.startswith('    ') or l.startswith('     ') or re.match(r'^    (if|for|while|do|switch)\b', l) or 'discard_fragment' in l)), None)
        if bent: report['quad_off'] = 'the body is not straight-line code'
        else:
            if not msl.has_fragcoord:
                msl.add_entry_param('float4 gl_FragCoord', '[[position]]'); msl.has_fragcoord = True
            pixel = 'gl_FragCoord.xy'
    report['quad'] = pixel != 'float2(0.0)'
    defines = dict(defines or {}, NXR_SKY_QUAD=str(max(1, min(2, int(quad)))) if report['quad'] else '0')
    msl.add_module('env_sky_clouds', patchers.module_text(SKY, defines))
    msl.insert_before_return([f'    {o}.xyz = nxr_sky_clouds({o}.xyz, {view}.xyz, {ld}.xyz, {lc}, float2(0.0), {pixel});'])
    return report


# ---- character rim ---------------------------------------------------------------------------------
def _top(msl, var):
    """Whether `var` is declared at the body's top level (in scope at the end of the body)."""
    return any(re.match(rf'^    [\w<>]+ {var} = ', l) for _, l in msl.body())


def sun_normal(msl, row):
    """The three variables the body dots with the sun direction at `row` (N.L of the first light): for each component the
    first top-level `-row.c` and the first statement that multiplies a variable by it → [x, y, z] or None."""
    body = msl.body()
    out = []
    for c in 'xyz':
        hit = None
        for i, l in body:
            m = re.match(rf'^    float (_\d+) = -{re.escape(row)}\.{c};$', l)
            if not m: continue
            neg = m[1]
            for _, l2 in body:
                u = re.match(rf'^    float _\d+ = (?:(_\d+) \* {neg}|{neg} \* (_\d+)|fma\((_\d+), {neg}, .+\)|fma\({neg}, (_\d+), .+\));$', l2)
                if u: hit = next(g for g in u.groups() if g); break
            if hit: break
        if not hit or not _top(msl, hit): return None
        out.append(hit)
    return out if len(set(out)) == 3 else None


def eye_vector(msl, row):
    """The surface-to-camera vector: for each component the first top-level `float v = <-p> + row.c;` (the camera
    position minus the world position) → [x, y, z] or None."""
    body = msl.body()
    neg = {m[1] for _, l in body if (m := re.match(r'^    float (_\d+) = -_\d+;$', l))}
    out = []
    for c in 'xyz':
        hit = next((m[1] for _, l in body if (m := re.match(rf'^    float (_\d+) = (_\d+) \+ {re.escape(row)}\.{c};$', l)) and m[2] in neg), None)
        if not hit: return None
        out.append(hit)
    return out if len(set(out)) == 3 else None


def backlit_rim(msl, uniforms=None, depth=None, lit_dir='litDir', lit_col='litCol', eye='vEye', buf='fp_c3', defines=None, **_):
    """Adds char_backlit_rim.metal at the end of a character lighting shader. Raises PatchError (with the reason) when the
    shader's sun N.L or its view vector is not found. depth: the argument-buffer member of the game's depth texture, where
    the shader has one (the deferred passes): the silhouette term then comes from it."""
    o = _out0(msl)
    ld = _row(msl, uniforms, lit_dir, buf)
    lc = _row(msl, uniforms, lit_col, buf)
    ey = _row(msl, uniforms, eye, buf)
    n = sun_normal(msl, ld)
    if not n: raise PatchError('no sun N.L found: no shading normal')
    v = eye_vector(msl, ey)
    if not v: raise PatchError('no camera-minus-position vector found')
    msl.add_module('char_backlit_rim', patchers.module_text(RIM, _prefixed(defines, 'NXR_BLR_', 'NXR_DEPTH_')))
    edge = 'NXR_BLR_NO_DEPTH'
    if depth and depth in msl.members and msl.members[depth][0] == 'texture2d<float>':
        if not msl.has_fragcoord:
            msl.add_entry_param('float4 gl_FragCoord', '[[position]]'); msl.has_fragcoord = True
        edge = f'nxr_blr_edge({SET}.{depth}, gl_FragCoord.xy)'
    msl.insert_before_return([f'    {o}.xyz = nxr_blr_rim({o}.xyz, float3({", ".join(n)}), float3({", ".join(v)}), {ld}.xyz, {lc}.xyz, {edge});'])
    return {'backlit': True, 'backlit_depth': edge != 'NXR_BLR_NO_DEPTH'}


def char_npr_p6(msl, ramp, depth=None, spec_mask=None, uniforms=None, defines=None, **kw):
    """char_npr, then the backlit rim. A shader without the rim's hooks keeps the char_npr part; the report says why
    (`backlit_off`)."""
    report = patchers.char_npr(msl, ramp, depth=depth, spec_mask=spec_mask, defines=_prefixed(defines, 'NXR_NPR_', 'NXR_TAN_', 'NXR_DEPTH_'))
    try: report.update(backlit_rim(msl, uniforms=uniforms, depth=depth, defines=defines, **kw))
    except PatchError as e: report.update(backlit=False, backlit_off=str(e))
    return report


# ---- composite light wrap --------------------------------------------------------------------------
def backlit_wrap(msl, scene, adapted=None, shaft=None, depth_slot=1, defines=None, **_):
    """scene / adapted / shaft: as sun_post (the HDR scene, the adapted exposure, the light-shaft buffer the sun is relayed
    in). The wrap is added to the HDR value the tonemap takes, at the line sun_post hooks; on a shader sun_post has
    patched, it runs ahead of sun_post's haze."""
    from .sun_post import _first
    f = patchers.find_filmic(msl)
    if not f: raise PatchError('no filmic (Hable) curve found: no HDR value to hook')
    if not scene or scene not in msl.members or msl.members[scene][0] != 'texture2d<float>': raise PatchError('no scene texture')
    s, _c = _first(msl.samples(scene), 'xyz')
    if not s: raise PatchError(f'no rgb sample of the scene texture `{scene}`')
    lines = []
    for v in f['hdr']:
        at = next((i for i, l in msl.body() if re.match(rf'^\s*float {v} = ', l)), None)
        if at is None: raise PatchError(f'HDR value `{v}` is not a plain declaration')
        lines.append(at)
    hook = max(lines)
    if s.line > hook: raise PatchError('the scene is sampled after the HDR value is made')
    exposure, report = '1.0', {'wrap': True, 'exposure': False, 'sun': False}
    if adapted and adapted in msl.members:
        a, c = _first(msl.samples(adapted), 'x')
        if a and a.line < hook: exposure, report['exposure'] = c, True
    sun = 'float4(0.0)'
    if shaft and shaft in msl.members and msl.members[shaft][0] == 'texture2d<float>':
        sun, report['sun'] = f'nxr_blw_relay_read({msl.texture(shaft)[0]})', True
    msl.add_module('char_backlit_post', patchers.module_text(WRAP, defines))
    msl.add_entry_param('depth2d<float> nxr_scene_depth', f'[[texture({depth_slot})]]')
    ind = re.match(r'\s*', msl.lines[hook])[0]
    r, g, b = f['hdr']
    msl.insert_after(hook, [
        f'{ind}float3 nxr_blw_hdr = nxr_blw_wrap(float3({r}, {g}, {b}), {s.coord}, {exposure}, {msl.texture(scene)[0]}, nxr_scene_depth, {sun});',
        f'{ind}{r} = nxr_blw_hdr.x;', f'{ind}{g} = nxr_blw_hdr.y;', f'{ind}{b} = nxr_blw_hdr.z;'])
    return report


def register():
    patchers.PATCHERS.update(sky_clouds=sky_clouds, char_npr_p6=char_npr_p6, backlit_wrap=backlit_wrap)


register()


# ---- command ---------------------------------------------------------------------------------------
STRICT = ['-c', '-O1', '-fpreserve-invariance', '-fwrapv', '-fmetal-math-mode=relaxed', '-fbracket-depth=1024', '-Wall', '-Wextra', '-Wno-unused-function']


def warnings(text, min_os='26.0'):
    """Compile one shader's MSL with -Wall -Wextra → (ok, sorted set of its warnings as `-Wname: message`, without
    positions so the stock and the patched text compare)."""
    with tempfile.TemporaryDirectory() as w:
        src = Path(w) / 'u.metal'; src.write_text(text)
        r = subprocess.run(['xcrun', '-sdk', 'macosx', 'metal', *STRICT, f'-mmacosx-version-min={min_os}', str(src), '-o', str(Path(w) / 'u.air')], capture_output=True, text=True)
    out = set()
    for l in r.stderr.splitlines():
        m = re.match(r'^[^:]+:\d+:\d+: (warning|error): (.*)$', l)
        if m: out.add(f'{m[1]}: {m[2]}')
    return r.returncode == 0, sorted(out)


def chain_patches(p5, p6, only=None):
    """The Phase 5 patches to apply ahead of Phase 6's: those of the recipe's `phase5` shape that share a selection with a
    Phase 6 patch being checked. char_npr_p6 stands in for char_npr_p5; the composite keeps agx, gtao and sun_post."""
    ids = {p['id'] for p in p6['patches'] if not only or p['id'] in only}
    want = ['agx_hdr', 'gtao_p5', 'sun_post_p5'] if 'backlit_wrap_p6' in ids else []
    by = {p['id']: p for p in p5['patches']}
    return [by[i] for i in want if i in by]


def main():
    from core.shader_patcher import apply as apply_mod
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--recipe', default=str(apply_mod.REPO / 'recipes/fire-emblem-three-houses'))
    ap.add_argument('--patches'); ap.add_argument('--only', action='append'); ap.add_argument('--compile', action='store_true')
    ap.add_argument('--strict', action='store_true'); ap.add_argument('--chain', action='store_true'); ap.add_argument('--out')
    a = ap.parse_args()
    recipe = Path(a.recipe)
    game = json.loads((recipe / 'game.json').read_text())
    build = Path(game['build']).expanduser()
    p6 = json.loads(Path(a.patches or recipe / 'shader_patches_p6.json').read_text())
    lib_path = build / 'shader/cache' / f'b-{game["chain"]}.img'
    roles = json.loads((recipe / 'shader_roles.json').read_text())
    p5 = json.loads((recipe / 'shader_patches.json').read_text()) if a.chain else None
    report, texts = {}, {}
    # one run a patch: several of them are alternatives for the same shaders and must not stack
    for patch in p6['patches']:
        if a.only and patch['id'] not in a.only: continue
        ahead = chain_patches(p5, p6, [patch['id']]) if a.chain else []
        out = str(Path(a.out) / patch['id']) if a.out else None
        rep, tx = apply_mod.run(game['title_id'], build / game['extract'], lib_path, roles, {'patches': ahead + [patch]}, compile_=a.compile, out=out)
        errs = {k: e for r in rep.values() for k, e in r['compile_errors'].items()}
        report[patch['id']] = rep[patch['id']]; report[patch['id']]['compile_errors'] = errs
        texts.update({(patch['id'], k): v for k, v in tx.items() if k in rep[patch['id']]['keys']})
    bad = 0
    for pid, r in report.items():
        print(f'{pid}: selected {r["selected"]}, patched {r["patched"]}, hooks {dict(r["hooks"])}' + (f', compile errors {len(r["compile_errors"])}' if a.compile else ''))
        for why, n in r['skipped'].most_common(): print(f'    skipped {n}: {why}')
        for why, n in r['notes'].most_common(): print(f'    {n} with {why}')
        for key, err in list(r['compile_errors'].items())[:3]: print(f'    {key}: {err}')
        bad += len(r['compile_errors'])
    if a.strict:
        from core import nxn
        lib = nxn.Library(lib_path)
        dirty, stock = 0, {}
        for (pid, key), text in texts.items():
            if key not in stock: stock[key] = warnings(lib.msl(key))[1]
            ok, mine = warnings(text)
            new = [w for w in mine if w not in stock[key]]
            if not ok or new:
                dirty += 1; print(f'    {pid} {key}: ' + ('does not compile; ' if not ok else '') + '; '.join(new[:3]))
        print(f'strict: {len(texts) - dirty} of {len(texts)} patched shader(s) compile with no warning the stock shader lacks (-Wall -Wextra)')
        bad += dirty
    print(f'{len(texts)} patched text(s)' + (f', written to {a.out}/<patch id>/' if a.out else ', nothing written (no --out)'))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
