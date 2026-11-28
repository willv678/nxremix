// Replay harness for core/shaders/env_pbr_sample.metal (+ agx_hdr): a tiled ground plane seen by the game's pinhole
// camera (run with --geometry ground), drawn the way a patched G-buffer material samples: parallax from the height in
// the replacement normal map's alpha, the albedo / normal / roughness taken again at the moved uv, then a simple sun
// so the relief can be seen. NXR_POM_VIEWPORT must be the target size: define it as float2(REPLAY_W, REPLAY_H).
// Slot 0: albedo. Slot 2: replacement normal (height in alpha). Slot 3: replacement roughness.
// REPLAY_STOCK 1 draws the same surface with the 1x1 stand-ins' result (no replacement maps): the stock cost.
#ifndef REPLAY_STOCK
#define REPLAY_STOCK 0
#endif
fragment float4 replay_fs(ReplayV in [[stage_in]], constant ReplayU& u [[buffer(0)]], texture2d<float> albedo [[texture(0)]],
                          texture2d<float> nxr_normal [[texture(2)]], texture2d<float> nxr_rough [[texture(3)]])
{
    constexpr sampler rep(filter::linear, mip_filter::linear, address::repeat, max_anisotropy(16));
    float2 uv = in.uv, gx = dfdx(uv), gy = dfdy(uv);
    float3 alb; float2 nxy = float2(0.5); float gloss = 0.3;
    if (REPLAY_STOCK) alb = albedo.sample(rep, uv).xyz;
    else
    {
        float4 pom = nxr_env_pom(nxr_normal, uv, in.pos, u.light.xyz);
        float2 puv = nxr_pom_shift(uv, gx, gy, pom);
        alb = albedo.sample(rep, puv, gradient2d(gx, gy)).xyz;
        if (pom.w > 0.0) alb *= pom.z;
        nxy = nxr_env_normal(nxy, nxr_normal, puv, gx, gy);
        gloss = nxr_env_gloss(gloss, nxr_rough, puv, gx, gy);
    }
    // tangent frame of the plane: u along +x, v along +z, normal +y (world); the map's y is up, v grows away from +y
    float2 t = nxy * 2.0 - 1.0;
    float3 n = normalize(float3(t.x, sqrt(saturate(1.0 - dot(t, t))), -t.y));
    float3x3 to_world = transpose(float3x3(u.view[0].xyz, u.view[1].xyz, u.view[2].xyz));
    float3 l = to_world * u.light.xyz;
    float3 v = normalize(float3(0.0, u.ground.y, 0.0) - in.world);
    float ndl = saturate(dot(n, l));
    float r = 1.0 - gloss, a2 = r * r * r * r, ndh = saturate(dot(n, normalize(v + l)));
    float d = ndh * ndh * (a2 - 1.0) + 1.0;
    float3 o = alb * (float3(0.22, 0.26, 0.34) + float3(2.6, 2.4, 2.0) * ndl) + float3(2.6, 2.4, 2.0) * ndl * 0.04 * a2 / (3.14159265 * d * d) * 0.25;
    return float4(nxr_agx(o * u.misc.x), 1.0);
}
