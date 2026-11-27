// NXRemix module: wider, warmer bloom from the game's own bloom texture, in the pre-UI composite.
//
// The composite adds `bloom * strength` to the HDR scene before the tonemap. This module returns a
// replacement for the game's bloom sample: the sample itself times NXR_BLOOM_GAIN, plus a soft
// halo of two 8-tap rings (NXR_BLOOM_RADIUS and twice that, in bloom-texture texels) times
// NXR_BLOOM_WIDE, tinted by NXR_BLOOM_TINT (luminance-neutral). The game's own strength still
// multiplies the result, so where the game switches bloom off this adds nothing.
//
// Contract: inject right after the composite's sample of its bloom texture (FE3H: smplBloom), with
// the same texture, sampler and uv. UI is drawn after the composite, so UI pixels never see it.
#ifndef NXR_BLOOM_GAIN
#define NXR_BLOOM_GAIN 1.10
#endif
#ifndef NXR_BLOOM_WIDE
#define NXR_BLOOM_WIDE 0.45
#endif
#ifndef NXR_BLOOM_RADIUS
#define NXR_BLOOM_RADIUS 5.0
#endif
#ifndef NXR_BLOOM_TINT
#define NXR_BLOOM_TINT float3(1.07, 1.00, 0.86)
#endif

static inline float3 nxr_bloom_warm(float3 b, texture2d<float> t, sampler s, float2 uv)
{
    float2 px = float(NXR_BLOOM_RADIUS) / float2(max(t.get_width(), 1u), max(t.get_height(), 1u));
    float3 wide = float3(0.0);
    for (int i = 0; i < 8; ++i)
    {
        float a = (float(i) + 0.5) * 0.78539816;
        float2 d = float2(cos(a), sin(a)) * px;
        wide += t.sample(s, uv + d).xyz * 0.65 + t.sample(s, uv + d * 2.1).xyz * 0.35;
    }
    wide *= 1.0 / 8.0;
    float3 tint = NXR_BLOOM_TINT / dot(NXR_BLOOM_TINT, float3(0.2126, 0.7152, 0.0722));
    return (max(b, float3(0.0)) * float(NXR_BLOOM_GAIN) + wide * float(NXR_BLOOM_WIDE)) * tint;
}
