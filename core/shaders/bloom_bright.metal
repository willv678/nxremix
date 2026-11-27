// NXRemix module: a soft-knee bright pass for the game's own quarter-size bloom chain.
//
// FE3H's bright pass (key 0a3918e02f132184, smplDownScale4x4Front) keeps colour c * saturate((lum - fThreshold) /
// (fMaxLum - fThreshold)) of the 4x4-downscaled scene, which its downscale already multiplied by the adapted exposure
// (so these are the composite's HDR units). In daylight that is 1.7 to 2.0: almost nothing. This module returns, in
// place of its output rgb, the part of c above NXR_BB_THRESHOLD with a soft knee, capped, times NXR_BB_GAIN. The game's
// blur passes then spread it, and the composite (and post_light's nxr_pl_bloom) read the result as smplBloom.
//
// Contract: c is the bright pass's sample of its source (rgb, HDR units). UI never passes through this chain.
#ifndef NXR_BB_THRESHOLD
#define NXR_BB_THRESHOLD 1.2
#endif
#ifndef NXR_BB_KNEE
#define NXR_BB_KNEE 0.4
#endif
#ifndef NXR_BB_CAP
#define NXR_BB_CAP 4.0              // most a texel may give (luminance after the threshold): the sun disk does not flood
#endif
#ifndef NXR_BB_GAIN
#define NXR_BB_GAIN 1.0
#endif

static inline float3 nxr_bb_bright(float3 c)
{
    c = max(c, float3(0.0));
    float l = dot(c, float3(0.2126, 0.7152, 0.0722));
    const float k = NXR_BB_KNEE;
    float soft = clamp(l - NXR_BB_THRESHOLD + k, 0.0, 2.0 * k);
    soft = soft * soft / (4.0 * k + 1e-5);
    float kept = max(soft, l - NXR_BB_THRESHOLD);
    float cap = kept > NXR_BB_CAP ? NXR_BB_CAP / kept : 1.0;
    float3 o = c * (kept / max(l, 1e-4) * cap * NXR_BB_GAIN);
    return select(o, float3(0.0), isnan(o) || isinf(o));
}
