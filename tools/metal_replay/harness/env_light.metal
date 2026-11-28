// Replay harness for core/shaders/env_light.metal (+ agx_hdr): a stand-in deferred sun pass around the module.
// The game's own lighting shader is not here: this one lights a G-buffer with one sun, one fill and a flat ambient,
// with the module's gains where the patcher puts them, and adds the module's GGX sun specular.
// Slot 0: G-buffer albedo, shadow factor in alpha. 1: scene depth. 4: world normal (octahedral xy) + gloss (z).
static inline float3 replay_oct(float2 e)
{
    float2 f = e * 2.0 - 1.0;
    float3 n = float3(f.x, f.y, 1.0 - abs(f.x) - abs(f.y));
    if (n.z < 0.0) n.xy = (1.0 - abs(n.yx)) * select(float2(-1.0), float2(1.0), n.xy >= 0.0);
    return normalize(n);
}
fragment float4 replay_fs(ReplayV in [[stage_in]], constant ReplayU& u [[buffer(0)]], texture2d<float> galbedo [[texture(0)]],
                          depth2d<float> depth [[texture(1)]], texture2d<float> gbuf [[texture(4)]])
{
    constexpr sampler pt(coord::normalized, address::clamp_to_edge, filter::nearest);
    float4 a = galbedo.sample(pt, in.uv, level(0));
    float4 g = gbuf.sample(pt, in.uv, level(0));
    if (depth.sample(pt, in.uv, level(0)) <= 0.0) return float4(nxr_agx(float3(0.9, 1.0, 1.25) * u.misc.x), 1.0);     // sky
    float3x3 to_world = transpose(float3x3(u.view[0].xyz, u.view[1].xyz, u.view[2].xyz));
    float2 ndc = float2(in.uv.x * 2.0 - 1.0, 1.0 - in.uv.y * 2.0);
    float3 v = to_world * normalize(-float3(ndc.x * u.ground.z * u.cam.w, ndc.y * u.ground.z, -1.0));
    float3 l = to_world * u.light.xyz;
    float3 n = replay_oct(g.xy);
    float ndl = saturate(dot(n, l));
    float vis = nxr_light_shadow_all(a.w);
    float3 sun = float3(2.2, 2.0, 1.6) * NXR_SUN_K;
    float3 fill = float3(0.10) * NXR_FILL_K * saturate(dot(n, normalize(float3(-0.5, 0.4, 0.7))));
    float3 amb = float3(0.22, 0.26, 0.34) * (0.6 + 0.4 * n.y) * NXR_AMB_K * NXR_LPV_GAIN;
    float3 o = a.xyz * (sun * ndl * vis + fill + amb);
    o += nxr_ggx_sun(n, v, l, ndl, g.z, a.xyz, 0.0, sun, vis);
    return float4(nxr_agx(o * u.misc.x), 1.0);
}
