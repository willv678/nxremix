// nxr soft_light: light that bounces from one surface to the next, and the shade where little gets in, from the finished light pass. An added pass (docs/added_passes.md).
// Half size, one turning direction a pixel over a 4x4 pattern, a mask of 32 directions filled by what stands around (Therrien et al. 2023, "Screen Space Indirect Lighting with Visibility Bitmask").
#include <metal_stdlib>
using namespace metal;
#ifndef NXR_SL_REACH
#define NXR_SL_REACH 4.0       // how far light and shade reach, in metres
#endif
#ifndef NXR_SL_THICK
#define NXR_SL_THICK 0.35      // how thick things are taken to be, in metres: light gets past a blade of grass
#endif
#ifndef NXR_SL_SHADE
#define NXR_SL_SHADE 0.6      // how strong the shade is
#endif
#ifndef NXR_SL_BOUNCE
#define NXR_SL_BOUNCE 6.0      // how strong the bounced light is
#endif
#ifndef NXR_SL_FAR
#define NXR_SL_FAR 220.0       // none beyond this distance
#endif
#ifndef NXR_SL_TAPS
#define NXR_SL_TAPS 4          // looks to each side
#endif
#ifndef NXR_SL_WIDE
#define NXR_SL_WIDE 0.14       // the farthest look, as a share of the picture's height
#endif
#ifndef NXR_SL_SHOW
#define NXR_SL_SHOW 0
#endif
// Where the game keeps its camera (rows of four numbers in the watched block); these are Tears of the Kingdom's
#ifndef NXR_CAM_RANGE
#define NXR_CAM_RANGE 14       // x near, y far: what the distances 0 and 1 mean, in metres
#endif
#ifndef NXR_CAM_VIEW
#define NXR_CAM_VIEW 17        // x and y: half the view's width and height at distance 1
#endif
#ifndef NXR_SL_MOST
#define NXR_SL_MOST 4.0        // the brightest a surface counts as a light of its own, in the scene's numbers
#endif
#ifndef NXR_UNIT
#define NXR_UNIT 1.0           // how many metres one of the game's units of length is
#endif
#ifndef NXR_NORMALS
#define NXR_NORMALS 0          // 0: Zelda's packed view normals. 1: world normals folded into two channels, turned into the view by the rows from NXR_CAM_TURN
#endif
#ifndef NXR_CAM_TURN
#define NXR_CAM_TURN 0
#endif
struct nst_params { float4 out_size, in_size; uint frame, prev_ok, pad[2]; };
struct sl_cam { float4 r[64]; };
constexpr sampler sl_near(coord::normalized, address::clamp_to_edge, filter::nearest);
constexpr sampler sl_lin(coord::normalized, address::clamp_to_edge, filter::linear);
static inline float sl_dist(float d, constant sl_cam& c) { return (d * (c.r[NXR_CAM_RANGE].y - c.r[NXR_CAM_RANGE].x) + c.r[NXR_CAM_RANGE].x) * float(NXR_UNIT); }
static inline float3 sl_pos(float2 uv, float dist, constant sl_cam& c) { float2 v = abs(c.r[NXR_CAM_VIEW].xy); return float3((uv * 2.0 - 1.0) * float2(v.x, -v.y), -1.0) * dist; }
// The small picture all the others look at: the normal folded into x and y, the distance in z
static inline float2 sl_fold(float3 n) { n /= abs(n.x) + abs(n.y) + abs(n.z); return n.z >= 0.0 ? n.xy : (1.0 - abs(n.yx)) * select(float2(-1.0), float2(1.0), n.xy >= 0.0); }
static inline float3 sl_open(float2 e) { float3 n = float3(e, 1.0 - abs(e.x) - abs(e.y)); float t = saturate(-n.z); n.xy += select(float2(t), float2(-t), n.xy >= 0.0); return normalize(n); }
// The game's normal, in view space
#if NXR_NORMALS == 1
static inline float3 sl_normal(float4 g, constant sl_cam& c)
{
    float3 n = sl_open(g.xy * 2.0 - 1.0); constant float4* m = c.r + NXR_CAM_TURN;
    return normalize(float3(dot(m[0].xyz, n), dot(m[1].xyz, n), dot(m[2].xyz, n)) + float3(0.0, 0.0, 1e-5));
}
#else   // the size of x and y, their signs in the third channel's lowest bits
static inline float3 sl_normal(float4 g, constant sl_cam&)
{
    uint b = uint(g.z * 255.0 + 0.5); float l = saturate(dot(g.xy, g.xy)); float2 e = g.xy * (2.0 * sqrt(1.0 - l));
    return normalize(float3(b & 2u ? e.x : -e.x, b & 1u ? e.y : -e.y, 1.0 - 2.0 * l) + float3(0.0, 0.0, 1e-5));
}
#endif
#define SL_SKY 24870.0
kernel void sl_small(texture2d<float, access::write> out [[texture(0)]], texture2d<float> depth [[texture(1)]], texture2d<float> normals [[texture(2)]],
                     constant nst_params& p [[buffer(0)]], constant sl_cam& c [[buffer(1)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; float d = depth.sample(sl_near, uv).x;
    out.write(float4(sl_fold(sl_normal(normals.sample(sl_near, uv), c)), d >= 0.995 ? 60000.0 : sl_dist(d, c), 0.0), q);
}
static inline uint sl_sectors(float a, float b) { uint i = uint(floor(saturate(a) * 32.0)), n = uint(round(saturate(b - a) * 32.0)); return n ? (0xFFFFFFFFu >> (32u - min(n, 32u))) << min(i, 31u) : 0u; }

kernel void sl_gather(texture2d<float, access::write> out [[texture(0)]], texture2d<float> scene [[texture(1)]], texture2d<float> small [[texture(2)]],
                      constant nst_params& p [[buffer(0)]], constant sl_cam& c [[buffer(1)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; float4 me = small.read(q); float dist = me.z;
    if (dist > float(NXR_SL_FAR)) { out.write(float4(0.0, 0.0, 0.0, 1.0), q); return; }
    float3 n = sl_open(me.xy), P = sl_pos(uv, dist * 0.998, c), V = normalize(-P);
    const uint bayer[16] = {0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5}; uint k = bayer[(q.y & 3u) * 4u + (q.x & 3u)];
    float turn = (float(k) + 0.5) / 16.0 * M_PI_F, j = fract(float(k) * 0.618034 + 0.37);
    float2 dir = float2(cos(turn), sin(turn)); float shape = p.out_size.x * p.out_size.w;
    float reach = min(float(NXR_SL_REACH) / (2.0 * abs(c.r[NXR_CAM_VIEW].y) * dist), float(NXR_SL_WIDE));                       // in picture heights
    float3 S = normalize(float3(dir.x, -dir.y, 0.0)), ax = normalize(cross(S, V)), T = cross(V, ax);   // the slice: seen along V, T to the side
    float3 pn = n - ax * dot(n, ax); float ln = max(length(pn), 1e-3), tilt = sign(dot(pn, T)) * acos(clamp(dot(pn, V) / ln, -1.0, 1.0));
    uint mask = 0; float3 light = 0.0;
    for (int side = -1; side <= 1; side += 2) for (int i = 0; i < NXR_SL_TAPS; i++) {
        float s = (float(i) + j) / float(NXR_SL_TAPS); s = s * s * reach + 1.5 * p.out_size.w;
        float2 u = uv + float(side) * s * dir * float2(1.0 / shape, 1.0); if (any(u != saturate(u))) break;
        float3 there = small.sample(sl_near, u).xyz; if (there.z >= SL_SKY) continue;
        float3 Q = sl_pos(u, there.z, c), v = Q - P; float len = length(v); float fade = saturate(2.0 - 2.0 * len / (1.6 * float(NXR_SL_REACH)));
        if (fade <= 0.0) continue;
        float3 b = v - V * (float(NXR_SL_THICK) + 0.02 * dist);
        float a0 = acos(clamp(dot(v, V) / max(len, 1e-4), -1.0, 1.0)), a1 = acos(clamp(dot(b, V) / max(length(b), 1e-4), -1.0, 1.0));
        float2 w = (float(side) * float2(a0, a1) - tilt) / M_PI_F + 0.5; if (side < 0) w = w.yx;
        uint m = sl_sectors(w.x, w.y), fresh = m & ~mask; mask |= m;
        if (fresh) {
            float3 L = v / max(len, 1e-4); float hit = float(popcount(fresh)) / 32.0 * saturate(dot(n, L)) * saturate(dot(sl_open(there.xy), -L) * 2.0);
            if (hit > 0.0) light += min(scene.sample(sl_lin, u, level(0)).xyz, float(NXR_SL_MOST)) * (hit * fade);
        }
    }
    float open = 1.0 - float(popcount(mask)) / 32.0, far = smoothstep(0.55, 1.0, dist / float(NXR_SL_FAR));
    out.write(float4(light * 2.0 * (1.0 - far), mix(open, 1.0, far)), q);
}
// A 4x4 mean over the pattern, of what lies on the same surface
kernel void sl_smooth(texture2d<float, access::write> out [[texture(0)]], texture2d<float, access::read> in [[texture(1)]], texture2d<float, access::read> small [[texture(2)]],
                      constant nst_params& p [[buffer(0)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float3 me = small.read(q).xyz; float m = me.z; float3 n = sl_open(me.xy); if (m >= SL_SKY) { out.write(float4(0.0, 0.0, 0.0, 1.0), q); return; }
    float4 sum = 0.0; float all = 0.0; int2 e = int2(p.out_size.xy) - 1;
    for (int y = -2; y < 2; y++) for (int x = -2; x < 2; x++) {
        int2 r = clamp(int2(q) + int2(x, y), int2(0), e); float3 o = small.read(uint2(r)).xyz;
        float z = o.z, w = saturate(1.6 - abs(z - m) / (0.02 * m + 0.05)) * (0.15 + saturate(dot(n, sl_open(o.xy)))) + 1e-3;
        sum += in.read(uint2(r)) * w; all += w;
    }
    out.write(sum / all, q);
}
fragment float4 sl_add(float4 pos [[position]], texture2d<float> soft [[texture(0)]], texture2d<float> small [[texture(1)]], texture2d<float> depth [[texture(2)]], texture2d<float> colour [[texture(3)]], constant nst_params& p [[buffer(0)]], constant sl_cam& c [[buffer(1)]])
{
    float2 uv = pos.xy * p.out_size.zw; float d = depth.sample(sl_near, uv).x, dist = sl_dist(d, c); if (d >= 0.995) return float4(0.0, 0.0, 0.0, 1.0);
    float2 sz = float2(soft.get_width(), soft.get_height()), g = uv * sz - 0.5, f = fract(g); int2 b = int2(floor(g)), e = int2(sz) - 1; float4 v = 0.0; float all = 0.0;
    for (int i = 0; i < 4; i++) {
        int2 o = int2(i & 1, i >> 1), r = clamp(b + o, int2(0), e); float z = small.read(uint2(r)).z; float2 h = select(1.0 - f, f, o == 1);
        float w = (h.x * h.y + 0.002) / (0.02 + abs(z - dist) / dist); v += soft.read(uint2(r)) * w; all += w;
    }
    v /= all; float shade = mix(1.0, saturate(v.w * 1.15), float(NXR_SL_SHADE)); float3 a = colour.sample(sl_near, uv).xyz;
#if NXR_SL_SHOW == 1
    return float4(float3(shade), 0.0);
#elif NXR_SL_SHOW == 2
    return float4(v.xyz * a * float(NXR_SL_BOUNCE), 0.0);
#endif
    return float4(v.xyz * a * float(NXR_SL_BOUNCE), shade);
}
