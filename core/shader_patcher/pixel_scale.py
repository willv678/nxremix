"""Patcher `pixel_scale`: pixel positions in the game's own pixels while the host draws its targets larger (DM_TARGET_SCALE).

The host makes the game's screen-shaped targets k times as large, and texture coordinates need nothing. A shader that counts in
pixels does: a list of lamps per screen tile, a place on the screen worked out from `gl_FragCoord`. At k = 2 ASTRAL CHAIN's
lamp loop read past the last tile, never met its end mark and hung the GPU. The host gives every pixel shader 1 / k of the pass it
runs in (third word of fragment buffer 28, nxnative `bz_bind`; 0 from a host without it, taken as 1), so one patched shader is
right at every size, and in the small targets that are not made larger.
"""
import re

from . import patchers
from .msl import PatchError

STRUCT = 'struct dm_blend_state { uint zero; uint round; };'


READ = re.compile(r'(spvDescriptorSet0\.\w+)\.read\(uint2\(int2\((_\d+), (_\d+)\)\) \+ uint2\(int2\(0\)\), 0\)')
AT = '''// NXRemaster: the texel for the game's pixel p when the host made this texture larger than the grid the game runs over it
template<typename T> static inline __attribute__((always_inline)) uint2 nxr_at(T t, int2 p, uint3 grid)
{
    float2 k = float2(t.get_width(), t.get_height()) / float2(grid.xy);
    return k.x > 1.01f && abs(k.x / k.y - 1.0f) < 0.02f ? uint2((float2(p) + 0.5f) * k) : uint2(p);
}
'''


def _kernel(msl):
    """A compute shader that runs once per screen pixel and reads distances by texel (the lamp lists are made from those).
    `threads_per_grid` is the picture's size as the game knows it."""
    n = 0
    for i in range(msl.sig_line, len(msl.lines)):
        msl.lines[i], k = READ.subn(r'\1.read(nxr_at(\1, int2(\2, \3), nxr_grid), 0)', msl.lines[i]); n += k
    if not n: raise PatchError('no read by texel in the known form')
    if '.write(' in '\n'.join(msl.lines[msl.sig_line:]): raise PatchError('it also writes a picture by texel: its grid would have to grow too')
    sig = msl.lines[msl.sig_line]; assert sig.endswith(')')
    msl.lines[msl.sig_line] = sig[:-1] + ', uint3 nxr_grid [[threads_per_grid]])'
    at = msl.sig_line - (1 if msl.lines[msl.sig_line - 1].startswith('[[') else 0)
    msl.lines[at:at] = AT.split('\n')
    return {'hooks': n}


def pixel_scale(msl, **_):
    if getattr(msl, 'kernel', False): return _kernel(msl)
    if not msl.has_fragcoord: raise PatchError('the shader does not read its pixel position')
    at = [i for i, l in enumerate(msl.lines) if l.startswith(STRUCT)]
    if len(at) != 1: raise PatchError('no `dm_blend_state` to take the factor from')
    if 'dm_blend_state& dm_blend' not in msl.lines[msl.body_sig_line]: raise PatchError('the body does not get `dm_blend`')
    msl.lines[at[0]] = ('struct dm_blend_state { uint zero; uint round; float px; uint pad; };   // px: 1 / the factor the host made this pass\'s targets at\n'
                        'static inline __attribute__((always_inline)) float nxr_px(float v, constant dm_blend_state& b) { return b.px > 0.0f ? v * b.px : v; }')
    n = 0
    for i, l in msl.body():
        new, k = re.subn(r'\bgl_FragCoord\.([xy])\b(?![xyzw])', r'nxr_px(gl_FragCoord.\1, dm_blend)', l)
        if re.search(r'\bgl_FragCoord\b(?!\.[xyzw]\b)', l): raise PatchError('pixel position used in a way this patcher does not know: ' + l.strip()[:80])
        if k: msl.lines[i] = new; n += k
    if not n: raise PatchError('only depth or w of the pixel position is read')
    return {'hooks': n}


patchers.PATCHERS['pixel_scale'] = pixel_scale
