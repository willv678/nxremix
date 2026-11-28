"""The patchers: each injects one core/shaders module at a hook it finds by structure.

A patcher takes an `Msl`, the argument-buffer members it should hook (resolved by the caller from
the engine's sampler names), and parameters. It raises `PatchError` when the shader lacks the hook,
and reports what it did. Applying the same patch twice is refused by its mark.

    filmic_to_agx   composite pass: the Hable curve's result is replaced by AgX of the same input
    scene_ao        composite pass: the HDR scene sample is multiplied by GTAO from the host's scene depth (texture slot 1)
    char_npr        character lighting: warm ramp, silhouette rim, metal specular
    env_pbr         environment G-buffer materials: replacement normal / roughness maps (texture slots 2 / 3) when bound,
                    parallax occlusion mapping from the height in the normal map's alpha, and (grass=True) the fragment
                    side of nxnative's shell grass where the albedo alone makes the colour target
"""
import re
from pathlib import Path

from .msl import Msl, PatchError, SET

SHADERS = Path(__file__).resolve().parent.parent / 'shaders'
_C = re.compile  # noqa: N816
_FLOAT = r'(?P<v>_\d+)'


def module_text(name, defines=None):
    head = ''.join(f'#define {k} {v}\n' for k, v in sorted((defines or {}).items()))
    return head + (SHADERS / name).read_text()


def comps(sample_type, swizzle, var, letters):
    """`var`'s components that hold texture channels `letters` (None when the fetch did not take them all)."""
    if any(c not in swizzle for c in letters): return None
    if sample_type == 'float': return var
    return var + '.' + ''.join('xyzw'[swizzle.index(c)] for c in letters)


# ---- filmic curve ---------------------------------------------------------------------------
# Hable's curve as the translator leaves it, per channel X:
#   s = fma(X, A, B)        B = 0.30 (or 0.50): the shoulder term A*x + B
#   t = fma(X, A, C*B)      C*B = 0.03 (or 0.05)
#   den = fma(X, s, D*F)    inv = 1.0 / den
#   num = fma(X, t, D*E)    res = fma(num, inv, -E/F)
# then usually res * white.
HABLE_CONSTANTS = [('0.300000011920928955078125', '0.02999999932944774627685546875'),
                   ('0.5', '0.0500000007450580596923828125')]


def find_filmic(msl):
    """→ {'hdr': [3 vars], 'result': [3 vars], 'white': expr or None, 'line': last result line, 'ind': indent} or None."""
    body = msl.body()
    for b_const, cb_const in HABLE_CONSTANTS:
        shoulder = [(i, m['v'], m['x']) for i, l in body
                    if (m := re.match(r'^\s*float ' + _FLOAT + r' = fma\((?P<x>_\d+), .+, ' + re.escape(b_const) + r'\);$', l))]
        if len(shoulder) != 3 or len({x for _, _, x in shoulder}) != 3: continue
        res, last = [], 0
        for _, s, x in shoulder:
            den = next((m['v'] for _, l in body if (m := re.match(rf'^\s*float {_FLOAT} = fma\({x}, {s}, .+\);$', l))), None)
            inv = den and next((m['v'] for _, l in body if (m := re.match(rf'^\s*float {_FLOAT} = 1\.0 / {den};$', l))), None)
            hit = inv and next(((i, m['v']) for i, l in body if (m := re.match(rf'^\s*float {_FLOAT} = fma\(_\d+, {inv}, .+\);$', l))), None)
            if not hit: break
            res.append(hit[1]); last = max(last, hit[0])
        if len(res) != 3: continue
        if not all(re.search(rf'fma\({x}, .+, {re.escape(cb_const)}\)', '\n'.join(l for _, l in body)) for _, _, x in shoulder): continue
        whites = {m['w'] for _, l in body for r in res if (m := re.match(rf'^\s*float _\d+ = {r} \* (?P<w>.+);$', l))}
        return {'hdr': [x for _, _, x in shoulder], 'result': res, 'white': whites.pop() if len(whites) == 1 else None,
                'line': last, 'ind': re.match(r'\s*', msl.lines[last])[0]}
    return None


def filmic_to_agx(msl, defines=None, **_):
    f = find_filmic(msl)
    if not f: raise PatchError('no filmic (Hable) curve found')
    msl.add_module('agx_hdr', module_text('agx_hdr.metal', defines))
    i, (r, g, b) = f['ind'], f['result']
    msl.insert_after(f['line'], [
        f'{i}float3 nxr_tm = nxr_agx_for_curve(float3({", ".join(f["hdr"])}), float3({r}, {g}, {b}), {f["white"] or "1.0"});',
        f'{i}{r} = nxr_tm.x;', f'{i}{g} = nxr_tm.y;', f'{i}{b} = nxr_tm.z;'])
    return {'hooks': 1, 'white_scale': bool(f['white'])}


# ---- scene AO -------------------------------------------------------------------------------
def scene_ao(msl, scene, depth_slot=1, half_slot=None, half_ao_slot=None, defines=None, max_hooks=4, **_):
    """scene: the argument-buffer member of the HDR scene colour texture.

    half_slot: the slot of the recipe's own half-size kernel (nxnative DM_NXR_HALF_KERNEL, Phase 5's gtao_half).
    half_ao_slot: the slot of the host's half-size occlusion (nxnative DM_HALF_RES_AO on the nxremix-p6-host branch,
    slot 5): the visibility is read from it (core/shaders/half_ao_read.metal, 9 fetches, no march) and the shader's own
    GTAO runs only while the slot holds the host's 1x1 stand-in. Radius, power and steps are then the host's
    (DM_HALF_RES_AO_TUNE); strength and bright protection stay in nxr_gtao_shade. One of the two at most."""
    hooks = [(s, comps(s.type, s.swizzle, s.var, 'xyz')) for s in msl.samples(scene)]
    hooks = [(s, c) for s, c in hooks if c and msl.members[scene][0] == 'texture2d<float>']
    if not hooks: raise PatchError(f'no rgb sample of the scene texture `{scene}`')
    if len(hooks) > max_hooks: raise PatchError(f'{len(hooks)} scene samples: more than {max_hooks} AO evaluations a pixel')
    if half_slot is not None and half_ao_slot is not None: raise PatchError('half_slot and half_ao_slot are two hosts\' half-size passes: one of them')
    if str((defines or {}).get('NXR_GTAO_QUAD', '0')) not in ('0', '0.0') and any(s.ind != '    ' for s, _ in hooks):
        raise PatchError('quad GTAO needs every scene sample at the body\'s top level (quad_shuffle in uniform control flow)')
    msl.add_module('gtao', module_text('gtao.metal', {k: v for k, v in (defines or {}).items() if not k.startswith('NXR_AO_')}))
    msl.add_entry_param('depth2d<float> nxr_scene_depth', f'[[texture({depth_slot})]]')
    msl.insert_after(msl.body_first, ['    float nxr_vis = -1.0;'])   # one AO evaluation a pixel, shared by every scene sample
    if half_slot is not None: msl.add_entry_param('texture2d<float> nxr_half', f'[[texture({half_slot})]]')
    once = 'nxr_gtao_once(nxr_vis, nxr_scene_depth, ' if half_slot is None else 'nxr_gtao_once_h(nxr_vis, nxr_scene_depth, nxr_half, '
    if half_ao_slot is not None:
        msl.add_module('half_ao_read', module_text('half_ao_read.metal', {k: v for k, v in (defines or {}).items() if k.startswith('NXR_AO_')}))
        msl.add_entry_param('texture2d<float> nxr_half_ao', f'[[texture({int(half_ao_slot)})]]')
        if not msl.has_fragcoord:
            msl.add_entry_param('float4 gl_FragCoord', '[[position]]'); msl.has_fragcoord = True
    for s, c in hooks:
        if half_ao_slot is not None:    # the slot holds one texture for the whole frame, so the branch is uniform (as nxr_gtao_once_h's)
            msl.insert_after(s.line, [f'{s.ind}if (nxr_vis < 0.0 && nxr_half_ao_has(nxr_half_ao)) nxr_vis = nxr_half_ao_read(nxr_half_ao, nxr_scene_depth, gl_FragCoord.xy);',
                                      f'{s.ind}nxr_vis = {once}{s.coord});',
                                      f'{s.ind}{c} = nxr_gtao_shade({c}, nxr_vis);'])
        else:
            msl.insert_after(s.line, [f'{s.ind}nxr_vis = {once}{s.coord});',
                                      f'{s.ind}{c} = nxr_gtao_shade({c}, nxr_vis);'])
    return {'hooks': len(hooks), **({'half_ao': True} if half_ao_slot is not None else {})}


# ---- character NPR --------------------------------------------------------------------------
def char_npr(msl, ramp, depth=None, spec_mask=None, defines=None, **_):
    """ramp / depth: argument-buffer members; spec_mask: (member, channel) of a G-buffer fetch, or None."""
    ramps = [(s, comps(s.type, s.swizzle, s.var, 'xyz')) for s in msl.samples(ramp)]
    ramps = [(s, c) for s, c in ramps if c]
    if not ramps: raise PatchError(f'no rgb sample of the ramp texture `{ramp}`')
    msl.add_module('char_npr_upgrade', module_text('char_npr_upgrade.metal', defines))
    for s, c in ramps:
        msl.insert_after(s.line, [f'{s.ind}{c} = nxr_npr_warm_ramp({c});'])
    report = {'ramp_hooks': len(ramps), 'rim': False, 'spec_mask': None}
    if depth and depth in msl.members and msl.members[depth][0] == 'texture2d<float>' and 0 in msl.outputs:
        if not msl.has_fragcoord:
            msl.add_entry_param('float4 gl_FragCoord', '[[position]]'); msl.has_fragcoord = True
        mask = '0.0'
        if spec_mask:
            member, ch = spec_mask
            got = next((comps(t, sw, var, ch) for _, var, t, sw in msl.reads(member) if ch in sw), None) \
                or next((comps(s.type, s.swizzle, s.var, ch) for s in msl.samples(member) if ch in s.swizzle), None)
            if got: mask = got; report['spec_mask'] = f'{member}.{ch}'
        o = f'out.{msl.outputs[0][1]}'
        msl.insert_before_return([f'    {o}.xyz = nxr_npr_finish({o}.xyz, {SET}.{depth}, gl_FragCoord.xy, {mask});'])
        report['rim'] = True
    return report


# ---- environment PBR ------------------------------------------------------------------------
POM = 'nxr_pom'
AUV, AGX, AGY, AUVP = 'nxr_auv', 'nxr_agx', 'nxr_agy', 'nxr_auvp'


def texture_reg(member):
    """The NVN texture register of an argument-buffer texture member (`fp_t_tcb_C` → 2: the translator names a combined
    texture by its handle's offset, 8 + 2 * register), or None for a member named another way."""
    m = re.fullmatch(r'[a-z]p_t_tcb_([0-9A-F]+)', member or '')
    if not m: return None
    off = int(m[1], 16) - 8
    return off // 2 if off >= 0 and off % 2 == 0 else None


def colour_sources(msl, index=0):
    """The texture members whose samples reach the rgb of colour output `index` (Msl.output_sources: transitive, approximate)."""
    if index not in msl.outputs: return set()
    name = msl.outputs[index][1]
    return {x.split('.')[0] for (o, ch), src in msl.output_sources().items() if o == name and ch in ('x', 'y', 'z', 'xyzw') for x in src}


def grass_hook(msl, albedo):
    """Whether a G-buffer shader can take shell grass → (register of its albedo, None) or (None, why not).
    The host repeats a draw as shells when any of its 2D textures is a tagged one, and tells the shader which registers
    hold one. That is enough to place blades only where the surface's colour is the tagged texture when the colour
    target is made from the albedo alone: the weight is then 1 or 0 for the whole draw. A shader that blends other
    textures into its colour (terrain layers, multi-material arrays under a mask) would need the blend's weight per
    pixel, which no pattern here finds: it gets no hook, and the recipe's grass.tsv names only the shaders that have one."""
    reg = texture_reg(albedo)
    if reg is None or reg > 31: return None, 'the albedo texture has no register the host can name'
    others = colour_sources(msl) - {albedo}
    if others: return None, 'the colour target blends other textures with the albedo'
    return reg, None


def _resample(s):
    """The lines that take sample `s` again at its coordinate moved by the parallax offset → (lines, moved coordinate
    arguments), or None when the statement is not the plain shape (the coordinate once, or twice inside the dm_bs
    border wrapper). The stock statement stays; the new one only runs when parallax did (nxr_pom.w > 0)."""
    at = re.compile(r'(?<![\w.])' + re.escape(s.coord) + r'(?![\w(])')
    if len(at.findall(s.expr)) not in (1, 2): return None
    gx, gy, uv = f'nxr_gx{s.var}', f'nxr_gy{s.var}', f'nxr_uv{s.var}'
    args = uv if s.extra else f'{uv}, gradient2d({gx}, {gy})'            # explicit gradients: no mip seams where the offset jumps
    return ([f'{s.ind}float2 {gx} = dfdx({s.coord}), {gy} = dfdy({s.coord});',
             f'{s.ind}float2 {uv} = nxr_pom_shift({s.coord}, {gx}, {gy}, {POM});',
             f'{s.ind}if ({POM}.w > 0.0) {s.var} = {at.sub(lambda _: args, s.expr)};'], f'{uv}, {gx}, {gy}')


def _view_rows(msl, uniforms, name, buf='fp_c3'):
    """The three float4 rows of world-to-view matrix uniform `name` (reflection: block 0 is the argument buffer's `buf`)
    → their expressions, or None unless the shader itself reads all three rows there (proof the block is that buffer)."""
    u = (uniforms or {}).get(name)
    if not u or buf not in msl.members: return None
    block, offset, _, count = u
    if block != 0 or offset < 0 or offset % 16 or count < 3: return None
    rows = [msl.uniform(buf, offset + 16 * k).removesuffix('.xyzw') for k in range(3)]
    body = '\n'.join(l for _, l in msl.body())
    return rows if all(r + '.' in body for r in rows) else None


def env_pbr(msl, normal=None, spec=None, albedo=None, gloss_channel=None, normal_slot=2, rough_slot=3,
            pom_scale=None, pom_steps=None, defines=None, albedo_uv=True, grass=False, grass_buffer=27, grass_light=None, grass_dark=None,
            viewport=None, view_matrix=None, light_world=None, uniforms=None, pom_lod=None, **_):
    """normal / spec / albedo: argument-buffer members of the game's normal map, specular map and albedo (any may be absent).

    pom_scale > 0 adds parallax occlusion mapping (the height is the replacement normal map's alpha): the ray is
    marched once, at the top of the body, in the albedo sample's uv, and the albedo, normal and specular samples are
    taken again at the uv it hits. That needs the albedo's coordinate before any of those samples: it is rewritten in
    terms of the shader's inputs and uniforms (Msl.pure_expr). A shader with no albedo sample, or whose albedo
    coordinate depends on a texture, is patched as without parallax and the report says why (`pom_off`).

    viewport (w, h): the G-buffer's size, for the view ray the march rebuilds from gl_FragCoord (NXR_POM_VIEWPORT).
    view_matrix + light_world: the engine's world-to-view uniform (looked up in `uniforms`, the shader's reflection) and a
    world direction towards the sun; with both, self-shadow follows that sun (`pom_light: world`), else a fixed
    tangent-space light (`pom_light: fixed`, with the reason).

    pom_lod [near, mid, far] (metres of view depth, optional 4th: where self-shadow ends, default mid): full layers up to
    near, falling to NXR_POM_LOD_LAYERS by mid, the relief fading out from mid to far and no parallax past far. Absent:
    the module's defaults (6, 12, 18). False / 0 / []: no distance LOD."""
    def tex2d(m): return bool(m) and m in msl.members and msl.members[m][0] == 'texture2d<float>'
    nh = [(s, comps(s.type, s.swizzle, s.var, 'xy')) for s in msl.samples(normal)] if tex2d(normal) else []
    nh = [(s, c) for s, c in nh if c]
    gh = [(s, comps(s.type, s.swizzle, s.var, gloss_channel)) for s in msl.samples(spec)] if gloss_channel and tex2d(spec) else []
    gh = [(s, c) for s, c in gh if c]
    if not nh and not gh: raise PatchError('no normal map or gloss sample to hook')
    defines = dict(defines or {})
    report = {'normal_hooks': len(nh), 'gloss_hooks': len(gh)}
    moved = {}                                                            # sample line → coordinate arguments after parallax
    if pom_scale is not None:
        defines.setdefault('NXR_POM_SCALE', str(float(pom_scale)))
        if pom_steps is not None: defines.setdefault('NXR_POM_STEPS', str(int(pom_steps)))
        if viewport: defines.setdefault('NXR_POM_VIEWPORT', f'float2({float(viewport[0])}, {float(viewport[1])})')
        if pom_lod is not None:
            if not pom_lod: defines.setdefault('NXR_POM_LOD_FAR', '0.0')
            else:
                lod = [float(x) for x in pom_lod]
                if len(lod) not in (3, 4) or not 0.0 <= lod[0] <= lod[1] <= lod[2] or (len(lod) == 4 and lod[3] < lod[0]):
                    raise PatchError(f'pom_lod must be [near, mid, far] (+ shadow end) in metres, near <= mid <= far: {pom_lod!r}')
                for k, v in zip(('NEAR', 'MID', 'FAR', 'SHADOW'), lod): defines.setdefault(f'NXR_POM_LOD_{k}', str(v))
        report.update(pom=False, pom_samples=0)
    base = msl.samples(albedo) if tex2d(albedo) else []
    uv = msl.pure_expr(base[0].coord) if base else None
    # The replacement maps are made from the albedo: they are read at the albedo's uv (moved by parallax when it runs),
    # not at the uv of the game's own normal / specular sample, which is often another set (other tiling, u and v swapped).
    at_albedo = uv is not None and albedo_uv
    if at_albedo: report['albedo_uv'] = True
    pom_on = pom_scale is not None and float(pom_scale) > 0.0
    top = []
    if at_albedo:
        top.append(f'    float2 {AUV} = {uv};')
        top.append(f'    float2 {AGX} = dfdx({AUV}), {AGY} = dfdy({AUV});')
    # Shell grass (nxnative DM_SHELL_GRASS): the host repeats a grass draw as shells moved up the screen; this call turns each
    # shell fragment into a blade or discards it, and nxr_grass_albedo then gives the blade's own colour (made from the albedo
    # texture at the blade's root, which is why the call takes the texture) in place of the sample, or darkens the ground under
    # the blades. Mode 0 (every other draw): no discard, and the sample is returned as it is.
    # The weight is 1 when the tagged texture is in the albedo's register and 0 when the draw binds it elsewhere (no blades).
    # Buffer 27 exists only on a host with the grass hook: use these shaders only there. A shader left without the hook
    # (grass_off) must get no shells: the host takes the hooked shaders' keys from grass.tsv's `fs` rows (tools/nxremix.py).
    greg, gwhy = grass_hook(msl, albedo) if grass and at_albedo else (None, 'no albedo coordinate to grow blades from')
    if grass and greg is None: report['grass_off'] = gwhy
    if grass and greg is not None:
        if not msl.has_fragcoord:
            msl.add_entry_param('float4 gl_FragCoord', '[[position]]'); msl.has_fragcoord = True
        msl.add_entry_param('constant nxr_grass_params& nxr_grass_c', f'[[buffer({int(grass_buffer)})]]')
        atex = msl.texture(albedo)[0]
        top.append(f'    nxr_grass_hit nxr_gh = nxr_grass(nxr_grass_c, {AUV}, float({atex}.get_width()) / float(max({atex}.get_height(), 1u)), gl_FragCoord, nxr_grass_weight(nxr_grass_c, {greg}u), {atex});')
        top.append('    if (nxr_gh.kill) discard_fragment();')
        report['grass'] = True
    if pom_on:
        others = [s for m in (normal, spec) if tex2d(m) for s in msl.samples(m)]
        if not base: report['pom_off'] = 'no albedo sample'
        elif uv is None: report['pom_off'] = 'the albedo coordinate is not a plain function of the shader inputs'
        else:
            if not msl.has_fragcoord:
                msl.add_entry_param('float4 gl_FragCoord', '[[position]]'); msl.has_fragcoord = True
            msl.add_entry_param('texture2d<float> nxr_normal', f'[[texture({normal_slot})]]')
            rows = _view_rows(msl, uniforms, view_matrix) if view_matrix and light_world else None
            if rows:
                lw = ', '.join(repr(float(c)) for c in light_world)
                top.append(f'    float3 nxr_lv = nxr_pom_light_view(float3({lw}), {", ".join(rows)});')
                report['pom_light'] = 'world'
            elif light_world:
                report['pom_light'] = 'fixed: ' + (f'no {view_matrix} rows read from the uniform buffer' if view_matrix else 'no view_matrix')
            top.append(f'    float4 {POM} = nxr_env_pom(nxr_normal, {AUV if at_albedo else uv}, gl_FragCoord' + (', nxr_lv);' if rows else ');'))
            seen = set()
            for s in base + others:
                if s.line in seen: continue
                seen.add(s.line)
                r = _resample(s)
                if not r: continue
                msl.insert_after(s.line, r[0]); moved[s.line] = r[1]
                if s in base and (rgb := comps(s.type, s.swizzle, s.var, 'xyz')):
                    msl.insert_after(s.line, [f'{s.ind}if ({POM}.w > 0.0) {rgb} = {rgb} * {POM}.z;'])
            report.update(pom=True, pom_samples=len(moved))
    if at_albedo:
        top.append(f'    float2 {AUVP} = ' + (f'nxr_pom_shift({AUV}, {AGX}, {AGY}, {POM});' if report.get('pom') else f'{AUV};'))
    if top: msl.insert_after(msl.body_first, top)
    if report.get('grass'):
        msl.add_module('shell_grass', module_text('shell_grass.metal', {'NXR_GRASS_DARK': str(float(grass_dark))} if grass_dark is not None else {}))
        # grass_light = [colour output, channels]: where the shader writes the surface's baked light (its light map / occlusion
        # term). A shell fragment carries its root's varyings, so what it computes there is the root's baked light: where that is
        # near black the ground is one the level's bake never lit (a lawn that runs on under a floor and shows at a step), and a
        # blade on it would be lit black. The test reads the output the body has just written, at its end; under modes 0 and 1
        # it does nothing.
        if grass_light and int(grass_light[0]) in msl.outputs:
            o = msl.outputs[int(grass_light[0])][1]
            live = [c for c in grass_light[1] if msl.output_constant(int(grass_light[0]), c) is None
                    and any(re.match(rf'^\s*out\.{o}\.{c} = ', l) for _, l in msl.body())]
            if live:
                light = ', '.join(f'out.{o}.{c}' for c in live)
                if len(live) > 1: light = f'min({light})' if len(live) == 2 else 'min(' + ', '.join(f'out.{o}.{c}' for c in live[:2]) + ')'
                msl.insert_before_return([f'    if (nxr_grass_unlit(nxr_gh, {light})) discard_fragment();'])
                report['grass_light'] = True
        for s in base:
            if (rgb := comps(s.type, s.swizzle, s.var, 'xyz')):
                msl.insert_after(s.line, [f'{s.ind}{rgb} = nxr_grass_albedo(nxr_gh, {rgb});'])
    msl.add_module('env_pbr_sample', module_text('env_pbr_sample.metal', defines))
    if nh: msl.add_entry_param('texture2d<float> nxr_normal', f'[[texture({normal_slot})]]')
    if gh: msl.add_entry_param('texture2d<float> nxr_rough', f'[[texture({rough_slot})]]')
    for s, c in nh:
        if at_albedo:
            ng = f'nxr_gx{s.var}, nxr_gy{s.var}' if s.line in moved else f'dfdx({s.coord}), dfdy({s.coord})'
            msl.insert_after(s.line, [f'{s.ind}{c} = nxr_env_normal_at({c}, nxr_normal, {AUVP}, {AGX}, {AGY}, {ng});'])
        else:
            msl.insert_after(s.line, [f'{s.ind}{c} = nxr_env_normal({c}, nxr_normal, {moved.get(s.line, s.coord)});'])
    for s, c in gh:
        args = f'{AUVP}, {AGX}, {AGY}' if at_albedo else moved.get(s.line, s.coord)
        msl.insert_after(s.line, [f'{s.ind}{c} = nxr_env_gloss({c}, nxr_rough, {args});'])
    return report


# ---- bloom ----------------------------------------------------------------------------------
def bloom_warm(msl, bloom=None, defines=None, **_):
    """bloom: argument-buffer member of the composite's bloom texture. Every rgb sample of it is replaced by
    nxr_bloom_warm(sample, texture, sampler, uv) (core/shaders/bloom_warm.metal)."""
    if not bloom or bloom not in msl.members or msl.members[bloom][0] != 'texture2d<float>':
        raise PatchError('no bloom texture')
    hooks = [(s, comps(s.type, s.swizzle, s.var, 'xyz')) for s in msl.samples(bloom)]
    hooks = [(s, c) for s, c in hooks if c]
    if not hooks: raise PatchError(f'no rgb sample of the bloom texture `{bloom}`')
    tex, smp, _ = msl.texture(bloom)
    msl.add_module('bloom_warm', module_text('bloom_warm.metal', dict(defines or {})))
    for s, c in hooks:
        msl.insert_after(s.line, [f'{s.ind}{c} = nxr_bloom_warm({c}, {tex}, {smp}, {s.coord});'])
    return {'bloom_hooks': len(hooks)}


PATCHERS = {'filmic_to_agx': filmic_to_agx, 'scene_ao': scene_ao, 'char_npr': char_npr, 'env_pbr': env_pbr, 'bloom_warm': bloom_warm}


from .env_light import env_light  # noqa: E402
PATCHERS['env_light'] = env_light
from .sun_post import bloom_bright, sun_post, sun_relay  # noqa: E402
PATCHERS.update(sun_post=sun_post, sun_relay=sun_relay, bloom_bright=bloom_bright)
# Phase 6 (docs/phase6_staging_ready.md). Each module registers its own patchers when imported.
from .ssgi import ssgi_bounce  # noqa: E402
PATCHERS['ssgi_bounce'] = ssgi_bounce
from . import phase6  # noqa: E402,F401  (registers sky_clouds, char_npr_p6, backlit_wrap)
from . import adaptive_grade as _adaptive_grade  # noqa: E402,F401  (registers adaptive_grade, grade_key)
from . import hextile  # noqa: E402,F401  (registers env_pbr_hex)
from . import foliage_v2  # noqa: E402,F401  (registers env_pbr_foliage)
from . import char_nextgen  # noqa: E402,F401  (registers char_tag, char_nextgen)
from . import water  # noqa: E402,F401  (registers water_surface, water_light)
from .pcss import pcss  # noqa: E402
PATCHERS['pcss'] = pcss


def apply(text, patch_id, patcher, **params):
    """Patch one shader's MSL → (new text, report). Raises PatchError when the hook is missing or the patch is already in."""
    msl = Msl(text)
    if patch_id in msl.patched: raise PatchError(f'already patched with `{patch_id}`')
    report = PATCHERS[patcher](msl, **params)
    msl.mark(patch_id)
    return msl.text(), report
