// NXRemix module: tree leaves in the G-buffer, for the showcase look.
//
// A tree's leaves were darkened four times: a dark picture, a baked darkness in the occlusion channel, a baked one in the sun's
// channel, and then the shadow map and ambient occlusion on top. From above they were black shapes. Here the two baked terms keep only
// part of their say (the live shadow and occlusion stay whole), the picture gets the brightness of a leaf, and the gloss says "leaf" to
// the lighting pass (showcase_light.metal), which lets light through it.
#ifndef NXR_LEAF_GAIN
#define NXR_LEAF_GAIN 2.1
#endif
#ifndef NXR_LEAF_TINT
#define NXR_LEAF_TINT float3(1.00, 1.10, 0.75)
#endif
#ifndef NXR_LEAF_BAKED
#define NXR_LEAF_BAKED float2(0.45, 0.35)          // share of the baked darkness kept: sky light, sun
#endif
#define NXR_LEAF_TAG (2.0 / 255.0)

// Lifts dark leaves most, so a light leaf or a flower does not burn out.
static inline float3 nxr_leaf_color(float3 a)
{
    float top = max3(a.x, a.y, a.z);
    float leaf = smoothstep(-0.05, 0.10, (a.y - a.z) / max(top, 1e-4));
    float3 o = a * NXR_LEAF_GAIN / (1.0 + (NXR_LEAF_GAIN - 1.0) * saturate(top * 1.6));
    return saturate(mix(a, o * NXR_LEAF_TINT, leaf));
}

static inline float nxr_leaf_open(float baked, float keep) { return max(baked, mix(1.0, saturate(baked), keep)); }
static inline float nxr_leaf_tag(float gloss) { return gloss < 0.012 ? float(NXR_LEAF_TAG) : gloss; }
