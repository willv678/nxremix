// NXRemix module: sky sheen on a character's dark cloth, for the showcase look.
//
// Black and navy cloth reflects almost nothing diffusely, so in the game's ramp shading a coat is one black shape. Real cloth has a
// soft sheen: it catches the sky on faces that look up and on folds seen at a flat angle. That is added here, to dark pixels only:
// skin, white cloth and metal are too bright to take any, and brown or red ones keep their hue.
// Contract: as char_backlit_rim.metal's nxr_blr_rim (call it before that, so that the rim lies on top).
#ifndef NXR_CLOTH_STRENGTH
#define NXR_CLOTH_STRENGTH 0.050
#endif
#ifndef NXR_CLOTH_SKY
#define NXR_CLOTH_SKY float3(0.62, 0.98, 1.90)
#endif
#ifndef NXR_CLOTH_DARK
#define NXR_CLOTH_DARK float2(0.015, 0.10)         // the lit colour's luminance from all of the sheen to none
#endif
static inline float3 nxr_cloth_sheen(float3 lit, float3 n, float3 to_eye, float3 sun_col)
{
    float nl = length(n), vl = length(to_eye);
    if (!(nl > 1e-6) || !(vl > 1e-6) || !all(isfinite(lit))) return lit;
    const float3 w = float3(0.2126, 0.7152, 0.0722);
    float3 c = max(lit, float3(0.0));
    float y = dot(c, w), dark = 1.0 - smoothstep(NXR_CLOTH_DARK.x, NXR_CLOTH_DARK.y, y);
    if (dark <= 0.0) return lit;
    n /= nl;
    float nv = saturate(dot(n, to_eye / vl)), graze = 1.0 - nv;
    float up = saturate(n.y * 0.5 + 0.5), day = smoothstep(0.04, 0.30, dot(max(sun_col, float3(0.0)), w));
    float shape = (0.12 + 0.88 * up * up) * (0.22 + 0.78 * graze * sqrt(graze));
    float top = max3(c.x, c.y, c.z);
    float3 own = top > 1e-5 ? c / top : float3(1.0);
    float3 hue = mix(float3(1.0), own / max(dot(own, w), 0.2), 0.45);
    return lit + NXR_CLOTH_SKY * hue * (float(NXR_CLOTH_STRENGTH) * dark * shape * mix(0.35, 1.0, day));
}
