"""What can be tuned in an NXRemix shader module, read from the module's own text and from a recipe's patches.

Shared by tools/metal_replay/bench.py and tools/studio. Standard library only.

A module (core/shaders/*.metal) lists its tunables as

    #ifndef NXR_NAME
    #define NXR_NAME 0.5      // what it does
    #endif

A recipe's patch (recipes/<game>/shader_patches.json) overrides some of them in `defines`, and a few through `params`
that the patcher turns into defines (env_pbr: pom_scale, pom_steps, pom_lod).
"""
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SHADERS = REPO / 'core/shaders'

# core/shader_patcher patcher name -> the module files it places ahead of the game's shader
PATCHER_MODULES = {
    'filmic_to_agx': ['agx_hdr.metal'], 'scene_ao': ['gtao.metal'], 'char_npr': ['char_npr_upgrade.metal'],
    'env_pbr': ['env_pbr_sample.metal'], 'bloom_warm': ['bloom_warm.metal'], 'env_light': ['env_light.metal'],
    'sun_post': ['sun_post.metal'], 'bloom_bright': ['bloom_bright.metal'], 'sun_relay': [],
}
# patch `params` that core/shader_patcher/patchers.py env_pbr writes as defines
PARAM_DEFINES = {'pom_scale': 'NXR_POM_SCALE', 'pom_steps': 'NXR_POM_STEPS'}
POM_LOD = ('NXR_POM_LOD_NEAR', 'NXR_POM_LOD_MID', 'NXR_POM_LOD_FAR', 'NXR_POM_LOD_SHADOW')

_DEF = re.compile(r'^#ifndef (\w+)\s*\n#define \1[ \t]+(.+?)[ \t]*(?://[ \t]*(.*))?$', re.M)
_NUM = re.compile(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?')
_VEC = re.compile(r'float([234])\(([^()]*)\)')


def parse_value(text):
    """A define's value -> ('number', float) | ('vector', [floats]) | ('other', text)."""
    t = str(text).strip()
    if _NUM.fullmatch(t): return 'number', float(t)
    m = _VEC.fullmatch(t)
    if m:
        parts = [p.strip() for p in m[2].split(',')]
        if len(parts) == int(m[1]) and all(_NUM.fullmatch(p) for p in parts): return 'vector', [float(p) for p in parts]
    return 'other', t


def format_value(kind, value, like=None):
    """Back to MSL text. `like` is the text the value replaces: an integer stays an integer."""
    def num(v, ref=None):
        if ref is not None and re.fullmatch(r'[-+]?\d+', str(ref).strip()) and float(v) == int(float(v)): return str(int(float(v)))
        s = f'{float(v):.6g}'
        return s if any(c in s for c in '.e') else s + '.0'
    if kind == 'number': return num(value, like)
    if kind == 'vector': return f'float{len(value)}(' + ', '.join(num(v) for v in value) + ')'
    return str(value)


def module_defines(path):
    """[{name, default, kind, value, comment}] for every guarded #define of a module, in file order."""
    out = []
    for name, value, comment in _DEF.findall(Path(path).read_text()):
        kind, v = parse_value(value)
        out.append({'name': name, 'default': value.strip(), 'kind': kind, 'value': v if kind != 'other' else None, 'comment': comment.strip()})
    return out


def patch_modules(patch):
    """The module file names a patch brings in."""
    mods = list(PATCHER_MODULES.get(patch.get('patcher'), []))
    if patch.get('patcher') == 'sun_post' and patch.get('params', {}).get('post_light'): mods.append('post_light.metal')
    return mods


def patch_defines(patch):
    """The defines a patch ends up with: its `defines`, plus the ones its params become (the patch's own defines win)."""
    d = {}
    p = patch.get('params', {})
    if patch.get('patcher') == 'env_pbr' and p.get('pom_scale') is not None:
        d['NXR_POM_SCALE'] = str(float(p['pom_scale']))
        if p.get('pom_steps') is not None: d['NXR_POM_STEPS'] = str(int(p['pom_steps']))
        lod = p.get('pom_lod')
        if lod is not None:
            if not lod: d['NXR_POM_LOD_FAR'] = '0.0'
            else: d.update({k: str(float(v)) for k, v in zip(POM_LOD, lod)})
    d.update({k: str(v) for k, v in patch.get('defines', {}).items()})
    return d


def slider_range(value, name=''):
    """A slider's (min, max, step) for a number with no declared range: 0 to a round figure past twice the value."""
    v = abs(float(value))
    if name.endswith(('_STEPS', '_TAPS', '_SLICES', '_LAYERS', '_REFINE', '_QUAD', '_DETAIL', '_EXACT', '_DEBUG')):
        return 0, max(32 if v > 1 else 1, int(v * 2)), 1
    top = 1.0
    if v > 0:
        import math
        k = 10.0 ** math.floor(math.log10(v * 2))
        top = next(m * k for m in (1, 2, 5, 10) if m * k >= v * 2 - 1e-12)
    lo = -top if float(value) < 0 else 0.0
    return lo, top, round(top / 200, 6)
