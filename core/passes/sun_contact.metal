// nxr sun_contact: the small shadows of the sun that a shadow map is too coarse for: a blade of grass on the ground, a pebble, a hand before a chest, the edge of a plank, and hills and trees beyond the
// map's last layer. An added pass (docs/added_passes.md). From each place a short way toward the sun is followed through the picture's distances; what stands in it takes the sun away.
// Only the sun's light goes. Light from the sky and bounced light stay, so that a shadow is as blue and as deep as the game's own:
//   sc_mask  where a game keeps the sun's shadow in a picture of its own (Breath of the Wild): that picture is shaded before the light is worked out
//   sc_add   after the light (Tears of the Kingdom, whose shadow lies in an alpha channel that steps cannot write): the sun's part of the light is worked out as the game does it, and that part goes
#include <metal_stdlib>
using namespace metal;
#ifndef NXR_SC_STRENGTH
#define NXR_SC_STRENGTH 0.7    // how much of the sun a full shadow takes. Mild 0.45, strong 0.95
#endif
#ifndef NXR_SC_REACH
#define NXR_SC_REACH 0.45      // how far a shadow is looked for, in metres, close to the camera. Mild 0.3, strong 0.6
#endif
#ifndef NXR_SC_GROW
#define NXR_SC_GROW 0.03       // and this much more for each metre of distance: the map's own texels grow like that
#endif
#ifndef NXR_SC_THICK
#define NXR_SC_THICK 0.05      // how thick things are taken to be, in metres: the sun gets past behind a blade of grass
#endif
#ifndef NXR_SC_AWAY
#define NXR_SC_AWAY 0.4        // how much of the small shadows is left from 45 metres on, where a blade of grass is smaller than a dot and would only flicker
#endif
#ifndef NXR_SC_LIFT
#define NXR_SC_LIFT 0.012      // what rises less than this over the surface, in metres, casts nothing: bumps in the ground and its own roundness
#endif
#ifndef NXR_SC_STEPS
#define NXR_SC_STEPS 8
#endif
#ifndef NXR_SC_THIN
#define NXR_SC_THIN 1.6       // a blade or a stick is thinner than the gap between two looks, so only some of the dots around find it: their mean, times this
#endif
#ifndef NXR_SC_FAR
#define NXR_SC_FAR 0.6         // how much of the sun a hill or a tree takes beyond the shadow map's end, 0 for none. Mild 0.4, strong 0.85
#endif
#ifndef NXR_SC_FAR_REACH
#define NXR_SC_FAR_REACH 0.25  // how far such a shadow is looked for, as a share of the distance
#endif
#ifndef NXR_SC_WIDE
#define NXR_SC_WIDE 0.20       // the longest way over the picture, as a share of its height
#endif
#ifndef NXR_SC_MOST
#define NXR_SC_MOST 0.85       // sc_add: the most of a pixel's light that is ever taken for the sun's, so that nothing turns black
#endif
#ifndef NXR_SC_KIND
#define NXR_SC_KIND 0.0        // sc_add: how the game marks water in the first channel of `kind`, which is then its last texture; 0 for none. Water shows no such shadows
#endif
#ifndef NXR_SC_SHOW
#define NXR_SC_SHOW 0          // for tuning: 1 the shadows alone, 2 the sun's part of the light (sc_add), 5 on and off by turns, a mark in the corner while on
#endif
#ifndef NXR_SUN_MOON
#define NXR_SUN_MOON 2.0       // a light no stronger than this is the moon's
#endif
#ifndef NXR_CAM_RANGE
#define NXR_CAM_RANGE 14       // the camera's rows, as in air_light.metal
#endif
#ifndef NXR_CAM_VIEW
#define NXR_CAM_VIEW 17
#endif
#ifndef NXR_CAM_ENDS
#define NXR_CAM_ENDS 58        // where each layer of the sun's shadow map ends, in metres
#endif
#ifndef NXR_SUN_WAY
#define NXR_SUN_WAY 0          // xyz the way sunlight travels, in view space; w its strength in clear weather
#endif
#ifndef NXR_SUN_LIGHT
#define NXR_SUN_LIGHT 1        // its colour in this weather
#endif
#ifndef NXR_WEATHER_WET
#define NXR_WEATHER_WET 1      // the row of `weather` whose x is 1 inside a building
#endif
#ifndef NXR_NORMALS
#define NXR_NORMALS 0          // how the game packs them, 0 or 3: see soft_light.metal
#endif
struct nst_params { float4 out_size, in_size; uint frame, prev_ok; float time; uint pad; };
struct sc_block { float4 r[64]; };
constexpr sampler sc_near(coord::normalized, address::clamp_to_edge, filter::nearest);
constexpr sampler sc_lin(coord::normalized, address::clamp_to_edge, filter::linear);
// How clear the sun shines, 0 to 1: nothing under cloud and in rain, nothing by moonlight. Under these numbers the host leaves out every step
// idle: sun[NXR_SUN_LIGHT].xyz <= 0.665*sun[NXR_SUN_WAY].w
// idle: sun[NXR_SUN_WAY].w <= 2.0
// idle: 1 <= weather[NXR_WEATHER_WET].x
static inline float sc_clear(constant sc_block& s)
{
    float3 l = s.r[NXR_SUN_LIGHT].xyz; float full = s.r[NXR_SUN_WAY].w;
    return smoothstep(0.665, 0.88, max(l.x, max(l.y, l.z)) / max(full, 1e-3)) * smoothstep(float(NXR_SUN_MOON), float(NXR_SUN_MOON) + 1.2, full);
}
static inline float sc_dist(float d, constant sc_block& c) { return d * (c.r[NXR_CAM_RANGE].y - c.r[NXR_CAM_RANGE].x) + c.r[NXR_CAM_RANGE].x; }
static inline float3 sc_ray(float2 uv, constant sc_block& c) { float2 v = abs(c.r[NXR_CAM_VIEW].xy); return float3((uv * 2.0 - 1.0) * float2(v.x, -v.y), -1.0); }   // times the distance: a view position
static inline float2 sc_uv(float3 P, constant sc_block& c) { float2 v = abs(c.r[NXR_CAM_VIEW].xy); return P.xy / (-P.z) / float2(v.x, -v.y) * 0.5 + 0.5; }
static inline float3 sc_normal(float4 g)
{
#if NXR_NORMALS == 3
    return normalize(g.xyz * 2.0 - 1.0 + float3(0.0, 0.0, 1e-5));
#endif
    uint b = uint(g.z * 255.0 + 0.5); float l = saturate(dot(g.xy, g.xy)); float2 e = g.xy * (2.0 * sqrt(1.0 - l));
    return normalize(float3(b & 2u ? e.x : -e.x, b & 1u ? e.y : -e.y, 1.0 - 2.0 * l) + float3(0.0, 0.0, 1e-5));
}
// Where the map ends: the last layer with an end (Breath of the Wild has three and writes a huge number for the fourth)
static inline float sc_end(constant sc_block& c) { float4 e = c.r[NXR_CAM_ENDS]; return e.w > 0.0 && e.w < 1e6 ? e.w : max(e.z, 100.0); }

// x: how much of the sun is covered, 0 to 1. y: the distance in metres, for the steps after it ("format": "rg16f")
static inline float2 sc_look(uint2 q, float left, texture2d<float> depth, texture2d<float> normals, constant nst_params& p, constant sc_block& c, constant sc_block& s)
{
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; uv = (floor(uv * p.in_size.xy) + 0.5) * p.in_size.zw;       // the place the distance was taken from
    float d = depth.sample(sc_near, uv).x, dist = sc_dist(d, c); const float2 none = float2(0.0, dist); if (d >= 0.995 || left <= 0.02 || sc_clear(s) <= 0.0) return none;
    float3 P = sc_ray(uv, c) * dist, L = -normalize(s.r[NXR_SUN_WAY].xyz), n = sc_normal(normals.sample(sc_near, uv));
    if (dot(n, L) <= 0.0) return none;                                                                               // it faces away: no sun to take
    float end = sc_end(c), far = smoothstep(0.75 * end, end, dist); if (float(NXR_SC_FAR) <= 0.0 && far >= 1.0) return none;
    float reach = mix(float(NXR_SC_REACH) + float(NXR_SC_GROW) * dist, float(NXR_SC_FAR_REACH) * dist, far), thick = mix(float(NXR_SC_THICK) + 0.006 * dist, 0.06 * dist, far), lift = mix(float(NXR_SC_LIFT) + 0.0015 * dist, 0.006 * dist, far);
    if (L.z > 0.0) reach = min(reach, 0.9 * dist / L.z);                                                        // not past the camera
    // Along the way the place on the screen runs on a straight line, and 1 / distance evenly with it
    float3 E = P + L * reach; float2 way = sc_uv(E, c) - uv; float ka = 1.0 / dist, kb = 1.0 / -E.z, shape = p.in_size.x * p.in_size.w, len = length(way * float2(shape, 1.0));
    float end_ = min(1.0, float(NXR_SC_WIDE) / max(len, 1e-6)); float2 px = way * p.in_size.xy; float dots = max(length(px), 1e-3); if (dots * end_ < 1.0) return none;
    const uint bayer[16] = {0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5}; float j = (float(bayer[(q.y & 3u) * 4u + (q.x & 3u)]) + 0.5) / 16.0, first = min(1.0 / dots, end_), hit = 0.0;
    for (int i = 0; i < NXR_SC_STEPS; i++) {
        float t = (float(i) + j) / float(NXR_SC_STEPS), at = first + (end_ - first) * t * t;                    // from the next dot on, closer together at the start
        float2 u = uv + way * at; if (any(u != saturate(u))) break;
        float2 r = floor(u * p.in_size.xy) + 0.5; u = r * p.in_size.zw;
        float own = clamp(at + dot(r - (uv + way * at) * p.in_size.xy, px) / (dots * dots), 0.0, 1.0);          // where the way passes this dot: half a dot off is a step on ground seen aslant
        float z = sc_dist(depth.sample(sc_near, u).x, c), ray = 1.0 / mix(ka, kb, own), over = ray - z;
        if (over < 0.0015 * dist || over > thick) continue;
        float3 v = sc_ray(u, c) * z - P; if (dot(n, v) < lift) continue;                                        // on the surface's own plane or behind it
        // Softer and weaker the farther away it stands, and toward the picture's edge, where the next step of the camera would take it away
        float2 e = smoothstep(0.0, 0.02, min(u, 1.0 - u)); hit = (1.0 - own * own / (end_ * end_)) * e.x * e.y; break;
    }
    return float2(left * hit * mix(mix(1.0, float(NXR_SC_AWAY), smoothstep(8.0, 45.0, dist)), float(NXR_SC_FAR) / max(float(NXR_SC_STRENGTH), 1e-3), far), dist);
}
kernel void sc_march(texture2d<float, access::write> out [[texture(0)]], texture2d<float> depth [[texture(1)]], texture2d<float> normals [[texture(2)]],
                     constant nst_params& p [[buffer(0)]], constant sc_block& c [[buffer(1)]], constant sc_block& s [[buffer(2)]], uint2 q [[thread_position_in_grid]])
{
    if (all(q < uint2(p.out_size.xy))) out.write(float4(sc_look(q, 1.0, depth, normals, p, c, s), 0.0, 0.0), q);
}
// The same for sc_add. mask.w: what the game's own shadow left of the sun, air.w: what the haze before a place leaves of its light. Where that is nothing there is nothing to look for
kernel void sc_march_left(texture2d<float, access::write> out [[texture(0)]], texture2d<float> depth [[texture(1)]], texture2d<float> normals [[texture(2)]], texture2d<float> mask [[texture(3)]], texture2d<float> air [[texture(4)]],
                          constant nst_params& p [[buffer(0)]], constant sc_block& c [[buffer(1)]], constant sc_block& s [[buffer(2)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; out.write(float4(sc_look(q, mask.sample(sc_near, uv).w * saturate(air.sample(sc_near, uv).w), depth, normals, p, c, s), 0.0, 0.0), q);
}
// The 16 looks of a neighbourhood put together, of what lies at the same distance
kernel void sc_smooth(texture2d<float, access::write> out [[texture(0)]], texture2d<float> in [[texture(1)]], constant nst_params& p [[buffer(0)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    // Nine gathers, dots -3 to 2 each way. The outer ones count half, so that each of the 16 looks counts the same: no trace of their order is left
    float2 px = p.out_size.zw, at = float2(q) * px; float4 h[9], any_ = 0.0; float m = in.read(q).y;
    for (int i = 0; i < 9; i++) { h[i] = in.gather(sc_near, at + float2(i % 3 - 1, i / 3 - 1) * 2.0 * px); any_ += h[i]; }
    if (dot(any_, 1.0) <= 0.0) { out.write(float4(0.0, m, 0.0, 0.0), q); return; }
    float k = 1.0 / (0.03 + (0.012 + 0.0008 * m) * m), sum = 0.0, all = 0.0;
    for (int i = 0; i < 9; i++) {
        float2 o = float2(i % 3 - 1, i / 3 - 1); float4 w = (saturate(1.5 - abs(in.gather(sc_near, at + o * 2.0 * px, int2(0), component::y) - m) * k) + 1e-3) * ((1.0 - 0.5 * abs(o.x)) * (1.0 - 0.5 * abs(o.y)));
        sum += dot(h[i], w); all += dot(w, 1.0);
    }
    out.write(float4(min(sum / all * float(NXR_SC_THIN), 1.0), m, 0.0, 0.0), q);
}
static inline float sc_left(float hit, constant sc_block& s) { return 1.0 - saturate(hit * float(NXR_SC_STRENGTH) * sc_clear(s)); }   // of the sun
// Onto a picture with the sun's shadow in its first channel, with "mix": "mul"
fragment float4 sc_mask(float4 pos [[position]], texture2d<float> soft [[texture(0)]], constant nst_params& p [[buffer(0)]], constant sc_block& s [[buffer(1)]])
{
#if NXR_SC_SHOW == 5
    if ((p.frame & 7u) < 4u) return float4(1.0);
#endif
    return float4(sc_left(soft.sample(sc_lin, pos.xy * p.out_size.zw).x, s), 1.0, 1.0, 1.0);
}
// Onto the lit picture. The sun's part is the surface's colour (colour.w: how much of it is metal, which has none), the sun's and the slope to the sun, the first term of the game's light shaders; what the
// game's shadow and the haze left of it is in `soft` already
fragment float4 sc_add(float4 pos [[position]], float4 now [[color(0)]], texture2d<float> soft [[texture(0)]], texture2d<float> depth [[texture(1)]], texture2d<float> colour [[texture(2)]],
                       texture2d<float> normals [[texture(3)]], texture2d<float> kind [[texture(4)]],
                       constant nst_params& p [[buffer(0)]], constant sc_block& c [[buffer(1)]], constant sc_block& s [[buffer(2)]])
{
    const float4 same = float4(0.0, 0.0, 0.0, 1.0); float2 uv = pos.xy * p.out_size.zw;
#if NXR_SC_SHOW == 5
    if ((p.frame & 7u) < 4u) return same;
    if (max(pos.x, pos.y) < 24.0) return float4(1.0, 0.0, 1.0, 0.0);
#endif
    float2 sz = float2(soft.get_width(), soft.get_height()), g = uv * sz - 0.5, b = floor(g), f = g - b, k = 1.0 - f;
    float4 h = soft.gather(sc_near, (b + 1.0) / sz).wzxy; if (NXR_SC_SHOW == 0 && all(h <= 0.02)) return same;                     // most of the picture: nothing stands in the way
    float d = depth.sample(sc_near, uv).x; if (d >= 0.995) return same;
    // The four small dots around, those at this pixel's distance first
    float dist = sc_dist(d, c); float4 z = soft.gather(sc_near, (b + 1.0) / sz, int2(0), component::y).wzxy;
    float4 w = (float4(k.x * k.y, f.x * k.y, k.x * f.y, f.x * f.y) + 0.002) / (0.01 + abs(z - dist) / dist);
    float hit = dot(h, w) / dot(w, 1.0), gone = 1.0 - sc_left(hit, s);
#if NXR_SC_SHOW == 1
    return float4(float3(1.0 - gone), 0.0);
#endif
    if (float(NXR_SC_KIND) > 0.0 && abs(kind.sample(sc_near, uv).x - float(NXR_SC_KIND)) < 0.0015) return same;
    float4 a = colour.sample(sc_near, uv); float3 L = -normalize(s.r[NXR_SUN_WAY].xyz);
    float3 sun = a.xyz * s.r[NXR_SUN_LIGHT].xyz * ((1.0 - a.w) * saturate(dot(sc_normal(normals.sample(sc_near, uv)), L)));
#if NXR_SC_SHOW == 2
    return float4(sun, 0.0);
#endif
    return float4(now.xyz - min(sun, now.xyz * float(NXR_SC_MOST)) * gone, 0.0);
}
