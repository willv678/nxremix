// Replay harness for core/shaders/sun_post.metal (+ agx_hdr): sun bloom, sun shafts and haze on the composite's HDR.
// Slot 0: HDR scene. Slot 1: scene depth. Slot 5: the game's light-shaft buffer (sun relayed in its alpha; when it
// carries none, the replayer's --sun is used).
fragment float4 replay_fs(ReplayV in [[stage_in]], constant ReplayU& u [[buffer(0)]], texture2d<float> scene [[texture(0)]],
                          depth2d<float> nxr_scene_depth [[texture(1)]], texture2d<float> shaft [[texture(5)]])
{
    constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::linear);
    float e = u.misc.x;
    float3 hdr = scene.sample(s, in.uv, level(0)).xyz * e;
    float4 sun = nxr_sun_relay_read(shaft);
    if (sun.w < 0.5) sun = u.sun;
    return float4(nxr_agx(nxr_sun_post(hdr, in.uv, e, scene, shaft, sun, nxr_scene_depth)), 1.0);
}
