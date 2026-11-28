// Replay harness for core/shaders/agx_hdr.metal: the scene's HDR colour through AgX.
// Slot 0: the HDR scene (linear). Output: linear display light (the replayer sRGB-encodes it for the PNG).
fragment float4 replay_fs(ReplayV in [[stage_in]], constant ReplayU& u [[buffer(0)]], texture2d<float> scene [[texture(0)]])
{
    constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::linear);
    float3 hdr = scene.sample(s, in.uv, level(0)).xyz * u.misc.x;
    return float4(nxr_agx(hdr), 1.0);
}
