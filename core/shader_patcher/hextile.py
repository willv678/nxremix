"""env_pbr_hex: env_pbr plus stochastic hex-tiling of tagged ground textures (core/shaders/env_hextile.metal).

Use instead of env_pbr, never with it. The patcher runs env_pbr unchanged and then adds, in the same shader:

    top of the body     nxr_hex_t nxr_hx = nxr_hex_setup(nxr_normal, nxr_auv, nxr_agx, nxr_agy, gl_FragCoord);
    each albedo sample  if (nxr_hx.w > 0.0) _60 = mix(_60, nxr_hex_albedo(<albedo>, <its sampler>, nxr_hx).xyzw, nxr_hx.w);
    each normal hook    if (nxr_hx.w > 0.0) _88.xy = nxr_hex_normal_at(_88.xy, nxr_hx, nxr_agx, nxr_agy, <the normal uv's derivatives>);
    each gloss hook     if (nxr_hx.w > 0.0) _106.x = nxr_hex_gloss(_106.x, nxr_rough, nxr_hx);

and puts `if (nxr_hx.w < 1.0)` ahead of env_pbr's own replacement-map lines, so a pixel that is hex-tiled alone does not
also fetch the stock layout's normal and roughness. No stock statement is touched. nxr_hx.w is 0 for every draw whose
replacement normal map is not tagged for hex-tiling (the module's header has the tag's contract), nearer than the
parallax's far half, and where a repeat is a few pixels on screen: there the shader computes what env_pbr's does.

It needs the albedo's coordinate at the top of the body (env_pbr's `albedo_uv`), and it is all or nothing: a shader with
no albedo sample it can take again through the hexagons gets env_pbr alone and the report says why (`hex_off`), because
a hex-tiled normal under a stock-layout albedo would be worse than the grid.

Importing this module registers the patcher (`patchers.PATCHERS['env_pbr_hex']`).
"""
import re

from . import patchers
from .msl import MARK, PatchError

HX = 'nxr_hx'
MODES = {'offset': 0, 'quarter': 1, 'free': 2}


def _hex_defines(defines, hex_range, hex_mode, hex_scale, pom_on, pom_lod):
    """The module's defines from the patch parameters (an explicit NXR_HEX_* define wins, as in env_pbr)."""
    d = {k: v for k, v in (defines or {}).items() if k.startswith('NXR_HEX_')}
    if hex_range is None and pom_on and pom_lod:                            # the span over which the parallax fades out
        hex_range = [float(pom_lod[1]), float(pom_lod[2])]
    if hex_range is not None:
        r = [float(x) for x in hex_range]
        if len(r) != 2 or not 0.0 <= r[0] <= r[1]: raise PatchError(f'hex_range must be [near, full] in metres, near <= full: {hex_range!r}')
        d.setdefault('NXR_HEX_NEAR', str(r[0])); d.setdefault('NXR_HEX_FULL', str(r[1]))
    if hex_mode is not None:
        if hex_mode not in MODES and hex_mode not in MODES.values(): raise PatchError(f'hex_mode must be one of {sorted(MODES)} (or 0, 1, 2): {hex_mode!r}')
        d.setdefault('NXR_HEX_FORCE_MODE', str(MODES.get(hex_mode, hex_mode)))
    if hex_scale is not None:
        if not float(hex_scale) > 0.0: raise PatchError(f'hex_scale must be > 0: {hex_scale!r}')
        d.setdefault('NXR_HEX_SCALE', str(float(hex_scale)))
    return d


def env_pbr_hex(msl, hex_range=None, hex_mode=None, hex_scale=None, defines=None, **kw):
    """env_pbr's arguments, and:

    hex_range [near, full] (metres of view depth): no hex-tiling up to near, all of it from full. Absent: the parallax's
    [mid, far] when the patch has pom_lod, else the module's defaults (7, 12).
    hex_mode 'offset' | 'quarter' | 'free': turns that mode on for every draw of the shader that has replacement maps,
    without reading the tag (NXR_HEX_FORCE_MODE). Absent: the tag in the replacement normal map decides, draw by draw.
    hex_scale: lattice vertices per texture repeat along u (NXR_HEX_SCALE)."""
    if any(l.startswith(f'{MARK}module env_pbr_sample') for l in msl.lines): raise PatchError('env_pbr is already in this shader: env_pbr_hex replaces it')
    pom_scale, pom_lod = kw.get('pom_scale'), kw.get('pom_lod')
    hex_defs = _hex_defines(defines, hex_range, hex_mode, hex_scale, pom_scale is not None and float(pom_scale) > 0.0, pom_lod)
    report = patchers.env_pbr(msl, defines={k: v for k, v in (defines or {}).items() if not k.startswith('NXR_HEX_')}, **kw)
    report.update(hex=False, hex_albedo=0, hex_normal=0, hex_gloss=0)
    albedo, normal, spec, gloss_channel = kw.get('albedo'), kw.get('normal'), kw.get('spec'), kw.get('gloss_channel')

    def tex2d(m): return bool(m) and m in msl.members and msl.members[m][0] == 'texture2d<float>'
    if not report.get('albedo_uv'):
        report['hex_off'] = 'no albedo coordinate at the top of the body'
        return report
    base = msl.samples(albedo)
    takes = [s for s in base if s.coord == base[0].coord and not s.extra]   # the samples env_pbr's nxr_auv stands for
    if not takes:
        report['hex_off'] = 'the albedo sample sets its own level of detail'
        return report
    ins = msl._inserts
    atex = msl.texture(albedo)[0]
    for s in takes:
        line = f'{s.ind}if ({HX}.w > 0.0) {s.var} = mix({s.var}, nxr_hex_albedo({atex}, {s.sampler}, {HX}).{s.swizzle}, {HX}.w);'
        mine = ins.setdefault(s.line, [])
        at = next((i for i, l in enumerate(mine) if 'nxr_grass_albedo(' in l), len(mine))   # shell grass colours the result, so it stays last
        mine.insert(at, line)
        report['hex_albedo'] += 1

    def guard(s, call):
        """`if (nxr_hx.w < 1.0)` ahead of env_pbr's own line for sample `s` (the one that calls `call`)."""
        for i, l in enumerate(ins.get(s.line, [])):
            if l.startswith(s.ind) and f' = {call}(' in l and not l.startswith(f'{s.ind}if '):
                ins[s.line][i] = f'{s.ind}if ({HX}.w < 1.0) {l[len(s.ind):]}'
    if tex2d(normal):
        for s in msl.samples(normal):
            c = patchers.comps(s.type, s.swizzle, s.var, 'xy')
            if not c: continue
            moved = any(f'float2 nxr_gx{s.var} = ' in l for l in ins.get(s.line, []))
            ng = f'nxr_gx{s.var}, nxr_gy{s.var}' if moved else f'dfdx({s.coord}), dfdy({s.coord})'
            guard(s, 'nxr_env_normal_at')
            msl.insert_after(s.line, [f'{s.ind}if ({HX}.w > 0.0) {c} = nxr_hex_normal_at({c}, {HX}, {patchers.AGX}, {patchers.AGY}, {ng});'])
            report['hex_normal'] += 1
    if gloss_channel and tex2d(spec):
        for s in msl.samples(spec):
            c = patchers.comps(s.type, s.swizzle, s.var, gloss_channel)
            if not c: continue
            guard(s, 'nxr_env_gloss')
            msl.insert_after(s.line, [f'{s.ind}if ({HX}.w > 0.0) {c} = nxr_hex_gloss({c}, nxr_rough, {HX});'])
            report['hex_gloss'] += 1
    # Textures other than the albedo that the shader reads at the albedo's own coordinate: they keep the stock layout
    # (a specular map's other channels, an occlusion or detail layer). Worth a look live when it is not zero.
    same = {m for m in msl.members if m != albedo and tex2d(m) and any(s.coord == base[0].coord for s in msl.samples(m))}
    report['hex_stock_layout_textures'] = len(same)
    if not msl.has_fragcoord:
        msl.add_entry_param('float4 gl_FragCoord', '[[position]]'); msl.has_fragcoord = True
    msl.add_entry_param('texture2d<float> nxr_normal', f'[[texture({int(kw.get("normal_slot", 2))})]]')
    hx_call = f'nxr_hex_setup(nxr_normal, {patchers.AUV}, {patchers.AGX}, {patchers.AGY}, gl_FragCoord)'
    hx_expr = f'(nxr_gh.mode == 2u) ? nxr_hex_t{{}} : {hx_call}' if report.get('grass') and not report.get('grass_terrain') else hx_call
    msl.insert_after(msl.body_first, [f'    nxr_hex_t {HX} = {hx_expr};'])
    msl.add_module('env_hextile', patchers.module_text('env_hextile.metal', hex_defs))
    report['hex'] = True
    return report


patchers.PATCHERS['env_pbr_hex'] = env_pbr_hex
