// Replay harness for core/shaders/gtao.metal (+ agx_hdr): the composite's scene sample times GTAO, then AgX.
// Slot 0: HDR scene. Slot 1: scene depth (reversed, depth2d). REPLAY_AO_ONLY 1 shows the visibility alone.
#ifndef REPLAY_AO_ONLY
#define REPLAY_AO_ONLY 0
#endif
fragment float4 replay_fs(ReplayV in [[stage_in]], constant ReplayU& u [[buffer(0)]], texture2d<float> scene [[texture(0)]],
                          depth2d<float> nxr_scene_depth [[texture(1)]])
{
    constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::linear);
    float3 hdr = scene.sample(s, in.uv, level(0)).xyz * u.misc.x;
    float ao = nxr_gtao_once(-1.0, nxr_scene_depth, in.uv);          // top level: quad mode shares work across the 2x2 quad
    if (REPLAY_AO_ONLY) return float4(float3(ao * ao), 1.0);
    return float4(nxr_agx(nxr_gtao_shade(hdr, ao)), 1.0);
}
