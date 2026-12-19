// NXRemaster universal module: Contrast-Adaptive Sharpening (AMD FidelityFX CAS-inspired).
//
// Engine-agnostic 5-tap cross filter with local min/max anti-ringing clamping.
// Safe on ANY game and ANY texture binding:
//   - Guards against LUTs, ramps, bloom taps, and 1x1 stand-ins via `get_width() > NXR_CAS_MIN_DIM`.
//   - NaN/Inf-safe via select().
//   - Zero host extensions required; works on stock dmhost (Switch 1 & Switch 2).
#ifndef NXR_CAS_SHARPNESS
#define NXR_CAS_SHARPNESS 0.45    // 0.0 = off, 0.4-0.6 = crisp natural detail, 1.0 = max
#endif
#ifndef NXR_CAS_MIN_DIM
#define NXR_CAS_MIN_DIM 256u      // skip small textures (LUTs, bloom mips, stand-ins)
#endif
#ifndef NXR_CAS_MAX_BOOST
#define NXR_CAS_MAX_BOOST 0.18    // cap peak negative lobe weight to prevent halos
#endif

static inline float nxr_cas_luma(float3 c)
{
    return dot(max(c, float3(0.0)), float3(0.2126, 0.7152, 0.0722));
}

static inline float3 nxr_cas_filter(
    texture2d<float> tex,
    sampler smp,
    float2 uv,
    float3 center_rgb,
    float sharpness = NXR_CAS_SHARPNESS)
{
    uint w = tex.get_width();
    uint h = tex.get_height();
    if (sharpness <= 0.0 || w <= NXR_CAS_MIN_DIM || h <= NXR_CAS_MIN_DIM) {
        return center_rgb;
    }
    float2 inv = float2(1.0 / float(w), 1.0 / float(h));
    float2 uvc = clamp(uv, inv * 0.5, float2(1.0) - inv * 0.5);
    float3 n = max(tex.sample(smp, uvc + float2(0.0, -inv.y)).rgb, float3(0.0));
    float3 s = max(tex.sample(smp, uvc + float2(0.0,  inv.y)).rgb, float3(0.0));
    float3 e = max(tex.sample(smp, uvc + float2( inv.x, 0.0)).rgb, float3(0.0));
    float3 wt = max(tex.sample(smp, uvc + float2(-inv.x, 0.0)).rgb, float3(0.0));
    float3 c = max(center_rgb, float3(0.0));

    // Local min/max for halo-free anti-ringing clamp.
    float3 mn = min(min(min(n, s), min(e, wt)), c);
    float3 mx = max(max(max(n, s), max(e, wt)), c);

    // CAS adaptive lobe weight (HDR- & SDR-safe via soft luma compression into [0, 1)):
    // stronger on soft low-contrast detail, weaker on hard high-contrast edges & super-bright speculars.
    float ln = nxr_cas_luma(n), ls = nxr_cas_luma(s), le = nxr_cas_luma(e), lw = nxr_cas_luma(wt), lc = nxr_cas_luma(c);
    float min_l = min(min(min(ln, ls), min(le, lw)), lc);
    float max_l = max(max(max(ln, ls), max(le, lw)), lc);
    float c_min = min_l / (1.0 + min_l);
    float c_max = max_l / (1.0 + max_l);
    float amp = sqrt(clamp(min(c_min, 1.0 - c_max) / max(c_max, 1e-4), 0.0, 1.0));
    float peak = -mix(0.04, NXR_CAS_MAX_BOOST, clamp(sharpness, 0.0, 1.0));
    float weight = amp * peak;

    float3 out = (c + weight * (n + s + e + wt)) / (1.0 + 4.0 * weight);
    // Smooth blend with strict anti-ringing clamp so edges never produce white/black fringes.
    out = clamp(out, mn, mx);
    return select(out, center_rgb, isnan(out) || isinf(out));
}

// Convenience wrapper that preserves float4 alpha when hooking a float4 scene fetch.
static inline float4 nxr_cas_filter4(
    texture2d<float> tex,
    sampler smp,
    float2 uv,
    float4 center_rgba,
    float sharpness = NXR_CAS_SHARPNESS)
{
    return float4(nxr_cas_filter(tex, smp, uv, center_rgba.rgb, sharpness), center_rgba.a);
}
