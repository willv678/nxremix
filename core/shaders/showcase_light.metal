// NXRemix module: the showcase look's light, for a deferred lighting pass that env_light.metal already splits into sun, fills and probes.
//
// env_light scales the lights by constants, so shade stays the same hue as sun, only darker. This module gives each part its own job:
//   1. light from everywhere else comes from a dome: cool from above and the sides, warm from the ground (nxr_show_sky). It keeps the
//      probe's own brightness, so nothing leaks light where the game has none. Under a weak sun (rooms, night) the probe keeps its colour;
//   2. materials are told apart before light touches them (nxr_show_paint): grey-brown stone goes neutral, bright sand pale gold, dark
//      wood red-brown, plants fresher. All by the surface's own colour, brightness kept;
//   3. leaves (tagged by showcase_leaf.metal) take light from behind and round their edges (nxr_show_leaf);
//   4. haze is taken off again near the camera and turned to blue air far away (nxr_show_air).
// Contract: scene-linear colours, world vectors, y up. Every function returns its input at strength 0.
#ifndef NXR_SHOW_SKY
#define NXR_SHOW_SKY 0.80                          // how much of the dome's colour the ambient takes; 0 = the probe's own
#endif
#ifndef NXR_SHOW_SKY_COLOR
#define NXR_SHOW_SKY_COLOR float3(0.55, 1.02, 2.10)      // luma 1
#endif
#ifndef NXR_SHOW_GROUND_COLOR
#define NXR_SHOW_GROUND_COLOR float3(1.20, 0.98, 0.62)   // luma 1
#endif
#ifndef NXR_SHOW_SKY_GAIN
#define NXR_SHOW_SKY_GAIN float2(0.95, 1.22)       // ambient on faces that look down, and up
#endif
#ifndef NXR_SHOW_DAY
#define NXR_SHOW_DAY float2(0.10, 0.22)            // luminance of the game's sun colour from a room to daylight
#endif
#ifndef NXR_SHOW_PAINT
#define NXR_SHOW_PAINT 1.0
#endif
#ifndef NXR_SHOW_LEAF
#define NXR_SHOW_LEAF 1.0
#endif
#ifndef NXR_SHOW_AIR
#define NXR_SHOW_AIR float2(0.30, 0.80)            // share of the game's haze kept near, and far
#endif
#ifndef NXR_SHOW_AIR_COLOR
#define NXR_SHOW_AIR_COLOR float3(0.66, 1.00, 1.80)      // luma about 1
#endif
#ifndef NXR_SHOW_AIR_TINT
#define NXR_SHOW_AIR_TINT 0.60
#endif

static inline float nxr_show_luma(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }

static inline float nxr_show_day(float3 sun) { return smoothstep(NXR_SHOW_DAY.x, NXR_SHOW_DAY.y, nxr_show_luma(max(sun, float3(0.0)))); }

// The leaf tag: a gloss no other surface writes (2/255), on something greener than blue. 0 or 1.
static inline float nxr_show_is_leaf(float gloss, float3 albedo)
{
    return gloss > 0.005 && gloss < 0.011 && albedo.y > albedo.z && albedo.y > albedo.x * 0.8 ? 1.0 : 0.0;
}

static inline float3 nxr_show_paint(float3 a, float gloss)
{
    float top = max3(a.x, a.y, a.z), low = min3(a.x, a.y, a.z);
    if (!(top > 1e-4) || nxr_show_is_leaf(gloss, a) > 0.0) return a;
    float full = (top - low) / top, y = nxr_show_luma(a);
    float warm = smoothstep(-0.02, 0.04, (a.x - a.y) / top) * smoothstep(-0.02, 0.04, (a.y - a.z) / top);
    float sat = smoothstep(0.28, 0.50, full), bright = smoothstep(0.08, 0.24, y);
    float stone = (1.0 - sat) * warm, sand = sat * bright * warm, wood = sat * (1.0 - bright) * warm;
    float green = smoothstep(0.02, 0.16, (a.y - max(a.x, a.z)) / top);
    float3 o = a;
    o += stone * 0.60 * (y * float3(0.96, 1.00, 1.08) - a);
    o += sand * 0.55 * (y * float3(1.20, 1.10, 0.76) - a);
    o += wood * (a * float3(1.28, 0.92, 0.70) - a);
    o += green * (a * float3(0.98, 1.14, 0.72) - a);
    return max(mix(a, o, float(NXR_SHOW_PAINT)), float3(0.0));
}

static inline float3 nxr_show_sky(float3 amb, float up, float3 sun)
{
    float day = nxr_show_day(sun), y = nxr_show_luma(amb);
    float sky = smoothstep(-0.75, 0.15, up);
    float3 dome = mix(NXR_SHOW_GROUND_COLOR, NXR_SHOW_SKY_COLOR, sky);
    float3 c = mix(amb, y * dome, float(NXR_SHOW_SKY) * day);
    return c * mix(1.0, mix(NXR_SHOW_SKY_GAIN.x, NXR_SHOW_SKY_GAIN.y, saturate(up * 0.5 + 0.5)), day);
}

// What a leaf gets beyond the game's one-sided light: light round the edge, and through it when the sun is behind it.
// vis: the sun's visibility. A crown shades itself almost whole in the shadow map, so some light always gets through.
static inline float3 nxr_show_leaf(float3 n, float3 v, float3 l, float3 albedo, float gloss, float3 sun, float vis)
{
    if (float(NXR_SHOW_LEAF) <= 0.0 || nxr_show_is_leaf(gloss, albedo) <= 0.0) return float3(0.0);
    n = normalize(n); v = normalize(v); l = normalize(l);
    float nl = dot(n, l), wrap = saturate((nl + 0.6) / 1.6);
    float through = pow(saturate(dot(-l, v)), 3.0);
    float3 back = albedo * float3(1.25, 1.20, 0.45);
    float open = mix(0.30, 1.0, saturate(vis));
    float3 o = sun * open * float(NXR_SHOW_LEAF) * (albedo * max(wrap * wrap - saturate(nl), 0.0) * 1.2 + back * (0.18 + 1.3 * through));
    return select(o, float3(0.0), isnan(o) || isinf(o));
}

// o = scene * keep + haze, as the pass ends (keep = exp2(-optical depth), haze = far * (1 - keep)); far: the haze at infinity.
static inline float3 nxr_show_air(float3 o, float3 keep, float3 far, float3 sun)
{
    float day = nxr_show_day(sun);
    float3 a = 1.0 - saturate(keep);
    float m = max3(a.x, a.y, a.z);
    if (!(m > 0.0) || m > 0.97 || day <= 0.0) return o;
    float3 scene = max((o - a * far) / (1.0 - a), float3(0.0));
    float3 b = a * mix(NXR_SHOW_AIR.x, NXR_SHOW_AIR.y, smoothstep(0.05, 0.60, m));
    float3 blue = mix(far, max(nxr_show_luma(far), 0.0) * NXR_SHOW_AIR_COLOR, float(NXR_SHOW_AIR_TINT));
    float3 r = mix(o, scene * (1.0 - b) + blue * b, day);
    return select(r, o, isnan(r) || isinf(r));
}

// Water: the game's sun highlight on it is so wide that a whole pool goes white. Keep the sparkle, bend the rest.
static inline float3 nxr_show_water(float3 c)
{
    float y = nxr_show_luma(max(c, float3(0.0)));
    const float knee = 0.22;
    if (!(y > knee)) return c;
    float to = knee + (y - knee) / (1.0 + 3.0 * (y - knee));
    return c * (to / y) * mix(float3(1.0), float3(0.80, 1.03, 1.12), saturate((y - knee) * 2.0));
}
