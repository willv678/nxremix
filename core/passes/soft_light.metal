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
#ifndef NXR_SL_KEEP
#define NXR_SL_KEEP 0          // 1: a surface keeps its own darkness: bounced light is held to a share of the light the surface has already, so a bright neighbour lays no pale veil over dark stone. sl_gather then takes the surface colours as its third texture
#endif
#ifndef NXR_SL_LIFT
#define NXR_SL_LIFT 0.5        // with NXR_SL_KEEP: the most the grey part of bounced light adds, in the light that falls on the surface already
#endif
#ifndef NXR_SL_TINT
#define NXR_SL_TINT 1.0        // the same for its coloured part, what is over grey in it: higher than the other keeps hue and drops the veil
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
#ifndef NXR_SL_ASLANT
#define NXR_SL_ASLANT 0.01     // how far off a weight may be when one filtered look stands for four, 0 to always read the four
#endif
#ifndef NXR_SL_SHOW
#define NXR_SL_SHOW 0          // for tuning: 1 the shade, 2 the bounced light, 3 which way surfaces face, 4 distances, 5 on and off by turns, a mark in the corner while on
#endif
#ifndef NXR_SL_SHOWN
#define NXR_SL_SHOWN 1.0       // how bright those are drawn: a game that brightens its picture afterwards turns them white at 1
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
#ifndef NXR_CAM_PROJ
#define NXR_CAM_PROJ -1        // for a game with only a depth buffer: the first row of its projection matrix. NXR_CAM_RANGE and NXR_CAM_VIEW are not used then
#endif
#ifndef NXR_CAM_GL
#define NXR_CAM_GL 0           // 1: that matrix counts depth from -1 to 1, as OpenGL does. Taken for 0 to 1, every distance comes out double
#endif
#ifndef NXR_CAM_ACROSS
#define NXR_CAM_ACROSS 0       // 1: that matrix lies the other way round, its columns are the block's rows (Xenoblade)
#endif
#ifndef NXR_SL_GAMMA
#define NXR_SL_GAMMA 0         // 1: the game's scene is gamma coded and it keeps no surface colours: light and shade scale what is there, in linear light
#endif
#ifndef NXR_SL_DARK
#define NXR_SL_DARK 0.004      // with NXR_SL_GAMMA: a place whose surroundings are darker than this counts as black, not as badly lit
#endif
#ifndef NXR_NORMALS
#define NXR_NORMALS 0          // 0: Tears of the Kingdom's packed view normals. 3: plain ones, 2 * rgb - 1 (Breath of the Wild). 1: world normals folded into two channels, turned into the view by the rows from NXR_CAM_TURN. 2: none kept, taken from the depth's slope
#endif
#ifndef NXR_CAM_TURN
#define NXR_CAM_TURN 0
#endif
#if NXR_SL_KEEP
#define SL_COLOUR , texture2d<float> paint [[texture(3)]]
#else
#define SL_COLOUR
#endif
struct nst_params { float4 out_size, in_size; uint frame, prev_ok, pad[2]; };
struct sl_cam { float4 r[64]; };
constexpr sampler sl_near(coord::normalized, address::clamp_to_edge, filter::nearest);
constexpr sampler sl_lin(coord::normalized, address::clamp_to_edge, filter::linear);
#if NXR_CAM_PROJ >= 0
static inline float sl_dist(float d, constant sl_cam& c) { float4 z = c.r[NXR_CAM_PROJ + 2]; if (NXR_CAM_ACROSS) z.w = c.r[NXR_CAM_PROJ + 3].z; float q = (NXR_CAM_GL ? 2.0 * d - 1.0 : d) + z.z; return abs(q) < 1e-7 ? 1e6 : min(abs(z.w / q), 1e6) * float(NXR_UNIT); }
static inline bool sl_sky(float d, constant sl_cam& c) { return sl_dist(d, c) > 20000.0; }
static inline float2 sl_half(constant sl_cam& c) { return 1.0 / float2(c.r[NXR_CAM_PROJ].x, c.r[NXR_CAM_PROJ + 1].y); }
#else
static inline bool sl_sky(float d, constant sl_cam&) { return d >= 0.995; }
static inline float2 sl_half(constant sl_cam& c) { return c.r[NXR_CAM_VIEW].xy; }
static inline float sl_dist(float d, constant sl_cam& c) { return (d * (c.r[NXR_CAM_RANGE].y - c.r[NXR_CAM_RANGE].x) + c.r[NXR_CAM_RANGE].x) * float(NXR_UNIT); }
#endif
static inline float3 sl_pos(float2 uv, float dist, constant sl_cam& c) { float2 v = abs(sl_half(c)); return float3((uv * 2.0 - 1.0) * float2(v.x, -v.y), -1.0) * dist; }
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
#elif NXR_NORMALS == 2
// Of the two neighbours each way, the one that goes on straight: across an edge the other side is another surface
static inline float3 sl_slope(texture2d<float> depth, float2 uv, float d, constant sl_cam& c)
{
    float2 px = 1.0 / float2(depth.get_width(), depth.get_height()); float3 P = sl_pos(uv, sl_dist(d, c), c), D[2];
    for (int k = 0; k < 2; k++) {
        float2 s = k ? float2(0.0, px.y) : float2(px.x, 0.0); float a = depth.sample(sl_near, uv - s).x, a2 = depth.sample(sl_near, uv - 2.0 * s).x, b = depth.sample(sl_near, uv + s).x, b2 = depth.sample(sl_near, uv + 2.0 * s).x;
        D[k] = abs(2.0 * a - a2 - d) < abs(2.0 * b - b2 - d) ? P - sl_pos(uv - s, sl_dist(a, c), c) : sl_pos(uv + s, sl_dist(b, c), c) - P;
    }
    float3 n = normalize(cross(D[1], D[0]) + float3(0.0, 0.0, 1e-9)); return dot(n, P) > 0.0 ? -n : n;
}
#else   // the size of x and y, their signs in the third channel's lowest bits
static inline float3 sl_normal(float4 g, constant sl_cam&)
{
#if NXR_NORMALS == 3
    return normalize(g.xyz * 2.0 - 1.0 + float3(0.0, 0.0, 1e-5));
#endif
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
    #if NXR_NORMALS == 2
    float3 n = sl_slope(depth, (floor(uv * p.in_size.xy) + 0.5) * p.in_size.zw, d, c);
#else
    float3 n = sl_normal(normals.sample(sl_near, uv), c);
#endif
    out.write(float4(sl_fold(n), sl_sky(d, c) ? 60000.0 : sl_dist(d, c), 0.0), q);
}
static inline uint sl_sectors(float a, float b) { uint i = uint(floor(saturate(a) * 32.0)), n = uint(round(saturate(b - a) * 32.0)); return n ? (0xFFFFFFFFu >> (32u - min(n, 32u))) << min(i, 31u) : 0u; }
#if NXR_SL_KEEP
// Bounced light, held to what the surface has. The light it has is its picture over its colour; what comes on top of that fades out toward a share of it, the grey part sooner than the coloured one
static inline float3 sl_kept(float3 light, float3 now, float3 paint)
{
    const float3 Y = float3(0.2126, 0.7152, 0.0722); float has = dot(now, Y) / max(dot(paint, Y), 0.02);
    float grey = min(light.x, min(light.y, light.z)); float3 hue = light - grey; float all = dot(light, Y) * float(NXR_SL_BOUNCE) + 1e-5;
    return grey * (float(NXR_SL_LIFT) * has / (float(NXR_SL_LIFT) * has + all)) + hue * (float(NXR_SL_TINT) * has / (float(NXR_SL_TINT) * has + all));
}
#endif

kernel void sl_gather(texture2d<float, access::write> out [[texture(0)]], texture2d<float> scene [[texture(1)]], texture2d<float> small [[texture(2)]] SL_COLOUR,
                      constant nst_params& p [[buffer(0)]], constant sl_cam& c [[buffer(1)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; float4 me = small.read(q); float dist = me.z;
    if (dist > float(NXR_SL_FAR)) { out.write(float4(0.0, 0.0, 0.0, 1.0), q); return; }
    float3 n = sl_open(me.xy), P = sl_pos(uv, dist * 0.998, c), V = normalize(-P);
    const uint bayer[16] = {0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5}; uint k = bayer[(q.y & 3u) * 4u + (q.x & 3u)];
    float turn = (float(k) + 0.5) / 16.0 * M_PI_F, j = fract(float(k) * 0.618034 + 0.37);
    float2 dir = float2(cos(turn), sin(turn)); float shape = p.out_size.x * p.out_size.w;
    float reach = min(float(NXR_SL_REACH) / (2.0 * abs(sl_half(c).y) * dist), float(NXR_SL_WIDE));                       // in picture heights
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
#if NXR_SL_GAMMA
            if (hit > 0.0) light += min(pow(max(scene.sample(sl_lin, u, level(0)).xyz, 0.0), 2.2), float(NXR_SL_MOST)) * (hit * fade);
#else
            if (hit > 0.0) light += min(scene.sample(sl_lin, u, level(0)).xyz, float(NXR_SL_MOST)) * (hit * fade);
#endif
        }
    }
    float open = 1.0 - float(popcount(mask)) / 32.0, far = smoothstep(0.55, 1.0, dist / float(NXR_SL_FAR));
    light *= 2.0;
#if NXR_SL_KEEP
    light = sl_kept(light, scene.sample(sl_lin, uv, level(0)).xyz, paint.sample(sl_lin, uv, level(0)).xyz);
#endif
    out.write(float4(light * (1.0 - far), mix(open, 1.0, far)), q);
}
// A 4x4 mean over the pattern, of what lies on the same surface
kernel void sl_smooth(texture2d<float, access::write> out [[texture(0)]], texture2d<float, access::read> in [[texture(1)]], texture2d<float, access::read> small [[texture(2)]],
                      constant nst_params& p [[buffer(0)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float3 me = small.read(q).xyz; float m = me.z; float3 n = sl_open(me.xy); if (m > 1.05 * float(NXR_SL_FAR)) { out.write(float4(0.0, 0.0, 0.0, 1.0), q); return; }
    float4 sum = 0.0; float all = 0.0; int2 e = int2(p.out_size.xy) - 1;
    for (int y = -2; y < 2; y++) for (int x = -2; x < 2; x++) {
        int2 r = clamp(int2(q) + int2(x, y), int2(0), e); float3 o = small.read(uint2(r)).xyz;
        float z = o.z, w = saturate(1.6 - abs(z - m) / (0.02 * m + 0.05)) * (0.15 + saturate(dot(n, sl_open(o.xy)))) + 1e-3;
        sum += in.read(uint2(r)) * w; all += w;
    }
    out.write(sum / all, q);
}
#if NXR_SL_GAMMA
// How bright the picture is around a place, an eighth of the size. A game that keeps no surface colours has them guessed as its picture over this, so a dark corner still takes the light that reaches it
kernel void sl_level(texture2d<float, access::write> out [[texture(0)]], texture2d<float> scene [[texture(1)]], constant nst_params& p [[buffer(0)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float sum = 0.0; for (int y = 0; y < 6; y++) for (int x = 0; x < 6; x++)
        sum += dot(pow(max(scene.sample(sl_lin, (float2(q) + (float2(x, y) - 1.0) / 4.0 + 0.125) * p.out_size.zw, level(0)).xyz, 0.0), 2.2), float3(0.2126, 0.7152, 0.0722));
    out.write(float4(sum / 36.0, 0.0, 0.0, 0.0), q);
}
// Black cloth and stone in the dark look alike up close. The brightness of a wide area tells them apart: beside a lit face the cloth is far below it and stays black
static inline float3 sl_paint(texture2d<float> around, float2 uv, float3 a, float shape)
{
    float m = 0.0;
    for (int i = 0; i < 12; i++) { float t = float(i) * 2.399963; m += around.sample(sl_lin, uv + float2(cos(t) / shape, sin(t)) * (0.03 + 0.018 * float(i))).x; }
    return clamp(a / max(m / 12.0, float(NXR_SL_DARK)) * 0.35, 0.0, 0.6);
}
#endif
fragment float4 sl_add(float4 pos [[position]], texture2d<float> soft [[texture(0)]], texture2d<float> small [[texture(1)]], texture2d<float> depth [[texture(2)]],
#if NXR_SL_GAMMA
                       float4 now [[color(0)]], texture2d<float> around [[texture(3)]],
#else
                       texture2d<float> colour [[texture(3)]],
#endif
                       constant nst_params& p [[buffer(0)]], constant sl_cam& c [[buffer(1)]])
{
    float2 uv = pos.xy * p.out_size.zw; float d = depth.sample(sl_near, uv).x, dist = sl_dist(d, c); if (sl_sky(d, c)) return float4(0.0, 0.0, 0.0, 1.0);
#if NXR_SL_SHOW == 0
    if (dist > 1.05 * float(NXR_SL_FAR)) return float4(0.0, 0.0, 0.0, 1.0);   // the effect has faded out before: nothing to look up
#endif
    // The four small pixels around, those at this pixel's distance first. Their distances come in one look at the corner between them. One filtered look then gives their sum: its place says how the weight
    // lies across and down, and only where that does not say it all (an edge that runs aslant) are the four read one by one. `aslant` is how far off a weight would be
    float2 sz = float2(soft.get_width(), soft.get_height()), g = uv * sz - 0.5, b = floor(g), f = g - b, k = 1.0 - f; float4 v;
    float4 w = (float4(k.x * k.y, f.x * k.y, k.x * f.y, f.x * f.y) + 0.002) / (0.02 + abs(small.gather(sl_near, (b + 1.0) / sz, int2(0), component::z).wzxy - dist) / dist); w /= dot(w, 1.0);
    float aslant = abs(w.x * w.w - w.y * w.z);
    if (aslant < float(NXR_SL_ASLANT)) v = soft.sample(sl_lin, (b + 0.5 + float2(w.y + w.w, w.z + w.w)) / sz, level(0));
    else { int2 r = int2(b), e = int2(sz) - 1; v = 0.0; for (int i = 0; i < 4; i++) v += soft.read(uint2(clamp(r + int2(i & 1, i >> 1), int2(0), e))) * w[i]; }
    float shade = mix(1.0, saturate(v.w * 1.15), float(NXR_SL_SHADE));
#if NXR_SL_GAMMA
    float3 a = pow(max(now.xyz, 0.0), 2.2), paint = sl_paint(around, uv, a, p.out_size.x * p.out_size.w);
#else
    float3 a = colour.sample(sl_near, uv).xyz;
#endif
#if NXR_SL_SHOW == 5
    if ((p.frame & 7u) < 4u) return float4(0.0, 0.0, 0.0, 1.0);
    if (max(pos.x, pos.y) < 24.0) return float4(1.0, 0.0, 1.0, 0.0);
#elif NXR_SL_SHOW == 1
    return float4(float3(shade) * float(NXR_SL_SHOWN), 0.0);
#elif NXR_SL_SHOW == 2
#if NXR_SL_GAMMA
    return float4(pow(v.xyz * paint * float(NXR_SL_BOUNCE), 1.0 / 2.2), 0.0);
#else
    return float4(v.xyz * a * float(NXR_SL_BOUNCE), 0.0);
#endif
#elif NXR_SL_SHOW == 3
    return float4(sl_open(small.sample(sl_near, uv).xy) * 0.5 + 0.5, 0.0) * float(NXR_SL_SHOWN);
#elif NXR_SL_SHOW == 4   // the distance: a band a metre, lighter further away
    return float4(fract(dist), saturate(dist / 20.0), saturate(dist / 200.0), 0.0) * float(NXR_SL_SHOWN);
#endif
#if NXR_SL_GAMMA
    return float4(pow(a * shade + v.xyz * paint * float(NXR_SL_BOUNCE), 1.0 / 2.2), 0.0);
#endif
    return float4(v.xyz * a * float(NXR_SL_BOUNCE), shade);
}
