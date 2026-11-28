"""env_pbr_foliage: env_pbr with shell grass, with core/shaders/foliage_v2.metal in place of shell_grass.metal.

Foliage V2 is a drop-in for the shell-grass module (the same host constants, the same calls), so this patcher lets
`patchers.env_pbr(grass=True)` place every hook as it does for `env_pbr_grass`, and then changes two things in what it
placed:

* the module: `foliage_v2.metal`, with the camera it rebuilds the view ray from (NXR_FOL_VIEWPORT from `viewport`,
  NXR_FOL_TAN_HALF_FOV_Y from the patch's NXR_POM_TAN_HALF_FOV_Y) and any NXR_FOL_* / NXR_GRASS_* value in `foliage`;
* the albedo line: `rgb = nxr_foliage_albedo(nxr_gh, rgb, nxr_lv)`, where `nxr_lv` is the view-space direction towards
  the sun that env_pbr already makes for parallax self-shadow (`view_matrix` + `light_world`). A shader that does not
  read the view matrix's rows, or a patch without them, gets `float3(0.0)`: blades with no backlight
  (`foliage_light: none: ...` in the report).

The report keeps `grass` / `grass_off` / `grass_light` as env_pbr gives them (tools/nxremix.py and apply.py read
`grass` to write grass.tsv's `fs` rows) and adds `foliage` and `foliage_light`.

Importing this module registers the patcher (`patchers.PATCHERS['env_pbr_foliage']`); patchers.py imports it.
"""
import re

from . import patchers
from .msl import PatchError

MODULE = 'foliage_v2.metal'
_ALBEDO = re.compile(r'^(?P<ind>\s*)(?P<rgb>\S+) = nxr_grass_albedo\(nxr_gh, (?P=rgb)\);$')
_NAME = re.compile(r'NXR_(FOL|GRASS)_[A-Z0-9_]+')


def foliage_defines(params, defines, foliage):
    """The #defines put before foliage_v2.metal: the G-buffer camera (the parallax module's, under this module's names),
    the unlit-root threshold, and the recipe's own NXR_FOL_* / NXR_GRASS_* values."""
    out = {}
    if params.get('viewport'): out['NXR_FOL_VIEWPORT'] = f'float2({float(params["viewport"][0])}, {float(params["viewport"][1])})'
    if (defines or {}).get('NXR_POM_TAN_HALF_FOV_Y'): out['NXR_FOL_TAN_HALF_FOV_Y'] = str(defines['NXR_POM_TAN_HALF_FOV_Y'])
    if params.get('grass_dark') is not None: out['NXR_GRASS_DARK'] = str(float(params['grass_dark']))
    for k, v in (foliage or {}).items():
        if not _NAME.fullmatch(k): raise PatchError(f'foliage: `{k}` is not an NXR_FOL_* / NXR_GRASS_* name')
        out[k] = str(v)
    return out


def env_pbr_foliage(msl, defines=None, foliage=None, hex=False, **params):
    """env_pbr's parameters (grass is always on), plus foliage: {NXR_FOL_* or NXR_GRASS_* name: value} for the module.

    hex: true runs env_pbr_hex (core/shader_patcher/hextile.py) in place of env_pbr, so one shader carries hex-tiling and
    Foliage V2 (Phase 6's phase6g). hextile puts its albedo line ahead of the grass albedo line, which is the one
    changed below; its own parameters (hex_range, hex_mode, hex_scale, NXR_HEX_* defines) pass through."""
    params['grass'] = True
    # Foliage V2 has no land-layer side (main's terrain hook for shell_grass, land0 / land1 / blend): left out here, so it
    # goes where it was designed and checked, the shaders whose colour is one albedo
    for k in ('land0', 'land1', 'blend'): params.pop(k, None)
    if hex:
        from . import hextile
        report = hextile.env_pbr_hex(msl, defines=defines, **params)
    else:
        for k in ('hex_range', 'hex_mode', 'hex_scale'):
            if params.get(k) is not None: raise PatchError(f'{k} without hex: true')
        report = patchers.env_pbr(msl, defines=defines, **params)
    if not report.get('grass'): return report                      # grass_off says why: the shader is patched as env_pbr alone
    at = next((i for i, (name, _) in enumerate(msl._modules) if name == 'shell_grass'), None)
    if at is None: raise PatchError('env_pbr placed the grass hook without its module')
    msl._modules[at] = ('foliage_v2', patchers.module_text(MODULE, foliage_defines(params, defines, foliage)))
    # The sun, in view space. env_pbr declares nxr_lv at the top of the body when parallax runs with a world light; when it
    # does not (no parallax in this shader, or pom_scale 0) the same line is added here.
    top = msl._inserts.get(msl.body_first, [])
    light, why = 'float3(0.0)', None
    if any(l.lstrip().startswith('float3 nxr_lv = ') for l in top): light = 'nxr_lv'
    elif not params.get('light_world'): why = 'no light_world'
    elif not params.get('view_matrix'): why = 'no view_matrix'
    else:
        rows = patchers._view_rows(msl, params.get('uniforms'), params['view_matrix'])
        if rows:
            lw = ', '.join(repr(float(c)) for c in params['light_world'])
            top.append(f'    float3 nxr_lv = nxr_pom_light_view(float3({lw}), {", ".join(rows)});')
            light = 'nxr_lv'
        else: why = f'no {params["view_matrix"]} rows read from the uniform buffer'
    hooks = 0
    for line, new in msl._inserts.items():
        for i, l in enumerate(new):
            m = _ALBEDO.match(l)
            if m: new[i] = f'{m["ind"]}{m["rgb"]} = nxr_foliage_albedo(nxr_gh, {m["rgb"]}, {light});'; hooks += 1
    if not hooks: raise PatchError('no albedo line to give the blades their colour')
    report['foliage'] = True
    report['foliage_light'] = 'world' if light == 'nxr_lv' else f'none: {why}'
    return report


patchers.PATCHERS['env_pbr_foliage'] = env_pbr_foliage
