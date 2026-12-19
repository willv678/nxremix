// NXRemaster universal module: cinematic pre-UI post-processing stack.
//
// Engine-agnostic, zero-host-extension final look pass:
//   - Gentle black-floor toe & exposure
//   - Midtone S-curve contrast (preserves cloud/snow highlights & shadow texture)
//   - Dual-tone warm sunlit highlights / cool ambient shadows
//   - Vibrance-weighted saturation (lifts muted tones without neon clipping)
//   - Soft highlight shoulder
//   - Optional subtle radial vignette (center-safe, smoothly tapered)
//   - Optional IGN triangular-ish gradient de-banding (eliminates 8-bit sky/fog banding)
//
// Works on Switch 1 & Switch 2 composite shaders alike; strictly NaN/Inf-safe.
#ifndef NXR_POST_EXPOSURE
#define NXR_POST_EXPOSURE 1.12
#endif
#ifndef NXR_POST_TOE
#define NXR_POST_TOE 0.005
#endif
#ifndef NXR_POST_LIFT
#define NXR_POST_LIFT 0.0
#endif
#ifndef NXR_POST_CONTRAST
#define NXR_POST_CONTRAST 1.14
#endif
#ifndef NXR_POST_SAT
#define NXR_POST_SAT 1.18
#endif
#ifndef NXR_POST_VIBRANCE
#define NXR_POST_VIBRANCE 0.34
#endif
#ifndef NXR_POST_WARM
#define NXR_POST_WARM 0.05
#endif
#ifndef NXR_POST_COOL
#define NXR_POST_COOL 0.045
#endif
#ifndef NXR_POST_SHOULDER
#define NXR_POST_SHOULDER 0.28
#endif
#ifndef NXR_POST_VIGNETTE
#define NXR_POST_VIGNETTE 0.12
#endif
#ifndef NXR_POST_VIGNETTE_INNER
#define NXR_POST_VIGNETTE_INNER 0.48
#endif
#ifndef NXR_POST_VIGNETTE_OUTER
#define NXR_POST_VIGNETTE_OUTER 1.08
#endif
#ifndef NXR_POST_DITHER
#define NXR_POST_DITHER 0.003921568627  // 1/255: breaks 8-bit sky/fog banding invisibly
#endif

static inline float nxr_post_ign(float2 px)
{
    return fract(52.9829189 * fract(dot(px, float2(0.06711056, 0.00583715))));
}

static inline float3 nxr_universal_post(float3 c, float2 uv, float2 frag_xy)
{
    c = max(c, float3(0.0));
    // Exposure + black-floor toe
    c = max((c + float3(NXR_POST_LIFT)) * NXR_POST_EXPOSURE - float3(NXR_POST_TOE), float3(0.0));
    // Midtone S-curve contrast (preserves detail above 1.0 and deep shadow readability)
    float3 x = clamp(c, float3(0.0), float3(1.0));
    float3 s_curve = x * x * (3.0 - 2.0 * x);
    float sc_amt = clamp((NXR_POST_CONTRAST - 1.0) * 1.35, 0.0, 0.65);
    c = mix(c, s_curve * max(c, float3(1.0)), sc_amt);
    // Warm sunlit highlight / cool shadow split-tone
    float lum = dot(c, float3(0.2126, 0.7152, 0.0722));
    float hi = smoothstep(0.28, 0.88, lum);
    float lo = 1.0 - smoothstep(0.0, 0.38, lum);
    c *= float3(1.0 + NXR_POST_WARM * hi - NXR_POST_COOL * 0.45 * lo,
                1.0 + NXR_POST_WARM * 0.25 * hi,
                1.0 - NXR_POST_WARM * 0.40 * hi + NXR_POST_COOL * lo);
    // Vibrance-weighted saturation
    lum = dot(c, float3(0.2126, 0.7152, 0.0722));
    float mx = max(max(c.x, c.y), c.z);
    float mn = min(min(c.x, c.y), c.z);
    float sat_cur = (mx - mn) / max(mx, 1e-4);
    float sat_mult = mix(NXR_POST_SAT + NXR_POST_VIBRANCE, NXR_POST_SAT, clamp(sat_cur, 0.0, 1.0));
    c = max(mix(float3(lum), c, sat_mult), float3(0.0));
    // Soft highlight shoulder
    c = c / (1.0 + max(c - float3(0.68), float3(0.0)) * NXR_POST_SHOULDER);
    // Subtle radial optical vignette (center untouched)
    if (NXR_POST_VIGNETTE > 0.0) {
        float2 d = (uv - float2(0.5)) * float2(1.45, 1.25);
        float r = length(d);
        float vig = 1.0 - NXR_POST_VIGNETTE * smoothstep(NXR_POST_VIGNETTE_INNER, NXR_POST_VIGNETTE_OUTER, r);
        c *= clamp(vig, 0.0, 1.0);
    }
    // IGN gradient de-banding (zero-cost anti-banding for skies, fog, and shadow ramps)
    if (NXR_POST_DITHER > 0.0) {
        float n = nxr_post_ign(frag_xy) - 0.5;
        float shadow_mask = smoothstep(0.002, 0.025, lum);
        c += float3(n * NXR_POST_DITHER * shadow_mask);
    }
    c = clamp(c, float3(0.0), float3(1.0));
    return select(c, float3(0.0), isnan(c) || isinf(c));
}
