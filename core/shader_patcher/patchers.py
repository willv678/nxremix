"""The patchers: each injects one core/shaders module at a hook it finds by structure.

A patcher takes an `Msl`, the argument-buffer members it should hook (resolved by the caller from
the engine's sampler names), and parameters. It raises `PatchError` when the shader lacks the hook,
and reports what it did. Applying the same patch twice is refused by its mark.

    filmic_to_agx   composite pass: the Hable curve's result is replaced by AgX of the same input
    scene_ao        composite pass: the HDR scene sample is multiplied by GTAO from the host's scene depth (texture slot 1)
    char_npr        character lighting: warm ramp, silhouette rim, metal specular
    env_pbr         environment G-buffer materials: replacement normal / roughness maps (texture slots 2 / 3) when bound,
                    parallax occlusion mapping from the height in the normal map's alpha, and (grass=True) the fragment
                    side of nxnative's shell grass where the albedo alone makes the colour target, or land layers
                    under weights that are found (terrain)
"""
import inspect
import re
from pathlib import Path

from .msl import Kernel, Msl, PatchError, SET, call_args, split_args

SHADERS = Path(__file__).resolve().parent.parent / 'shaders'
_C = re.compile  # noqa: N816
_FLOAT = r'(?P<v>_\d+)'
_VAR_RE = re.compile(r'\b_\d+\b')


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


def filmic_to_agx(msl, defines=None, module='agx_hdr', **_):
    """module: agx_hdr, or rich_tone, which has the same entry point (core/shaders/rich_tone.metal)."""
    f = find_filmic(msl)
    if not f: raise PatchError('no filmic (Hable) curve found')
    if module not in ('agx_hdr', 'rich_tone'): raise PatchError(f'no tone module `{module}`')
    msl.add_module(module, module_text(f'{module}.metal', defines))
    i, (r, g, b) = f['ind'], f['result']
    msl.insert_after(f['line'], [
        f'{i}float3 nxr_tm = nxr_agx_for_curve(float3({", ".join(f["hdr"])}), float3({r}, {g}, {b}), {f["white"] or "1.0"});',
        f'{i}{r} = nxr_tm.x;', f'{i}{g} = nxr_tm.y;', f'{i}{b} = nxr_tm.z;'])
    return {'hooks': 1, 'white_scale': bool(f['white'])}


# ---- scene AO -------------------------------------------------------------------------------
def scene_ao(msl, scene, depth_slot=1, half_slot=None, half_ao_slot=None, defines=None, max_hooks=4, **_):
    """scene: the argument-buffer member of the HDR scene colour texture.

    half_slot: the slot of the recipe's own half-size kernel (nxnative DM_NXR_HALF_KERNEL, Phase 5's gtao_half).
    half_ao_slot: the slot of the host's half-size occlusion (nxnative DM_HALF_RES_AO,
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
        msl.insert_before_return([f'    if ({o}.w >= NXR_NPR_ALPHA_MIN) {o}.xyz = nxr_npr_finish({o}.xyz, {SET}.{depth}, gl_FragCoord.xy, {mask});'])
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
    textures into its colour needs the blend's weight per pixel: terrain layers have their own way in (terrain_hook);
    multi-material arrays under a mask get no hook, and the recipe's grass.tsv names only the shaders that have one."""
    reg = texture_reg(albedo)
    if reg is None or reg > 31: return None, 'the albedo texture has no register the host can name'
    others = colour_sources(msl) - {albedo}
    if others: return None, 'the colour target blends other textures with the albedo'
    return reg, None


_LAND = '\0L'          # a land layer's sample channel as a factor of a term: '\0L<layer>.<channel>'
_NUMBER = re.compile(r'-?\d+(?:\.\d+)?(?:e[+-]?\d+)?')


def _top_split(e, op):
    """`e` cut at each ` op ` outside brackets."""
    out, depth, at, i = [], 0, 0, 0
    while i < len(e):
        if e[i] in '([': depth += 1
        elif e[i] in ')]': depth -= 1
        elif depth == 0 and e.startswith(op, i): out.append(e[at:i]); i += len(op); at = i; continue
        i += 1
    return out + [e[at:]]


def _whole_call(e, name):
    """The arguments of `name(...)` when that call is all of `e`, else None."""
    if not e.startswith(name + '('): return None
    args, end = call_args(e, len(name))
    return split_args(args) if end == len(e) else None


def _padd(a, b, k=1.0):
    out = dict(a)
    for t, c in b.items():
        out[t] = out.get(t, 0.0) + k * c
        if out[t] == 0.0: del out[t]
    return out


def _pmul(a, b):
    out = {}
    for ta, ca in a.items():
        for tb, cb in b.items():
            t = tuple(sorted(ta + tb)); out[t] = out.get(t, 0.0) + ca * cb
            if out[t] == 0.0: del out[t]
    return out


def terrain_weights(msl, lands, index=0):
    """How much of colour output `index` each land layer is, per pixel → ([(member, Sample, weight expression)], line the
    last thing they need is defined on), or (None, why not).

    A terrain shader blends its land layers into the colour target as a sum of products, written out by the translator in
    fma / * / + over scalars: colour.c = land0.c * w0 + land1.c * w1 + (whatever else: a far texture, a layer drawn before).
    The body's statements from the colour target back to the land samples are multiplied out into that sum; a layer's weight
    is what multiplies its sample, and must be the same expression for red, green and blue. It is found whatever the weights
    are made of (which blend map channels, a far fade, another layer in the normaliser) as long as they are scalars the body
    assigns once, outside any branch. Anything else (a land sample that reaches the colour through a branch, a division, a
    function) gives no weight, and the shader gets no hook."""
    if index not in msl.outputs or msl.outputs[index][0] != 'float4': return None, 'no float colour target'
    out_name = msl.outputs[index][1]
    samples = []
    for m in lands:
        s = msl.samples(m)
        if len(s) != 1 or sum(f'{SET}.{m}.sample(' in l for _, l in msl.body()) != 1 or s[0].ind != '    ':
            return None, 'a land layer is not sampled once, outside any branch'
        if any(c not in s[0].swizzle for c in 'xyz'): return None, 'a land layer is not sampled for its colour'
        if texture_reg(m) is None or texture_reg(m) > 31: return None, 'a land texture has no register the host can name'
        samples.append(s[0])
    land_var = {s.var: i for i, s in enumerate(samples)}
    defs, where = {}, {}
    for i, l in msl.body():
        m = re.match(r'^(\s*)(?:[\w<>]+ )?(_\d+) = (.*);$', l)
        if not m: continue
        defs[m[2]] = None if m[2] in defs else m[3]                       # None: assigned more than once
        where[m[2]] = (i, m[1] == '    ')
    deps = msl.deps()
    on_land = {}

    def from_land(v):
        if v not in on_land:
            seen, stack = set(), [v]
            while stack:
                x = stack.pop()
                if x in seen: continue
                seen.add(x); stack.extend(deps.get(x, ()))
            on_land[v] = bool(seen & set(land_var)) or any(x.split('.')[0] in lands for x in seen)
        return on_land[v]

    memo = {}

    def var(v, depth):
        if v in land_var: raise PatchError('a land sample is used whole')
        if not from_land(v): return {(v,): 1.0}
        if defs.get(v) is None or depth > 64: raise PatchError('a land layer reaches the colour through a branch')
        if v not in memo: memo[v] = poly(defs[v], depth + 1)
        return memo[v]

    def poly(e, depth):
        e = e.strip()
        while e.startswith('(') and call_args(e, 0)[1] == len(e): e = e[1:-1].strip()
        if _NUMBER.fullmatch(e): return {(): float(e)} if float(e) != 0.0 else {}
        if re.fullmatch(r'_\d+', e): return var(e, depth)
        c = re.fullmatch(r'(_\d+)\.([xyzw])', e)
        if c and c[1] in land_var:
            sw = samples[land_var[c[1]]].swizzle
            if 'xyzw'.index(c[2]) >= len(sw): raise PatchError('a land sample component that was not fetched')
            return {(f'{_LAND}{land_var[c[1]]}.{sw["xyzw".index(c[2])]}',): 1.0}
        if (a := _whole_call(e, 'fma')) and len(a) == 3: return _padd(_pmul(poly(a[0], depth), poly(a[1], depth)), poly(a[2], depth))
        for name, op in (('spvFAdd', '+'), ('spvFSub', '-'), ('spvFMul', '*')):
            if (a := _whole_call(e, name)) and len(a) == 2:
                x, y = poly(a[0], depth), poly(a[1], depth)
                return _pmul(x, y) if op == '*' else _padd(x, y, 1.0 if op == '+' else -1.0)
        for op in (' + ', ' - ', ' * '):
            parts = _top_split(e, op)
            if len(parts) < 2: continue
            acc = poly(parts[0], depth)
            for p in parts[1:]:
                acc = _pmul(acc, poly(p, depth)) if op == ' * ' else _padd(acc, poly(p, depth), 1.0 if op == ' + ' else -1.0)
            return acc
        if e.startswith('-'): return _padd({}, poly(e[1:], depth), -1.0)
        if any(v in land_var or from_land(v) for v in _VAR_RE.findall(e)):
            raise PatchError('a land layer reaches the colour through more than sums and products')
        return {(f'({e})',): 1.0}                                         # a uniform, an input, a quotient of other things: one factor

    weights = [None] * len(lands)
    try:
        for ch in 'xyz':
            w = [m[1] for _, l in msl.body() if (m := re.match(rf'^    out\.{out_name}\.{ch} = (.*);$', l))]
            if len(w) != 1 or sum(bool(re.match(rf'^\s*out\.{out_name}(\.{ch})? = ', l)) for _, l in msl.body()) != 1:
                raise PatchError('the colour target is not written once, outside any branch')
            got = [{} for _ in lands]
            for term, coef in poly(w[0], 0).items():
                layer = [f for f in term if f.startswith(_LAND)]
                if not layer: continue                                    # the colour's other parts
                if len(layer) > 1: raise PatchError('land samples multiply each other in the colour')
                i, c = int(layer[0][len(_LAND):].split('.')[0]), layer[0][-1]
                if c != ch: raise PatchError("a land layer's channels are mixed in the colour")
                rest = tuple(f for f in term if f != layer[0])
                got[i][rest] = got[i].get(rest, 0.0) + coef
            for i, g in enumerate(got):
                if not g: raise PatchError('a land layer does not reach the colour target')
                if weights[i] is None: weights[i] = g
                elif weights[i] != g: raise PatchError("a land layer's weight differs between red, green and blue")
    except PatchError as e:
        return None, str(e)
    last = max(s.line for s in samples)
    exprs = []
    for g in weights:
        for term in g:
            for v in {v for f in term for v in _VAR_RE.findall(f)}:
                if defs.get(v) is None or not where[v][1]: return None, "a land layer's weight is set in a branch"
                last = max(last, where[v][0])
        exprs.append(' + '.join((' * '.join(term) if coef == 1.0 and term else ' * '.join((repr(coef),) + term)) for term, coef in sorted(g.items())))
    return [(m, s, x) for m, s, x in zip(lands, samples, exprs)], last


def terrain_hook(msl, lands, blend):
    """Whether a terrain G-buffer shader (no one albedo: land layers under a blend map) can take shell grass →
    ((layers with their weights, line), None) or (None, why not). One or two land layers: nxr_grass or nxr_grass2."""
    if len(lands) > 2: return None, 'more than two land layers'
    if blend and len(lands) < 2:
        # one land layer times a blend map channel is a layer drawn on its own, to the texture another pass lays over the
        # ground (FE3H's sRtt): its colour is not the ground's, and its shells would be drawn into that texture
        return None, 'one land layer under a blend map: a layer drawn on its own, not the ground'
    found, line = terrain_weights(msl, lands)
    return ((found, line), None) if found else (None, line)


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
            viewport=None, view_matrix=None, light_world=None, uniforms=None, pom_lod=None, land0=None, land1=None, blend=None, **_):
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

    land0 / land1 / blend: a terrain shader's land layer textures and its blend map (any may be absent). With grass=True
    a shader that has no albedo to take the hook at gets it from its land layers where their per-pixel weights in the
    colour target are found (terrain_weights): `grass_terrain` in the report, else `grass_off` says why not.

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
    # A terrain shader has no one albedo: its colour is land layers under per-pixel weights. Where those are found the hook goes
    # in further down the body, once they are known (still outside any branch): the weight is each layer's share of the colour
    # where the host says that layer's texture is a tagged one, the blades stand in that layer's uv and take its texture's colour
    # (of two tagged layers, the one with the larger share at the pixel), and the colour target as a whole goes through
    # nxr_grass_albedo at the end of the body. Mode 0: no discard, the colour as it was.
    lands = [m for m in (land0, land1) if tex2d(m)]
    terrain = None
    if grass and greg is None and lands and not base:
        terrain, twhy = terrain_hook(msl, lands, blend if tex2d(blend) else None)
        if terrain is None: gwhy = twhy
    if grass and greg is None and terrain is None: report['grass_off'] = gwhy
    if terrain is not None:
        layers, line = terrain
        if not msl.has_fragcoord:
            msl.add_entry_param('float4 gl_FragCoord', '[[position]]'); msl.has_fragcoord = True
        msl.add_entry_param('constant nxr_grass_params& nxr_grass_c', f'[[buffer({int(grass_buffer)})]]')
        part = [(s.coord, f'nxr_grass_weight(nxr_grass_c, {texture_reg(m)}u) * ({w})', msl.texture(m)[0]) for m, s, w in layers]
        if len(part) == 1:
            uv_, w_, tex_ = part[0]
            call = f'nxr_grass(nxr_grass_c, {uv_}, float({tex_}.get_width()) / float(max({tex_}.get_height(), 1u)), gl_FragCoord, {w_}, {tex_})'
        else: call = 'nxr_grass2(nxr_grass_c, gl_FragCoord, ' + ', '.join(', '.join(x) for x in part) + ')'
        msl.insert_after(line, [f'    nxr_grass_hit nxr_gh = {call};', '    if (nxr_gh.kill) discard_fragment();'])
        o = msl.outputs[0][1]
        msl.insert_before_return([f'    out.{o}.xyz = nxr_grass_albedo(nxr_gh, out.{o}.xyz);'])
        report['grass'] = report['grass_terrain'] = True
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
            pom_call = f'nxr_env_pom(nxr_normal, {AUV if at_albedo else uv}, gl_FragCoord' + (', nxr_lv)' if rows else ')')
            if grass and greg is not None:
                top.append(f'    float4 {POM} = float4(0.0, 0.0, 1.0, 0.0);')
                top.append(f'    if (nxr_gh.mode != 2u) {POM} = {pom_call};')
            else:
                top.append(f'    float4 {POM} = {pom_call};')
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
    shell_guard = bool(grass and greg is not None)
    for s, c in nh:
        if at_albedo:
            ng = f'nxr_gx{s.var}, nxr_gy{s.var}' if s.line in moved else f'dfdx({s.coord}), dfdy({s.coord})'
            rhs = f'nxr_env_normal_at({c}, nxr_normal, {AUVP}, {AGX}, {AGY}, {ng})'
        else:
            rhs = f'nxr_env_normal({c}, nxr_normal, {moved.get(s.line, s.coord)})'
        expr = f'(nxr_gh.mode == 2u) ? {c} : {rhs}' if shell_guard else rhs
        msl.insert_after(s.line, [f'{s.ind}{c} = {expr};'])
    for s, c in gh:
        args = f'{AUVP}, {AGX}, {AGY}' if at_albedo else moved.get(s.line, s.coord)
        rhs = f'nxr_env_gloss({c}, nxr_rough, {args})'
        expr = f'(nxr_gh.mode == 2u) ? {c} : {rhs}' if shell_guard else rhs
        msl.insert_after(s.line, [f'{s.ind}{c} = {expr};'])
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
from . import epd_grade as _epd_grade  # noqa: E402,F401  (registers epd_agx, epd_bloom)
from . import universal_post as _universal_post  # noqa: E402,F401  (registers cas_sharpen, universal_post, god_rays_fx, ssr_fx)
from . import detail_layers as _detail_layers  # noqa: E402,F401  (registers detail_layers)
from . import corner_light as _corner_light  # noqa: E402,F401  (registers corner_light)
from . import sun_rays as _sun_rays  # noqa: E402,F401  (registers sun_rays)
from . import clear_tone as _clear_tone  # noqa: E402,F401  (registers clear_tone)
from . import showcase as _showcase  # noqa: E402,F401  (registers showcase_light, showcase_leaf, showcase_cloth)
from . import pixel_scale as _pixel_scale  # noqa: E402,F401  (registers pixel_scale)


KERNEL_PATCHERS = {'pixel_scale'}      # those that also take a compute shader (msl.Kernel)


def takes(patcher, name):
    """Whether a patcher asks for the argument `name` (such as `uniforms`, the shader's reflection)"""
    return patcher in PATCHERS and name in inspect.signature(PATCHERS[patcher]).parameters


def apply(text, patch_id, patcher, **params):
    """Patch one shader's MSL → (new text, report). Raises PatchError when the hook is missing or the patch is already in."""
    kernel = '\nkernel void main0(' in text
    if kernel and patcher not in KERNEL_PATCHERS: raise PatchError('a compute shader, which this patcher does not take')
    msl = Kernel(text) if kernel else Msl(text)
    if patch_id in msl.patched: raise PatchError(f'already patched with `{patch_id}`')
    report = PATCHERS[patcher](msl, **params)
    msl.mark(patch_id)
    return msl.text(), report
