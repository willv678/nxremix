// NXRemix module: non-photorealistic character upgrade for ramp-shaded (cel) characters.
//
// Three additions, each with its own strength so any of them can be 0:
// 1. Warm shadow ramp: the shadow end of the game's ramp lookup is tinted warm, so shaded skin
//    and cloth stop going grey-blue.
// 2. Warm silhouette rim: a screen-space rim where the scene behind a character pixel, a few
//    pixels toward a fixed back light, is much farther away (depth-offset rim, as in recent
//    cel-shaded games).
// 4. Key rim and ground bounce (Phase 5): a Fresnel rim from the depth-rebuilt normal, strongest where the normal
//    faces a warm key light behind and above the character (NXR_NPR_KEY_DIR), so hair, shoulders and cloaks catch
//    the light; and a warm lift on surfaces facing down (light bounced off a sunlit floor). Both follow exposure.
// 3. Metal specular: a tight view-space highlight on pixels the material marks as specular
//    (armour, weapons), from a normal rebuilt out of the depth buffer.
//
// Contract:
// * Inject in the shader that resolves character lighting (deferred ramp pass, or a forward ramp
//   material), where the scene depth is already bound. The shader must only run on character pixels.
// * depth: the game's own depth texture as that shader already binds it (not a reserved slot),
//   reversed-Z (near = 1, sky = 0; define NXR_DEPTH_FORWARD_Z otherwise), read at integer
//   pixels of the same size as the target.
// * pixel: gl_FragCoord.xy.
// * Colours are scene-linear HDR, before the tonemap.
//
// Tunables:
#ifndef NXR_TAN_HALF_FOV_Y
#define NXR_TAN_HALF_FOV_Y 0.4142
#endif
#ifndef NXR_NPR_SHADOW_TINT
#define NXR_NPR_SHADOW_TINT float3(1.08, 0.96, 0.90)   // multiplied into the dark end of the ramp
#endif
#ifndef NXR_NPR_SHADOW_RANGE
#define NXR_NPR_SHADOW_RANGE float2(0.35, 0.85)        // ramp luminance where the tint fades out
#endif
#ifndef NXR_NPR_RAMP_STRENGTH
#define NXR_NPR_RAMP_STRENGTH 1.0
#endif
#ifndef NXR_NPR_RIM_COLOR
#define NXR_NPR_RIM_COLOR float3(1.00, 0.86, 0.68)
#endif
#ifndef NXR_NPR_RIM_DIR
#define NXR_NPR_RIM_DIR float2(-0.6, -0.8)             // toward the back light on screen (y down): upper left
#endif
#ifndef NXR_NPR_RIM_WIDTH
#define NXR_NPR_RIM_WIDTH 3.0                          // pixels at 1080p for a character at reference distance
#endif
#ifndef NXR_NPR_RIM_DEPTH_RATIO
#define NXR_NPR_RIM_DEPTH_RATIO 0.08                   // neighbour must be this much farther (fraction of own distance)
#endif
#ifndef NXR_NPR_RIM_STRENGTH
#define NXR_NPR_RIM_STRENGTH 0.6
#endif
#ifndef NXR_NPR_SPEC_COLOR
#define NXR_NPR_SPEC_COLOR float3(1.00, 0.95, 0.85)
#endif
#ifndef NXR_NPR_SPEC_LIGHT
#define NXR_NPR_SPEC_LIGHT float3(-0.4, -0.6, -0.7)    // view-space direction toward the key light (x right, y down, z forward)
#endif
#ifndef NXR_NPR_SPEC_POWER
#define NXR_NPR_SPEC_POWER 48.0
#endif
#ifndef NXR_NPR_SPEC_STRENGTH
#define NXR_NPR_SPEC_STRENGTH 0.0                      // off until the recipe names a verified specular mask
#endif

#ifndef NXR_NPR_KEY_STRENGTH
#define NXR_NPR_KEY_STRENGTH 0.0                       // Fresnel key rim; 0 = off
#endif
#ifndef NXR_NPR_KEY_DIR
#define NXR_NPR_KEY_DIR float3(-0.45, -0.6, 0.65)      // view space towards the key light (x right, y down, z away): behind, upper left
#endif
#ifndef NXR_NPR_KEY_POWER
#define NXR_NPR_KEY_POWER 3.0
#endif
#ifndef NXR_NPR_KEY_COLOR
#define NXR_NPR_KEY_COLOR float3(1.00, 0.80, 0.55)
#endif
#ifndef NXR_NPR_BOUNCE_STRENGTH
#define NXR_NPR_BOUNCE_STRENGTH 0.0                    // warm ground bounce on down-facing surfaces; 0 = off
#endif
#ifndef NXR_NPR_BOUNCE_COLOR
#define NXR_NPR_BOUNCE_COLOR float3(1.00, 0.84, 0.66)
#endif

#ifndef NXR_NPR_RED_GUARD
#define NXR_NPR_RED_GUARD float2(0.0, 0.0)             // red / max(green, blue) over which the added light fades out (x to y);
#endif                                                 // 0,0 = off. FE3H draws enemy previews red: AgX turned the lit ones white
#ifndef NXR_NPR_ALPHA_MIN
#define NXR_NPR_ALPHA_MIN -1.0                         // forward draws with output alpha under this keep their colour (no rim,
#endif                                                 // key or bounce): translucent previews (FE3H's red enemy ghosts) stay as drawn

static inline float nxr_npr_luma(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }

// 1. The game's ramp sample → the same ramp with a warm shadow end and subsurface terminator bleed.
static inline float3 nxr_npr_warm_ramp(float3 ramp)
{
    float l = nxr_npr_luma(ramp);
    float lit = smoothstep(NXR_NPR_SHADOW_RANGE.x, NXR_NPR_SHADOW_RANGE.y, l);
    float3 tint = mix(NXR_NPR_SHADOW_TINT, float3(1.0), lit);
    float term = smoothstep(0.08, 0.34, l) * (1.0 - smoothstep(0.42, 0.78, l));
    float3 sss = ramp * tint + float3(0.075, 0.022, 0.008) * term;
    return mix(ramp, sss, float(NXR_NPR_RAMP_STRENGTH));
}

static inline float nxr_npr_depth(texture2d<float> depth, float2 pixel)
{
    float2 lim = float2(depth.get_width(), depth.get_height()) - 1.0;
    return depth.read(uint2(clamp(pixel, float2(0.0), lim)), 0).x;
}

static inline float nxr_npr_z(float d)
{
#ifdef NXR_DEPTH_FORWARD_Z
    return 1.0 / max(1.0 - d, 1e-6);
#else
    return 1.0 / max(d, 1e-6);
#endif
}

// 2. Rim factor 0..1 at this pixel.
static inline float nxr_npr_rim(texture2d<float> depth, float2 pixel)
{
    float scale = float(depth.get_height()) / 1080.0;
    float z = nxr_npr_z(nxr_npr_depth(depth, pixel));
    float2 dir = normalize(NXR_NPR_RIM_DIR);
    float2 off = dir * NXR_NPR_RIM_WIDTH * scale;
    float z1 = nxr_npr_z(nxr_npr_depth(depth, pixel + off));
    float z2 = nxr_npr_z(nxr_npr_depth(depth, pixel + off * 0.5));
    float far1 = saturate((z1 / z - 1.0) / NXR_NPR_RIM_DEPTH_RATIO - 1.0);
    float far2 = saturate((z2 / z - 1.0) / NXR_NPR_RIM_DEPTH_RATIO - 1.0);
    return max(far1, far2 * 0.6);
}

static inline float3 nxr_npr_view_pos(texture2d<float> depth, float2 pixel)
{
    float2 size = float2(depth.get_width(), depth.get_height());
    float z = nxr_npr_z(nxr_npr_depth(depth, pixel));
    float2 ndc = (pixel / size) * 2.0 - 1.0;
    return float3(ndc.x * NXR_TAN_HALF_FOV_Y * (size.x / size.y) * z, ndc.y * NXR_TAN_HALF_FOV_Y * z, z);
}

// View-space normal facing the camera, from the nearer neighbour on each axis; p: the pixel's view position.
static inline float3 nxr_npr_normal(texture2d<float> depth, float2 pixel, float3 p)
{
    float3 l = nxr_npr_view_pos(depth, pixel - float2(1.0, 0.0));
    float3 r = nxr_npr_view_pos(depth, pixel + float2(1.0, 0.0));
    float3 u = nxr_npr_view_pos(depth, pixel - float2(0.0, 1.0));
    float3 d = nxr_npr_view_pos(depth, pixel + float2(0.0, 1.0));
    float3 dx = abs(l.z - p.z) < abs(r.z - p.z) ? p - l : r - p;
    float3 dy = abs(u.z - p.z) < abs(d.z - p.z) ? p - u : d - p;
    float3 n = normalize(cross(dx, dy));
    return dot(n, -p) < 0.0 ? -n : n;
}

// 4. Key rim and bounce, as colour to add (lit: the lit colour, for the exposure follow).
static inline float3 nxr_npr_key(texture2d<float> depth, float2 pixel, float base)
{
    float3 p = nxr_npr_view_pos(depth, pixel);
    float3 n = nxr_npr_normal(depth, pixel, p);
    float3 v = normalize(-p);
    float3 o = float3(0.0);
    if (!all(isfinite(n))) return o;
    float fres = pow(1.0 - saturate(dot(n, v)), float(NXR_NPR_KEY_POWER));
    float facing = saturate(dot(n, normalize(NXR_NPR_KEY_DIR)) * 0.7 + 0.3);
    o += NXR_NPR_KEY_COLOR * (fres * facing * NXR_NPR_KEY_STRENGTH * base);
    o += NXR_NPR_BOUNCE_COLOR * (saturate(n.y) * NXR_NPR_BOUNCE_STRENGTH * base);
    return o;
}

// 3. Specular factor 0..1 from a depth-rebuilt normal and a fixed view-space key light.
static inline float nxr_npr_spec(texture2d<float> depth, float2 pixel)
{
    float3 p = nxr_npr_view_pos(depth, pixel);
    float3 l = nxr_npr_view_pos(depth, pixel - float2(1.0, 0.0));
    float3 r = nxr_npr_view_pos(depth, pixel + float2(1.0, 0.0));
    float3 u = nxr_npr_view_pos(depth, pixel - float2(0.0, 1.0));
    float3 d = nxr_npr_view_pos(depth, pixel + float2(0.0, 1.0));
    float3 dx = abs(l.z - p.z) < abs(r.z - p.z) ? p - l : r - p;
    float3 dy = abs(u.z - p.z) < abs(d.z - p.z) ? p - u : d - p;
    float3 n = normalize(cross(dx, dy));
    float3 v = normalize(-p);
    if (dot(n, v) < 0.0) n = -n;
    float3 h = normalize(normalize(NXR_NPR_SPEC_LIGHT) + v);
    return pow(saturate(dot(n, h)), float(NXR_NPR_SPEC_POWER));
}

// Final hook: lit character colour → the same with rim and metal specular added.
// spec_mask: 0..1 from the material (0 where the recipe has none).
static inline float3 nxr_npr_finish(float3 lit, texture2d<float> depth, float2 pixel, float spec_mask)
{
    if (depth.get_width() <= 1) return lit;
    float3 c = lit;
    float base = 0.25 + nxr_npr_luma(max(lit, float3(0.0)));   // rim and spec follow scene exposure
    if (NXR_NPR_RED_GUARD.y > 0.0)
        base *= 1.0 - smoothstep(NXR_NPR_RED_GUARD.x, NXR_NPR_RED_GUARD.y, max(lit.x, 0.0) / max(max(lit.y, lit.z), 1e-3));
    if (NXR_NPR_RIM_STRENGTH > 0.0)
        c += NXR_NPR_RIM_COLOR * (nxr_npr_rim(depth, pixel) * NXR_NPR_RIM_STRENGTH * base);
    if (NXR_NPR_KEY_STRENGTH > 0.0 || NXR_NPR_BOUNCE_STRENGTH > 0.0)
        c += nxr_npr_key(depth, pixel, base);
    if (NXR_NPR_SPEC_STRENGTH > 0.0)
        c += NXR_NPR_SPEC_COLOR * (nxr_npr_spec(depth, pixel) * saturate(spec_mask) * NXR_NPR_SPEC_STRENGTH * base);
    return c;
}
