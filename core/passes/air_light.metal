// nxr air_light: beams of sunlight in the air, from the game's own sun shadow map. An added pass (docs/added_passes.md).
#include <metal_stdlib>
using namespace metal;
#ifndef NXR_AL_STRENGTH
#define NXR_AL_STRENGTH 5.0    // how strong the beams are
#endif
#ifndef NXR_AL_SHADE
#define NXR_AL_SHADE 5.0       // how much darker the air between them is
#endif
#ifndef NXR_AL_BRIGHT
#define NXR_AL_BRIGHT 1.15     // how bright lit air can get, in the brightness of the game's haze
#endif
#ifndef NXR_AL_COVER
#define NXR_AL_COVER 0.6       // the most a beam hides of what is behind it: a dark trunk stays dark
#endif
#ifndef NXR_AL_AIR
#define NXR_AL_AIR 45.0        // metres of air until most of a beam is seen
#endif
#ifndef NXR_AL_SUN
#define NXR_AL_SUN 0.6         // the colour of lit air: 0 the haze's, 1 the sun's
#endif
#ifndef NXR_AL_GLOW
#define NXR_AL_GLOW 0.0        // lit air is at least this share of the sun's own brightness: for a look with little haze, where the haze's brightness would make grey smoke of a beam
#endif
#ifndef NXR_AL_FAR
#define NXR_AL_FAR 160.0       // how far the beams are followed, in metres
#endif
#ifndef NXR_AL_STEPS
#define NXR_AL_STEPS 14
#endif
#ifndef NXR_AL_BACK
#define NXR_AL_BACK 0.45       // how much of a beam shows with the sun behind the camera: all of it shows looking at the sun
#endif
#ifndef NXR_AL_ASLANT
#define NXR_AL_ASLANT 0.01     // how far off a weight may be when one filtered look stands for four, 0 to always read the four
#endif
#ifndef NXR_AL_SHOW
#define NXR_AL_SHOW 0
#endif
// Where the game keeps its camera (rows of four numbers in the watched block); these are Tears of the Kingdom's
#ifndef NXR_CAM_RANGE
#define NXR_CAM_RANGE 14       // x near, y far: what the distances 0 and 1 mean, in metres
#endif
#ifndef NXR_CAM_VIEW
#define NXR_CAM_VIEW 17        // x and y: half the view's width and height at distance 1
#endif
#ifndef NXR_CAM_SHADOW
#define NXR_CAM_SHADOW 42      // four rows for each of four shadow layers: a view position to its place in the layer
#endif
#ifndef NXR_CAM_ENDS
#define NXR_CAM_ENDS 58        // where each layer ends, in metres
#endif
// The same for its sun, rows of the watched piece
#ifndef NXR_SUN_WAY
#define NXR_SUN_WAY 0          // xyz the way sunlight travels, in view space; w its strength in clear weather
#endif
#ifndef NXR_SUN_LIGHT
#define NXR_SUN_LIGHT 1        // its colour in this weather
#endif
#ifndef NXR_SUN_HAZE
#define NXR_SUN_HAZE 26        // the colour of the haze
#endif
#ifndef NXR_SUN_AIR
#define NXR_SUN_AIR NXR_SUN_LIGHT      // the row whose colour lit air takes: the game's own glow around the sun where it has one, else the sun's light
#endif
#ifndef NXR_SUN_MOON
#define NXR_SUN_MOON 2.0       // a light no stronger than this is the moon's: its beams are faint, and none are drawn on the sky
#endif
#ifndef NXR_AL_NIGHT
#define NXR_AL_NIGHT 0.35      // the strength of beams by moonlight
#endif
// A game with one sun shadow map for the whole view, whose place is in a number block of its own (Super Mario Odyssey)
#ifndef NXR_AL_ONE
#define NXR_AL_ONE 0           // 1: `shadow` is one plain map, the step's last block says where a view position lies in it, and the last block of al_add is the haze alone
#endif
#ifndef NXR_ONE_MAP
#define NXR_ONE_MAP 10         // its four rows in that block
#endif
#ifndef NXR_CAM_SUN
#define NXR_CAM_SUN 21         // the row of the camera with the way to the sun, in view space
#endif
#ifndef NXR_ONE_CLEAR
#define NXR_ONE_CLEAR 0.5, 2.0 // haze darker than the first number is no air to see light in, brighter than the second is
#endif
#ifndef NXR_ONE_ACROSS
#define NXR_ONE_ACROSS 0       // 1: that matrix lies the other way round, its columns are the block's rows (Xenoblade)
#endif
#ifndef NXR_CAM_PROJ
#define NXR_CAM_PROJ -1        // for a game with only a depth buffer: the first row of its projection matrix. NXR_CAM_RANGE and NXR_CAM_VIEW are not used then
#endif
#ifndef NXR_CAM_GL
#define NXR_CAM_GL 0           // 1: that matrix counts depth from -1 to 1, as OpenGL does. Taken for 0 to 1, every distance comes out double
#endif
#ifndef NXR_CAM_ACROSS
#define NXR_CAM_ACROSS 0       // 1: the projection matrix lies the other way round
#endif
#ifndef NXR_UNIT
#define NXR_UNIT 1.0           // metres in one unit of the game's world
#endif
#if NXR_AL_ONE
#define AL_SHADOW depth2d<float>
#define AL_BLOCK , constant al_cam& m [[buffer(2)]]
#define AL_LIT(at, t) al_lit(at, shadow, m)
#define AL_LAST 3
#else
#define AL_SHADOW depth2d_array<float>
#define AL_BLOCK
#define AL_LIT(at, t) al_lit(at, t, shadow, c)
#define AL_LAST 2
#endif
#ifndef NXR_SUN_OPEN
#define NXR_SUN_OPEN -1        // the row of the weather block (the last one a step gets) whose z says how much of the sun comes through, 1 to 0. -1: the weather is told from the sun's colour, which a thunderstorm can leave as it is
#endif
#ifndef NXR_AL_IDLE
#define NXR_AL_IDLE 0          // 1: every kernel gets, as its last block, the one al_add takes the sun and haze from, and does nothing under a sky that shows no beams
#endif
struct nst_params { float4 out_size, in_size; uint frame, prev_ok, pad[2]; };
struct al_cam { float4 r[64]; };
struct al_sun { float4 r[64]; };
// How clear the weather is, 0 to 1. Under 0.01 al_add draws nothing
// The same for the host, which then leaves out every step (core/added_passes.py `idle`): at 0.665 it is 0.009. Change it with al_clear
// idle with NXR_AL_ONE 0: sun[NXR_SUN_LIGHT].xyz <= 0.665*sun[NXR_SUN_WAY].w
#if NXR_AL_ONE
static inline float al_clear(constant al_sun& s) { float3 haze = s.r[NXR_SUN_HAZE].xyz; return smoothstep(NXR_ONE_CLEAR, max(haze.x, max(haze.y, haze.z))); }
#else
static inline float al_most(constant al_sun& s) { return max(s.r[NXR_SUN_LIGHT].x, max(s.r[NXR_SUN_LIGHT].y, s.r[NXR_SUN_LIGHT].z)); }
static inline float al_clear(constant al_sun& s) { return smoothstep(0.65, 0.92, al_most(s) / max(s.r[NXR_SUN_WAY].w, 1e-3)); }      // under cloud and in rain the sun's colour is weaker than the sun
#endif
#if NXR_AL_IDLE
#define AL_SUN(n) , constant al_sun& s [[buffer(n)]]
#define AL_NONE (al_clear(s) < 0.005)
#else
#define AL_SUN(n)
#define AL_NONE false
#endif

#if NXR_CAM_PROJ >= 0
static inline float al_dist(float d, constant al_cam& c) { float4 z = c.r[NXR_CAM_PROJ + 2]; if (NXR_CAM_ACROSS) z.w = c.r[NXR_CAM_PROJ + 3].z; float q = (NXR_CAM_GL ? 2.0 * d - 1.0 : d) + z.z; return abs(q) < 1e-7 ? 1e6 : min(abs(z.w / q), 1e6) * float(NXR_UNIT); }
static inline float3 al_ray(float2 uv, constant al_cam& c) { return float3((uv * 2.0 - 1.0) / float2(abs(c.r[NXR_CAM_PROJ].x), -abs(c.r[NXR_CAM_PROJ + 1].y)), -1.0); }
#else
static inline float al_dist(float d, constant al_cam& c) { return (d * (c.r[NXR_CAM_RANGE].y - c.r[NXR_CAM_RANGE].x) + c.r[NXR_CAM_RANGE].x) * float(NXR_UNIT); }
static inline float3 al_ray(float2 uv, constant al_cam& c) { return float3((uv * 2.0 - 1.0) * float2(abs(c.r[NXR_CAM_VIEW].x), -abs(c.r[NXR_CAM_VIEW].y)), -1.0); }   // times the distance: a view position
#endif

constexpr sampler al_cmp(coord::normalized, address::clamp_to_edge, filter::linear, compare_func::less_equal);
#if NXR_AL_ONE
static inline float al_lit(float3 at, depth2d<float> shadow, constant al_cam& m)
{
    float4 v = float4(at / float(NXR_UNIT), 1.0);
#if NXR_ONE_ACROSS
    v = m.r[NXR_ONE_MAP] * v.x + m.r[NXR_ONE_MAP + 1] * v.y + m.r[NXR_ONE_MAP + 2] * v.z + m.r[NXR_ONE_MAP + 3]; float w = v.w; float3 u = v.xyz / w;
#else
    float w = dot(m.r[NXR_ONE_MAP + 3], v); float3 u = float3(dot(m.r[NXR_ONE_MAP], v), dot(m.r[NXR_ONE_MAP + 1], v), dot(m.r[NXR_ONE_MAP + 2], v)) / w;
#endif
    return w > 0.0 && all(u == saturate(u)) ? shadow.sample_compare(al_cmp, u.xy, u.z, level(0)) : 1.0;
}
#else
static inline float al_lit(float3 at, float t, depth2d_array<float> shadow, constant al_cam& c)
{
    float4 v = float4(at, 1.0); int k = t < c.r[NXR_CAM_ENDS].x ? 0 : t < c.r[NXR_CAM_ENDS].y ? 1 : t < c.r[NXR_CAM_ENDS].z ? 2 : 3, m = NXR_CAM_SHADOW + 4 * k;
    float3 u = float3(dot(c.r[m], v), dot(c.r[m + 1], v), dot(c.r[m + 2], v)) / dot(c.r[m + 3], v);
    return all(u.xy == saturate(u.xy)) ? shadow.sample_compare(al_cmp, u.xy, k, u.z, level(0)) : 1.0;
}
#endif
constant uint al_bayer[16] = {0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5};
constant float al_end[5] = {0.0, 0.05, 0.156, 0.4375, 1.0};      // four stretches of air, as shares of NXR_AL_FAR: to 8, 25, 70 and 160 m

// How much of each stretch of air is lit, up to what stands in it; -1 where a stretch is not seen at all
kernel void al_usual(texture2d<float, access::write> out [[texture(0)]], texture2d<float> depth [[texture(1)]], AL_SHADOW shadow [[texture(2)]],
                     constant nst_params& p [[buffer(0)]], constant al_cam& c [[buffer(1)]] AL_BLOCK AL_SUN(AL_LAST), uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy)) || AL_NONE) return;
    constexpr sampler near(coord::normalized, address::clamp_to_edge, filter::nearest);
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; float dist = al_dist(depth.sample(near, uv).x, c); float3 ray = al_ray(uv, c); float4 v = -1.0;
    float j = (float(al_bayer[(q.y & 3u) * 4u + (q.x & 3u)]) + 0.5) / 16.0;
    for (int k = 0; k < 4; k++) {
        float a = al_end[k] * float(NXR_AL_FAR), b = al_end[k + 1] * float(NXR_AL_FAR), sum = 0.0, n = 0.0;
        for (int i = 0; i < 5; i++) { float t = mix(a, b, (float(i) + j) / 5.0); if (t >= dist) break; sum += AL_LIT(ray * t, t); n += 1.0; }
        if (n > 0.0) v[k] = sum / n;
    }
    out.write(v, q);
}
// Its mean over a wide area. Beams are what differs from it, stretch by stretch: open land gets no veil, a wood gets shade between its beams, and a near leaf has the same
// air before it as the view past it, so no edge comes between the two
kernel void al_around(texture2d<float, access::write> out [[texture(0)]], texture2d<float> in [[texture(1)]], constant nst_params& p [[buffer(0)]] AL_SUN(1), uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy)) || AL_NONE) return;
    // Each look takes a block of 2x2: nearly the mean of the 4x4 pattern above, which would show through as a grid of dots
    // It changes so slowly that a quarter of the size will do: al_march looks it up smoothly
    int2 e = int2(p.in_size.xy) - 1, me = int2((float2(q) + 0.5) * p.in_size.xy * p.out_size.zw); float2 far = float2(0.028, 0.05) * p.in_size.xy; float4 all = 1e-4, sum = 0.5e-4;
    for (int y = -4; y <= 4; y++) for (int x = -4; x <= 4; x++) {
        int2 at = me + int2(round(float2(x, y) * far)); float g = exp(-0.09 * float(x * x + y * y));
        for (int i = 0; i < 4; i++) { float4 v = in.read(uint2(clamp(at + int2(i & 1, i >> 1), int2(0), e))), w = select(float4(0.0), float4(g), v >= 0.0); sum += w * v; all += w; }
    }
    out.write(sum / all, q);
}
// x: how much more light than usual the air before this pixel holds, y: how much less, z: the distance. The two are kept apart, stretch by stretch: a beam before a leaf
// lies over the leaf and over the view past it alike, and shade further back only darkens what is further back
kernel void al_march(texture2d<float, access::write> out [[texture(0)]], texture2d<float> depth [[texture(1)]], AL_SHADOW shadow [[texture(2)]], texture2d<float> around [[texture(3)]],
                     constant nst_params& p [[buffer(0)]], constant al_cam& c [[buffer(1)]] AL_BLOCK AL_SUN(AL_LAST), uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy)) || AL_NONE) return;
    constexpr sampler near(coord::normalized, address::clamp_to_edge, filter::nearest); constexpr sampler lin(coord::normalized, address::clamp_to_edge, filter::linear);
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; float dist = al_dist(depth.sample(near, uv).x, c), end = min(dist, float(NXR_AL_FAR));
    float3 ray = al_ray(uv, c); float j = (float(al_bayer[(q.y & 3u) * 4u + (q.x & 3u)]) + 0.5) / 16.0;
    float4 net = 0.0, usual = around.sample(lin, uv);
    // The share of all air up to a distance t is 1 - exp(-(t / NXR_AL_AIR)^1.5): little near the camera, so what is near stays clear. The steps end at end * b * b, so the power is one number for the pixel times b^3
    float thick = end / float(NXR_AL_AIR), left = 1.0; thick *= sqrt(thick);
    for (int i = 0; i < NXR_AL_STEPS; i++) {
        float a = (float(i) + j) / float(NXR_AL_STEPS), b = float(i + 1) / float(NXR_AL_STEPS), t = end * a * a, rest = exp(-thick * b * b * b), w = left - rest; left = rest;
        int k = 0; while (k < 3 && t > al_end[k + 1] * float(NXR_AL_FAR)) k++;
        net[k] += w * (AL_LIT(ray * t, t) - usual[k]);
    }
    out.write(float4(dot(max(net, 0.0), 1.0), dot(max(-net, 0.0), 1.0), min(dist, 60000.0), 0.0), q);
}
// The 4x4 pattern of the march is 4 pixels wide: a 4x4 mean of what lies at the same distance removes it
kernel void al_smooth(texture2d<float, access::write> out [[texture(0)]], texture2d<float, access::read> in [[texture(1)]], constant nst_params& p [[buffer(0)]] AL_SUN(1), uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy)) || AL_NONE) return;
    float3 m = in.read(q).xyz; float2 sum = 0.0; float all = 0.0; int2 e = int2(p.out_size.xy) - 1;
    for (int y = -2; y < 2; y++) for (int x = -2; x < 2; x++) {
        float3 v = in.read(uint2(clamp(int2(q) + int2(x, y), int2(0), e))).xyz; float w = 1.0 / (1e-3 + abs(min(v.z, 200.0) - min(m.z, 200.0)) / (0.5 + 0.05 * min(m.z, 200.0)) + 0.05);
        sum += v.xy * w; all += w;
    }
    out.write(float4(sum / all, m.z, 0.0), q);
}
fragment float4 al_add(float4 pos [[position]], texture2d<float> air [[texture(0)]], texture2d<float> depth [[texture(1)]],
                       constant nst_params& p [[buffer(0)]], constant al_cam& c [[buffer(1)]], constant al_sun& s [[buffer(2)]]
#if NXR_SUN_OPEN >= 0
                       , constant al_sun& weather [[buffer(3)]]
#endif
                       )
{
#if NXR_AL_ONE
    float3 haze = s.r[NXR_SUN_HAZE].xyz;
#else
    float most = al_most(s);
#endif
    float clear = al_clear(s);
#if NXR_SUN_OPEN >= 0
    clear *= smoothstep(0.35, 0.85, weather.r[NXR_SUN_OPEN].z);
#endif
    if (clear < 0.01) return float4(0.0, 0.0, 0.0, 1.0);
    constexpr sampler near(coord::normalized, address::clamp_to_edge, filter::nearest);
    float2 uv = pos.xy * p.out_size.zw; float dist = al_dist(depth.sample(near, uv).x, c);
#if !NXR_AL_ONE
    bool sky = dist >= 24870.0; float day = smoothstep(float(NXR_SUN_MOON), 1.75 * float(NXR_SUN_MOON), s.r[NXR_SUN_WAY].w);
#if NXR_AL_SHOW == 0
    if (sky && day <= 0.0) return float4(0.0, 0.0, 0.0, 1.0);   // no moonbeams on the sky
#endif
#endif
    // The four small pixels around, those at this pixel's distance first: distances in one look at the corner between them, their sum in one filtered look, or four where an edge runs aslant (see sl_add in soft_light.metal)
    constexpr sampler lin(coord::normalized, address::clamp_to_edge, filter::linear); float near_by = min(dist, 300.0);
    float2 sz = float2(air.get_width(), air.get_height()), g = uv * sz - 0.5, b = floor(g), f = g - b, h = 1.0 - f, v;
    float4 w = (float4(h.x * h.y, f.x * h.y, h.x * f.y, f.x * f.y) + 0.001) / (0.02 + abs(min(air.gather(near, (b + 1.0) / sz, int2(0), component::z).wzxy, 300.0) - near_by) / near_by); w /= dot(w, 1.0);
    if (abs(w.x * w.w - w.y * w.z) < float(NXR_AL_ASLANT)) v = air.sample(lin, (b + 0.5 + float2(w.y + w.w, w.z + w.w)) / sz, level(0)).xy;
    else { int2 r = int2(b), e = int2(sz) - 1; v = 0.0; for (int i = 0; i < 4; i++) v += air.read(uint2(clamp(r + int2(i & 1, i >> 1), int2(0), e))).xy * w[i]; }
#if NXR_AL_ONE
    float3 l = normalize(c.r[NXR_CAM_SUN].xyz);
#else
    float3 l = -normalize(s.r[NXR_SUN_WAY].xyz);
#endif
    float3 look = normalize(al_ray(uv, c)); float to = saturate(0.5 + 0.5 * dot(look, l)); to *= to;
    float phase = float(NXR_AL_BACK) + (1.0 - float(NXR_AL_BACK)) * to * to;
#if NXR_AL_SHOW == 1
    return float4(float3(0.4 + 1.5 * (v.x - v.y)), 0.0);
#endif
#if NXR_AL_ONE
    float3 hue = haze; bool sky = dist >= min(0.995 * al_dist(1.0, c), 20000.0);
#else
    float3 gold = s.r[NXR_SUN_AIR].xyz; float lead = max(gold.x, max(gold.y, gold.z)); gold = lead > 1e-3 ? gold / lead : s.r[NXR_SUN_LIGHT].xyz / max(most, 1e-3);
    float3 haze = s.r[NXR_SUN_HAZE].xyz, hue = mix(haze, gold * max(max(haze.x, max(haze.y, haze.z)), most * float(NXR_AL_GLOW)), float(NXR_AL_SUN));                    // as bright as the game's own haze: dim by moonlight
#endif
    float up = float(NXR_AL_COVER) * (1.0 - exp(-float(NXR_AL_STRENGTH) * 2.0 / float(NXR_AL_COVER) * clear * phase * v.x)), down = float(NXR_AL_SHADE) * clear * phase * v.y;
    // Toward the light's colour, never past it. The sky is brighter than the haze already: a beam may not dim it
#if !NXR_AL_ONE
    float moon = mix(sky ? 0.0 : float(NXR_AL_NIGHT), 1.0, day);
    up *= moon; down *= moon;
#endif
    float cover = sky ? 0.35 : 1.0; if (sky) down *= 0.5;
    return float4(hue * float(NXR_AL_BRIGHT) * up, (1.0 - up * cover) * exp(-down));
}
