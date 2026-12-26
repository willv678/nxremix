"""Patcher `detail_layers`: fine grain on ground whose texture is stretched over many screen pixels.

Many games keep all their ground in one texture with a layer per kind of ground, and draw it so large that up close
one texel covers several pixels. This reads the same layer again, a few times smaller, takes away its average and adds
what is left: rock gets the grain of the same rock. It fades in only where the texture is magnified, so nothing changes
at a distance. It needs no files and no memory, and works on the colour layers and on the bump layers alike.

Params:
  layers    the number of layers the ground's textures have; any other texture is left alone (checked as the game runs)
  scale     how many times smaller the second read is (5.3: not a whole number, so the two do not line up)
  strength  how much of the grain is added (1.0: as strong as in the texture itself)
  start     how far the texture must be stretched before it shows, and `full` where it is complete, in halvings (0 and 1.5)
  skip      layers with a pattern that would look wrong small (paving, carved floors)
"""
import re

from . import patchers
from .msl import PatchError

SAMPLE = re.compile(r'(spvDescriptorSet0\.\w+)\.sample\((spvDescriptorSet0\.\w+), (\w+)\.xy, uint\(rint\(\3\.z\)\)\)')

HELPER = '''// nxr detail_layers: the same layer read {scale} times smaller, without its average, where the texture is magnified
static inline float4 nxr_detail(texture2d_array<float> t, sampler s, float2 uv, uint l)
{{
    float4 c = t.sample(s, uv, l);
    float2 dx = dfdx(uv), dy = dfdy(uv);
    if (t.get_array_size() != {layers}u{skip}) return c;
    float2 px = float2(t.get_width(), t.get_height());
    float a = max(dot(dx * px, dx * px), 1e-12), b = max(dot(dy * px, dy * px), 1e-12);
    float lod = 0.5 * log2(max(a, b));                                      // below 0: magnified
    float w = saturate((-lod - {start}) / {span}) * {strength};
    if (w <= 0.0) return c;
    float2 uv2 = uv * {scale} + float2(0.37, 0.71);
    // both reads name their level: no anisotropic filter, which would cost more than all the rest. The level lies between the two axes
    float4 hi = t.sample(s, uv2, l, level(max(0.25 * log2(a * b) + log2({scale}), 0.0)));
    float4 lo = t.sample(s, uv2, l, level(log2(px.x) - 4.0));
    return saturate(c + w * (hi - lo));
}}
'''


def detail_layers(msl, layers, scale=5.3, strength=0.8, start=0.0, full=1.5, skip=(), **_):
    if full <= start: raise PatchError('`full` must be above `start`')
    n = 0
    for i, line in enumerate(msl.lines):
        new, k = SAMPLE.subn(r'nxr_detail(\1, \2, \3.xy, uint(rint(\3.z)))', line)
        if k: msl.lines[i] = new; n += k
    if not n: raise PatchError('no sample of a layered texture')
    sk = ''.join(f' || l == {int(x)}u' for x in skip)
    msl.add_module('detail_layers', HELPER.format(layers=int(layers), scale=float(scale), strength=float(strength), start=float(start), span=float(full - start), skip=sk))
    return {'hooks': n}


patchers.PATCHERS['detail_layers'] = detail_layers
