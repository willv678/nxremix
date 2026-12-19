// NXRemaster module: screen-space radial volumetric god rays (crepuscular scattering).
//
// Engine-agnostic composite pass module: marches from `uv` toward the projected sun position
// `sun_uv`, accumulating bright sky texels gated by the scene depth buffer (texture(1)).
// Supports both reversed-Z (default: near 1, far/sky 0) and forward-Z (define NXR_GR_FORWARD_Z).
// Returns additive RGB scattering in the scene's HDR units (NaN/Inf-safe, 0 on stand-ins or
// when the sun is offscreen/behind the camera).
#ifndef NXR_GR_SAMPLES
#define NXR_GR_SAMPLES 24
#endif
#ifndef NXR_GR_DENSITY
#define NXR_GR_DENSITY 0.92
#endif
#ifndef NXR_GR_DECAY
#define NXR_GR_DECAY 0.94
#endif
#ifndef NXR_GR_WEIGHT
#define NXR_GR_WEIGHT 0.22
#endif
#ifndef NXR_GR_EXPOSURE
#define NXR_GR_EXPOSURE 0.35
#endif
#ifndef NXR_GR_SKY_EPS
#define NXR_GR_SKY_EPS 0.0005
#endif
#ifndef NXR_GR_MAX_SAMPLE
#define NXR_GR_MAX_SAMPLE 6.0
#endif

constexpr sampler nxr_gr_lin(coord::normalized, address::clamp_to_edge, filter::linear, mip_filter::none);
constexpr sampler nxr_gr_pt(coord::normalized, address::clamp_to_edge, filter::nearest, mip_filter::none);

static inline float nxr_gr_ign(float2 px)
{
    return fract(52.9829189 * fract(dot(px, float2(0.06711056, 0.00583715))));
}

static inline float nxr_gr_is_sky(float d)
{
#ifdef NXR_GR_FORWARD_Z
    return d >= (1.0 - NXR_GR_SKY_EPS) ? 1.0 : 0.0;
#else
    return d <= NXR_GR_SKY_EPS ? 1.0 : 0.0;
#endif
}

static inline float3 nxr_god_rays(
    texture2d<float> scene,
    depth2d<float> depth,
    float2 uv,
    float2 frag_xy,
    float2 sun_uv,
    float sun_facing,
    float intensity = 1.0)
{
    if (scene.get_width() <= 1 || depth.get_width() <= 1 || intensity <= 0.0 || sun_facing <= 0.0) {
        return float3(0.0);
    }
    // Smoothly fade rays out as the sun moves past the screen bounds.
    float2 edge = max(abs(sun_uv - float2(0.5)) - float2(0.5), float2(0.0));
    float offscreen = saturate(1.0 - length(edge) * 2.0);
    if (offscreen <= 0.001) {
        return float3(0.0);
    }

    float2 delta = (uv - sun_uv) * (NXR_GR_DENSITY / float(NXR_GR_SAMPLES));
    float jitter = nxr_gr_ign(frag_xy);
    float2 cur = uv - delta * jitter;
    float illum = 1.0;
    float3 accum = float3(0.0);

    for (int i = 0; i < NXR_GR_SAMPLES; ++i) {
        cur -= delta;
        if (cur.x < 0.0 || cur.x > 1.0 || cur.y < 0.0 || cur.y > 1.0) {
            illum *= NXR_GR_DECAY;
            continue;
        }
        float d = depth.sample(nxr_gr_pt, cur);
        float sky = nxr_gr_is_sky(d);
        if (sky > 0.0) {
            float3 c = max(scene.sample(nxr_gr_lin, cur).rgb, float3(0.0));
            float lum = dot(c, float3(0.2126, 0.7152, 0.0722));
            if (lum > NXR_GR_MAX_SAMPLE) {
                c *= (NXR_GR_MAX_SAMPLE / max(lum, 1e-4));
            }
            accum += c * (illum * NXR_GR_WEIGHT);
        }
        illum *= NXR_GR_DECAY;
    }

    float dist_fade = saturate(1.0 - length(uv - sun_uv) * 0.65);
    float3 out = accum * (NXR_GR_EXPOSURE * offscreen * sun_facing * dist_fade * intensity);
    return select(out, float3(0.0), isnan(out) || isinf(out));
}
