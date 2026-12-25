"""Engine-agnostic Nintendo EPD (sead/agl) & Monolith Soft HDR compose & bloom patchers.

Registers:
  - `epd_agx`: replaces `alHdrCompose`'s flat `1.0 - exp(-hdr)` curve with `core/shaders/agx_hdr.metal`
    (when `-1.442695` exponential tonemapping is present) or applies a clean NaN-safe v2 filmic look
    grade (gentle shadow toe, S-curve contrast, vibrance-weighted saturation, warm/cool split-tone,
    and soft highlight shoulder) to LUT-graded `color(0)` output right before `dm_blend0(out, dm_blend);`.
  - `epd_bloom`: applies a soft HDR glow boost & luminance cap to the bloom bright pass output.
"""
import re

from . import patchers

_OUT_COLOR_RE = re.compile(r'struct main0_out\s*\{([^}]*)\}', re.S)
_COLOR0_FIELD_RE = re.compile(r'\bfloat4\s+(m_\d+)\s*\[\[color\(0\)\]\]')
_BLEND_CALL_RE = re.compile(r'^([ \t]*)dm_blend0\s*\(\s*out\s*,\s*dm_blend\s*\)\s*;', re.M)

_EPD_GRADE_HELPER = """
#ifndef NXR_EPD_CONTRAST
#define NXR_EPD_CONTRAST 1.15
#endif
#ifndef NXR_EPD_SAT
#define NXR_EPD_SAT 1.24
#endif
#ifndef NXR_EPD_VIBRANCE
#define NXR_EPD_VIBRANCE 0.35
#endif
#ifndef NXR_EPD_EXPOSURE
#define NXR_EPD_EXPOSURE 1.14
#endif
#ifndef NXR_EPD_TOE
#define NXR_EPD_TOE 0.006
#endif
#ifndef NXR_EPD_WARM
#define NXR_EPD_WARM 0.055
#endif
#ifndef NXR_EPD_COOL
#define NXR_EPD_COOL 0.045
#endif
#ifndef NXR_EPD_LIFT
#define NXR_EPD_LIFT 0.0
#endif
#ifndef NXR_EPD_SHOULDER
#define NXR_EPD_SHOULDER 0.32          // 0 where the game's own curve already rolls its whites off: a second one greys them
#endif
static inline float3 nxr_epd_grade(float3 c)
{
    c = max(c, float3(0.0));
    // Gentle black-floor toe removal + bright-preserving exposure
    c = max((c + float3(NXR_EPD_LIFT)) * NXR_EPD_EXPOSURE - float3(NXR_EPD_TOE), float3(0.0));
    // Soft S-curve pivoted around mid-grey (preserves shadow texture detail & bright clouds/whites)
    float3 x = clamp(c, float3(0.0), float3(1.0));
    float3 s_curve = x * x * (3.0 - 2.0 * x);
    float sc_amt = clamp((NXR_EPD_CONTRAST - 1.0) * 1.4, 0.0, 0.65);
    c = mix(c, s_curve * max(c, float3(1.0)), sc_amt);
    // Subtle warm sunlit highlights / cool shadow ambient split
    float lum = dot(c, float3(0.2126, 0.7152, 0.0722));
    float hi = smoothstep(0.28, 0.88, lum);
    float lo = 1.0 - smoothstep(0.0, 0.38, lum);
    c *= float3(1.0 + NXR_EPD_WARM * hi - NXR_EPD_COOL * 0.45 * lo,
                1.0 + NXR_EPD_WARM * 0.25 * hi,
                1.0 - NXR_EPD_WARM * 0.4 * hi + NXR_EPD_COOL * lo);
    // Vibrance-weighted saturation: boosts muted colors more than already-vivid reds/blues
    lum = dot(c, float3(0.2126, 0.7152, 0.0722));
    float mx = max(max(c.x, c.y), c.z);
    float mn = min(min(c.x, c.y), c.z);
    float sat_cur = (mx - mn) / max(mx, 1e-4);
    float sat_mult = mix(NXR_EPD_SAT + NXR_EPD_VIBRANCE, NXR_EPD_SAT, clamp(sat_cur, 0.0, 1.0));
    c = max(mix(float3(lum), c, sat_mult), float3(0.0));
    // Soft highlight shoulder (keeps moon/clouds bright without harsh clipping)
    c = c / (1.0 + max(c - float3(0.65), float3(0.0)) * NXR_EPD_SHOULDER);
    c = clamp(c, float3(0.0), float3(1.0));
    return select(c, float3(0.0), isnan(c) || isinf(c));
}
"""

_EPD_EXP_TO_AGX_HELPER = """
#ifndef NXR_EPD_AGX_EXPOSURE
#define NXR_EPD_AGX_EXPOSURE 1.48
#endif
#ifndef NXR_EPD_AGX_LIFT
#define NXR_EPD_AGX_LIFT 1.08
#endif
static inline float3 nxr_epd_exp_to_agx(float3 c)
{
    // Recover pre-tonemap linear HDR from Nintendo EPD's `1.0 - exp(-hdr)` output.
    float3 s = clamp(c, float3(0.0), float3(0.9999));
    float3 hdr = -log(max(float3(1.0) - s, float3(1e-4))) * NXR_EPD_AGX_EXPOSURE;
    float3 o = nxr_agx(hdr) * NXR_EPD_AGX_LIFT;
    // Soft highlight shoulder so sunlit whites gleam cleanly without clipping
    o = o / (1.0 + max(o - float3(0.75), float3(0.0)) * 0.25);
    o = clamp(o, float3(0.0), float3(1.0));
    o = select(o, float3(0.0), isnan(o) || isinf(o));
    return mix(c, o, float(NXR_AGX_MIX));   // 0 = the game's own curve
}
"""

_EPD_BLOOM_HELPER = """
#ifndef NXR_EPD_BLOOM_GAIN
#define NXR_EPD_BLOOM_GAIN 1.55
#endif
#ifndef NXR_EPD_BLOOM_CAP
#define NXR_EPD_BLOOM_CAP 3.2
#endif
static inline float3 nxr_epd_bloom(float3 c)
{
    c = max(c, float3(0.0));
    float lum = dot(c, float3(0.2126, 0.7152, 0.0722));
    float boost = smoothstep(0.12, 0.85, lum);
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
    """Apply AgX HDR (for exp tonemap shaders) or v2 filmic grade (for LUT shaders) before dm_blend0."""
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
