"""Patcher `corner_light`: corner shading (ambient occlusion) inside a deferred light pass, from what the pass already has.

Nintendo's engine of Breath of the Wild and Tears of the Kingdom lights the picture in a few full-size passes, one for each
kind of surface. Each reads a texture of distances (0 at the camera, 1 at the far end), and gets from its vertex shader the
place in that texture (input 0, x and y) and the view ray (input 0, z and w). That is all corner shading needs: no camera
to find, no extra pass, and grass, characters and rock all get it. The lines are found by their form, so the shaders of
both games fit without an address.

Params:
  defines   NXR_CL_RADIUS (metres), NXR_CL_POWER, NXR_CL_FLOOR, NXR_CL_FAR, NXR_CL_TINT; NXR_CL_SHOW to see the shading alone
"""
import re

from . import patchers
from .msl import PatchError
from .universal_post import _color0_field

U = r'\(\*spvDescriptorSet0\.\w+\)\._m0'
LINEAR = re.compile(rf'float (_\d+) = fma\((_\d+), ({U}\[16\]\.x), ({U}\[14\]\.x)\);')      # distance = texture x (far - near) + near
READ = r'float {} = (spvDescriptorSet0\.\w+)\.gather\(\w+\.\w+, (?:select\((_\d+)|(_\d+)),'


def light_pass(msl):
    """→ (the distance texture, the input with the place and the view ray, the two numbers that turn the texture into metres, the pixel's place)"""
    body = '\n'.join(msl.lines)
    lin = LINEAR.search(body)
    if not lin: raise PatchError('no line that turns a texture into a distance')
    read = re.search(READ.format(lin[2]), body)
    if not read: raise PatchError('the distance is not read with a gather')
    uv = read[2] or read[3]
    whole = re.search(rf'float2 {uv} = select\((_\d+)', body)
    if whole: uv = whole[1]
    pair = re.search(rf'float2 {uv} = float2\((_\d+), (_\d+)\);', body)
    where = pair and [re.search(rf'float {pair[i]} = (in\.\w+)\.{c};', body) for i, c in ((1, 'x'), (2, 'y'))]
    if not where or not all(where) or where[0][1] != where[1][1]: raise PatchError('the place in the distance texture is not an input')
    f = where[0][1]
    ray = re.search(rf'float (_\d+) = {re.escape(f)}\.z;', body)
    neg = re.findall(rf'float (_\d+) = -{lin[1]};', body)
    if not ray or not any(re.search(rf'= (?:{ray[1]} \* {n}|{n} \* {ray[1]});', body) for n in neg): raise PatchError('the same input does not hold the view ray')
    pos = 'gl_FragCoord.xy' if 'gl_FragCoord' in msl.text() else f'{f}.xy * float2({read[1]}.get_width(), {read[1]}.get_height())'
    return read[1], f, f'float2({lin[3]}, {lin[4]})', f'floor({pos})'


def corner_light(msl, defines=None, **_):
    depth, f, lin, pix = light_pass(msl)
    msl.add_module('corner_light', patchers.module_text('corner_light.metal', defines or {}))
    c0 = _color0_field(msl.text())
    msl.insert_before_return([
        f'    nxr_cl_view nxr_v = {{ {f}.xy, {f}.zw, float2(dfdx({f}.z) / dfdx({f}.x), dfdy({f}.w) / dfdy({f}.y)), {lin} }};',
        f'    out.{c0}.xyz = nxr_cl_shade(out.{c0}.xyz, nxr_cl_corner({depth}, nxr_v, {pix}));'])
    return {'hooks': 1, 'member': depth.split('.')[-1]}


patchers.PATCHERS['corner_light'] = corner_light
