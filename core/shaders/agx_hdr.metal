// NXRemix module: AgX tonemap for a game's pre-UI composite pass.
//
// Replaces a filmic (Hable / Uncharted 2) curve, which lifts blacks and desaturates midtones (the
// "milky grey haze"), with AgX: a log-encoded sigmoid in a rotated primaries space that keeps
// blacks at black and rolls bright saturated colours off toward white without hue skew.
//
// Contract: input is scene-linear HDR colour, exactly what the game fed its own curve. Output is
// linear display light in 0..NXR_AGX_PEAK (the game sRGB-encodes later). The module is injected in
// the composite shader only, ahead of every UI pass, so UI pixels never go through it.
//
// AgX matrices and the sigmoid polynomial: Troy Sobotka's AgX, in Benjamin Wrensch's minimal
// formulation (MIT).
//
// Tunables (the patcher writes #defines ahead of this text; these are the defaults):
#ifndef NXR_AGX_EXPOSURE
#define NXR_AGX_EXPOSURE 0.53      // scale on the HDR input; 0.53 keeps 18% grey where a Hable curve with white point 11.2 puts it (core/shaders/reference.py solve_exposure)
#endif
#ifndef NXR_AGX_SLOPE
#define NXR_AGX_SLOPE 1.0          // ASC CDL slope of the look, applied in AgX log space
#endif
#ifndef NXR_AGX_POWER
#define NXR_AGX_POWER 1.10         // ASC CDL power: above 1 deepens shadows and midtone contrast
#endif
#ifndef NXR_AGX_SATURATION
#define NXR_AGX_SATURATION 1.15    // look saturation
#endif
#ifndef NXR_AGX_PEAK
#define NXR_AGX_PEAK 1.0           // output scale: 1.0 for an SDR target, above 1 for an EDR target
#endif
#ifndef NXR_AGX_MIX
#define NXR_AGX_MIX 1.0            // 0 = the game's own curve, 1 = AgX
#endif

static inline float3 nxr_agx_sigmoid(float3 x)
{
    float3 x2 = x * x;
    float3 x4 = x2 * x2;
    return 15.5 * x4 * x2 - 40.14 * x4 * x + 31.96 * x4 - 6.868 * x2 * x + 0.4298 * x2 + 0.1191 * x - 0.00232;
}

// Scene-linear HDR → linear display light.
static inline float3 nxr_agx(float3 hdr)
{
    const float3x3 to_agx = float3x3(float3(0.842479062253094, 0.0423282422610123, 0.0423756549057051),
                                     float3(0.0784335999999992, 0.878468636469772, 0.0784336),
                                     float3(0.0792237451477643, 0.0791661274605434, 0.879142973793104));
    const float3x3 from_agx = float3x3(float3(1.19687900512017, -0.0528968517574562, -0.0529716355144438),
                                       float3(-0.0980208811401368, 1.15190312990417, -0.0980434501171241),
                                       float3(-0.0990297440797205, -0.0989611768448433, 1.15107367264116));
    const float min_ev = -12.47393;
    const float max_ev = 4.026069;
    float3 v = to_agx * max(hdr * NXR_AGX_EXPOSURE, float3(0.0));
    v = clamp(log2(max(v, float3(1e-10))), min_ev, max_ev);
    v = nxr_agx_sigmoid((v - min_ev) / (max_ev - min_ev));
    // look: slope and power, then saturation around luma
    v = pow(max(v * NXR_AGX_SLOPE, float3(0.0)), float3(NXR_AGX_POWER));
    float l = dot(v, float3(0.2126, 0.7152, 0.0722));
    v = l + NXR_AGX_SATURATION * (v - l);
    v = from_agx * v;
    return pow(saturate(v), float3(2.2)) * NXR_AGX_PEAK;
}

// For a composite that computes `curve(hdr) * white` (Hable with a white-point scale): returns the
// value to put in place of curve(hdr), so the game's later `* white` yields the AgX result.
// stock is the game's own curve(hdr); with NXR_AGX_MIX 0 it is returned unchanged.
static inline float3 nxr_agx_for_curve(float3 hdr, float3 stock, float white)
{
    if (NXR_AGX_MIX <= 0.0) return stock;
    float w = abs(white) > 1e-6 ? white : 1.0;
    return mix(stock, nxr_agx(hdr) / w, float(NXR_AGX_MIX));
}
