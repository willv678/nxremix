"""env_light: the world deferred lighting pass's sun / shade balance and a GGX sun specular.

The engine's deferred directional lighting shader (FE3H: ENV_WORLD deferred_light, the PBDS
technique) lights every world pixel from three directional lights (litDir / litCol: the sun and
two flat fills), an ambient irradiance probe, a reflection probe and a light propagation volume,
with the sun shadowed by the screen-space shadow buffer and the G-buffer's baked visibility.

Hooks, all found by structure in every permutation:

* sun colour: every read of litCol[0]'s row is multiplied by NXR_SUN_K, litCol[1] and [2] by
  NXR_FILL_K (a substitution inside the existing statements: the uniform is read inline);
* ambient: right after each rgb sample of the irradiance probe, the reflection probe and the LPV,
  the sample is scaled (NXR_AMB_K, NXR_AMB_SPEC_GAIN, NXR_LPV_GAIN);
* GGX: the sun's N.L chain (N * -litDir[0].x, fma(N.y, -litDir[0].y, ..), fma(N.z, ..), clamped)
  gives the world normal and N.L; the half-vector terms (V + -litDir[0]) give the view vector; the
  G-buffer fetches give gloss (target 1 z), albedo and metalness (target 0), baked light and sun
  visibility (target 2 x / y); the shadow buffer sample, when there is one, the real-time shadow.
  The specular is added to colour output 0 before the body returns. A permutation that samples a
  shadow map directly (no shadow buffer) gets no GGX: its real-time shadow is not one value we can
  read, and an unshadowed highlight is worse than none.
"""
import re

from .msl import Msl, PatchError, SET, _DECL

ROW_RE = r'\(\*' + re.escape(SET) + r'\.fp_c3\)\._m0\[{row}\]\.([xyz])\b'


def _row(uniforms, name, default):
    u = (uniforms or {}).get(name)
    return u[1] // 16 if u else default


def _decls(msl):
    """var → (line, indent, type, expr) of every single-assignment statement of the body."""
    out = {}
    for i, l in msl.body():
        m = _DECL.match(l)
        if m: out[m['var']] = (i, m['ind'], m['type'], m['expr'])
    return out


def find_sun_terms(msl, dir_row):
    """→ {'n': [3 exprs], 'v': [3 exprs], 'ndl': var} for the sun's N.L chain and view vector, or raises PatchError."""
    d = _decls(msl)
    top = {v for v, (_, ind, _, _) in d.items() if ind == '    '}
    neg = {}
    for v, (_, _, _, e) in d.items():
        m = re.fullmatch(r'-\(\*' + re.escape(SET) + r'\.fp_c3\)\._m0\[' + str(dir_row) + r'\]\.([xyz])', e)
        if m: neg.setdefault(m[1], []).append(v)
    if set(neg) != set('xyz'): raise PatchError('no -litDir[0] terms')
    comp = {v: c for c, vs in neg.items() for v in vs}
    view, chains = {}, {}
    for v, (_, ind, _, e) in d.items():
        if ind != '    ': continue
        m = re.fullmatch(r'(?P<a>[\w.()<>\[\] ]+?) \+ (?P<b>_\d+)', e)
        if m and m['b'] in comp and comp[m['b']] not in view: view[comp[m['b']]] = m['a']; continue
        m = re.fullmatch(r'(?P<a>_\d+) \* (?P<b>_\d+)', e)
        if m and m['b'] in comp: chains[v] = ({comp[m['b']]: m['a']}, None); continue
        m = re.fullmatch(r'fma\((?P<a>_\d+), (?P<b>_\d+), (?P<acc>_\d+)\)', e)
        if m and m['b'] in comp and m['acc'] in chains:
            n, _ = chains[m['acc']]
            chains[v] = ({**n, comp[m['b']]: m['a']}, m['acc'])
    full = [v for v, (n, _) in chains.items() if set(n) == set('xyz')]
    ndl = None
    for v, (_, ind, _, e) in d.items():
        m = re.fullmatch(r'precise::clamp\((_\d+), 0\.0, 1\.0\)', e)
        if m and m[1] in full and ind == '    ': ndl, last = v, m[1]; break
    if not ndl: raise PatchError('no clamped sun N.L')
    if set(view) != set('xyz'): raise PatchError('no view vector (half-vector terms)')
    n = chains[last][0]
    for e in list(n.values()) + list(view.values()):
        for w in re.findall(r'\b_\d+\b', e):
            if w not in top: raise PatchError(f'sun term `{w}` is not at the body\'s top level')
    return {'n': [n[c] for c in 'xyz'], 'v': [view[c] for c in 'xyz'], 'ndl': ndl}


def _fetch(msl, member, ch):
    """The expression of channel(s) `ch` of the first top-level texel fetch of `member`, or None."""
    if not member: return None
    for line, var, t, sw in msl.reads(member):
        if not msl.lines[line].startswith('    ') or msl.lines[line].startswith('     '): continue
        if all(c in sw for c in ch):
            return var if t == 'float' else var + '.' + ''.join('xyzw'[sw.index(c)] for c in ch)
    return None


def _scale_samples(msl, member, k):
    if not member or member not in msl.members: return 0
    n = 0
    for s in msl.samples(member):
        if s.type not in ('float3', 'float4'): continue
        tgt = s.var if s.type == 'float3' or not k.startswith('NXR_AMB_K') else s.var + '.xyz'
        msl.insert_after(s.line, [f'{s.ind}{tgt} *= {k};'])
        n += 1
    return n


def env_light(msl, amb_dif=None, amb_spec=None, lpv=None, gbuf0=None, gbuf1=None, gbuf2=None, shadow=None, shadow_map=None,
              uniforms=None, defines=None, ggx=True, **_):
    """amb_dif / amb_spec / lpv / gbuf0..2 / shadow: argument-buffer members (any may be absent)."""
    if 0 not in msl.outputs: raise PatchError('no colour output 0')
    dir_row = _row(uniforms, 'litDir', 0)
    col_row = _row(uniforms, 'litCol', 3)
    occ_row = _row(uniforms, 'vOccRate', 53)
    report = {'sun_reads': 0, 'fill_reads': 0, 'amb_hooks': 0, 'ggx': False}
    for row, k, key in ((col_row, 'NXR_SUN_K', 'sun_reads'), (col_row + 1, 'NXR_FILL_K', 'fill_reads'), (col_row + 2, 'NXR_FILL_K', 'fill_reads')):
        rx = re.compile(ROW_RE.format(row=row))
        for i, l in msl.body():
            new, n = rx.subn(lambda m: f'({m[0]} * {k}.{m[1]})', l)
            if n: msl.lines[i] = new; report[key] += n
    if not report['sun_reads']: raise PatchError('no read of the sun colour uniform')
    report['amb_hooks'] += _scale_samples(msl, amb_dif, 'NXR_AMB_K')
    report['amb_hooks'] += _scale_samples(msl, amb_spec, 'NXR_AMB_SPEC_GAIN')
    report['amb_hooks'] += _scale_samples(msl, lpv, 'NXR_LPV_GAIN')
    from .patchers import module_text
    msl.add_module('env_light', module_text('env_light.metal', defines))
    if not ggx: report['ggx_off'] = 'set off'; return report
    try: t = find_sun_terms(msl, dir_row)
    except PatchError as e: report['ggx_off'] = str(e); return report
    gloss, albedo, metal = _fetch(msl, gbuf1, 'z'), _fetch(msl, gbuf0, 'xyz'), _fetch(msl, gbuf0, 'w')
    bake, sunvis = _fetch(msl, gbuf2, 'x'), _fetch(msl, gbuf2, 'y')
    if not (gloss and albedo and metal and bake and sunvis): report['ggx_off'] = 'G-buffer fetches not found'; return report
    vis = f'max({sunvis}, 0.0)'
    if shadow and shadow in msl.members:
        sh = [s for s in msl.samples(shadow) if s.type == 'float' and s.ind == '    ']
        if not sh: report['ggx_off'] = 'no top-level shadow buffer sample'; return report
        msl.insert_after(sh[0].line, [f'{sh[0].ind}{sh[0].var} = nxr_light_shadow_all({sh[0].var});'])   # the game's own sun diffuse too
        report['shadow_pow'] = True
        vis = f'precise::min(precise::max({sh[0].var}, 0.0), {vis})'
    elif shadow_map and shadow_map in msl.members:
        report['ggx_off'] = 'shadow map sampled directly'; return report
    c3 = f'(*{SET}.fp_c3)._m0'
    o = f'out.{msl.outputs[0][1]}'
    msl.insert_before_return([
        f'    float nxr_l_vis = {vis} * mix(1.0, {bake}, {c3}[{occ_row}].x);',
        f'    {o}.xyz += nxr_ggx_sun(float3({", ".join(t["n"])}), float3({", ".join(t["v"])}), -{c3}[{dir_row}].xyz, {t["ndl"]}, '
        f'{gloss}, {albedo}, {metal}, {c3}[{col_row}].xyz * NXR_SUN_K, nxr_l_vis);',
    ])
    report['ggx'] = True
    return report
