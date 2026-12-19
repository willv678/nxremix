// NXRemix module: light in the air and on polished floors, in the pre-UI composite's HDR (after sun_post).
//
//     nxr_pl_post(hdr) = ssr(hdr) + bloom + window shafts        (contact shadows multiply hdr first)
//
// * sky fraction: 12 point taps of the scene depth on a fixed grid over the upper frame, the same texels for every
//   pixel (cached), three taps a pixel shared over the 2x2 quad. 0 = an interior (no sky anywhere), 1 = open sky. sun_post's haze and the shafts below scale by it.
// * bloom: from the game's own bloom texture (FE3H smplBloom, a quarter-size chain fed by its bright pass, which the
//   `bloom_bright` patch rethresholds), a centre tap and a ring of six. Replaces sun_post's full-size bloom taps,
//   which cost 8 ms at 4K (docs/phase5.md).
// * window shafts: a march over the same bloom texture from the pixel towards the light: towards the sun's screen
//   position when the game relayed it (sun_relay; away from it when the sun is behind the camera), else from above.
//   Every bright thing the bloom chain kept (stained glass, a lattice roof against the sky, a sunlit gate) streaks
//   away from the light. Scaled by the air between the camera and the pixel and by the sky fraction (strongest indoors).
// * SSR: screen-space reflections on glossy pixels only. Gloss from the G-buffer (nxnative DM_EXPOSE_SCENE_GBUF:
//   fragment texture slot 4, the normal + gloss target, gloss in NXR_PL_GLOSS_CH); position and normal rebuilt from the
//   scene depth (exact on the flat floors this is for). A perspective-correct march of NXR_PL_SSR_STEPS steps, a
//   binary refinement, Schlick Fresnel, fades at the screen edge, for rays towards the camera and at the end of the ray.
// * contact shadows: a short march from the pixel towards the sun in view space over the scene depth; where something
//   nearer covers the ray within NXR_PL_CS_THICK, the pixel is darkened by NXR_PL_CS_STRENGTH. Needs the relayed sun.
//
// Contract: as sun_post (hdr in the composite's HDR units, uv 0..1 top-left, exposure = the composite's adapted
// exposure, depth = slot 1, reversed). bloom: the game's bloom texture, or any texture with has_bloom = 0. gbuf: slot 4,
// or the 1x1 stand-in (get_width() <= 1: no SSR). sun: nxr_sun_relay_read() of the shaft buffer, or 0.
//
// Tunables (the patcher writes #defines ahead of this text; these defaults leave the frame as sun_post leaves it):
#ifndef NXR_PL_SKY_DEPTH
#define NXR_PL_SKY_DEPTH 0.0002          // raw depth at or under which a pixel is sky
#endif
#ifndef NXR_PL_BLOOM_STRENGTH
#define NXR_PL_BLOOM_STRENGTH 0.0        // weight of the game's bloom texture added here (0 = none)
#endif
#ifndef NXR_PL_BLOOM_R1
#define NXR_PL_BLOOM_R1 8.0              // ring radius, bloom-texture texels
#endif
#ifndef NXR_PL_BLOOM_TINT
#define NXR_PL_BLOOM_TINT float3(1.0, 0.93, 0.80)
#endif
#ifndef NXR_PL_SHAFT_STRENGTH
#define NXR_PL_SHAFT_STRENGTH 0.0        // window shafts indoors (sky fraction 0); 0 = none
#endif
#ifndef NXR_PL_SHAFT_OUTDOOR
#define NXR_PL_SHAFT_OUTDOOR 0.35        // share of that strength under open sky
#endif
#ifndef NXR_PL_SHAFT_TAPS
#define NXR_PL_SHAFT_TAPS 8
#endif
#ifndef NXR_PL_SHAFT_LENGTH
#define NXR_PL_SHAFT_LENGTH 0.30         // march length, frame heights
#endif
#ifndef NXR_PL_SHAFT_DECAY
#define NXR_PL_SHAFT_DECAY 0.90
#endif
#ifndef NXR_PL_SHAFT_DIR
#define NXR_PL_SHAFT_DIR float2(-0.25, -1.0)   // towards the light when no sun is relayed (screen, y down): from above
#endif
#ifndef NXR_PL_SHAFT_AIR
#define NXR_PL_SHAFT_AIR float2(150.0, 1500.0) // view depth (cm) over which the shafts fade in: none on what is right at the lens
#endif
#ifndef NXR_PL_SHAFT_TINT
#define NXR_PL_SHAFT_TINT float3(1.0, 0.86, 0.64)
#endif
#ifndef NXR_PL_SHAFT_DESAT
#define NXR_PL_SHAFT_DESAT 0.0           // 1 = the shaft takes only the brightness of what it marched over (no leaf green), tinted by SHAFT_TINT
#endif
#ifndef NXR_PL_SHAFT_OCCLUDE
#define NXR_PL_SHAFT_OCCLUDE 0.0         // 1 = depth gate per tap: a pixel well in front of the bright thing gets no shaft from it, nor does one behind it
#endif
#ifndef NXR_PL_SHAFT_SRC_FAR
#define NXR_PL_SHAFT_SRC_FAR 2500.0      // view depth (cm) a light source is clamped to for that gate (sky is at infinity)
#endif
#ifndef NXR_PL_SSR_STRENGTH
#define NXR_PL_SSR_STRENGTH 0.0          // 0 = no reflections
#endif
#ifndef NXR_PL_GLOSS_CH
#define NXR_PL_GLOSS_CH z
#endif
#ifndef NXR_PL_GLOSS_MIN
#define NXR_PL_GLOSS_MIN 0.75            // gloss where reflections start (roughness 0.25)
#endif
#ifndef NXR_PL_GLOSS_FULL
#define NXR_PL_GLOSS_FULL 0.90
#endif
#ifndef NXR_PL_TAG_MAX
#define NXR_PL_TAG_MAX 0.4375            // the gloss channel at or under this is not gloss: on character pixels the char_tag patcher writes a
#endif                                   // material id there (skin 1/8, hair 2/8, metal 3/8), and a character never reflects. Under 0: no guard
#ifndef NXR_PL_SSR_UP
#define NXR_PL_SSR_UP float2(0.75, 0.92)  // world normal y (G-buffer, octahedral xy) over which reflections fade in; x <= -1: any surface
#endif
#ifndef NXR_PL_SSR_STEPS
#define NXR_PL_SSR_STEPS 16
#endif
#ifndef NXR_PL_SSR_REFINE
#define NXR_PL_SSR_REFINE 6
#endif
#ifndef NXR_PL_SSR_REACH
#define NXR_PL_SSR_REACH 8000.0          // longest ray, view units (cm)
#endif
#ifndef NXR_PL_SSR_THICK
#define NXR_PL_SSR_THICK 0.04            // a hit: the ray is behind the surface by at most this fraction of its distance
#endif
#ifndef NXR_PL_SSR_F0
#define NXR_PL_SSR_F0 0.04
#endif
#ifndef NXR_PL_SSR_EDGE
#define NXR_PL_SSR_EDGE 0.08             // uv margin over which reflections fade at the frame edge
#endif
#ifndef NXR_PL_SSR_MAX
#define NXR_PL_SSR_MAX 0.42              // largest blend towards the reflection
#endif
#ifndef NXR_PL_SSR_LUMA_CAP
#define NXR_PL_SSR_LUMA_CAP 1.6          // soft shoulder above 1.0 luminance on reflected samples so bright sky/wall reflections do not clip water to solid white
#endif
#ifndef NXR_PL_CS_STRENGTH
#define NXR_PL_CS_STRENGTH 0.0           // 0 = no contact shadows
#endif
#ifndef NXR_PL_CS_MAXZ
#define NXR_PL_CS_MAXZ 3000.0            // no contact shadows past this view depth (cm): the shadow map holds there
#endif
#ifndef NXR_PL_CS_STEPS
#define NXR_PL_CS_STEPS 6
#endif
#ifndef NXR_PL_CS_REACH
#define NXR_PL_CS_REACH 0.03             // march length, fraction of the pixel's own distance
#endif
#ifndef NXR_PL_CS_THICK
#define NXR_PL_CS_THICK 0.012            // an occluder: nearer than the ray by at most this fraction of the distance
#endif
#ifndef NXR_PL_DEBUG
#define NXR_PL_DEBUG 0                   // 1: the frame shows the G-buffer gloss (grey) instead of the scene
#endif
#ifndef NXR_PL_TAN_HALF_FOV_Y
#define NXR_PL_TAN_HALF_FOV_Y 0.36397    // FE3H exploration camera, 40 degrees
#endif
#ifndef NXR_PL_DEPTH_NEAR
#define NXR_PL_DEPTH_NEAR 25.004
#endif
#ifndef NXR_PL_DEPTH_OFFSET
#define NXR_PL_DEPTH_OFFSET 0.0001667
#endif
#ifndef NXR_PL_SMAA_STRENGTH
#define NXR_PL_SMAA_STRENGTH 1.0         // 0 = off; 1.0 = 1-pass pre-MetalFX morphological edge antialiasing
#endif
#ifndef NXR_PL_SMAA_THRESHOLD
#define NXR_PL_SMAA_THRESHOLD 0.08       // perceptual luma edge threshold
#endif
#ifndef NXR_PL_CREASE_STRENGTH
#define NXR_PL_CREASE_STRENGTH 0.42      // 0 = off; micro-contact depth crease AO at floor/furniture/boot joints
#endif
#ifndef NXR_PL_CREASE_RANGE
#define NXR_PL_CREASE_RANGE 45.0         // max depth step (cm) counted as a contact crease
#endif
#ifndef NXR_PL_CREASE_MAXZ
#define NXR_PL_CREASE_MAXZ 2200.0        // no micro-crease AO past this view depth (cm)
#endif
#ifndef NXR_PL_DOF_STRENGTH
#define NXR_PL_DOF_STRENGTH 0.65         // 0 = off; subtle close-up dialogue background bokeh
#endif
#ifndef NXR_PL_DOF_RADIUS
#define NXR_PL_DOF_RADIUS 0.0042         // max bokeh radius in frame-height UV units
#endif
#ifndef NXR_PL_DOF_NEAR_Z
#define NXR_PL_DOF_NEAR_Z 220.0          // foreground character depth (cm) that triggers close-up dialogue framing
#endif
#ifndef NXR_PL_DOF_BG_Z
#define NXR_PL_DOF_BG_Z 290.0            // background depth (cm) where bokeh starts
#endif
#ifndef NXR_PL_DOF_FAR_Z
#define NXR_PL_DOF_FAR_Z 700.0           // background depth (cm) at full bokeh radius
#endif

constexpr sampler nxr_pl_lin(coord::normalized, address::clamp_to_edge, filter::linear, mip_filter::none);
constexpr sampler nxr_pl_pt(coord::normalized, address::clamp_to_edge, filter::nearest, mip_filter::none);

static inline float nxr_pl_luma(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }
static inline float3 nxr_pl_unit(float3 t) { return t / max(nxr_pl_luma(t), 1e-4); }
static inline float nxr_pl_ign(float2 p) { return fract(52.9829189 * fract(dot(p, float2(0.06711056, 0.00583715)))); }

static inline float nxr_pl_z(float raw) { return NXR_PL_DEPTH_NEAR / max(raw + NXR_PL_DEPTH_OFFSET, 1e-7); }   // view depth, cm

// View position (x right, y down, z forward, cm) of uv at view depth z.
static inline float3 nxr_pl_pos(float2 uv, float z, float aspect)
{
    float2 ndc = uv * 2.0 - 1.0;
    return float3(ndc.x * NXR_PL_TAN_HALF_FOV_Y * aspect * z, ndc.y * NXR_PL_TAN_HALF_FOV_Y * z, z);
}
static inline float2 nxr_pl_uv(float3 p, float aspect)
{
    return float2(p.x / (p.z * NXR_PL_TAN_HALF_FOV_Y * aspect), p.y / (p.z * NXR_PL_TAN_HALF_FOV_Y)) * 0.5 + 0.5;
}
static inline float3 nxr_pl_pos_at(depth2d<float> d, float2 uv, float aspect)
{
    return nxr_pl_pos(uv, nxr_pl_z(d.sample(nxr_pl_pt, uv, level(0))), aspect);
}
// Normal facing the camera from the nearer neighbour on each axis, widening to 2px central diffs on coplanar surfaces
// so 1080p reversed depth quantization does not create normal facets across flat marble floors.
static inline float3 nxr_pl_normal(depth2d<float> d, float2 uv, float3 p, float aspect, float2 px)
{
    float3 l = nxr_pl_pos_at(d, uv - float2(px.x, 0.0), aspect), r = nxr_pl_pos_at(d, uv + float2(px.x, 0.0), aspect);
    float3 u = nxr_pl_pos_at(d, uv - float2(0.0, px.y), aspect), b = nxr_pl_pos_at(d, uv + float2(0.0, px.y), aspect);
    float3 l2 = nxr_pl_pos_at(d, uv - float2(px.x * 2.0, 0.0), aspect), r2 = nxr_pl_pos_at(d, uv + float2(px.x * 2.0, 0.0), aspect);
    float3 u2 = nxr_pl_pos_at(d, uv - float2(0.0, px.y * 2.0), aspect), b2 = nxr_pl_pos_at(d, uv + float2(0.0, px.y * 2.0), aspect);
    float3 dx = abs(l2.z + r2.z - 2.0 * p.z) < 0.004 * p.z ? 0.5 * (r2 - l2)
              : (abs(l.z - p.z) < abs(r.z - p.z) ? p - l : r - p);
    float3 dy = abs(u2.z + b2.z - 2.0 * p.z) < 0.004 * p.z ? 0.5 * (b2 - u2)
              : (abs(u.z - p.z) < abs(b.z - p.z) ? p - u : b - p);
    float3 n = normalize(cross(dx, dy));
    return dot(n, p) > 0.0 ? -n : n;
}

// The G-buffer's world normal: octahedral in xy (FE3H ENV_WORLD deferred_light decodes it so).
static inline float3 nxr_pl_oct(float2 e)
{
    float2 f = e * 2.0 - 1.0;
    float3 n = float3(f.x, f.y, 1.0 - abs(f.x) - abs(f.y));
    if (n.z < 0.0) n.xy = (1.0 - abs(n.yx)) * select(float2(-1.0), float2(1.0), n.xy >= 0.0);
    return normalize(n);
}

// ---- sky fraction --------------------------------------------------------------------------------
static inline float nxr_pl_sky_frac(depth2d<float> depth, float2 uv)
{
    if (depth.get_width() <= 1u) return 1.0;
    uint2 px = uint2(uv * float2(depth.get_width(), depth.get_height()));
    uint lane = (px.x & 1u) + 2u * (px.y & 1u);                                 // quad-shared: three taps a pixel
    float n = 0.0;
    for (uint k = 0; k < 3u; k++)
    {
        uint t = lane * 3u + k, i = t & 3u, j = t >> 2;
        n += depth.sample(nxr_pl_pt, float2((float(i) + 0.5) * 0.25, 0.08 + 0.2 * float(j)), level(0)) <= NXR_PL_SKY_DEPTH ? 1.0 : 0.0;
    }
    n = quad_shuffle(n, 0) + quad_shuffle(n, 1) + quad_shuffle(n, 2) + quad_shuffle(n, 3);
    return n * (1.0 / 12.0);
}

// ---- bloom from the game's chain -----------------------------------------------------------------
static inline float3 nxr_pl_bloom(texture2d<float> b, float2 uv)
{
    float2 px = 1.0 / float2(max(b.get_width(), 1u), max(b.get_height(), 1u));
    float3 c = b.sample(nxr_pl_lin, uv, level(0)).xyz * 0.45, r1 = float3(0.0);
    for (int i = 0; i < 6; i++)
    {
        float a = float(i) * 1.04719755 + 0.5;
        r1 += b.sample(nxr_pl_lin, uv + float2(cos(a), sin(a)) * px * NXR_PL_BLOOM_R1, level(0)).xyz;
    }
    return max(c + r1 * (0.55 / 6.0), float3(0.0));
}

// ---- window shafts -------------------------------------------------------------------------------
static inline float3 nxr_pl_shafts(texture2d<float> b, float2 uv, float4 sun, float aspect, float z, float sky, depth2d<float> depth, float2 scr_size)
{
    float k = NXR_PL_SHAFT_STRENGTH * mix(1.0, NXR_PL_SHAFT_OUTDOOR, smoothstep(0.05, 0.4, sky));
    k *= smoothstep(NXR_PL_SHAFT_AIR.x, NXR_PL_SHAFT_AIR.y, z);
    if (k <= 0.0) return float3(0.0);
    float2 dir = normalize(NXR_PL_SHAFT_DIR);                                   // frame-height units, y down
    if (sun.w > 0.5)
    {
        float2 vp = float2(0.5 + 0.5 * sun.x, 0.5 - 0.5 * sun.y);
        float2 d = (vp - uv) * float2(aspect, 1.0);
        float front = (sun.z > 0.0 && sun.z < 1.0) ? 1.0 : -1.0;
        if (dot(d, d) > 1e-8) dir = normalize(d) * front;
    }
    float2 step = dir * (NXR_PL_SHAFT_LENGTH / float(NXR_PL_SHAFT_TAPS)) / float2(aspect, 1.0);
    float2 perp = float2(-dir.y / aspect, dir.x) * (1.5 / max(scr_size.y, 1.0));
    float jit = nxr_pl_ign(floor(uv * scr_size));
    float3 acc = float3(0.0);
    float ws = 0.0;
    for (int i = 0; i < NXR_PL_SHAFT_TAPS; i++)
    {
        float ti = float(i) + jit;
        float jit_side = ((i & 1) == 0 ? 1.0 : -1.0) * (jit - 0.5);
        float2 p = uv + step * ti + perp * jit_side;
        float w = pow(float(NXR_PL_SHAFT_DECAY), ti);
        float g = 1.0;
        if (NXR_PL_SHAFT_OCCLUDE > 0.0 && depth.get_width() > 1u)
        {
            float zt = nxr_pl_z(depth.sample(nxr_pl_pt, p, level(0)));          // the bright thing's depth
            float air = smoothstep(0.25, 0.9, z / min(zt, NXR_PL_SHAFT_SRC_FAR));  // the pixel's share of the air column in front of it
            float behind = smoothstep(0.45 * z, 0.75 * z, zt);                     // smooth occlusion threshold so silhouettes do not stripe
            g = mix(1.0, air * behind, NXR_PL_SHAFT_OCCLUDE);
        }
        acc += b.sample(nxr_pl_lin, p, level(0)).xyz * (w * g);
        ws += w;
    }
    acc = mix(acc, float3(nxr_pl_luma(acc)), NXR_PL_SHAFT_DESAT);
    return acc / ws * k * nxr_pl_unit(NXR_PL_SHAFT_TINT);
}

// ---- screen-space reflections --------------------------------------------------------------------
static inline float nxr_pl_ssr_t(float t0, float i, float jit)       // march parameter of step i: denser near the start
{
    float u = (i + jit) / float(NXR_PL_SSR_STEPS);
    return t0 + (1.0 - t0) * u * u;
}

// Quad-shared: each pixel of a 2x2 quad tests every fourth step of its own ray (the quad shares one step schedule), the
// quad takes the earliest step where a ray went behind the scene, and each pixel refines its own ray in that interval.
// Must be reached by the whole quad (top-level control flow).
// The reflection weight of a G-buffer gloss value. Values at or under NXR_PL_TAG_MAX are character material ids
// (core/shader_patcher/char_nextgen.py, TAGS over TAG_SCALE), not gloss: 0 whatever the gloss range is set to, so a
// lowered NXR_PL_GLOSS_MIN cannot turn skin, hair or armour into a mirror.
static inline float nxr_pl_ssr_gloss(float ch)
{
    if (ch <= NXR_PL_TAG_MAX) return 0.0;
    return smoothstep(NXR_PL_GLOSS_MIN, NXR_PL_GLOSS_FULL, ch);
}

static inline float3 nxr_pl_ssr(float3 hdr, float2 uv, float exposure, texture2d<float> scene, depth2d<float> depth, texture2d<float> gbuf)
{
    if (NXR_PL_SSR_STRENGTH <= 0.0 || gbuf.get_width() <= 1u || depth.get_width() <= 1u) return hdr;
    float2 size = float2(depth.get_width(), depth.get_height());
    float aspect = size.x / size.y;
    float jit = nxr_pl_ign(floor(uv * size));
    float4 gb = gbuf.sample(nxr_pl_pt, uv, level(0));
    float g = nxr_pl_ssr_gloss(gb.NXR_PL_GLOSS_CH);                             // 0 on a tagged character pixel
    if (NXR_PL_SSR_UP.x > -1.0) g *= smoothstep(NXR_PL_SSR_UP.x, NXR_PL_SSR_UP.y, nxr_pl_oct(gb.xy).y);   // floors only
    float raw = depth.sample(nxr_pl_pt, uv, level(0));
    bool on = g > 0.0 && raw > NXR_PL_SKY_DEPTH;
    float z = on ? nxr_pl_z(raw) : 1e6;
    float3 n = float3(0.0, -1.0, 0.0);
    bool hit = false;
    float3 refl = float3(0.0);
    float refl_w = 0.0;
    if (on)
    {
        float3 p = nxr_pl_pos(uv, z, aspect);
        n = nxr_pl_normal(depth, uv, p, aspect, 1.0 / size);
        float3 v = normalize(-p);
        float3 r = reflect(-v, n);
        float ndv = saturate(dot(n, v));
        float L = NXR_PL_SSR_REACH;
        if (r.z < 0.0) L = min(L, (p.z - NXR_PL_DEPTH_NEAR * 4.0) / max(-r.z, 1e-4));   // stay in front of the lens
        float3 q = p + r * max(L, 0.0);
        float2 u0 = uv, u1 = nxr_pl_uv(q, aspect);
        float iz0 = 1.0 / p.z, iz1 = 1.0 / max(q.z, 1e-3);
        float lenpx = length((u1 - u0) * size);
        if (L > 1.0 && lenpx >= 2.0 && all(isfinite(u1)))
        {
            float t0 = 2.0 / lenpx;                                             // start two pixels out: no self-hit
            float prev_t = t0, hit_t = -1.0;
            for (int i = 0; i < NXR_PL_SSR_STEPS; i++)
            {
                float t = nxr_pl_ssr_t(t0, float(i), jit);
                float2 s = mix(u0, u1, t);
                if (any(s < 0.0) || any(s > 1.0)) break;
                float zr = 1.0 / mix(iz0, iz1, t);
                if (zr > nxr_pl_z(depth.sample(nxr_pl_pt, s, level(0)))) { hit_t = t; break; }
                prev_t = t;
            }
            if (hit_t > 0.0)
            {
                float lo = prev_t, hi = hit_t;
                for (int i = 0; i < NXR_PL_SSR_REFINE; i++)
                {
                    float m = 0.5 * (lo + hi);
                    float zr = 1.0 / mix(iz0, iz1, m);
                    if (zr > nxr_pl_z(depth.sample(nxr_pl_pt, mix(u0, u1, m), level(0)))) hi = m; else lo = m;
                }
                float2 hs = mix(u0, u1, hi);
                float zr = 1.0 / mix(iz0, iz1, hi), zs = nxr_pl_z(depth.sample(nxr_pl_pt, hs, level(0)));
                if (zr - zs <= NXR_PL_SSR_THICK * zs)
                {
                    hit = true;
                    float rough = saturate(1.0 - gb.NXR_PL_GLOSS_CH);
                    float2 blur_r = (0.55 + 2.25 * rough) / size;
                    float3 c = scene.sample(nxr_pl_lin, hs, level(0)).xyz * 2.0
                             + scene.sample(nxr_pl_lin, hs + float2(blur_r.x, 0.0), level(0)).xyz
                             + scene.sample(nxr_pl_lin, hs - float2(blur_r.x, 0.0), level(0)).xyz
                             + scene.sample(nxr_pl_lin, hs + float2(0.0, blur_r.y), level(0)).xyz
                             + scene.sample(nxr_pl_lin, hs - float2(0.0, blur_r.y), level(0)).xyz;
                    c = max(c * (exposure / 6.0), float3(0.0));
                    float clum = nxr_pl_luma(c);
                    if (clum > 1.0 && NXR_PL_SSR_LUMA_CAP > 0.0)
                    {
                        float over = clum - 1.0;
                        c *= (1.0 + over / (1.0 + over / float(NXR_PL_SSR_LUMA_CAP))) / clum;
                    }
                    float2 e = min(hs, 1.0 - hs);
                    float fade = smoothstep(0.0, NXR_PL_SSR_EDGE, min(e.x, e.y));
                    fade *= 1.0 - smoothstep(0.7, 1.0, hi);                     // the far end of the ray
                    fade *= r.z < 0.0 ? 0.5 : 1.0;                              // towards the camera: half
                    float F = NXR_PL_SSR_F0 + (1.0 - NXR_PL_SSR_F0) * pow(1.0 - ndv, 5.0);
                    float w = min(g * F * fade * NXR_PL_SSR_STRENGTH, NXR_PL_SSR_MAX);
                    if (NXR_PL_DEBUG == 3) { c = float3(3.0, 0.0, 3.0); w = g * fade; }
                    refl = c;
                    refl_w = w;
                }
            }
        }
    }
    // Depth/normal-aware 2x2 quad bilateral filter over reflection color and weight (all lanes uniform).
    float3 bsum = refl * refl_w;
    float wsum = refl_w;
    float bil_norm = hit ? 1.0 : 0.0;
    for (ushort q = 0; q < 4; q++)
    {
        float qh = quad_shuffle(hit ? 1.0 : 0.0, q);
        float qz = quad_shuffle(z, q);
        float3 qn = float3(quad_shuffle(n.x, q), quad_shuffle(n.y, q), quad_shuffle(n.z, q));
        float3 qc = float3(quad_shuffle(refl.x, q), quad_shuffle(refl.y, q), quad_shuffle(refl.z, q));
        float qw = quad_shuffle(refl_w, q);
        float bil = qh * exp(-abs(qz - z) / max(0.015 * z, 1.0)) * pow(max(dot(qn, n), 0.0), 8.0);
        bsum += qc * (qw * bil * 0.5);
        wsum += qw * (bil * 0.5);
        bil_norm += bil * 0.5;
    }
    if (!on || wsum <= 1e-5 || bil_norm <= 1e-5) return hdr;
    float3 filtered_c = bsum / wsum;
    float filtered_w = hit ? mix(refl_w, wsum / bil_norm, 0.45) : (wsum / bil_norm) * 0.55;
    float3 o = mix(hdr, filtered_c, filtered_w);
    return select(o, hdr, isnan(o) || isinf(o));
}

// ---- contact shadows -----------------------------------------------------------------------------
// Visibility 0..1 of the sun at uv from a short depth march. The sun's view direction comes from its relayed screen
// position: a direction at infinity projects to ndc (x / (z tan aspect), -y / (z tan)), so l = (ndc.x tan aspect,
// -ndc.y tan, 1), negated when the game's own test puts the sun behind the camera. Quad-shared as the SSR: each pixel
// tests every fourth step, and a pixel is shadowed when it or a quad neighbour at its depth found an occluder.
static inline float nxr_pl_contact(float2 uv, float4 sun, depth2d<float> depth)
{
    if (NXR_PL_CS_STRENGTH <= 0.0 || sun.w < 0.5 || depth.get_width() <= 1u) return 1.0;
    float2 size = float2(depth.get_width(), depth.get_height());
    float aspect = size.x / size.y;
    uint2 px = uint2(uv * size);
    float lane = float((px.x & 1u) + 2u * (px.y & 1u));
    float raw = depth.sample(nxr_pl_pt, uv, level(0));
    float z = nxr_pl_z(raw);
    float occ = 0.0;
    if (raw > NXR_PL_SKY_DEPTH && z < NXR_PL_CS_MAXZ)
    {
        float3 l = float3(sun.x * NXR_PL_TAN_HALF_FOV_Y * aspect, -sun.y * NXR_PL_TAN_HALF_FOV_Y, 1.0);
        if (!(sun.z > 0.0 && sun.z < 1.0)) l = -l;
        l = normalize(l);
        float3 p = nxr_pl_pos(uv, z, aspect);
        float reach = NXR_PL_CS_REACH * p.z;
        float jit = nxr_pl_ign(floor(uv * size) + float2(31.0, 7.0));
        for (int k = 0; k < (NXR_PL_CS_STEPS + 3) / 4; k++)
        {
            float t = (float(k * 4) + lane + jit) / float(NXR_PL_CS_STEPS);
            if (t >= 1.0) break;
            float3 q = p + l * (reach * (0.04 + 0.96 * t));
            if (q.z < NXR_PL_DEPTH_NEAR * 2.0) break;
            float2 s = nxr_pl_uv(q, aspect);
            if (any(s < 0.0) || any(s > 1.0)) break;
            float d = q.z - nxr_pl_z(depth.sample(nxr_pl_pt, s, level(0)));    // > 0: something nearer covers the ray
            if (d > 0.0015 * q.z && d < NXR_PL_CS_THICK * q.z) { occ = 1.0 - t * 0.5; break; }
        }
        occ *= 1.0 - smoothstep(NXR_PL_CS_MAXZ * 0.6, NXR_PL_CS_MAXZ, z);
    }
    float m = occ;
    float wsum = 1.0;
    for (ushort i = 0; i < 4; i++)
    {
        float oi = quad_shuffle(occ, i), zi = quad_shuffle(z, i);
        float w = exp(-abs(zi - z) / max(0.015 * z, 1.0)) * 0.5;
        m += oi * w;
        wsum += w;
    }
    return 1.0 - (m / wsum) * NXR_PL_CS_STRENGTH;
}

// ---- pre-MetalFX 1x morphological edge antialiasing ----------------------------------------------
// Fast 1-pass edge-search AA on the raw HDR scene texture before MetalFX spatial upscaling.
// Skips flat areas and low-contrast baked face shading; smooths high-contrast outlines, hair strands, and arches.
static inline float nxr_pl_perceptual_luma(float3 c, float exposure)
{
    float l = max(nxr_pl_luma(c * exposure), 0.0);
    return l / (1.0 + l);
}

static inline float3 nxr_pl_smaa(float3 hdr, float2 uv, float exposure, texture2d<float> scene, depth2d<float> depth, texture2d<float> gbuf)
{
    if (NXR_PL_SMAA_STRENGTH <= 0.0 || scene.get_width() <= 1u) return hdr;
    float2 px = 1.0 / float2(scene.get_width(), scene.get_height());
    float3 cC = scene.sample(nxr_pl_pt, uv, level(0)).xyz;
    float lC = nxr_pl_perceptual_luma(cC, exposure);
    float lN = nxr_pl_perceptual_luma(scene.sample(nxr_pl_pt, uv - float2(0.0, px.y), level(0)).xyz, exposure);
    float lS = nxr_pl_perceptual_luma(scene.sample(nxr_pl_pt, uv + float2(0.0, px.y), level(0)).xyz, exposure);
    float lW = nxr_pl_perceptual_luma(scene.sample(nxr_pl_pt, uv - float2(px.x, 0.0), level(0)).xyz, exposure);
    float lE = nxr_pl_perceptual_luma(scene.sample(nxr_pl_pt, uv + float2(px.x, 0.0), level(0)).xyz, exposure);
    float dN = abs(lN - lC), dS = abs(lS - lC), dW = abs(lW - lC), dE = abs(lE - lC);
    float dmax = max(max(dN, dS), max(dW, dE));
    float thresh = NXR_PL_SMAA_THRESHOLD;
    if (dmax < thresh) return hdr;
    if (gbuf.get_width() > 1u && gbuf.sample(nxr_pl_pt, uv, level(0)).NXR_PL_GLOSS_CH <= NXR_PL_TAG_MAX)
        thresh *= 1.45;                                                          // protect baked face/clothing textures; smooth outlines & hair
    if (dmax < thresh) return hdr;
    bool horiz = (dN + dS) >= (dW + dE);
    float2 tangent = horiz ? float2(px.x, 0.0) : float2(0.0, px.y);
    float2 normal_dir = horiz ? float2(0.0, dS > dN ? px.y : -px.y) : float2(dE > dW ? px.x : -px.x, 0.0);
    float eL = 0.0, eR = 0.0;
    for (int s = 1; s <= 2; s++)
    {
        float f = float(s);
        float l_neg = nxr_pl_perceptual_luma(scene.sample(nxr_pl_pt, uv - tangent * f, level(0)).xyz, exposure);
        float l_pos = nxr_pl_perceptual_luma(scene.sample(nxr_pl_pt, uv + tangent * f, level(0)).xyz, exposure);
        if (abs(l_neg - lC) < thresh * 0.5) eL += 1.0;
        if (abs(l_pos - lC) < thresh * 0.5) eR += 1.0;
    }
    float span = max(eL + eR, 1.0);
    float blend = saturate((0.5 - min(eL, eR) / span) * 0.9) * saturate((dmax - thresh) / max(thresh, 1e-4)) * 0.45 * NXR_PL_SMAA_STRENGTH;
    if (blend <= 1e-3) return hdr;
    float3 cAA = scene.sample(nxr_pl_lin, uv + normal_dir * blend, level(0)).xyz;
    float3 delta = (cAA - cC) * exposure;
    return max(hdr + delta, float3(0.0));
}

// ---- depth-based micro-contact crease AO ---------------------------------------------------------
// Detects concave floor-furniture, pillar, and boot contact creases via 2nd-difference depth concavity,
// quad-shared across the 2x2 pixel quad for zero noise and minimal cache footprint.
static inline float nxr_pl_crease(float2 uv, float z, depth2d<float> depth)
{
    if (NXR_PL_CREASE_STRENGTH <= 0.0 || depth.get_width() <= 1u) return 1.0;
    float2 size = float2(depth.get_width(), depth.get_height());
    uint2 px = uint2(uv * size);
    uint lane = (px.x & 1u) + 2u * (px.y & 1u);
    float occ = 0.0;
    if (z < NXR_PL_CREASE_MAXZ)
    {
        float2 px_step = 1.0 / size;
        float jit = nxr_pl_ign(floor(uv * size) + float2(11.0, 29.0)) * 0.35;
        float a = (float(lane) + jit) * 0.78539816;                             // 4 orientations across the 2x2 quad (0..pi)
        float rad_px = clamp(2400.0 / max(z, 80.0), 1.5, 3.5);
        float2 d = float2(cos(a), sin(a)) * (px_step * rad_px);
        float z1 = nxr_pl_z(depth.sample(nxr_pl_pt, clamp(uv + d, 0.0, 1.0), level(0)));
        float z2 = nxr_pl_z(depth.sample(nxr_pl_pt, clamp(uv - d, 0.0, 1.0), level(0)));
        float jump = max(abs(z1 - z), abs(z2 - z));
        float conc = z - 0.5 * (z1 + z2);                                        // > 0 in concave corners (floor/wall, boot/floor)
        if (jump < NXR_PL_CREASE_RANGE && conc > 0.0)
            occ = smoothstep(0.0, max(0.012 * z, 0.6), conc);
        occ *= 1.0 - smoothstep(NXR_PL_CREASE_MAXZ * 0.65, NXR_PL_CREASE_MAXZ, z);
    }
    float m = occ, wsum = 1.0;
    for (ushort i = 0; i < 4; i++)
    {
        float oi = quad_shuffle(occ, i), zi = quad_shuffle(z, i);
        float w = exp(-abs(zi - z) / max(0.015 * z, 1.0)) * 0.55;
        m += oi * w;
        wsum += w;
    }
    return 1.0 - clamp((m / wsum) * NXR_PL_CREASE_STRENGTH, 0.0, 0.65);
}

// ---- subtle close-up dialogue depth of field -----------------------------------------------------
// Activates only when a foreground character fills the upper-mid portrait zone (< 2.2m) in front of
// a distant background (> 2.9m), using depth-rejected bokeh taps so hair outlines never halo.
static inline float3 nxr_pl_dof(float3 hdr, float2 uv, float z, float exposure, texture2d<float> scene, depth2d<float> depth)
{
    if (NXR_PL_DOF_STRENGTH <= 0.0 || depth.get_width() <= 1u || scene.get_width() <= 1u) return hdr;
    float zmax = max(max(quad_shuffle(z, 0), quad_shuffle(z, 1)), max(quad_shuffle(z, 2), quad_shuffle(z, 3)));
    if (zmax <= NXR_PL_DOF_BG_Z) return hdr;
    float2 size = float2(depth.get_width(), depth.get_height());
    uint2 px = uint2(uv * size);
    uint lane = (px.x & 1u) + 2u * (px.y & 1u);
    float close_cnt = 0.0, far_cnt = 0.0;
    for (uint k = 0u; k < 2u; k++)
    {
        uint idx = lane * 2u + k;
        float2 puv = float2(0.32 + 0.36 * fract(float(idx) * 0.37 + 0.13), 0.22 + 0.30 * float(idx / 2u) / 3.0);
        float draw = depth.sample(nxr_pl_pt, puv, level(0));
        float dz = nxr_pl_z(draw);
        if (draw > NXR_PL_SKY_DEPTH && dz < NXR_PL_DOF_NEAR_Z) close_cnt += 1.0;
        if (dz > NXR_PL_DOF_BG_Z) far_cnt += 1.0;
    }
    close_cnt = quad_shuffle(close_cnt, 0) + quad_shuffle(close_cnt, 1) + quad_shuffle(close_cnt, 2) + quad_shuffle(close_cnt, 3);
    far_cnt = quad_shuffle(far_cnt, 0) + quad_shuffle(far_cnt, 1) + quad_shuffle(far_cnt, 2) + quad_shuffle(far_cnt, 3);
    float active = smoothstep(1.5, 3.5, close_cnt) * step(1.0, far_cnt);
    if (active <= 0.0 || z <= NXR_PL_DOF_BG_Z) return hdr;
    float coc = NXR_PL_DOF_RADIUS * NXR_PL_DOF_STRENGTH * active * smoothstep(NXR_PL_DOF_BG_Z, NXR_PL_DOF_FAR_Z, z);
    if (coc <= 1e-4) return hdr;
    float aspect = float(max(scene.get_width(), 1u)) / float(max(scene.get_height(), 1u));
    float2 rad = float2(coc / aspect, coc);
    float rot = nxr_pl_ign(floor(uv * size) + float2(5.0, 17.0)) * 6.2831853;
    float3 acc = hdr;
    float wsum = 1.0;
    for (int i = 0; i < 4; i++)
    {
        float fi = float(i) + 0.5;
        float r = sqrt(fi / 4.0);
        float a = fi * 2.3999632 + rot;
        float2 suv = clamp(uv + float2(cos(a), sin(a)) * (rad * r), 0.0, 1.0);
        float sz = nxr_pl_z(depth.sample(nxr_pl_pt, suv, level(0)));
        float fg_reject = smoothstep(NXR_PL_DOF_NEAR_Z, NXR_PL_DOF_BG_Z, sz);
        if (fg_reject > 0.01)
        {
            acc += scene.sample(nxr_pl_lin, suv, level(0)).xyz * exposure * fg_reject;
            wsum += fg_reject;
        }
    }
    return acc / wsum;
}

// ---- all of it -----------------------------------------------------------------------------------
// has_bloom: 1 when `bloom` is the game's bloom texture (bloom and window shafts use it), 0 otherwise.
static inline float3 nxr_pl_post(float3 hdr, float2 uv, float exposure, texture2d<float> scene, texture2d<float> bloom, float has_bloom,
                                 float4 sun, depth2d<float> depth, texture2d<float> gbuf, float sky)
{
    float aspect = float(max(scene.get_width(), 1u)) / float(max(scene.get_height(), 1u));
    float z = depth.get_width() > 1u ? nxr_pl_z(depth.sample(nxr_pl_pt, uv, level(0))) : 1e6;
    float3 o = nxr_pl_smaa(hdr, uv, exposure, scene, depth, gbuf);
    o = nxr_pl_dof(o, uv, z, exposure, scene, depth);
    o *= nxr_pl_contact(uv, sun, depth) * nxr_pl_crease(uv, z, depth);
    o = nxr_pl_ssr(o, uv, exposure, scene, depth, gbuf);
    if (NXR_PL_DEBUG == 1 && gbuf.get_width() > 1u) return float3(gbuf.sample(nxr_pl_pt, uv, level(0)).NXR_PL_GLOSS_CH * 1.5);
    if (NXR_PL_DEBUG == 2 && gbuf.get_width() > 1u && uv.x < 0.3 && uv.y > 0.6)     // inset: the whole frame at 0.3 size
    {
        float2 q = float2(uv.x / 0.3, (uv.y - 0.6) / 0.4) * float2(1.0, 0.4 / 0.3 * 0.3 / 0.4);
        q.y = (uv.y - 0.6) / 0.3;
        if (q.y <= 1.0)
        {
            float4 t = gbuf.sample(nxr_pl_pt, q, level(0));
            float3 n = nxr_pl_oct(t.xy);
            return float3(t.NXR_PL_GLOSS_CH, saturate(n.y), saturate(n.z)) * 1.6;
        }
    }
    if (has_bloom > 0.5)
    {
        if (NXR_PL_BLOOM_STRENGTH > 0.0) o += nxr_pl_bloom(bloom, uv) * (NXR_PL_BLOOM_STRENGTH * nxr_pl_unit(NXR_PL_BLOOM_TINT));
        if (NXR_PL_SHAFT_STRENGTH > 0.0)
        {
            float2 scr_size = float2(max(scene.get_width(), 1u), max(scene.get_height(), 1u));
            float3 sh = nxr_pl_shafts(bloom, uv, sun, aspect, z, sky, depth, scr_size);
            float3 ssum = sh;
            float sw = 1.0;
            for (ushort q = 0; q < 4; q++)
            {
                float qz = quad_shuffle(z, q);
                float3 qsh = float3(quad_shuffle(sh.x, q), quad_shuffle(sh.y, q), quad_shuffle(sh.z, q));
                float dw = exp(-abs(qz - z) / max(0.05 * z, 1.0)) * 0.55;
                ssum += qsh * dw;
                sw += dw;
            }
            o += ssum / sw;
        }
    }
    return o;
}
