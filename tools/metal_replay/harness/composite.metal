// Replay harness for the whole pre-UI composite as the Phase 5 sets patch it: GTAO on the scene sample, sun_post
// (haze, sun shafts), post_light (contact shadows, SSR, bloom and window shafts from the bloom chain), AgX.
// Slot 0: HDR scene. 1: scene depth. 4: G-buffer normal + gloss. 5: light-shaft buffer. 6: the game's bloom texture.
fragment float4 replay_fs(ReplayV in [[stage_in]], constant ReplayU& u [[buffer(0)]], texture2d<float> scene [[texture(0)]],
                          depth2d<float> nxr_scene_depth [[texture(1)]], texture2d<float> nxr_gbuf [[texture(4)]],
                          texture2d<float> shaft [[texture(5)]], texture2d<float> bloom [[texture(6)]])
{
    constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::linear);
    float e = u.misc.x;
    float2 uv = in.uv;
    float3 hdr = scene.sample(s, uv, level(0)).xyz * e;
    float ao = nxr_gtao_once(-1.0, nxr_scene_depth, uv);
    hdr = nxr_gtao_shade(hdr, ao);
    float4 sun = nxr_sun_relay_read(shaft);
    if (sun.w < 0.5) sun = u.sun;
    float sky = nxr_pl_sky_frac(nxr_scene_depth, uv);
    hdr = nxr_sun_post(hdr, uv, e, scene, shaft, sun, nxr_scene_depth, sky);
    hdr = nxr_pl_post(hdr, uv, e, scene, bloom, 1.0, sun, nxr_scene_depth, nxr_gbuf, sky);
    return float4(nxr_agx(hdr), 1.0);
}
