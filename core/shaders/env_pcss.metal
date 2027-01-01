// env_pcss: percentage-closer soft shadows (contact hardening) for the engine's sun shadow map.
//
// Injected by core/shader_patcher/pcss.py in two places:
// * where a shader turns a world position into the shadow map's space itself (the screen-space shadow resolve,
//   and the deferred lighting permutations that sample the map directly), nxr_pcss replaces the game's filter
//   (four bilinear lookups two texels apart plus a 2x2 screen dither: a kernel of constant texel size, so every
//   edge is equally hard);
// * where a shader reads the resolved shadow buffer (half the render size, one 8-bit channel), nxr_pcss_filter
//   replaces the plain bilinear read by a small box with a range weight: it averages the grain a rotated kernel
//   leaves in a wide penumbra and returns the plain read at a clean edge.
//
// The map as the game makes it (docs/pcss_handoff.md): a colour texture holding z / w + a constant caster
// bias, larger = further from the light, cleared to 1, point sampled, compared by hand (texel < receiver means
// shadow). One or two cascades in one texture, each with a rectangle (scale xy, offset zw). The projection is
// orthographic, so a depth difference is a distance along the light and the kernel's size in world units comes
// from the matrix itself: nothing here depends on the map's resolution or on how tightly the engine fits it.
//
// Steps of nxr_pcss, per pixel:
// 1. receiver plane: the depth gradient over the map's uv from the screen derivatives of the position. Every
//    tap is compared against the plane's depth at that tap (so a wide kernel on sloped ground does not shadow
//    itself), less a slope-scaled bias of NXR_PCSS_SLOPE_TEXELS texels of that gradient;
// 2. blocker search: NXR_PCSS_BLOCKER_TAPS gathers (four texels each) on a Vogel disk turned by interleaved
//    gradient noise, pooled over the 2x2 quad; none blocked is lit, all blocked is shadow (no filter taps in
//    either case);
// 3. penumbra: radius = NXR_PCSS_LIGHT_SIZE / 2 x the mean blocker distance, between a floor (the pixel's own
//    footprint in the map, at least NXR_PCSS_MIN_TEXELS) and NXR_PCSS_MAX_RADIUS;
// 4. filter: NXR_PCSS_PCF_TAPS gathers on the same disk, each a bilinear 2x2 comparison; in a wide penumbra the
//    quad's four results (four turns of the disk) are averaged.
// Past NXR_PCSS_LOD_FAR (view depth) the whole thing is four bilinear lookups over the pixel's footprint; from
// NXR_PCSS_LOD_NEAR the penumbra shrinks towards that, so there is no line where the two meet.

#ifndef NXR_PCSS_LIGHT_SIZE
#define NXR_PCSS_LIGHT_SIZE 0.085         // penumbra width per unit of receiver-to-blocker distance (the real sun: 0.0093)
#endif
#ifndef NXR_PCSS_MAX_RADIUS
#define NXR_PCSS_MAX_RADIUS 9.0           // world units (FE3H: cm): largest penumbra radius, and the blocker search radius
#endif
#ifndef NXR_PCSS_MIN_TEXELS
#define NXR_PCSS_MIN_TEXELS 0.60          // smallest filter radius, in shadow-map texels (the contact end)
#endif
#ifndef NXR_PCSS_FOOTPRINT_MAX
#define NXR_PCSS_FOOTPRINT_MAX 12.0       // texels: cap on the pixel-footprint floor (a depth edge gives a wild footprint)
#endif
#ifndef NXR_PCSS_BLOCKER_TAPS
#define NXR_PCSS_BLOCKER_TAPS 6           // gathers: 4 texels each
#endif
#ifndef NXR_PCSS_PCF_TAPS
#define NXR_PCSS_PCF_TAPS 8               // gathers: a bilinear 2x2 comparison each
#endif
#ifndef NXR_PCSS_SLOPE_TEXELS
#define NXR_PCSS_SLOPE_TEXELS 0.95        // slope-scaled bias: this many texels of the receiver plane's depth gradient
#endif
#ifndef NXR_PCSS_SLOPE_MAX
#define NXR_PCSS_SLOPE_MAX 6.0            // largest slope used (tan of the angle between the surface and the map's plane)
#endif
#ifndef NXR_PCSS_BIAS
#define NXR_PCSS_BIAS 0.02                // constant bias, world units along the light
#endif
#ifndef NXR_PCSS_CASTER_BIAS
#define NXR_PCSS_CASTER_BIAS 0.0022       // depth units of the caster's own constant bias to take back out (FE3H writes
#endif                                    // z + 0.006: 2.8 cm, which lifts a shadow off its caster; tightened for bangs/collars)
#ifndef NXR_PCSS_LOD_NEAR
#define NXR_PCSS_LOD_NEAR 1400.0          // view depth (world units) where the penumbra starts to shrink
#endif
#ifndef NXR_PCSS_LOD_FAR
#define NXR_PCSS_LOD_FAR 2400.0           // past this: four bilinear lookups, no search
#endif
#ifndef NXR_PCSS_STRENGTH
#define NXR_PCSS_STRENGTH 1.0             // 0: lit everywhere
#endif
#ifndef NXR_PCSS_FADE_GAIN
#define NXR_PCSS_FADE_GAIN 1.45           // extends the far cascade fade ramp so distant Courtyard arch shadows stay visible
#endif
#ifndef NXR_PCSS_TURN_FROM
#define NXR_PCSS_TURN_FROM 0.75           // filter radius (screen pixels) up to which every pixel uses the same disk: a narrow penumbra
#endif                                    // then has no grain, and its ten steps are finer than a pixel
#ifndef NXR_PCSS_TURN_FULL
#define NXR_PCSS_TURN_FULL 2.0            // and from which each pixel's disk is turned by the full noise value (the buffer filter's range)
#endif
#ifndef NXR_PCSS_SEARCH_TURN
#define NXR_PCSS_SEARCH_TURN 1.0          // share of the noise value that turns the blocker search's disk (0: the same disk everywhere)
#endif
#ifndef NXR_PCSS_QUAD_SEARCH
#define NXR_PCSS_QUAD_SEARCH 1            // 1: the four pixels of a 2x2 quad pool their blocker searches (a steadier penumbra size)
#endif
#ifndef NXR_PCSS_NOISE
#define NXR_PCSS_NOISE 0                  // how each pixel turns its disk. 0: interleaved gradient noise   1: a 3x3 tile   2: a 4x4 tile
#endif
#ifndef NXR_PCSS_QUAD
#define NXR_PCSS_QUAD 0                   // 1: the four pixels of a 2x2 quad pool their blocker searches and, in a wide penumbra, their results.
                                          // For a shader that samples the map at full size with no buffer filter after it; with the filter it adds nothing
#endif
#ifndef NXR_PCSS_QUAD_SPLIT
#define NXR_PCSS_QUAD_SPLIT 0             // 1: one disk a 2x2 quad, each pixel taking a quarter of its taps (search and filter), the quad
#endif                                    // pooling both. The tap counts are then per quad: a full-size pass costs what the half-size one does
#ifndef NXR_PCSS_DEBUG
#define NXR_PCSS_DEBUG 0                  // 1: return the penumbra radius / NXR_PCSS_MAX_RADIUS instead of the shadow
#endif
#ifndef NXR_PCSS_FILTER
#define NXR_PCSS_FILTER 1                 // 0: nxr_pcss_filter returns the game's own bilinear read
#endif
#ifndef NXR_PCSS_FILTER_GATHERS
#define NXR_PCSS_FILTER_GATHERS 2         // gathers a side: 2 is a 3x3-texel box (4 gathers), 3 a 5x5 box (9 gathers)
#endif
#ifndef NXR_PCSS_FILTER_EDGE
#define NXR_PCSS_FILTER_EDGE 0.012        // a buffer texel within this of 0 or 1 is lit or dark, not penumbra (3 of 255)
#endif
#ifndef NXR_PCSS_FILTER_FROM
#define NXR_PCSS_FILTER_FROM 0.3          // penumbra share of the box where the box starts to count
#endif
#ifndef NXR_PCSS_FILTER_FULL
#define NXR_PCSS_FILTER_FULL 0.6          // and where it is all that counts
#endif

#ifndef NXR_PCSS_SHADE_KEEP
#define NXR_PCSS_SHADE_KEEP 0.42          // where no sun reaches (indoors, in a building's shade): share of the light a character's shadow leaves
#endif
#ifndef NXR_PCSS_SHADE_FROM
#define NXR_PCSS_SHADE_FROM 0.02          // baked sun up to which a place counts as shade (the game's floor for it is 0.01)
#endif
#ifndef NXR_PCSS_SHADE_TO
#define NXR_PCSS_SHADE_TO 0.15            // and from which the game's own rule holds unchanged
#endif
#ifndef NXR_PCSS_DARK_KEEP
#define NXR_PCSS_DARK_KEEP 0.70           // the game's extra darkening of a full shadow (-0.05) never takes more than the rest of this
#endif

constexpr sampler nxr_pcss_smp(filter::nearest, mip_filter::none, address::clamp_to_edge);

static inline float nxr_pcss_ign(float2 pixel)   // interleaved gradient noise, 0..1
{
    return fract(52.9829189 * fract(dot(pixel, float2(0.06711056, 0.00583715))));
}

// The world-to-shadow matrix's scale: how far the map's u, v and depth move per world unit (the three rows the
// engine multiplies the world x, y and z by; the translation row is not needed).
static inline float3 nxr_pcss_scale(float4 rx, float4 ry, float4 rz)
{
    return float3(length(float3(rx.x, ry.x, rz.x)), length(float3(rx.y, ry.y, rz.y)), length(float3(rx.z, ry.z, rz.z)));
}

// View depth from the scene depth sample d, as the engine unprojects it (clip z = 2 d - 1): pz and pw are the w
// of the third and fourth rows of its projection-to-world matrix. The unprojected w is 1 / view depth.
static inline float nxr_pcss_viewz(float d, float pz, float pw)
{
    float w = fma(fma(d, 2.0, -1.0), pz, pw);
    return w > 1e-12 ? 1.0 / w : 1e12;
}

struct nxr_pcss_map
{
    float2 size;      // the texture, in texels
    float4 rect;      // the cascade's rectangle: uv scale xy, offset zw
    float2 grad;      // receiver plane: depth per unit of cascade uv
    float ref;        // receiver depth at the pixel
    float bias;       // depth units
};

// Which texels are nearer the light than depth r. The map is cleared to 1: an empty texel never blocks, also not where r is past 1. A floor at the far end of the
// map gets there by the caster bias taken back out, and was then in full shadow up to a straight line (Three Houses' Entrance Hall).
static inline float4 nxr_pcss_nearer(float4 d, float r) { return float4(d < float4(min(r, 1.0))); }

// Shadowed fraction (bilinear over 2x2 texels) at cascade uv `uv`.
static inline float nxr_pcss_tap(texture2d<float> map, nxr_pcss_map m, float2 uv0, float2 uv)
{
    float2 t = fma(saturate(uv), m.rect.xy, m.rect.zw) * m.size - 0.5;
    float2 f = fract(t);
    float4 d = map.gather(nxr_pcss_smp, (floor(t) + 1.0) / m.size);     // x: (0,1)  y: (1,1)  z: (1,0)  w: (0,0)
    float r = m.ref + dot(m.grad, uv - uv0) - m.bias;
    float4 s = nxr_pcss_nearer(d, r);
    return mix(mix(s.w, s.z, f.x), mix(s.x, s.y, f.x), f.y);
}

struct nxr_pcss_ctx
{
    nxr_pcss_map m;
    float3 p;         // the pixel in the cascade's space: uv, depth
    float3 k;         // the cascade matrix's scale (uv and depth per world unit)
    float2 rmin, rs;  // filter floor and blocker search radius, cascade uv
    float px;         // one screen pixel in cascade uv
    float2 dxu, dyu;  // the pixel's footprint: uv per screen pixel
    float fd, lod, phi, jit;
    int lane;         // split mode: which quarter of the disk's taps this pixel of its 2x2 quad takes
    int path;         // 0: lit (off the map, faded out)   1: far (four lookups)   2: search and filter
};

static inline nxr_pcss_ctx nxr_pcss_setup(texture2d<float> map, float4 s0, float4 s1, float3 p0, float3 p1, float3 dx0, float3 dy0, float3 dx1, float3 dy1,
                                          float3 k0, float3 k1, float4 split, float4 fade, float4 rect0, float4 rect1, float2 pixel, float viewz)
{
    nxr_pcss_ctx c;
    c.fd = saturate(dot(s0, fade) * NXR_PCSS_FADE_GAIN) * NXR_PCSS_STRENGTH;
    bool far = dot(s0, split) > 0.0;
    float3 dx = far ? dx1 : dx0, dy = far ? dy1 : dy0;
    c.p = far ? p1 : p0;
    c.k = max((far ? k1 / max(abs(s1.w), 1e-6) : k0 / max(abs(s0.w), 1e-6)), float3(1e-12));
    c.m.size = float2(map.get_width(), map.get_height());
    c.m.rect = far ? rect1 : rect0;
    c.m.ref = min(c.p.z, 1.0) + NXR_PCSS_CASTER_BIAS;
    float2 texel = 1.0 / (c.m.size * max(abs(c.m.rect.xy), float2(1e-6)));        // one texel in cascade uv
    float2 rmax = NXR_PCSS_MAX_RADIUS * c.k.xy;                                    // the widest penumbra in cascade uv
    // receiver plane and bias
    float det = dx.x * dy.y - dy.x * dx.y;
    float2 g = abs(det) > 1e-20 ? float2(dx.z * dy.y - dy.z * dx.y, dx.x * dy.z - dy.x * dx.z) / det : float2(0.0);
    float2 gmax = NXR_PCSS_SLOPE_MAX * c.k.z / c.k.xy;
    g = select(clamp(g, -gmax, gmax), float2(0.0), isnan(g));
    c.m.grad = g;
    c.m.bias = NXR_PCSS_BIAS * c.k.z + NXR_PCSS_SLOPE_TEXELS * dot(abs(g), texel);
    // the pixel's own footprint in the map: the filter is never narrower, so a map finer than the screen does not alias
    float2 lim = NXR_PCSS_FOOTPRINT_MAX * texel;
    c.dxu = clamp(dx.xy, -lim, lim); c.dyu = clamp(dy.xy, -lim, lim);
    c.px = clamp(sqrt(abs(det)), texel.x, lim.x);
    c.rmin = max(NXR_PCSS_MIN_TEXELS * texel, float2(0.5 * c.px));
    c.lod = viewz < 0.0 ? 0.0 : saturate((viewz - NXR_PCSS_LOD_NEAR) / max(NXR_PCSS_LOD_FAR - NXR_PCSS_LOD_NEAR, 1.0));
    c.rs = max(rmax * (1.0 - c.lod), c.rmin);
#if NXR_PCSS_NOISE == 1
    const float order3[9] = {0.0, 5.0, 7.0, 3.0, 8.0, 1.0, 6.0, 2.0, 4.0};                // every row, column and 2x2 block spread over the turn
    int2 q = int2(pixel) % 3;
    float j = order3[q.x + 3 * q.y];
    c.phi = j * (6.2831853 / 9.0); c.jit = (fmod(j * 4.0, 9.0) + 0.5) / 9.0;
#elif NXR_PCSS_NOISE == 2
    const float order4[16] = {0.0, 8.0, 2.0, 10.0, 12.0, 4.0, 14.0, 6.0, 3.0, 11.0, 1.0, 9.0, 15.0, 7.0, 13.0, 5.0};
    int2 q = int2(pixel) & 3;
    float j = order4[q.x + 4 * q.y];
    c.phi = j * (6.2831853 / 16.0); c.jit = (fmod(j * 7.0, 16.0) + 0.5) / 16.0;
#else
    c.phi = nxr_pcss_ign(NXR_PCSS_QUAD_SPLIT ? floor(pixel * 0.5) : pixel) * 6.2831853; c.jit = 0.5;
#endif
    c.lane = NXR_PCSS_QUAD_SPLIT ? (int(pixel.x) & 1) + 2 * (int(pixel.y) & 1) : 0;
    c.path = (!(c.fd > 0.0) || any(c.p.xy < -rmax) || any(c.p.xy > 1.0 + rmax)) ? 0 : (c.lod >= 1.0 ? 1 : 2);   // off the map: its border is the clear value, lit
    return c;
}

// Blocker search → (texels nearer the light than the receiver plane, their summed distance to it in depth units,
// texels looked at).
static inline float3 nxr_pcss_search(texture2d<float> map, nxr_pcss_ctx c)
{
    float3 acc = float3(0.0);
    if (c.path != 2) return acc;
    for (int i = c.lane; i < NXR_PCSS_BLOCKER_TAPS; i += NXR_PCSS_QUAD_SPLIT ? 4 : 1)
    {
        float a = float(i) * 2.3999632 + c.phi * NXR_PCSS_SEARCH_TURN;
        float2 o = sqrt((float(i) + c.jit) / float(NXR_PCSS_BLOCKER_TAPS)) * float2(cos(a), sin(a)) * c.rs;
        float2 t = fma(saturate(c.p.xy + o), c.m.rect.xy, c.m.rect.zw) * c.m.size - 0.5;
        float4 d = map.gather(nxr_pcss_smp, (floor(t) + 1.0) / c.m.size);
        float r = c.m.ref + dot(c.m.grad, o) - c.m.bias;
        float4 b = nxr_pcss_nearer(d, r);
        acc += float3(b.x + b.y + b.z + b.w, dot(b, float4(r) - d), 4.0);
    }
    return acc;
}

// blockers: (count, summed distance, texels looked at). → (shadowed fraction before the fade, how much of the
// quad's mean to take: 0 at a contact edge a pixel wide, 1 in a wide penumbra).
static inline float2 nxr_pcss_shade(texture2d<float> map, nxr_pcss_ctx c, float3 blockers)
{
    if (c.path == 0) return float2(0.0);
    if (c.path == 1)
    {
        float2 a = 0.375 * c.dxu + 0.125 * c.dyu, b = 0.125 * c.dxu - 0.375 * c.dyu;     // a rotated grid over the pixel
        float s = nxr_pcss_tap(map, c.m, c.p.xy, c.p.xy + a) + nxr_pcss_tap(map, c.m, c.p.xy, c.p.xy - a)
                + nxr_pcss_tap(map, c.m, c.p.xy, c.p.xy + b) + nxr_pcss_tap(map, c.m, c.p.xy, c.p.xy - b);
        return float2(NXR_PCSS_DEBUG ? 0.0 : 0.25 * s, 0.0);
    }
    if (blockers.x < 0.5) return float2(0.0);
    if (blockers.x > blockers.z - 0.5 && !NXR_PCSS_DEBUG) return float2(1.0, 0.0);
    float dist = blockers.y / blockers.x / c.k.z;                                        // depth units → world units along the light
    float rw = min(0.5 * NXR_PCSS_LIGHT_SIZE * dist, NXR_PCSS_MAX_RADIUS) * (1.0 - c.lod);
    float2 rf = max(rw * c.k.xy, c.rmin);
    float rpx = rf.x / c.px;                                                             // the filter radius in screen pixels
    float wide = saturate((rpx - NXR_PCSS_TURN_FROM) / (NXR_PCSS_TURN_FULL - NXR_PCSS_TURN_FROM));
    float phi = c.phi * wide;
    if (NXR_PCSS_DEBUG) return float2(rw / NXR_PCSS_MAX_RADIUS, 0.0);
    float sh = 0.0, n = 0.0;
    for (int i = c.lane; i < NXR_PCSS_PCF_TAPS; i += NXR_PCSS_QUAD_SPLIT ? 4 : 1)
    {
        float a = float(i) * 2.3999632 + phi + 1.1;
        float2 o = sqrt((float(i) + c.jit) / float(NXR_PCSS_PCF_TAPS)) * float2(cos(a), sin(a)) * rf;
        sh += nxr_pcss_tap(map, c.m, c.p.xy, c.p.xy + o); n += 1.0;
    }
    return float2(sh / max(n, 1.0), NXR_PCSS_QUAD_SPLIT ? max(wide, 0.5) : wide);
}

// s0 / s1: the world position through each cascade's matrix (before the divide); p0 / p1: the same after it;
// dx* / dy*: the screen derivatives of p0 / p1; k0 / k1: nxr_pcss_scale of each matrix; split: the engine's
// cascade plane (cascade 1 where dot(s0, split) > 0); fade: its shadow distance plane (shadow x
// saturate(dot(s0, fade))); rect0 / rect1: each cascade's rectangle in the texture; pixel: gl_FragCoord.xy;
// viewz: view depth in world units, negative when the shader has none.
// Returns the shadowed fraction 0..1, fade and strength included.
//
// Must be called at the top level of the fragment function (the derivatives and quad_shuffle need all four pixels
// of a 2x2 quad to get here). Each pixel turns its disk by its own noise value, so a quad holds four different
// kernels: the blocker search is pooled over the quad before the penumbra is sized (a steadier radius), and in a
// wide penumbra the result is the quad's mean (four times the taps). A neighbour counts only when it lies on this
// pixel's receiver plane, so nothing is shared across a depth edge, and a narrow penumbra shares nothing.
static inline float nxr_pcss(texture2d<float> map, float4 s0, float4 s1, float3 p0, float3 p1, float3 dx0, float3 dy0, float3 dx1, float3 dy1,
                             float3 k0, float3 k1, float4 split, float4 fade, float4 rect0, float4 rect1, float2 pixel, float viewz)
{
    nxr_pcss_ctx c = nxr_pcss_setup(map, s0, s1, p0, p1, dx0, dy0, dx1, dy1, k0, k1, split, fade, rect0, rect1, pixel, viewz);
    float3 found = nxr_pcss_search(map, c);
    float3 me = float3(c.p.xy, c.m.ref), pool = float3(0.0);
    float4 same = float4(0.0);
    float searching = c.path == 2 ? 1.0 : 0.0;
#if NXR_PCSS_QUAD || NXR_PCSS_QUAD_SEARCH || NXR_PCSS_QUAD_SPLIT
    for (ushort i = 0; i < 4; i++)
    {
        float3 pi = quad_shuffle(me, i);
        float3 fi = quad_shuffle(found, i);
        float si = quad_shuffle(searching, i);
        float on = abs(pi.z - (me.z + dot(c.m.grad, pi.xy - me.xy))) <= 2.0 * c.m.bias + 1e-7 ? si : 0.0;
        same[i] = on;
        pool += fi * on;
    }
    if (pool.z < 0.5) pool = found;
#else
    pool = found;
#endif
    float2 v = nxr_pcss_shade(map, c, pool);
#if NXR_PCSS_QUAD || NXR_PCSS_QUAD_SPLIT
    float acc = 0.0, n = 0.0;
    for (ushort i = 0; i < 4; i++)
    {
        float2 vi = quad_shuffle(v, i);
        acc += vi.x * same[i]; n += same[i];
    }
    if (n > 0.5) v.x = mix(v.x, acc / n, v.y);
#endif
    return v.x * c.fd;
}

// How much sun a world pixel gets. s: the real-time shadow (1 = lit), baked: the light map's sun, never under 0.01. The game takes
// min(s, baked). In the open that is right. Indoors the 0.01 is all the light a floor has, and the min turns every soft edge
// into on / off (lit from s = 0.01 up) with black inside. There the shadow scales the light instead, and leaves a part of it.
static inline float nxr_pcss_sun(float s, float baked)
{
    float shade = baked * mix(NXR_PCSS_SHADE_KEEP, 1.0, saturate(s));
    return mix(shade, min(max(s, 0.0), baked), smoothstep(NXR_PCSS_SHADE_FROM, NXR_PCSS_SHADE_TO, baked));
}

// The game adds a constant (`extra`, -0.05) to each channel where the shadow is complete, as a switch. In a dim hall that is most of
// the light: a cut-out with its blue gone. Here it comes in with the shadow and keeps a share of each channel.
static inline float nxr_pcss_dark(float c, float extra, float s)
{
    return max(c + extra * (1.0 - saturate(s)), min(c, c * mix(NXR_PCSS_DARK_KEEP, 1.0, saturate(s))));
}

// The shadow buffer read: s is the game's own bilinear sample at uv (1 = lit). A box of 2 n - 1 texels a side
// (n = NXR_PCSS_FILTER_GATHERS: 3x3 or 5x5), placed continuously around uv. Interleaved gradient noise spreads its
// values evenly over any 3x3 block, so the box is the mean of nine (or 25) differently turned disks and the grain
// of a wide penumbra averages out. How much of the box is taken depends on how much of it is penumbra (texels
// neither lit nor fully shadowed): all of it inside a wide penumbra, none of it at an edge a texel or two wide,
// which stays the plain read (a contact shadow is not blurred, and a neighbouring surface that is simply lit or
// dark does not bleed in). Lit and fully shadowed pixels return at once.
static inline float nxr_pcss_filter(texture2d<float> buf, float2 uv, float s)
{
    if (!NXR_PCSS_FILTER || !(s > 0.0) || !(s < 1.0)) return s;
    const int n = NXR_PCSS_FILTER_GATHERS;
    float2 size = float2(buf.get_width(), buf.get_height());
    float2 t = uv * size - 0.5, b = floor(t), f = t - b;
    float acc = 0.0, mid = 0.0;
    for (int j = 0; j < n; j++)
    {
        float2 cy = float2(j == 0 ? 1.0 - f.y : 1.0, j == n - 1 ? f.y : 1.0);                 // rows 2j and 2j + 1 of the box
        for (int i = 0; i < n; i++)
        {
            float2 cx = float2(i == 0 ? 1.0 - f.x : 1.0, i == n - 1 ? f.x : 1.0);
            float4 v = buf.gather(nxr_pcss_smp, (b + float2(2 * i - (n - 2), 2 * j - (n - 2))) / size);   // x: (0,1) y: (1,1) z: (1,0) w: (0,0)
            float4 w = float4(cx.x * cy.y, cx.y * cy.y, cx.y * cy.x, cx.x * cy.x);
            acc += dot(w, v);
            mid += dot(w, float4(v > float4(NXR_PCSS_FILTER_EDGE) && v < float4(1.0 - NXR_PCSS_FILTER_EDGE)));
        }
    }
    float area = float((2 * n - 1) * (2 * n - 1));
    return mix(s, acc / area, smoothstep(NXR_PCSS_FILTER_FROM, NXR_PCSS_FILTER_FULL, mid / area));
}
