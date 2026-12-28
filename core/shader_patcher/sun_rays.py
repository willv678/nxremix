"""Patcher `sun_rays`: shafts of sunlight between trees, towers and cliffs, inside a deferred light pass.

For Nintendo's engine of Breath of the Wild and Tears of the Kingdom, beside `corner_light`: the pass has the distances, the
view ray, and the sun's way and colour (c9[4], c9[5]; c13[2].w turns its sign). A pixel looks along the line to the sun and
counts how much open sky is on it. No camera to find and no extra pass.
The screen is lit in tiles, and tiles that lie in shadow use shaders that do not read the sun; its buffer is bound there too, so they get the same shafts. The sky itself is not drawn here and stays as it is.

Params:
  defines   NXR_SR_STRENGTH, NXR_SR_AIR (metres), NXR_SR_WIDE, NXR_SR_LENGTH; NXR_SR_SHOW to see the shafts alone
"""
import re

from . import patchers
from .corner_light import light_pass
from .msl import PatchError
from .universal_post import _color0_field

C = '(*spvDescriptorSet0.fp_c{})._m0[{}]'


def sun_rays(msl, defines=None, **_):
    text = msl.text()
    if not all(re.search(rf'constant \w+\* fp_c{n} \[\[id', text) for n in (9, 13)): raise PatchError("the sun's settings are not bound here")
    depth, f, lin, pix = light_pass(msl)
    msl.add_module('sun_rays', patchers.module_text('sun_rays.metal', defines or {}))
    c0 = _color0_field(text)
    show = 'NXR_SR_SHOW' in (defines or {})
    msl.insert_before_return([
        f'    out.{c0}.xyz = nxr_sr_rays(out.{c0}.xyz, {depth}, {f}.xy, {f}.zw, float2(dfdx({f}.z) / dfdx({f}.x), dfdy({f}.w) / dfdy({f}.y)), {lin},',
        f'        {C.format(9, 4)}.xyz * {C.format(13, 2)}.w, {C.format(9, 5)}.xyz, {pix});'])
    return {'hooks': 1, 'member': depth.split('.')[-1]}


patchers.PATCHERS['sun_rays'] = sun_rays
