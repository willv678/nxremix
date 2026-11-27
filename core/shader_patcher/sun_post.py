"""Patchers for core/shaders/sun_post.metal: a sun bloom, sun shafts and warm aerial haze in the pre-UI composite.

    sun_post    composite pass: the HDR value the tonemap curve takes gets haze, bloom from the scene texture and
                shafts marched over the game's light-shaft buffer towards the relayed sun (texture slot 1: scene depth)
    sun_relay   the game's last light-shaft pass: its sun screen position (vLightShaftLightPos) goes into the alpha
                of the first four texels of its target, which the composite reads back (it samples only rgb of it)

Registered in patchers.PATCHERS. The helpers of patchers.py are imported inside the functions, so either module
can be imported first.
"""
import re

from .msl import PatchError

MODULE = 'sun_post.metal'


def _first(samples, letters):
    from .patchers import comps
    for s in samples:
        c = comps(s.type, s.swizzle, s.var, letters)
        if c: return s, c
    return None, None


def sun_post(msl, scene, adapted=None, shaft=None, depth_slot=1, defines=None, **_):
    """scene / adapted / shaft: argument-buffer members of the HDR scene texture, the adapted exposure (a 1x1 the
    composite multiplies the scene by) and the game's light-shaft buffer. adapted and shaft may be absent: the exposure
    is then 1.0, and without the shaft buffer there are no shafts and no sun term in the haze."""
    from .patchers import find_filmic, module_text
    f = find_filmic(msl)
    if not f: raise PatchError('no filmic (Hable) curve found: no HDR value to hook')
    if not scene or scene not in msl.members or msl.members[scene][0] != 'texture2d<float>':
        raise PatchError('no scene texture')
    s, _ = _first(msl.samples(scene), 'xyz')
    if not s: raise PatchError(f'no rgb sample of the scene texture `{scene}`')
    body = msl.body()
    defs = {}
    for v in f['hdr']:
        at = next((i for i, l in body if re.match(rf'^\s*float {v} = ', l)), None)
        if at is None: raise PatchError(f'HDR value `{v}` is not a plain declaration')
        defs[v] = at
    hook = max(defs.values())
    if s.line > hook: raise PatchError('the scene is sampled after the HDR value is made')
    exposure, report = '1.0', {'exposure': False, 'shafts': False}
    if adapted and adapted in msl.members:
        a, c = _first(msl.samples(adapted), 'x')
        if a and a.line < hook: exposure, report['exposure'] = c, True
    sun, shaft_tex = 'float4(0.0)', f'{msl.texture(scene)[0]}'
    if shaft and shaft in msl.members and msl.members[shaft][0] == 'texture2d<float>':
        shaft_tex = msl.texture(shaft)[0]
        sun = f'nxr_sun_relay_read({shaft_tex})'
        report['shafts'] = True
    msl.add_module('sun_post', module_text(MODULE, defines))
    msl.add_entry_param('depth2d<float> nxr_scene_depth', f'[[texture({depth_slot})]]')
    ind = re.match(r'\s*', msl.lines[hook])[0]
    r, g, b = f['hdr']
    msl.insert_after(hook, [
        f'{ind}float3 nxr_sun_hdr = nxr_sun_post(float3({r}, {g}, {b}), {s.coord}, {exposure}, {msl.texture(scene)[0]}, {shaft_tex}, {sun}, nxr_scene_depth);',
        f'{ind}{r} = nxr_sun_hdr.x;', f'{ind}{g} = nxr_sun_hdr.y;', f'{ind}{b} = nxr_sun_hdr.z;'])
    return report


def sun_relay(msl, uniforms=None, light_pos='vLightShaftLightPos', buf='fp_c3', defines=None, **_):
    """uniforms: the shader's reflection; light_pos: the uniform holding the sun's screen position (ndc x, ndc y, the
    pass's depth gate). The shader must read that row itself (proof the reflection's block 0 is `buf`)."""
    from .patchers import module_text
    u = (uniforms or {}).get(light_pos)
    if not u: raise PatchError(f'no uniform `{light_pos}`')
    block, offset = u[0], u[1]
    if block != 0 or offset % 16: raise PatchError(f'`{light_pos}` is not a whole row of block 0')
    row = msl.uniform(buf, offset).removesuffix('.xyzw')
    if row + '.' not in '\n'.join(l for _, l in msl.body()): raise PatchError(f'the shader does not read `{light_pos}` at {row}')
    if 0 not in msl.outputs or msl.outputs[0][0] != 'float4': raise PatchError('no float4 colour output 0')
    if not msl.has_fragcoord:
        msl.add_entry_param('float4 gl_FragCoord', '[[position]]'); msl.has_fragcoord = True
    msl.add_module('sun_post', module_text(MODULE, defines))
    o = f'out.{msl.outputs[0][1]}'
    msl.insert_before_return([f'    {o}.w = nxr_sun_relay_write({o}.w, gl_FragCoord.xy, {row});'])
    return {'relay': True}
