// NXRemix grade v0 for FE3H's final composite (fragment shader 1abcf3e67b889673, pass that
// writes the 1920x1080 RGBA8 target before the UI). Input and output are display-encoded 0..1.
// Deliberately modest: firmer blacks, a gentle S-curve, a small saturation lift.
static inline float3 nxr_grade(float3 c)
{
    c = saturate(c);
    // Lower the black floor a little: the stock image never gets very dark.
    const float black = 0.025;
    c = saturate((c - black) / (1.0 - black));
    // Gentle S-curve around mid grey (30% toward smoothstep).
    float3 s = c * c * (3.0 - 2.0 * c);
    c = mix(c, s, 0.30);
    // Small saturation lift around Rec. 709 luma.
    float l = dot(c, float3(0.2126, 0.7152, 0.0722));
    return saturate(mix(float3(l), c, 1.12));
}

