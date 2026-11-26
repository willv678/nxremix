// NXRemix grade v1 for FE3H's final composite (fragment shader 1abcf3e67b889673, the pass that
// writes the 1920x1080 RGBA8 target before the UI).
// The composite writes linear light; the frame is sRGB-encoded after it (measured: an offline model
// of v0 in linear space matched the live frame to a median of 0.9 levels; in display space it was
// 11 levels off). So v1 encodes to sRGB, grades there, and decodes back.
// Look: brightness kept (contrast pivot near the scene average), firmer blacks, about 10% more
// contrast, a small saturation lift.
static inline float3 nxr_srgb_enc(float3 x)
{
    x = saturate(x);
    return select(1.055 * pow(x, float3(1.0 / 2.4)) - 0.055, x * 12.92, x <= 0.0031308);
}

static inline float3 nxr_srgb_dec(float3 x)
{
    return select(pow((x + 0.055) / 1.055, float3(2.4)), x / 12.92, x <= 0.04045);
}

static inline float3 nxr_grade(float3 lin)
{
    const float black = 0.012;   // display-space black point
    const float p = 0.38;        // contrast pivot (display space)
    const float k = 1.18;        // contrast strength
    const float sat = 1.10;      // saturation
    float3 d = saturate((nxr_srgb_enc(lin) - black) / (1.0 - black));
    float3 lo = p * pow(d / p, float3(k));
    float3 hi = 1.0 - (1.0 - p) * pow((1.0 - d) / (1.0 - p), float3(k));
    d = select(hi, lo, d < p);
    float l = dot(d, float3(0.2126, 0.7152, 0.0722));
    d = saturate(mix(float3(l), d, sat));
    return nxr_srgb_dec(d);
}

