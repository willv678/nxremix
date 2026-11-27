// NXRemix module: replacement tangent-space normal and roughness for environment materials.
//
// A G-buffer material shader samples its own normal map and specular/gloss map. When the host has
// bound replacement maps for the draw's albedo texture (nxnative DM_TEX_OVERRIDE_DIR:
// `{hash}_normal.ktx2` in fragment texture slot 2, `{hash}_rough.ktx2` in slot 3), these functions
// return the replacement in the game's own encoding, so the shader's existing tangent-frame
// transform and G-buffer packing run unchanged. A draw without replacement maps gets the host's
// 1x1 stand-ins in those slots, and the functions return the game's value untouched: it renders
// exactly as stock.
//
// Contract (nxnative docs/nxremix_hooks_proposal.md):
// * Entry-point declarations: `texture2d<float> nxr_normal [[texture(2)]]`,
//   `texture2d<float> nxr_rough [[texture(3)]]`. The slots always hold a texture; a real map is
//   told from the stand-in by get_width() > 1. The shader must only run on a host started with
//   one of the hook switches (that is what makes slots 1 to 3 exist).
// * No sampler slot is reserved: the maps are read with the constexpr sampler below, at the uv of
//   the game's own sample.
// * Replacement normal map: tangent space, x right / y up (OpenGL convention), stored as
//   xy * 0.5 + 0.5 in RG (BC5 or RGB both work; z is rebuilt by the game or ignored).
// * Replacement roughness map: linear roughness in R, 0 = mirror, 1 = matte.
// * The game's normal sample is taken as xy * 0.5 + 0.5 in the two channels the patcher passes;
//   its gloss channel as 1 - roughness (define NXR_ENV_STOCK_IS_ROUGHNESS when it stores roughness).
//
// Tunables:
#ifndef NXR_ENV_NORMAL_STRENGTH
#define NXR_ENV_NORMAL_STRENGTH 1.0   // 0 = keep the game's normal, 1 = the replacement
#endif
#ifndef NXR_ENV_ROUGH_STRENGTH
#define NXR_ENV_ROUGH_STRENGTH 1.0
#endif
#ifndef NXR_ENV_ROUGH_MIN
#define NXR_ENV_ROUGH_MIN 0.08        // floor, so synthesized maps cannot make a surface a perfect mirror
#endif

constexpr sampler nxr_env_smp(filter::linear, mip_filter::linear, address::repeat);

// The game's encoded normal xy (0..1) → the replacement's, when one is bound.
static inline float2 nxr_env_normal(float2 stock_xy, texture2d<float> normal_map, float2 uv)
{
    if (normal_map.get_width() <= 1) return stock_xy;
    float2 n = normal_map.sample(nxr_env_smp, uv).xy;
#ifdef NXR_ENV_NORMAL_FLIP_Y
    n.y = 1.0 - n.y;
#endif
    return mix(stock_xy, n, float(NXR_ENV_NORMAL_STRENGTH));
}

// The game's gloss (or roughness) channel → the replacement's, when one is bound.
static inline float nxr_env_gloss(float stock, texture2d<float> rough_map, float2 uv)
{
    if (rough_map.get_width() <= 1) return stock;
    float rough = max(rough_map.sample(nxr_env_smp, uv).x, float(NXR_ENV_ROUGH_MIN));
#ifdef NXR_ENV_STOCK_IS_ROUGHNESS
    float v = rough;
#else
    float v = 1.0 - rough;
#endif
    return mix(stock, v, float(NXR_ENV_ROUGH_STRENGTH));
}
