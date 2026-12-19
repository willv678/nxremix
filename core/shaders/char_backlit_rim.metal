// NXRemix module: sun-aligned backlit rim for ramp-shaded (cel) characters.
//
// A character standing between the camera and a bright sky or window is read by the light that wraps its outline:
// hair, shoulders, a bow's limb. This module adds that rim where three things agree:
// 1. Grazing angle: a crisp band of the Fresnel term 1 - N.V (a smoothstep, not a soft power: the band has an edge,
//    as a drawn highlight does).
// 2. The sun: the rim is kept only where the surface's outward normal leans towards the sun (N.L, with a wrap), and it
//    is strongest when the sun is behind the character as the camera sees it (the view direction and the direction
//    towards the sun agree); a sun at the camera's back leaves NXR_BLR_SIDE of it.
// 3. Silhouette (only where the shader has the scene depth): the band is full where a neighbour pixel is much farther
//    away (a real outline, and whole against sky), and NXR_BLR_INNER of it inside the figure, where the same grazing
//    angle is only a fold of cloth. An outline the band misses (a blade or a ribbon seen flat on) still gets
//    NXR_BLR_EDGE_ONLY of the rim from the depth edge alone.
//
// It never glows: the rim's energy is a multiple (NXR_BLR_STRENGTH at most) of the lit colour's own luminance plus a
// small base, so it follows exposure; it fades with the sun's own level (NXR_BLR_SUN_LIT: an interior with a dim or
// absent key light gets little or none) and keeps NXR_BLR_SHADE of itself where the character's lit colour is deep
// shade. With NXR_BLR_STRENGTH 0 the function returns its input.
//
// Contract:
// * Inject at the end of the shader that resolves character lighting (deferred ramp pass or forward ramp material),
//   after everything else that changes its colour. The shader must only run on character pixels.
// * n: the world-space shading normal (the vector the shader dots with its sun direction; any length).
//   to_eye: world vector from the surface to the camera (any length). lit_dir: the direction the sun's light travels
//   (KTGL litDir[0]). sun_col: the sun's colour (litCol[0]). lit: the colour the shader computed (scene-linear HDR).
// * edge: nxr_blr_edge() of the game's own depth texture as the shader binds it (reversed-Z: near 1, sky 0; define
//   NXR_DEPTH_FORWARD_Z otherwise), or NXR_BLR_NO_DEPTH where the shader has none (forward materials).
//
// Tunables:
#ifndef NXR_BLR_STRENGTH
#define NXR_BLR_STRENGTH 0.9                    // rim energy as a multiple of (NXR_BLR_BASE + the lit colour's luminance); 0 = off
#endif
#ifndef NXR_BLR_BASE
#define NXR_BLR_BASE 0.22
#endif
#ifndef NXR_BLR_COLOR
#define NXR_BLR_COLOR float3(1.00, 0.80, 0.52)  // golden; mixed with the sun's own colour by NXR_BLR_SUN_TINT
#endif
#ifndef NXR_BLR_SUN_TINT
#define NXR_BLR_SUN_TINT 0.4
#endif
#ifndef NXR_BLR_BAND
#define NXR_BLR_BAND float2(0.58, 0.74)         // 1 - N.V where the band begins and where it is whole (closer together: crisper)
#endif
#ifndef NXR_BLR_WRAP
#define NXR_BLR_WRAP float2(-0.30, 0.30)        // N.L where the rim begins and where it is whole
#endif
#ifndef NXR_BLR_BACK
#define NXR_BLR_BACK float2(-0.25, 0.55)        // dot(view direction, towards the sun): from side-lit to backlit
#endif
#ifndef NXR_BLR_SIDE
#define NXR_BLR_SIDE 0.22                       // what is left of the rim with the sun behind the camera
#endif
#ifndef NXR_BLR_SUN_LIT
#define NXR_BLR_SUN_LIT float2(0.12, 0.90)      // sun colour luminance from no rim to the whole rim
#endif
#ifndef NXR_BLR_SHADE
#define NXR_BLR_SHADE 0.35                      // what is left of the rim where the lit colour is deep shade
#endif
#ifndef NXR_BLR_SHADE_RANGE
#define NXR_BLR_SHADE_RANGE float2(0.04, 0.40)  // lit luminance from deep shade to lit
#endif
#ifndef NXR_BLR_INNER
#define NXR_BLR_INNER 0.40                      // with depth: the band's strength away from a real silhouette
#endif
#ifndef NXR_BLR_EDGE_ONLY
#define NXR_BLR_EDGE_ONLY 0.35                  // with depth: rim from a silhouette the grazing band misses
#endif
#ifndef NXR_BLR_WIDTH
#define NXR_BLR_WIDTH 2.5                       // depth edge reach, pixels at 1080p
#endif
#ifndef NXR_BLR_DEPTH_RATIO
#define NXR_BLR_DEPTH_RATIO 0.06                // a neighbour this much farther (fraction of the pixel's own distance) is behind the figure
#endif
#ifndef NXR_BLR_FAR_EDGE
#define NXR_BLR_FAR_EDGE 0.65                   // an edge against geometry, relative to an edge against the sky (1)
#endif
#define NXR_BLR_NO_DEPTH (-1.0)
#ifndef NXR_BLR_SPEC_STRENGTH
#define NXR_BLR_SPEC_STRENGTH 0.0                // crisp directional cel specular on hair/armor/gold trim; 0 = off
#endif

static inline float nxr_blr_luma(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }

static inline float nxr_blr_raw(texture2d<float> depth, float2 pixel)
{
    float2 lim = float2(depth.get_width(), depth.get_height()) - 1.0;
    return depth.read(uint2(clamp(pixel, float2(0.0), lim)), 0).x;
}

// (distance up to a constant factor, 1 when the texel is sky)
static inline float2 nxr_blr_z(float d)
{
#ifdef NXR_DEPTH_FORWARD_Z
    d = 1.0 - d;
#endif
    return float2(1.0 / max(d, 1e-7), d <= 1e-6 ? 1.0 : 0.0);
}

// One neighbour's say: 0 not behind, NXR_BLR_FAR_EDGE behind, 1 sky.
static inline float nxr_blr_behind(float z, float2 zn)
{
    float far = saturate((zn.x / z - 1.0) / float(NXR_BLR_DEPTH_RATIO) - 1.0);
    return max(far * float(NXR_BLR_FAR_EDGE), zn.y);
}

// Silhouette factor 0..1 of a character pixel: the strongest of its four neighbours NXR_BLR_WIDTH away.
static inline float nxr_blr_edge(texture2d<float> depth, float2 pixel)
{
    if (depth.get_width() <= 1u) return NXR_BLR_NO_DEPTH;
    float w = float(NXR_BLR_WIDTH) * float(depth.get_height()) / 1080.0;
    float z = nxr_blr_z(nxr_blr_raw(depth, pixel)).x;
    float e = nxr_blr_behind(z, nxr_blr_z(nxr_blr_raw(depth, pixel + float2(w, 0.0))));
    e = max(e, nxr_blr_behind(z, nxr_blr_z(nxr_blr_raw(depth, pixel - float2(w, 0.0)))));
    e = max(e, nxr_blr_behind(z, nxr_blr_z(nxr_blr_raw(depth, pixel + float2(0.0, w)))));
    e = max(e, nxr_blr_behind(z, nxr_blr_z(nxr_blr_raw(depth, pixel - float2(0.0, w)))));
    return e;
}

// The rim's weight 0..1 before colour and energy (what the tests look at). n, v, l: unit vectors (normal, towards the
// camera, towards the sun).
static inline float nxr_blr_weight(float3 n, float3 v, float3 l, float edge)
{
    float band = smoothstep(NXR_BLR_BAND.x, NXR_BLR_BAND.y, 1.0 - saturate(dot(n, v)));
    float wrap = smoothstep(NXR_BLR_WRAP.x, NXR_BLR_WRAP.y, dot(n, l));
    float back = mix(float(NXR_BLR_SIDE), 1.0, smoothstep(NXR_BLR_BACK.x, NXR_BLR_BACK.y, dot(-v, l)));
    float up = smoothstep(-0.20, 0.02, l.y);                       // a sun under the horizon lights nothing
    float shape = band * wrap;
    // An outline seen flat on faces the camera, so its normal says nothing of which side the sun is on: half of the
    // edge-only rim is kept whatever N.L is (a backlit ribbon is rimmed on both edges).
    if (edge >= 0.0) shape = band * wrap * mix(float(NXR_BLR_INNER), 1.0, edge) + (1.0 - band) * edge * float(NXR_BLR_EDGE_ONLY) * (0.5 + 0.5 * wrap);
    return saturate(shape * back * up);
}

// Final hook: lit character colour → the same with the backlit rim added.
static inline float3 nxr_blr_rim(float3 lit, float3 n, float3 to_eye, float3 lit_dir, float3 sun_col, float edge)
{
    if (float(NXR_BLR_STRENGTH) <= 0.0) return lit;
    float nl = length(n), vl = length(to_eye), ll = length(lit_dir);
    if (!(nl > 1e-6) || !(vl > 1e-6) || !(ll > 1e-6) || !all(isfinite(lit))) return lit;
    float sl = nxr_blr_luma(max(sun_col, float3(0.0)));
    float level = smoothstep(NXR_BLR_SUN_LIT.x, NXR_BLR_SUN_LIT.y, sl);
    if (level <= 0.0) return lit;
    float3 nu = n / nl, vu = to_eye / vl, lu = -lit_dir / ll;
    float own = nxr_blr_luma(max(lit, float3(0.0)));
    float3 tint = mix(NXR_BLR_COLOR, max(sun_col, float3(0.0)) / max(sl, 1e-4), float(NXR_BLR_SUN_TINT));
    tint /= max(nxr_blr_luma(tint), 1e-4);
    float3 out_c = lit;
    float w = nxr_blr_weight(nu, vu, lu, edge);
    if (w > 0.0)
    {
        float shade = mix(float(NXR_BLR_SHADE), 1.0, smoothstep(NXR_BLR_SHADE_RANGE.x, NXR_BLR_SHADE_RANGE.y, own));
        out_c += tint * (w * level * shade * float(NXR_BLR_STRENGTH) * (float(NXR_BLR_BASE) + own));
    }
    if (float(NXR_BLR_SPEC_STRENGTH) > 0.0)
    {
        float3 h = normalize(vu + lu);
        float ndh = saturate(dot(nu, h));
        float spec = smoothstep(0.92, 0.985, ndh) * smoothstep(0.05, 0.35, dot(nu, lu));
        out_c += tint * (spec * level * float(NXR_BLR_SPEC_STRENGTH) * own);
    }
    return out_c;
}
