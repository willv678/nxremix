// nxr water_light: rivers, lakes and the sea reflect the shore, rocks, trees and hills that are on the screen, the sun leaves a steady path on the ripples, and shallow water shows how deep
// it is. An added pass (docs/added_passes.md), from the finished light, before the clouds and the air. For games that mark their water and draw it into the pictures the light reads.
// The game's own reflection (a small cube of the sky around the camera) stays wherever the screen has no answer: this takes its place only where a ray meets something.
#include <metal_stdlib>
using namespace metal;
#ifndef NXR_WL_STRENGTH
#define NXR_WL_STRENGTH 0.75   // how much of what the ray meets takes the place of the game's own reflection. Mild 0.5, strong 1.0
#endif
#ifndef NXR_WL_DEPTH
#define NXR_WL_DEPTH 0.35      // how far shallow water takes the colour of its depth. Mild 0.2, strong 0.55
#endif
#ifndef NXR_WL_GLITTER
#define NXR_WL_GLITTER 0.10    // the sun's path on the ripples, in the sun's own colour, 0 for only the game's. Mild 0.06, strong 0.16
#endif
#ifndef NXR_WL_FACING
#define NXR_WL_FACING 0.10     // what water reflects seen straight on. Real water has 0.02
#endif
#ifndef NXR_WL_RIPPLE
#define NXR_WL_RIPPLE 0.45     // how far the game's ripples bend the reflection, 0 for a flat mirror
#endif
#ifndef NXR_WL_KIND
#define NXR_WL_KIND 0.2        // how the game marks water in the first channel of `kind`: 51 of 255 in Tears of the Kingdom
#endif
#ifndef NXR_WL_STEPS
#define NXR_WL_STEPS 12
#endif
#ifndef NXR_WL_REACH
#define NXR_WL_REACH 3000.0    // how far a ray goes, in metres. The looks are spread over the screen, so a long ray costs no more
#endif
#ifndef NXR_WL_FAR
#define NXR_WL_FAR 1500.0      // no reflections on water beyond this distance
#endif
#ifndef NXR_WL_MOST
#define NXR_WL_MOST 6.0        // the brightest thing water shows, in the scene's numbers
#endif
#ifndef NXR_WL_SHOW
#define NXR_WL_SHOW 0          // for tuning: 1 what is reflected, 2 where there is water (blue) and how smooth (red), 3 its depth (a band a metre), 5 on and off by turns, a mark in the corner while on
#endif
#ifndef NXR_CAM_TO_WORLD
#define NXR_CAM_TO_WORLD 11    // three rows from the view to the world: the middle one is the world's up as the view sees it
#endif
#ifndef NXR_SHELTER
#define NXR_SHELTER 0          // 1: a step that asks how enclosed the camera is gets the game's wind block last: row 2 w is the wind in the open (none: a cave, a shrine, no sky), row 1 z what of it is left here (a third in a house, but also under its eaves). 0: the near end is asked, which some games move outdoors too
#endif
#ifndef NXR_CAM_RANGE
#define NXR_CAM_RANGE 14       // the camera's rows, as in soft_light.metal
#endif
#ifndef NXR_CAM_VIEW
#define NXR_CAM_VIEW 17
#endif
#ifndef NXR_SUN_WAY
#define NXR_SUN_WAY 0
#endif
#ifndef NXR_SUN_LIGHT
#define NXR_SUN_LIGHT 1
#endif
#ifndef NXR_UNIT
#define NXR_UNIT 1.0
#endif
#ifndef NXR_NORMALS
#define NXR_NORMALS 0          // 0: the size of x and y, their signs in the third channel's lowest bits. 3: plain, 2 * rgb - 1
#endif
#ifndef NXR_WL_CLOUDS
#define NXR_WL_CLOUDS 0         // 1: wl_trace also takes the cloud picture of clouds.metal, as its last picture (prev:heap_keep): open water shows the clouds
#endif
struct nst_params { float4 out_size, in_size; uint frame, prev_ok; float time; uint pad; };
struct wl_block { float4 r[64]; };
constexpr sampler wl_near(coord::normalized, address::clamp_to_edge, filter::nearest);
constexpr sampler wl_lin(coord::normalized, address::clamp_to_edge, filter::linear);
static inline float wl_dist(float d, constant wl_block& c) { return (d * (c.r[NXR_CAM_RANGE].y - c.r[NXR_CAM_RANGE].x) + c.r[NXR_CAM_RANGE].x) * float(NXR_UNIT); }
#if NXR_SHELTER && NXR_WL_CLOUDS
// 1 where there is no wind at all: under the ground, with no sky
static inline float wl_under(constant wl_block& w) { return 1.0 - smoothstep(0.05, 0.40, w.r[2].w); }
#endif
static inline float3 wl_ray(float2 uv, constant wl_block& c) { float2 v = abs(c.r[NXR_CAM_VIEW].xy); return float3((uv * 2.0 - 1.0) * float2(v.x, -v.y), -1.0); }
static inline float2 wl_uv(float3 P, constant wl_block& c) { float2 v = abs(c.r[NXR_CAM_VIEW].xy); return P.xy / (-P.z) / float2(v.x, -v.y) * 0.5 + 0.5; }
static inline float3 wl_normal(float4 g)
{
#if NXR_NORMALS == 3
    return normalize(g.xyz * 2.0 - 1.0 + float3(0.0, 0.0, 1e-5));
#endif
    uint b = uint(g.z * 255.0 + 0.5); float l = saturate(dot(g.xy, g.xy)); float2 e = g.xy * (2.0 * sqrt(1.0 - l));
    return normalize(float3(b & 2u ? e.x : -e.x, b & 1u ? e.y : -e.y, 1.0 - 2.0 * l) + float3(0.0, 0.0, 1e-5));
}
static inline bool wl_water(float k) { return abs(k - float(NXR_WL_KIND)) < 0.0015; }   // less than half of 1 / 255

// The distances as they are before water is drawn over them, for a game that writes its water into the same picture
kernel void wl_bed(texture2d<float, access::write> out [[texture(0)]], texture2d<float> depth [[texture(1)]], constant nst_params& p [[buffer(0)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    out.write(depth.sample(wl_near, (float2(q) + 0.5) * p.out_size.zw), q);
}
// What a flat mirror at the water's height shows, and how sure it is (w). -1 where there is no water
kernel void wl_trace(texture2d<float, access::write> out [[texture(0)]], texture2d<float> scene [[texture(1)]], texture2d<float> depth [[texture(2)]], texture2d<float> kind [[texture(3)]],
#if NXR_WL_CLOUDS
                     texture2d<float> clouds [[texture(4)]],
#endif
                     constant nst_params& p [[buffer(0)]], constant wl_block& c [[buffer(1)]]
#if NXR_WL_CLOUDS && NXR_SHELTER
                     , constant wl_block& wind [[buffer(3)]]
#endif
                     , uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; if (!wl_water(kind.sample(wl_near, uv).x)) { out.write(float4(0.0, 0.0, 0.0, -1.0), q); return; }
    out.write(float4(0.0), q);
    float dist = wl_dist(depth.sample(wl_near, uv).x, c); if (dist > float(NXR_WL_FAR)) return;
    float3 V = wl_ray(uv, c), up = normalize(float3(c.r[NXR_CAM_TO_WORLD + 1].xyz)); float down = dot(V, up); if (down > -0.002) return;   // from below, or along the surface
    float3 R = V - 2.0 * down * up, P = V * dist; if (R.z > -0.05) return;                      // looking almost straight down there is only what stands behind the camera
    // Along the ray the place on the screen runs on a straight line, and 1 / distance evenly with it
    float3 E = P + R * float(NXR_WL_REACH); float2 a = uv, b = wl_uv(E, c), way = b - a; float ka = 1.0 / dist, kb = 1.0 / -E.z;
    // Up to the picture's upper border. A little beyond the sides the border's own dots stand for what is there, so that no bare strip follows a turning camera
    float2 room = select((select(float2(0.0, 0.0), float2(1.0, 1.0), way > 0.0) + select(float2(-0.10, 0.0), float2(0.10, 0.0), way > 0.0) - a) / way, float2(1e9), abs(way) < 1e-6); float end = min(1.0, min(room.x, room.y));
    const uint bayer[16] = {0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5}; float j = (float(bayer[(q.y & 3u) * 4u + (q.x & 3u)]) + 0.5) / 16.0;
    float s0 = 0.0, hit = 0.0, s = 0.0;
    for (int i = 0; i < NXR_WL_STEPS; i++) {
        s = (float(i) + j) / float(NXR_WL_STEPS); s = end * s * sqrt(s);                        // closer together at the water's edge
        float r = 1.0 / mix(ka, kb, s), z = wl_dist(depth.sample(wl_near, a + way * s).x, c);
        if (r - z > 0.02 + 0.002 * r) {
            float lo = s0, hi = s; for (int k = 0; k < 4; k++) { float m = (lo + hi) * 0.5; if (1.0 / mix(ka, kb, m) > wl_dist(depth.sample(wl_near, a + way * m).x, c)) hi = m; else lo = m; }
            float h = 1.0 / mix(ka, kb, hi), over = h - wl_dist(depth.sample(wl_near, a + way * hi).x, c);
            if (over < 0.3 + 0.04 * h + (h - 1.0 / mix(ka, kb, lo))) { s = hi; hit = 1.0; break; }   // else it passed behind something: go on
        }
        s0 = s;
    }
#if NXR_WL_CLOUDS
    if (hit == 0.0) {        // nothing in the way: the clouds that stand there, so far off that only the way counts
#if NXR_SHELTER
        if (!p.prev_ok || wl_under(wind) > 0.5) return;
#else
        if (!p.prev_ok || c.r[NXR_CAM_RANGE].x < 0.3) return;
#endif
        float2 at = wl_uv(R, c), e = smoothstep(float2(-0.05, 0.0), float2(0.03, 0.10), at) * smoothstep(float2(-0.05, 0.0), float2(0.03, 0.02), 1.0 - at); float4 v = clouds.sample(wl_lin, at, level(0));
        out.write(float4(min(v.xyz, float(NXR_WL_MOST)), 1.0 - v.w) * (e.x * e.y), q); return;
    }
#endif
    if (hit == 0.0) return;
    float2 at = a + way * s; if (wl_water(kind.sample(wl_near, at).x)) return;                  // water in water is only a rounding
    float2 e = smoothstep(float2(-0.10, 0.0), float2(0.0, 0.08), at) * smoothstep(float2(-0.10, 0.0), float2(0.0, 0.02), 1.0 - at); hit = e.x * e.y * smoothstep(1.0, 0.6, dist / float(NXR_WL_FAR));
    out.write(float4(min(scene.sample(wl_near, at).xyz, float(NXR_WL_MOST)) * hit, hit), q);
}
// The 16 looks of a neighbourhood put together. What is no water does not count, and next to water it takes the water's, so that one filtered look is right up to the edge
kernel void wl_smooth(texture2d<float, access::write> out [[texture(0)]], texture2d<float, access::read> in [[texture(1)]], constant nst_params& p [[buffer(0)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float4 sum = 0.0; float all = 0.0; int2 e = int2(p.out_size.xy) - 1;
    if (in.read(q).w < 0.0 && in.read(uint2(max(int2(q) - 2, 0))).w < 0.0 && in.read(uint2(min(int2(q) + 2, e))).w < 0.0 && in.read(uint2(clamp(int2(q) + int2(2, -2), int2(0), e))).w < 0.0 && in.read(uint2(clamp(int2(q) + int2(-2, 2), int2(0), e))).w < 0.0) { out.write(float4(0.0, 0.0, 0.0, -1.0), q); return; }
    for (int y = -2; y < 2; y++) for (int x = -2; x < 2; x++) { float4 v = in.read(uint2(clamp(int2(q) + int2(x, y), int2(0), e))); if (v.w >= 0.0) { sum += v; all += 1.0; } }
    out.write(all > 0.0 ? sum / all : float4(0.0, 0.0, 0.0, -1.0), q);
}
fragment float4 wl_add(float4 pos [[position]], float4 now [[color(0)]], texture2d<float> mirror [[texture(0)]], texture2d<float> normals [[texture(1)]], texture2d<float> kind [[texture(2)]],
                       constant nst_params& p [[buffer(0)]], constant wl_block& c [[buffer(1)]], constant wl_block& sun [[buffer(2)]])
{
#if NXR_WL_SHOW == 5
    if ((p.frame & 7u) < 4u) return float4(0.0, 0.0, 0.0, 1.0);
    if (max(pos.x, pos.y) < 24.0) return float4(1.0, 0.0, 1.0, 0.0);
#endif
    float2 uv = pos.xy * p.out_size.zw; if (!wl_water(kind.sample(wl_near, uv).x)) return float4(0.0, 0.0, 0.0, 1.0);
    float4 g = normals.sample(wl_near, uv);
    float3 up = normalize(float3(c.r[NXR_CAM_TO_WORLD + 1].xyz)), n = wl_normal(g), V = normalize(wl_ray(uv, c));
    float calm = smoothstep(0.0, 0.5, g.w) * smoothstep(0.55, 0.85, dot(n, up));                // foam and the last hand's breadth at the shore are rough, a waterfall stands upright
#if NXR_WL_SHOW == 2
    return float4(g.w, 0.0, 1.0, 0.0) * 0.5;
#endif
    float3 m = normalize(mix(up, n, float(NXR_WL_RIPPLE) * (0.35 + 0.65 * smoothstep(0.0, 0.12, -dot(V, up))))), flat = reflect(V, up), R = reflect(V, m);
    // A ripple shows another place of the same mirror: the one where the flat water sends the eye that way
    float2 bend = 0.0; if (R.z < -0.05 && flat.z < -0.05) { bend = wl_uv(R, c) - wl_uv(flat, c); bend = clamp(float2(bend.x, -bend.y), -0.06, 0.06); }
    float4 v = mirror.sample(wl_lin, uv + bend, level(0)); if (v.w < 0.0) v = max(mirror.sample(wl_lin, uv, level(0)), 0.0);
#if NXR_WL_SHOW == 1
    return float4(v.xyz, 0.0);
#endif
    float aside = 1.0 - saturate(-dot(m, V)), F = float(NXR_WL_FACING) + (1.0 - float(NXR_WL_FACING)) * aside * aside * aside, w = saturate(F * calm * float(NXR_WL_STRENGTH));
    // The sun's path: a wider, weaker light around the game's own sparks, so that it holds together where a ripple is smaller than a pixel. Not where the ray met something: that stands before the sun
    float3 to = -normalize(sun.r[NXR_SUN_WAY].xyz), S = reflect(V, normalize(mix(up, n, 0.8))); float k = saturate(dot(S, to)); k *= k; k *= k; k *= k; k *= k; k *= k; k *= k;   // to the 64th
    float3 path = sun.r[NXR_SUN_LIGHT].xyz * (k * float(NXR_WL_GLITTER) * calm * F * (1.0 - v.w) * smoothstep(0.0, 0.06, dot(to, up)));
    float3 spark = max(now.xyz - 0.4 * sun.r[NXR_SUN_LIGHT].xyz, 0.0);                          // the game's own sparks of the sun know its shadows: they stay
    return float4((now.xyz - spark) * (1.0 - w * v.w) + spark + v.xyz * w + max(path, 0.0), 0.0);
}
// Shallow water takes the colour of its depth: red goes first. By brightness it stays as it was, and deep water keeps the game's own colour
fragment float4 wl_depth(float4 pos [[position]], float4 now [[color(0)]], texture2d<float> bed [[texture(0)]], texture2d<float> depth [[texture(1)]], texture2d<float> kind [[texture(2)]],
                         constant nst_params& p [[buffer(0)]], constant wl_block& c [[buffer(1)]])
{
#if NXR_WL_SHOW == 5
    if ((p.frame & 7u) < 4u) return float4(0.0, 0.0, 0.0, 1.0);
#endif
    float2 uv = pos.xy * p.out_size.zw; if (!wl_water(kind.sample(wl_near, uv).x)) return float4(0.0, 0.0, 0.0, 1.0);
    float3 V = wl_ray(uv, c); float d = wl_dist(depth.sample(wl_near, uv).x, c), through = wl_dist(bed.sample(wl_near, uv).x, c) - d;
    float deep = through * max(-dot(V, normalize(float3(c.r[NXR_CAM_TO_WORLD + 1].xyz))), 0.0);   // metres straight down
#if NXR_WL_SHOW == 3
    return float4(fract(deep), deep > 1.0 ? 0.5 : 0.0, deep > 3.0 ? 0.5 : 0.0, 0.0);
#endif
    if (deep <= 0.0 || deep > 5.0) return float4(0.0, 0.0, 0.0, 1.0);
    float3 T = exp(-min(deep, 3.0) * float3(0.45, 0.10, 0.12)); T /= dot(T, float3(0.25, 0.6, 0.15));
    return float4(now.xyz * mix(float3(1.0), T, float(NXR_WL_DEPTH) * smoothstep(5.0, 2.0, deep)), 0.0);
}
