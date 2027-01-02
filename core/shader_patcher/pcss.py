"""pcss: contact-hardening soft shadows for the engine's sun shadow map (core/shaders/env_pcss.metal).

Two hooks, either or both in one shader, found by structure:

* resolve: a shader that carries a world position into the shadow map's space with the world-to-shadow matrices
  (FE3H: the SDW screen-space shadow resolve, and the deferred lighting permutations that sample sShadow
  themselves) ends its filter in `base - (four lookups) * fade / 4`, which the translator writes as
  `float X = fma(sum_times_fade, -0.25, base);` (the character lighting permutations that sample the map take sixteen
  lookups of one cascade with no rectangle: `-0.0625`, and the whole texture). Right after that statement X is set again to
  `base - nxr_pcss(...)`. The game's sixteen samples then feed nothing and the compiler drops them. The position
  in each cascade's space is the last term of the matrix product (`fma(w, mW2S[c] row 3 . component, ..)`, one
  top-level statement a component); the matrix scale, the cascade plane, the fade plane and the cascade rectangles
  are read from the uniform buffer at the offsets the shader's reflection gives. With the scene depth and the
  projection-to-world matrix the call also gets the view depth, for the distance LOD. A shader with other textures than
  the map and the depth is a lighting pass at the full render size: it is left stock (the patch is refused with the
  reason) unless the recipe passes `full_size`; then it gets NXR_PCSS_QUAD_SPLIT with DIRECT_TAPS (one disk a 2x2
  quad, a quarter of its taps a pixel), unless the recipe's defines say otherwise.

* filter: a shader that reads the resolved shadow buffer (the deferred lighting passes) gets
  `v = nxr_pcss_filter(buffer, uv, v);` after each top-level sample of it. When env_light's shadow power is in
  the same set, apply pcss after it: the lines of a later patch go nearest the sample, so the filter then runs on
  the buffer's own value and the power on its result.

* sun: a world lighting pass takes `min(shadow, max(baked sun, 0.01))`. Right after it the value is set again to
  nxr_pcss_sun(shadow, baked): the same in the open, a soft partial shadow where no sun reaches (see env_pcss.metal).

* dark: `if (shadow <= 0) colour += -0.05;`, channel by channel, becomes nxr_pcss_dark: the same at a full shadow in a bright
  place, faded in with the shadow, and a share of each channel is always left.

A shader with none of these hooks raises PatchError. The forward-lit materials that take their shadow coordinate from
the vertex shader have no matrix in the pixel shader and are left alone.
"""
import re

from .msl import PatchError, SET

# Tap counts a 2x2 quad for a full-size pass in split mode (3 search and 5 filter gathers a pixel): the most that stayed
# under 1 ms at 4K in the preview (docs/pcss_handoff.md, section 4).
DIRECT_TAPS = {'NXR_PCSS_BLOCKER_TAPS': '12', 'NXR_PCSS_PCF_TAPS': '20'}
C3 = r'\(\*' + re.escape(SET) + r'\.{buf}\)\._m0\[{row}\]'


def _rows(uniforms, name, need=1):
    """First float4 row of uniform `name` in block 0 (the argument buffer's fp_c3), or None."""
    u = (uniforms or {}).get(name)
    if not u: return None
    block, offset, _, count = u
    if block != 0 or offset < 0 or offset % 16 or count < need: return None
    return offset // 16


def _row_expr(buf, row): return f'(*{SET}.{buf})._m0[{row}]'


def _last_terms(msl, buf, row):
    """The four statements `float _n = fma(_w, <buf>[row].c, _acc);` (c = x, y, z, w) at the body's top level → [4 vars], or None."""
    out = []
    for c in 'xyzw':
        rx = re.compile(r'^    float (_\d+) = fma\(_\d+, ' + C3.format(buf=buf, row=row) + r'\.' + c + r', _\d+\);$')
        hit = [m[1] for _, l in msl.body() if (m := rx.match(l))]
        if len(hit) != 1: return None
        out.append(hit[0])
    return out


def _reaches(msl, var, member):
    d, seen, stack = msl.deps(), set(), [var]
    while stack:
        x = stack.pop()
        if x in seen: continue
        seen.add(x); stack.extend(d.get(x, ()))
    return member in seen or any(x.startswith(member + '.') for x in seen)


def find_resolve(msl, shadow_map, uniforms, buf='fp_c3'):
    """→ the pieces of the resolve hook, or raises PatchError naming the first one missing."""
    if not shadow_map or shadow_map not in msl.members or msl.members[shadow_map][0] != 'texture2d<float>':
        raise PatchError('no shadow map texture')
    if not msl.samples(shadow_map): raise PatchError('no sample of the shadow map')
    if buf not in msl.members: raise PatchError(f'no uniform buffer `{buf}`')
    mat, of, fade = _rows(uniforms, 'mW2S'), _rows(uniforms, 'vSMOf'), _rows(uniforms, 'sdplane')
    if mat is None: raise PatchError('no world-to-shadow matrix (mW2S) in the pixel shader: the shadow coordinate comes from the vertex shader')
    if fade is None: raise PatchError('no fade plane (sdplane) uniform')
    s0 = _last_terms(msl, buf, mat + 3)
    if not s0: raise PatchError('the shadow-space position (last term of mW2S[0]) was not found')
    two = (of is not None and uniforms['mW2S'][3] >= 2 and uniforms['vSMOf'][3] >= 2 and _rows(uniforms, 'vS2VZ') is not None)
    s1 = _last_terms(msl, buf, mat + 7) if two else None
    hooks = [(i, m) for i, l in msl.body() if (m := re.match(r'^(?P<ind>\s*)float (?P<var>_\d+) = fma\((?P<sum>_\d+), -0\.(?:25|0625), (?P<base>[^;]+)\);$', l))]
    hooks = [(i, m) for i, m in hooks if _reaches(msl, m['sum'], shadow_map)]
    if len(hooks) != 1: raise PatchError(f'{len(hooks)} statements of the form base - shadow sum / 4 or / 16 (need exactly one)')
    line, m = hooks[0]
    if m['ind'] != '    ': raise PatchError('the shadow sum is not at the body\'s top level (the call takes screen derivatives)')
    return {'line': line, 'var': m['var'], 'base': m['base'], 's0': s0, 's1': s1, 'mat': mat, 'of': of, 'fade': fade,
            'split': _rows(uniforms, 'vS2VZ') if s1 else None}


def _viewz(msl, depth, uniforms, buf):
    """View depth expression from the scene depth fetch and mP2W, or None."""
    p = _rows(uniforms, 'mP2W')
    if p is None or not depth or depth not in msl.members: return None
    for line, var, t, sw in msl.reads(depth):
        if msl.lines[line].startswith('    ') and not msl.lines[line].startswith('     ') and t == 'float' and sw == 'x':
            return f'nxr_pcss_viewz({var}, {_row_expr(buf, p + 2)}.w, {_row_expr(buf, p + 3)}.w)'
    return None


def find_sun(msl, *shadows):
    """The world light's `min(shadow, max(baked, 0.01))` → (line, result, shadow, baked), or None. The translator writes the min behind a
    both-are-zero test: `float X = precise::min(as_type<float>(S), as_type<float>(B));` then `float V = c ? as_type<float>(d) : X;`. A newer one
    leaves out an as_type that changes nothing, so either side may be the plain float. S and B are returned as they stand in the min."""
    floor = {m[1] for _, l in msl.body() if (m := re.match(r'^    float (_\d+) = precise::max\(_\d+, 0\.01000\d*\);$', l))}
    shadows = [s for s in shadows if s and s in msl.members]
    if not floor or not shadows: return None
    body = list(msl.body()); deps = msl.deps()
    for _, l in body:
        m = re.match(r'^    float (_\d+) = precise::min\((as_type<float>\(_\d+\)|_\d+), (as_type<float>\(_\d+\)|_\d+)\);$', l)
        if not m: continue
        for s, b in ((m[2], m[3]), (m[3], m[2])):
            sv, bv = (re.search(r'_\d+', x)[0] for x in (s, b))
            if not (bv in floor or floor & set(deps.get(bv, ()))) or not any(_reaches(msl, sv, t) for t in shadows): continue
            for i, k in body:
                if v := re.match(rf'^    float (_\d+) = _\d+ \? as_type<float>\(_\d+\) : {m[1]};$', k): return i, v[1], s, b
    return None


def find_dark(msl, shadow):
    """The switch on a full shadow → (line of `bool C = shadow <= const;`, C, shadow, [(line, result, colour, constant)]), or None."""
    if not shadow or shadow not in msl.members: return None
    sampled = {s.var for s in msl.samples(shadow)}; body = list(msl.body()); K = C3.format(buf='fp_c1', row=r'\d+') + r'\.[xyzw]'
    for i, l in body:
        m = re.match(r'^    bool (_\d+) = (_\d+) <= ' + K + ';$', l)
        if not m or m[2] not in sampled: continue
        adds, inside = [], False
        for j, k in body:
            if k == f'    if ({m[1]})': inside = True
            elif k == '    }': inside = False
            elif inside and (a := re.match(rf'^        float (_\d+) = (_\d+) \+ ({K});$', k)): adds.append((j, a[1], a[2], a[3]))
        if len(adds) == 3: return i, m[1], m[2], adds
    return None


FULL_SIZE_OFF = 'the shadow map is sampled at the full render size with no buffer filter after it: left stock (full_size)'


def pcss(msl, shadow_map=None, shadow=None, depth=None, uniforms=None, defines=None, buf='fp_c3', resolve=True, filter=True, full_size=False, sun=True, **_):  # noqa: A002
    """shadow_map: the shadow map (sShadow); shadow: the resolved shadow buffer (sShadowBuffer); depth: the scene
    depth (sDepth). Argument-buffer members, any may be absent. uniforms: the shader's reflection."""
    from .patchers import module_text
    report = {'resolve': False, 'filter_hooks': 0}
    defines = dict(defines or {})
    why = None
    if resolve and shadow_map and shadow_map in msl.members:
        try: h = find_resolve(msl, shadow_map, uniforms, buf)
        except PatchError as e: h, why = None, str(e)
        # A lighting pass that samples the map itself (it has other textures than the map and the depth) runs at the full
        # render size with nothing to filter it afterwards: PCSS there is grainy inside the budget and clean only at about
        # 2 ms at 4K (docs/pcss_handoff.md, section 4). Left stock unless the recipe says full_size.
        direct = any(ty.startswith(('texture', 'depth')) and m not in (shadow_map, depth) for m, (ty, _) in msl.members.items())
        if h and direct and not full_size: h, why = None, FULL_SIZE_OFF
        if h:
            if not msl.has_fragcoord:
                msl.add_entry_param('float4 gl_FragCoord', '[[position]]'); msl.has_fragcoord = True
            r = lambda row: _row_expr(buf, row)                                              # noqa: E731
            m0, m1 = h['mat'], h['mat'] + 4 if h['s1'] else h['mat']
            s1 = h['s1'] or h['s0']
            vz = _viewz(msl, depth, uniforms, buf)
            ind = '    '
            rect0 = r(h['of']) if h['of'] is not None else 'float4(1.0, 1.0, 0.0, 0.0)'     # no cascade rectangle: the whole texture
            msl.insert_after(h['line'], [
                f'{ind}float4 nxr_ps0 = float4({", ".join(h["s0"])}), nxr_ps1 = float4({", ".join(s1)});',
                f'{ind}float3 nxr_pp0 = nxr_ps0.xyz / nxr_ps0.w, nxr_pp1 = nxr_ps1.xyz / nxr_ps1.w;',
                f'{ind}{h["var"]} = {h["base"]} - nxr_pcss({msl.texture(shadow_map)[0]}, nxr_ps0, nxr_ps1, nxr_pp0, nxr_pp1, '
                f'dfdx(nxr_pp0), dfdy(nxr_pp0), dfdx(nxr_pp1), dfdy(nxr_pp1), '
                f'nxr_pcss_scale({r(m0)}, {r(m0 + 1)}, {r(m0 + 2)}), nxr_pcss_scale({r(m1)}, {r(m1 + 1)}, {r(m1 + 2)}), '
                f'{r(h["split"]) if h["split"] is not None else "float4(0.0, 0.0, 0.0, -1.0)"}, {r(h["fade"])}, '
                f'{rect0}, {r(h["of"] + 1) if h["s1"] else rect0}, gl_FragCoord.xy, {vz or "-1.0"});'])
            report.update(resolve=True, cascades=2 if h['s1'] else 1, lod=bool(vz))
            if direct:                                                # one disk a 2x2 quad, a quarter of its taps a pixel
                defines.setdefault('NXR_PCSS_QUAD_SPLIT', '1'); report['split'] = True
                if defines['NXR_PCSS_QUAD_SPLIT'] not in ('0', '0.0'):
                    for k, v in DIRECT_TAPS.items(): defines.setdefault(k, v)
    if filter and shadow and shadow in msl.members and msl.members[shadow][0] == 'texture2d<float>':
        tex = msl.texture(shadow)[0]
        for s in msl.samples(shadow):
            if s.type != 'float' or s.ind != '    ' or s.extra: continue
            msl.insert_after(s.line, [f'{s.ind}{s.var} = nxr_pcss_filter({tex}, {s.coord}, {s.var});'])
            report['filter_hooks'] += 1
    if sun and (h := find_sun(msl, shadow, shadow_map)):
        msl.insert_after(h[0], [f'    {h[1]} = nxr_pcss_sun({h[2]}, {h[3]});']); report['sun'] = True
    if sun and (h := find_dark(msl, shadow)):
        msl.insert_after(h[0], [f'    {h[1]} = true;'])
        for line, var, colour, k in h[3]: msl.insert_after(line, [f'        {var} = nxr_pcss_dark({colour}, {k}, {h[2]});'])
        report['dark'] = True
    if not report['resolve'] and not report['filter_hooks'] and not report.get('sun'):
        raise PatchError(why or 'no shadow map filter and no shadow buffer read to hook')
    if why: report['resolve_off'] = why
    msl.add_module('env_pcss', module_text('env_pcss.metal', defines))
    return report


def apply(text, patch_id='pcss', **params):
    """Patch one shader's MSL → (new text, report): patchers.apply with this patcher."""
    from . import patchers
    return patchers.apply(text, patch_id, 'pcss', **params)
