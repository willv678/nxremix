"""Patcher `detail_layers`: fine grain on ground whose texture is stretched over many screen pixels.

Many games keep all their ground in one texture with a layer per kind of ground, and draw it so large that up close
one texel covers several pixels. This reads the same layer again, a few times smaller, takes away its average and adds
what is left: rock gets the grain of the same rock. It fades in only where the texture is magnified, so nothing changes
at a distance. It needs no files and no memory, and works on the colour layers and on the bump layers alike.

It has two forms. With `layers`, reads of a texture with that many layers. With `plain`, reads of ordinary textures, for
rocks and walls: choose those shaders with care, a face has no grain.

Params:
  layers    the number of layers the ground's textures have; any other texture is left alone (checked as the game runs)
  plain     True for ordinary textures; only those of at least `min_size` texels on each side (256)
  coarsest  the size of the largest grain that is added, in halvings from one texel (6: up to 64 texels of the texture, 3:
            only the finest, so that a carving does not come back small)
  scale     how many times smaller the second read is (5.3: not a whole number, so the two do not line up)
  strength  how much of the grain is added (1.0: as strong as in the texture itself)
  start     how far the texture must be stretched before it shows, and `full` where it is complete, in halvings (0 and 1.5)
  skip      layers with a pattern that would look wrong small (paving, carved floors)
"""
import re

from . import patchers
from .msl import PatchError

SAMPLE = re.compile(r'(spvDescriptorSet0\.\w+)\.sample\((spvDescriptorSet0\.\w+), (\w+)\.xy, uint\(rint\(\3\.z\)\)\)')

PLAIN = re.compile(r'(spvDescriptorSet0\.\w+)\.sample\((spvDescriptorSet0\.\w+), (select\((\w+), float2\(0\.0\), isnan\(\4\)\))\)')

HELPER = '''// nxr detail_layers: the same texture read {scale} times smaller, without its average, where it is magnified
static inline float4 nxr_detail({type}<float> t, sampler s, float2 uv{arg})
{{
    float4 c = t.sample(s, uv{l});
    float2 dx = dfdx(uv), dy = dfdy(uv);
    if ({leave}) return c;
    float2 px = float2(t.get_width(), t.get_height());
    float a = max(dot(dx * px, dx * px), 1e-12), b = max(dot(dy * px, dy * px), 1e-12);
    float lod = 0.5 * log2(max(a, b));                                      // below 0: magnified
    float w = saturate((-lod - {start}) / {span}) * {strength};
    if (w <= 0.0) return c;
    float2 uv2 = uv * {scale} + float2(0.37, 0.71);
    // both reads name their level: no anisotropic filter, which would cost more than all the rest. The level lies between the two axes
    float4 hi = t.sample(s, uv2{l}, level(max(0.25 * log2(a * b) + log2({scale}), 0.0)));
    float4 lo = t.sample(s, uv2{l}, level({coarsest}));
    return saturate(c + w * (hi - lo));
}}
'''


def detail_layers(msl, layers=None, plain=False, min_size=256, scale=5.3, strength=0.8, coarsest=6.0, start=0.0, full=1.5, skip=(), **_):
    if full <= start: raise PatchError('`full` must be above `start`')
    if bool(layers) == bool(plain): raise PatchError('give either `layers` or `plain`')
    form, to = (PLAIN, r'nxr_detail(\1, \2, \3)') if plain else (SAMPLE, r'nxr_detail(\1, \2, \3.xy, uint(rint(\3.z)))')
    n = 0
    for i, line in enumerate(msl.lines):
        new, k = form.subn(to, line)
        if k: msl.lines[i] = new; n += k
    if not n: raise PatchError('no sample of an ordinary texture' if plain else 'no sample of a layered texture')
    leave = f'min(t.get_width(), t.get_height()) < {int(min_size)}u' if plain else f't.get_array_size() != {int(layers)}u' + ''.join(f' || l == {int(x)}u' for x in skip)
    msl.add_module('detail_layers', HELPER.format(type='texture2d' if plain else 'texture2d_array', arg='' if plain else ', uint l', l='' if plain else ', l', leave=leave,
                                                  scale=float(scale), strength=float(strength), coarsest=float(coarsest), start=float(start), span=float(full - start)))
    return {'hooks': n}


patchers.PATCHERS['detail_layers'] = detail_layers
