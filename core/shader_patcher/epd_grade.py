"""Engine-agnostic Nintendo EPD (sead/agl) HDR compose & bloom patchers.

Registers:
  - `epd_agx`: replaces `alHdrCompose`'s flat `1.0 - exp(-hdr)` curve with `core/shaders/agx_hdr.metal`
    (when `-1.442695` exponential tonemapping is present) or applies a clean NaN-safe filmic look grade
    to LUT-graded `color(0)` output right before `dm_blend0(out, dm_blend);`.
  - `epd_bloom`: applies a subtle HDR glow boost & soft clamp to the bloom bright pass output.
"""
import re

from . import patchers

_OUT_COLOR_RE = re.compile(r'struct main0_out\s*\{([^}]*)\}', re.S)
_COLOR0_FIELD_RE = re.compile(r'\bfloat4\s+(m_\d+)\s*\[\[color\(0\)\]\]')
_BLEND_CALL_RE = re.compile(r'^([ \t]*)dm_blend0\s*\(\s*out\s*,\s*dm_blend\s*\)\s*;', re.M)

_EPD_GRADE_HELPER = """
#ifndef NXR_EPD_CONTRAST
#define NXR_EPD_CONTRAST 1.18
#endif
#ifndef NXR_EPD_SAT
#define NXR_EPD_SAT 1.18
#endif
#ifndef NXR_EPD_EXPOSURE
#define NXR_EPD_EXPOSURE 1.04
#endif
#ifndef NXR_EPD_TOE
#define NXR_EPD_TOE 0.012
#endif
#ifndef NXR_EPD_WARM
#define NXR_EPD_WARM 0.04
#endif
static inline float3 nxr_epd_grade(float3 c)
{
    c = max(c, float3(0.0));
    // Gentle linear-light exposure + black-floor toe cleanup (removes milky Switch haze)
    c = max(c * NXR_EPD_EXPOSURE - float3(NXR_EPD_TOE), float3(0.0));
    // Pivoted power contrast in display-linear space (preserves crisp highlights)
    c = pow(max(c, float3(1e-5)), float3(NXR_EPD_CONTRAST));
    // Subtle warm sunlit highlights / cool shadow split
    float lum = dot(c, float3(0.2126, 0.7152, 0.0722));
    float hi = smoothstep(0.25, 0.85, lum);
    float lo = 1.0 - smoothstep(0.0, 0.35, lum);
    c *= float3(1.0 + NXR_EPD_WARM * hi - 0.025 * lo, 1.0 + 0.012 * hi, 1.0 - 0.02 * hi + 0.04 * lo);
    // Vibrance-aware saturation boost around luma
    lum = dot(c, float3(0.2126, 0.7152, 0.0722));
    c = max(mix(float3(lum), c, NXR_EPD_SAT), float3(0.0));
    // Soft highlight shoulder
    c = c / (1.0 + c * 0.14);
    c = clamp(c, float3(0.0), float3(1.0));
    return select(c, float3(0.0), isnan(c) || isinf(c));
}
"""

_EPD_EXP_TO_AGX_HELPER = """
#ifndef NXR_EPD_AGX_EXPOSURE
#define NXR_EPD_AGX_EXPOSURE 1.15
#endif
static inline float3 nxr_epd_exp_to_agx(float3 c)
{
    // Recover pre-tonemap linear HDR from Nintendo EPD's `1.0 - exp(-hdr)` output.
    float3 s = clamp(c, float3(0.0), float3(0.9999));
    float3 hdr = -log(max(float3(1.0) - s, float3(1e-4))) * NXR_EPD_AGX_EXPOSURE;
    float3 o = nxr_agx(hdr);
    return select(o, float3(0.0), isnan(o) || isinf(o));
}
"""

_EPD_BLOOM_HELPER = """
#ifndef NXR_EPD_BLOOM_GAIN
#define NXR_EPD_BLOOM_GAIN 1.45
#endif
#ifndef NXR_EPD_BLOOM_CAP
#define NXR_EPD_BLOOM_CAP 3.0
#endif
static inline float3 nxr_epd_bloom(float3 c)
{
    c = max(c, float3(0.0));
    float lum = dot(c, float3(0.2126, 0.7152, 0.0722));
    float boost = smoothstep(0.15, 0.9, lum);
    float3 o = c * mix(1.0, NXR_EPD_BLOOM_GAIN, boost);
    float ol = dot(o, float3(0.2126, 0.7152, 0.0722));
    if (ol > NXR_EPD_BLOOM_CAP) o *= (NXR_EPD_BLOOM_CAP / max(ol, 1e-4));
    return select(o, float3(0.0), isnan(o) || isinf(o));
}
"""


def _color0_field(text: str) -> str:
    m_out = _OUT_COLOR_RE.search(text)
    if not m_out:
        raise patchers.PatchError('no struct main0_out found')
    m_c0 = _COLOR0_FIELD_RE.search(m_out.group(1))
    if not m_c0:
        raise patchers.PatchError('no float4 color(0) output field in main0_out')
    return m_c0.group(1)


def _format_defines(defines: dict | None) -> str:
    if not defines:
        return ''
    return '\n'.join(f'#define {k} {v}' for k, v in defines.items()) + '\n'


def epd_agx(msl, defines=None, **_):
    """Apply AgX HDR (for exp tonemap shaders) or filmic grade (for LUT shaders) before dm_blend0."""
    text = msl.text()
    c0 = _color0_field(text)
    m_blend = _BLEND_CALL_RE.search(text)
    if not m_blend:
        raise patchers.PatchError('no dm_blend0(out, dm_blend) call found')
    line_idx = text[:m_blend.start()].count('\n')
    ind = m_blend.group(1)
    defs = dict(defines or {})
    if '-1.442695' in text:
        agx_defs = {k: v for k, v in defs.items() if k.startswith('NXR_AGX_')}
        epd_defs = {k: v for k, v in defs.items() if k.startswith('NXR_EPD_')}
        msl.add_module('agx_hdr', patchers.module_text('agx_hdr.metal', agx_defs))
        msl.add_module('epd_exp_to_agx', _format_defines(epd_defs) + _EPD_EXP_TO_AGX_HELPER)
        msl.insert_after(line_idx - 1, [f'{ind}out.{c0}.xyz = nxr_epd_exp_to_agx(out.{c0}.xyz);'])
        return {'mode': 'agx_exp', 'color0': c0}
    epd_defs = {k: v for k, v in defs.items() if k.startswith('NXR_EPD_')}
    msl.add_module('epd_grade', _format_defines(epd_defs) + _EPD_GRADE_HELPER)
    msl.insert_after(line_idx - 1, [f'{ind}out.{c0}.xyz = nxr_epd_grade(out.{c0}.xyz);'])
    return {'mode': 'grade_lut', 'color0': c0}


def epd_bloom(msl, defines=None, **_):
    """Boost HDR bloom highlights safely before dm_blend0."""
    text = msl.text()
    c0 = _color0_field(text)
    m_blend = _BLEND_CALL_RE.search(text)
    if not m_blend:
        raise patchers.PatchError('no dm_blend0(out, dm_blend) call found')
    line_idx = text[:m_blend.start()].count('\n')
    ind = m_blend.group(1)
    msl.add_module('epd_bloom', _format_defines(defines) + _EPD_BLOOM_HELPER)
    msl.insert_after(line_idx - 1, [f'{ind}out.{c0}.xyz = nxr_epd_bloom(out.{c0}.xyz);'])
    return {'mode': 'bloom', 'color0': c0}


patchers.PATCHERS.update(epd_agx=epd_agx, epd_bloom=epd_bloom)
