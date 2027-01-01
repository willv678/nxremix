// NXRemix module: AgX with its shadows kept honest, for a game's pre-UI composite. Takes agx_hdr.metal's place (same entry
// point, nxr_agx_for_curve), for a look that is rich without going black or red in the shade.
//
// Why. A look on AgX works on each channel's log value: a power of 1.25 and a saturation of 1.15 pull the smallest channel down
// fastest, so a brown of 1 : 0.66 : 0.42 in the scene leaves as 1 : 0.41 : 0.14 three stops under middle grey, and as pure red
// below that: warm stone turns blood-red in the shade, and dark cloth and wood turn black. Here:
//   1. brightness is AgX's with nearly the same look, so middle greys and highlights stay where they were; the deep shade alone
//      is opened, by up to NXR_RT_OPEN stops around NXR_RT_OPEN_AT, never more than the curve can take without folding over;
//   2. that is a multiplication and ends towards black: black stays black, so there is no grey veil;
//   3. colour comes from the scene's own channel ratios, made richer by one and the same power at every brightness
//      (NXR_RT_RICH; less for what is strong already), so a stone has one hue in sun and shade; AgX's own colour takes over in
//      bright parts, where it has to fade towards white (NXR_RT_KEEP);
//   4. a slightly cool shade against warm light (NXR_RT_COOL). Neutral at middle grey and above.
//
// Contract: as agx_hdr.metal: scene-linear HDR in, linear display light 0..NXR_AGX_PEAK out; UI never passes through.
#ifndef NXR_AGX_EXPOSURE
#define NXR_AGX_EXPOSURE 0.78
#endif
#ifndef NXR_RT_SLOPE
#define NXR_RT_SLOPE 1.11
#endif
#ifndef NXR_RT_POWER
#define NXR_RT_POWER 1.20
#endif
#ifndef NXR_AGX_SATURATION
#define NXR_AGX_SATURATION 1.15
#endif
#ifndef NXR_RT_OPEN
#define NXR_RT_OPEN 0.75          // stops the deep shade opens
#endif
#ifndef NXR_RT_OPEN_AT
#define NXR_RT_OPEN_AT float2(-4.2, 3.4)  // scene stops from middle grey: where it opens most, and how far to either side it reaches
#endif
#ifndef NXR_RT_RICH
#define NXR_RT_RICH float2(1.34, 1.12)  // power on the channel ratios: for greyish colours, for strong ones
#endif
#ifndef NXR_RT_KEEP
#define NXR_RT_KEEP float2(0.22, 0.75)  // display light from the scene's own colour (below x) to AgX's (above y)
#endif
#ifndef NXR_RT_COOL
#define NXR_RT_COOL float3(0.95, 1.0, 1.09)
#endif
#ifndef NXR_AGX_PEAK
#define NXR_AGX_PEAK 1.0
#endif

static inline float3 nxr_agx_sigmoid(float3 x)
{
    float3 x2 = x * x;
    float3 x4 = x2 * x2;
    return 15.5 * x4 * x2 - 40.14 * x4 * x + 31.96 * x4 - 6.868 * x2 * x + 0.4298 * x2 + 0.1191 * x - 0.00232;
}

static inline float nxr_rt_luma(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }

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
    float3 scene = max(hdr, float3(0.0));
    float3 v = to_agx * (scene * NXR_AGX_EXPOSURE);
    v = clamp(log2(max(v, float3(1e-10))), min_ev, max_ev);
    v = nxr_agx_sigmoid((v - min_ev) / (max_ev - min_ev));
    v = pow(max(v * NXR_RT_SLOPE, float3(0.0)), float3(NXR_RT_POWER));
    float l = nxr_rt_luma(v);
    v = from_agx * (l + NXR_AGX_SATURATION * (v - l));
    float3 agx = pow(saturate(v), float3(2.2));
    float y = nxr_rt_luma(agx);
    // open the deep shade
    float lum = max(nxr_rt_luma(scene), 1e-7);
    float at = (log2(lum * NXR_AGX_EXPOSURE * (1.0 / 0.14)) - NXR_RT_OPEN_AT.x) * (1.0 / NXR_RT_OPEN_AT.y);
    float open = max(1.0 - at * at, 0.0);
    y *= exp2(NXR_RT_OPEN * open * open);
    // the scene's own ratios at that brightness
    float top = max3(scene.x, scene.y, scene.z), low = min3(scene.x, scene.y, scene.z);
    float3 own = pow(max(scene / max(top, 1e-7), float3(1e-4)), float3(mix(NXR_RT_RICH.x, NXR_RT_RICH.y, (top - low) / max(top, 1e-7))));
    own *= mix(NXR_RT_COOL, float3(1.0), smoothstep(0.0, 0.18, y));
    own *= y / nxr_rt_luma(own);
    float3 c = mix(own, agx, smoothstep(NXR_RT_KEEP.x, NXR_RT_KEEP.y, y));
    return saturate(c) * NXR_AGX_PEAK;
}

// As agx_hdr.metal's: the value to put in place of curve(hdr) in a composite that computes curve(hdr) * white.
static inline float3 nxr_agx_for_curve(float3 hdr, float3 stock, float white)
{
    float w = abs(white) > 1e-6 ? white : 1.0;
    float3 o = nxr_agx(hdr) / w;
    return select(o, stock, isnan(o) || isinf(o));
}
