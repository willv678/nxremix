// NXRemix module: replacement tangent-space normal and roughness for environment materials.
//
// A G-buffer material shader samples its own normal map and specular/gloss map. When the host has
// bound replacement maps for the draw's albedo texture (nxnative DM_TEX_OVERRIDE_DIR:
// `{hash}_normal.ktx2`, `{hash}_rough.ktx2` on reserved texture slots), these functions return the
// replacement in the game's own encoding, so the shader's existing tangent-frame transform and
// G-buffer packing run unchanged. With nothing bound they return the game's value untouched:
// a draw without replacement maps renders exactly as stock.
//
// Contract:
// * The functions are called right after the game's own sample, with the same sampler and uv.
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

// The game's encoded normal xy (0..1) → the replacement's, when one is bound.
static inline float2 nxr_env_normal(float2 stock_xy, texture2d<float> normal_map, sampler s, float2 uv)
{
    if (is_null_texture(normal_map)) return stock_xy;
    float2 n = normal_map.sample(s, uv).xy;
#ifdef NXR_ENV_NORMAL_FLIP_Y
    n.y = 1.0 - n.y;
#endif
    return mix(stock_xy, n, float(NXR_ENV_NORMAL_STRENGTH));
}

// The game's gloss (or roughness) channel → the replacement's, when one is bound.
static inline float nxr_env_gloss(float stock, texture2d<float> rough_map, sampler s, float2 uv)
{
    if (is_null_texture(rough_map)) return stock;
    float rough = max(rough_map.sample(s, uv).x, float(NXR_ENV_ROUGH_MIN));
#ifdef NXR_ENV_STOCK_IS_ROUGHNESS
    float v = rough;
#else
    float v = 1.0 - rough;
#endif
    return mix(stock, v, float(NXR_ENV_ROUGH_STRENGTH));
}
