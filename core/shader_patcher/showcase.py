"""The showcase look: patchers for showcase_light, showcase_leaf and showcase_cloth (core/shaders/showcase_*.metal).

showcase_light   env_light with a sky dome for the ambient, materials told apart, light through leaves, and clear near air;
showcase_leaf    the G-buffer shader of tree leaves: less baked darkness, a tag for the lighting pass;
showcase_cloth   the character shader as char_npr_p6 leaves it, with a sky sheen on dark cloth under the rim.
Every hook is found by structure and one that is not there is reported, never guessed.
"""
import re

from . import patchers
from .env_light import _decls, _fetch, _row, env_light, find_sun_terms
from .msl import PatchError, SET, call_args, split_args


def _haze_end(msl):
    """→ (keep, far): three variables each, when the pass ends in out.c = fma(keep, scene - far, far); or None."""
    d = _decls(msl); top = {v for v, (_, ind, _, _) in d.items() if ind == '    '}; member = msl.outputs[0][1]; keep, far = [], []
    for c in 'xyz':
        m = next((m for _, l in msl.body() if (m := re.fullmatch(rf'    out\.{member}\.{c} = (_\d+);', l))), None)
        e = m and m[1] in d and re.fullmatch(r'fma\((_\d+), (_\d+), (_\d+)\)', d[m[1]][3])
        a = e and e[2] in d and re.fullmatch(r'_\d+ \+ (_\d+)', d[e[2]][3])
        if not a or a[1] not in d or d[a[1]][3] != f'-{e[3]}' or not {e[1], e[3]} <= top: return None
        keep.append(e[1]); far.append(e[3])
    return keep, far


def showcase_light(msl, amb_dif=None, gbuf0=None, gbuf1=None, gbuf2=None, shadow=None, water=None, uniforms=None, defines=None, light_defines=None, **kw):
    """water: a member only the water's pass has (its G-buffer target 2 holds no light, so it gets no highlight, leaf or paint)."""
    wet = bool(water and water in msl.members); c3 = f'(*{SET}.fp_c3)._m0'
    sun = f'{c3}[{_row(uniforms, "litCol", 3)}].xyz'; l = f'-{c3}[{_row(uniforms, "litDir", 0)}].xyz'
    report = {'water': wet}; o = f'out.{msl.outputs[0][1]}.xyz'
    haze = _haze_end(msl); gloss, albedo = _fetch(msl, gbuf1, 'z'), _fetch(msl, gbuf0, 'xyz')
    fetch = next((i for i, v, _, _ in msl.reads(gbuf0) if albedo == f'{v}.xyz'), None) if albedo else None
    early = next((i for i, v, _, _ in msl.reads(gbuf1) if gloss and gloss.startswith(v)), None) if gloss else None
    domes = []
    for s in msl.samples(amb_dif) if amb_dif in msl.members else []:
        m = re.search(r'\b(_\d+)\b', s.coord); d = _decls(msl); v = m and d.get(m[1])
        up = v and re.fullmatch(r'float3\(_\d+, (_\d+), _\d+\)', v[3])
        if up: domes.append((s, up[1]))
    report.update(env_light(msl, amb_dif=None, gbuf0=gbuf0, gbuf1=gbuf1, gbuf2=gbuf2, shadow=shadow, uniforms=uniforms, defines=light_defines, ggx=not wet, **kw))
    msl.add_module('showcase_light', patchers.module_text('showcase_light.metal', defines))
    for s, up in domes:
        t = s.var if s.type == 'float3' else s.var + '.xyz'
        msl.insert_after(s.line, [f'{s.ind}{t} = nxr_show_sky({t} * NXR_AMB_K, {up}, {sun});'])
    report['dome'] = len(domes)
    if fetch is not None and early is not None and early < fetch and not wet:
        msl.insert_after(fetch, [f'    {albedo} = nxr_show_paint({albedo}, {gloss});']); report['paint'] = True
    end = []
    if haze:
        end.append(f'    {o} = nxr_show_air({o}, float3({", ".join(haze[0])}), float3({", ".join(haze[1])}), {sun});'); report['air'] = True
    if report.get('ggx'):
        t = find_sun_terms(msl, _row(uniforms, 'litDir', 0))
        end.append(f'    {o} += nxr_show_leaf(float3({", ".join(t["n"])}), float3({", ".join(t["v"])}), {l}, {albedo}, {gloss}, {sun} * NXR_SUN_K, nxr_l_vis);'); report['leaf'] = True
    if wet: end.append(f'    {o} = nxr_show_water({o});')
    if not domes and not end: raise PatchError('nothing of the showcase light fits this shader')
    msl.insert_before_return(end)
    return report


def showcase_leaf(msl, defines=None, **_):
    if not {0, 1, 2} <= set(msl.outputs): raise PatchError('not a G-buffer shader with three targets')
    a, n, b = (f'out.{msl.outputs[i][1]}' for i in range(3))
    msl.add_module('showcase_leaf', patchers.module_text('showcase_leaf.metal', defines))
    msl.insert_before_return([f'    {a}.xyz = nxr_leaf_color({a}.xyz);', f'    {n}.z = nxr_leaf_tag({n}.z);',
                              f'    {b}.x = nxr_leaf_open({b}.x, NXR_LEAF_BAKED.x);', f'    {b}.y = nxr_leaf_open({b}.y, NXR_LEAF_BAKED.y);'])
    return {'leaf': True}


def showcase_cloth(msl, defines=None, **_):
    """After char_npr_p6: its rim call has the normal, the eye vector and the sun, and the sheen goes in front of it."""
    at = next(((i, l) for i, l in msl.body() if ' = nxr_blr_rim(' in l), None)         # the rim is a line of the body by now: patches chain on text
    if not at: raise PatchError('no rim call: this patch goes after char_npr_p6')
    i, l = at; args = split_args(call_args(l, l.index('nxr_blr_rim(') + len('nxr_blr_rim'))[0])
    lit, n, eye, _, sun, _ = args; start = l.index(lit + ' = ')
    msl.add_module('showcase_cloth', patchers.module_text('showcase_cloth.metal', defines))
    msl.lines[i] = f'{l[:start]}{lit} = nxr_blr_rim(nxr_cloth_sheen({lit}, {n}, {eye}, {sun}), ' + ', '.join(args[1:]) + l[l.rindex(');'):]
    return {'sheen': True}


patchers.PATCHERS.update(showcase_light=showcase_light, showcase_leaf=showcase_leaf, showcase_cloth=showcase_cloth)
