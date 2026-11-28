// Replay harness for core/shaders/bloom_bright.metal: the bright pass alone (what the game's blur chain is fed).
// Slot 0: the HDR scene. Run it at a quarter of the frame size to match the game's chain.
fragment float4 replay_fs(ReplayV in [[stage_in]], constant ReplayU& u [[buffer(0)]], texture2d<float> scene [[texture(0)]])
{
    constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::linear);
    return float4(nxr_bb_bright(scene.sample(s, in.uv, level(0)).xyz * u.misc.x), 1.0);
}
