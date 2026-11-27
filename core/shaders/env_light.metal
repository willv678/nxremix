// env_light: sun / shade rebalance and GGX sun specular for a deferred world lighting pass.
//
// Injected by core/shader_patcher/env_light.py into the engine's deferred directional lighting
// shader (the full-screen pass that reads the G-buffer, the shadow buffer and the ambient probes
// and writes the HDR light buffer). Character lighting is a separate pass and is not touched.
//
// What the patcher does with these:
// * every read of the sun's colour uniform is multiplied by NXR_SUN_K (gain and a warm tint), so
//   the game's own sun diffuse and specular both get brighter and warmer;
// * the two secondary directional lights (the engine's flat fills) by NXR_FILL_K;
// * the ambient irradiance probe sample by NXR_AMB_K (lower, slightly cool), the light propagation
//   volume by NXR_LPV_GAIN and the reflection probe by NXR_AMB_SPEC_GAIN: shade gets deeper and
//   cooler while lit surfaces keep their colour, so sunlit areas separate from the shadow;
// * where it finds the sun's N.L, the view vector, the G-buffer gloss and the shadow factor, a GGX
//   sun specular (Smith height-correlated visibility, Schlick Fresnel, dielectric F0 0.04 or the
//   albedo for metal) is added to the output. Roughness is 1 - gloss, floored at NXR_GGX_ROUGH_MIN
//   so worn stone and wood get a dry grazing sheen instead of a wet highlight.
//
// Units: the light buffer is linear HDR before the composite's exposure and tonemap.

#ifndef NXR_SUN_GAIN
#define NXR_SUN_GAIN 1.45
#endif
#ifndef NXR_SUN_TINT
#define NXR_SUN_TINT float3(1.05, 1.0, 0.86)     // golden: more red, less blue (luma about 1.0)
#endif
#ifndef NXR_FILL_GAIN
#define NXR_FILL_GAIN 0.80
#endif
#ifndef NXR_FILL_TINT
#define NXR_FILL_TINT float3(0.94, 0.99, 1.08)
#endif
#ifndef NXR_AMB_GAIN
#define NXR_AMB_GAIN 0.80
#endif
#ifndef NXR_AMB_TINT
#define NXR_AMB_TINT float3(0.93, 0.99, 1.10)    // cool sky shift in the shade
#endif
#ifndef NXR_LPV_GAIN
#define NXR_LPV_GAIN 0.85
#endif
#ifndef NXR_AMB_SPEC_GAIN
#define NXR_AMB_SPEC_GAIN 0.90
#endif
#ifndef NXR_GGX_STRENGTH
#define NXR_GGX_STRENGTH 0.6
#endif
#ifndef NXR_GGX_ROUGH_MIN
#define NXR_GGX_ROUGH_MIN 0.35
#endif
#ifndef NXR_GGX_F0
#define NXR_GGX_F0 0.04
#endif
#ifndef NXR_GGX_MAX
#define NXR_GGX_MAX 4.0                           // cap on the added specular, in sun-colour units
#endif
#ifndef NXR_SHADOW_POW
#define NXR_SHADOW_POW 1.0                        // >1 tightens the penumbra towards the dark side
#endif

#define NXR_SUN_K (NXR_SUN_GAIN * NXR_SUN_TINT)
#define NXR_FILL_K (NXR_FILL_GAIN * NXR_FILL_TINT)
#define NXR_AMB_K (NXR_AMB_GAIN * NXR_AMB_TINT)

static inline float nxr_light_shadow(float s)
{
    return NXR_SHADOW_POW == 1.0 ? s : pow(saturate(s), NXR_SHADOW_POW);
}

// The shadow buffer sample itself, for every use the game makes of it (sun diffuse and specular, and the GGX
// below): exactly the game's value at NXR_SHADOW_POW 1.
static inline float nxr_light_shadow_all(float s)
{
    return NXR_SHADOW_POW == 1.0 ? s : pow(saturate(s), NXR_SHADOW_POW);
}

// n: world normal, v: towards the eye, l: towards the sun (unit or not), ndl: the game's clamped N.L,
// gloss: G-buffer gloss 0..1, sun: the (already scaled) sun colour, vis: shadow factor 0..1.
static inline float3 nxr_ggx_sun(float3 n, float3 v, float3 l, float ndl, float gloss, float3 albedo, float metal,
                                 float3 sun, float vis)
{
    if (!(ndl > 0.0) || !(vis > 0.0)) return float3(0.0);
    n = normalize(n); v = normalize(v); l = normalize(l);
    float r = max(1.0 - saturate(gloss), NXR_GGX_ROUGH_MIN);
    float a = r * r, a2 = a * a;
    float3 h = normalize(v + l);
    float ndh = saturate(dot(n, h));
    float ndv = max(dot(n, v), 1e-3);
    float vdh = saturate(dot(v, h));
    float d = fma(ndh * ndh, a2 - 1.0, 1.0);
    float D = a2 / (M_PI_F * d * d);
    float gv = ndl * sqrt(fma(ndv * ndv, 1.0 - a2, a2));
    float gl = ndv * sqrt(fma(ndl * ndl, 1.0 - a2, a2));
    float V = 0.5 / max(gv + gl, 1e-4);
    float3 f0 = mix(float3(NXR_GGX_F0), saturate(albedo), saturate(metal));
    float fw = pow(1.0 - vdh, 5.0);
    float3 F = f0 + (1.0 - f0) * fw;
    float3 s = D * V * F * ndl * vis * NXR_GGX_STRENGTH;
    s = min(s, float3(NXR_GGX_MAX));
    float3 o = s * sun;
    return select(o, float3(0.0), isnan(o) || isinf(o));
}
