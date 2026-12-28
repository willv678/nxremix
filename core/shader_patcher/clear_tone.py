"""Patcher `clear_tone`: contrast and colour at the end of a game's tone curve pass, before its HUD is drawn.

For a pass that writes linear light from 0 to 1 to its first target. The HUD, the menus and later passes are not touched.

Params:
  scene     the pass's picture before the curve (`fp_t_tcb_8`): how bright it is, so that nights and caves stay as they
            are; without it every scene gets the full grade
  defines   NXR_CT_BLACK, NXR_CT_CONTRAST, NXR_CT_COLOUR, NXR_CT_WARM (see clear_tone.metal)
"""
from . import patchers
from .universal_post import _color0_field


def clear_tone(msl, scene=None, defines=None, **_):
    t = msl.texture(scene)[0] if scene else None
    msl.add_module('clear_tone', patchers.module_text('clear_tone.metal', defines or {}))
    c0 = _color0_field(msl.text())
    meter = f'nxr_ct_meter({t})' if t else '1.0'
    msl.insert_before_return([f'    out.{c0}.xyz = nxr_clear_tone(out.{c0}.xyz, {meter});'])
    return {'hooks': 1}


patchers.PATCHERS['clear_tone'] = clear_tone
