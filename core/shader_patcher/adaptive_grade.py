"""Patchers for core/shaders/adaptive_grade.metal: the scene-adaptive grade of the pre-UI composite.

    adaptive_grade   composite pass, after sun_post (with or without post_light) and the tonemap patch: the HDR the
                     tonemap takes is graded by the frame's environment weights, and the tonemapped value is guarded
                     against pure white and pure black
    grade_key        the game's luminance adaptation pass: the frame's mean scene luminance is packed into the low
                     bits of the 1x1 adapted exposure it writes (and its own read of last frame's value is unpacked),
                     so the composite gets the key from a sample it already takes

Not yet in patchers.PATCHERS: importing this module adds both (see docs/adaptive_grade_handoff.md for the one-line
registration). The helpers of patchers.py are imported inside the functions, as sun_post.py does.
"""
import re

from .msl import PatchError, call_args, split_args

MODULE = 'adaptive_grade.metal'


def _call(line, name):
    at = line.index(name + '(') + len(name)
    return split_args(call_args(line, at)[0])


def adaptive_grade(msl, adapted=None, own_bloom=False, defines=None, **_):
    """adapted: argument-buffer member of the 1x1 adapted exposure (None: no key, the module's default).
    own_bloom: the module adds the game's bloom texture itself, weighted by the environment (set post_light's
    NXR_PL_BLOOM_STRENGTH to 0.0 in the same set, or the bloom is there twice)."""
    from .patchers import comps, find_filmic, module_text
    body = msl.body()
    pl = next((i for i, l in body if 'nxr_sun_hdr = nxr_pl_post(' in l), None)
    sp = next((i for i, l in body if 'float3 nxr_sun_hdr = nxr_sun_post(' in l), None)
    if sp is None: raise PatchError('no sun_post hook: adaptive_grade follows sun_post in a set')
    ind = re.match(r'\s*', msl.lines[sp])[0]
    key, report = '1.0', {'key': False, 'bloom': False, 'ssr': False, 'guard': None}
    if adapted and adapted in msl.members:
        for s in msl.samples(adapted):
            c = comps(s.type, s.swizzle, s.var, 'x')
            if c and s.line < sp: key, report['key'] = c, True; break
    if pl is not None:
        _, uv, exposure, scene, bloom, has_bloom, _, depth, gbuf, sky = _call(msl.lines[pl], 'nxr_pl_post')
        report['ssr'] = gbuf == 'nxr_scene_gbuf'
        if not own_bloom: has_bloom = '0.0'
        report['bloom'] = has_bloom == '1.0'
        msl.insert_after(pl - 1, [f'{ind}float3 nxr_ag_pre = nxr_sun_hdr;'])
        hook, pre = pl, 'nxr_ag_pre'
    else:
        _, uv, exposure, scene, _, _, depth = _call(msl.lines[sp], 'nxr_sun_post')[:7]
        bloom, has_bloom, gbuf, sky, hook, pre = scene, '0.0', scene, '0.0', sp, 'nxr_sun_hdr'
    msl.add_module('adaptive_grade', module_text(MODULE, defines))
    msl.insert_after(hook, [
        f'{ind}nxr_ag_env_t nxr_ag_e = nxr_ag_env({key}, {sky});',
        f'{ind}nxr_sun_hdr = nxr_ag_grade({pre}, nxr_sun_hdr, {uv}, {exposure}, {bloom}, {has_bloom}, {depth}, {gbuf}, nxr_ag_e);'])
    tm = next((i for i, l in body if 'float3 nxr_tm = nxr_agx_for_curve(' in l), None)
    if tm is not None:
        white = _call(msl.lines[tm], 'nxr_agx_for_curve')[-1]
        msl.insert_after(tm, [f'{re.match(r"\s*", msl.lines[tm])[0]}nxr_tm = nxr_ag_guard(nxr_tm, {white});'])
        report['guard'] = 'agx'
    else:
        f = find_filmic(msl)
        if not f: raise PatchError('no tonemap result to guard')
        r, g, b = f['result']; i = f['ind']
        msl.insert_after(f['line'], [f'{i}float3 nxr_ag_d = nxr_ag_guard(float3({r}, {g}, {b}), {f["white"] or "1.0"});',
                                     f'{i}{r} = nxr_ag_d.x;', f'{i}{g} = nxr_ag_d.y;', f'{i}{b} = nxr_ag_d.z;'])
        report['guard'] = 'stock curve'
    return report


def grade_key(msl, cur, tone, defines=None, **_):
    """cur: member of last frame's adapted exposure (FE3H smplAdaptedLumCur); tone: member of this frame's measured
    luminance (smplToneMap, measured on the exposure-scaled scene). The pass's output x becomes
    nxr_ag_relay_pack(its exposure, measured / last exposure low-passed against last frame's packed key)."""
    from .patchers import comps, module_text
    def first(member):
        for s in (msl.samples(member) if member and member in msl.members else []):
            c = comps(s.type, s.swizzle, s.var, 'x')
            if c: return s, c
        return None, None
    a, ca = first(cur); t, ct = first(tone)
    if not a or not t: raise PatchError('no x sample of the adapted exposure and the measured luminance')
    if a.ind != '    ' or a.type != 'float' or 0 not in msl.outputs or msl.outputs[0][0] != 'float4': raise PatchError('not the adaptation pass: a float sample and a float4 output 0')
    msl.add_module('adaptive_grade', module_text(MODULE, defines))
    msl.insert_after(a.line, [f'{a.ind}float nxr_ag_last = {ca};', f'{a.ind}{ca} = nxr_ag_relay_exposure({ca});'])
    o = f'out.{msl.outputs[0][1]}'
    msl.insert_before_return([f'    {o}.x = nxr_ag_relay_pack({o}.x, nxr_ag_relay_smooth(nxr_ag_last, {ct} / max({ca}, 1e-6)));'])
    return {'relay': True}


def register():
    from . import patchers
    patchers.PATCHERS.update(adaptive_grade=adaptive_grade, grade_key=grade_key)


register()
