// nxr far_light: what stands far away comes out of the haze a little: mountains get their shape back, and islands in the sky can be seen. An added pass (docs/added_passes.md).
// Games mix the haze in while they light a surface, so there is no clear picture to go back to. Far surfaces are lit again, simply, from their own colour and normal.
#include <metal_stdlib>
using namespace metal;
#ifndef NXR_FL_CLEAR
#define NXR_FL_CLEAR 0.45      // how much of the haze goes, far away: 0 none, 1 all of it
#endif
#ifndef NXR_FL_NEAR
#define NXR_FL_NEAR 200.0      // from here on, in metres
#endif
#ifndef NXR_FL_FULL
#define NXR_FL_FULL 2000.0     // all of it from here on
#endif
#ifndef NXR_FL_SKYLIGHT
#define NXR_FL_SKYLIGHT 0.8    // light from the sky, in the brightness of the haze
#endif
#ifndef NXR_FL_SHADE
#define NXR_FL_SHADE 0.6       // a slope this bright, in the brightness of the haze, is taken to lie in the shade; one as bright as the haze in the sun
#endif
#ifndef NXR_FL_SHOW
#define NXR_FL_SHOW 0
#endif
#ifndef NXR_FL_CLOUDY
#define NXR_FL_CLOUDY 0.35     // how much of all this is left under a thick sky: rain and storm keep their haze
#endif
#ifndef NXR_CAM_RANGE
#define NXR_CAM_RANGE 14       // the row of the camera block with near and far
#endif
#ifndef NXR_SUN_WAY
#define NXR_SUN_WAY 0
#endif
#ifndef NXR_SUN_LIGHT
#define NXR_SUN_LIGHT 1
#endif
#ifndef NXR_SUN_HAZE
#define NXR_SUN_HAZE 26
#endif
struct nst_params { float4 out_size, in_size; uint frame, prev_ok, pad[2]; };
struct fl_block { float4 r[64]; };
static inline float3 fl_normal(float4 g)      // the game's packed normal: see soft_light.metal
{
    uint b = uint(g.z * 255.0 + 0.5); float l = saturate(dot(g.xy, g.xy)); float2 e = g.xy * (2.0 * sqrt(1.0 - l));
    return normalize(float3(b & 2u ? e.x : -e.x, b & 1u ? e.y : -e.y, 1.0 - 2.0 * l) + float3(0.0, 0.0, 1e-5));
}
// The lit picture at half size, to know what glows by itself
kernel void fl_keep(texture2d<float, access::write> out [[texture(0)]], texture2d<float> in [[texture(1)]], constant nst_params& p [[buffer(0)]], uint2 q [[thread_position_in_grid]])
{
    constexpr sampler lin(coord::normalized, address::clamp_to_edge, filter::linear);
    if (all(q < uint2(p.out_size.xy))) out.write(in.sample(lin, (float2(q) + 0.5) * p.out_size.zw), q);
}
fragment float4 fl_add(float4 pos [[position]], texture2d<float> depth [[texture(0)]], texture2d<float> colour [[texture(1)]], texture2d<float> normals [[texture(2)]], texture2d<float> kept [[texture(3)]],
                       constant nst_params& p [[buffer(0)]], constant fl_block& c [[buffer(1)]], constant fl_block& s [[buffer(2)]])
{
    constexpr sampler near(coord::normalized, address::clamp_to_edge, filter::nearest);
    float2 uv = pos.xy * p.out_size.zw; float d = depth.sample(near, uv).x; if (d >= 0.995) return float4(0.0, 0.0, 0.0, 1.0);
    float dist = d * (c.r[NXR_CAM_RANGE].y - c.r[NXR_CAM_RANGE].x) + c.r[NXR_CAM_RANGE].x;
    float w = float(NXR_FL_CLEAR) * smoothstep(log(float(NXR_FL_NEAR)), log(float(NXR_FL_FULL)), log(max(dist, 1.0))); if (w <= 0.0) return float4(0.0, 0.0, 0.0, 1.0);
    float most = max(s.r[NXR_SUN_LIGHT].x, max(s.r[NXR_SUN_LIGHT].y, s.r[NXR_SUN_LIGHT].z));       // under cloud and in rain the sun's colour is weaker than the sun
    w *= mix(float(NXR_FL_CLOUDY), 1.0, smoothstep(0.45, 0.85, most / max(s.r[NXR_SUN_WAY].w, 1e-3)));
    // Far normals are noisy: a mean of four
    float3 n = 0.0, sun = -normalize(s.r[NXR_SUN_WAY].xyz);
    for (int i = 0; i < 4; i++) n += fl_normal(normals.sample(near, uv + (float2(i & 1, i >> 1) * 3.0 - 1.5) * p.out_size.zw));
    n = normalize(n + float3(0.0, 0.0, 1e-5));
    // What glows by itself (red gloom, lava) is redder than the haze before it, and this light knows nothing of it: it stays as it was
    constexpr sampler lin(coord::normalized, address::clamp_to_edge, filter::linear);
    float3 was = kept.sample(lin, uv).xyz, haze = s.r[NXR_SUN_HAZE].xyz;
    float red = was.x / max(max(was.y, was.z), 1e-4) / max(haze.x / max(max(haze.y, haze.z), 1e-4), 1e-3);
    w *= 1.0 - smoothstep(1.05, 1.35, red);
    // No shadow map reaches this far. The game's own picture tells the slopes in the sun from those in the shade: seen through haze, shade is darker than the haze itself
    float seen = smoothstep(float(NXR_FL_SHADE), 1.0, dot(was, float3(0.2126, 0.7152, 0.0722)) / max(dot(haze, float3(0.2126, 0.7152, 0.0722)), 1e-4));
    float3 light = s.r[NXR_SUN_LIGHT].xyz * (saturate(dot(n, sun)) / M_PI_F) * seen + haze * float(NXR_FL_SKYLIGHT);
#if NXR_FL_SHOW == 1
    return float4(float3(seen), 0.0);
#endif
    return float4(colour.sample(near, uv).xyz * light * w, 1.0 - w);
}
