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
//   Alpha is the height for parallax occlusion mapping (below): 1 = top of the surface, lower =
//   deeper. Alpha 1.0 means "no height": maps written before the channel existed, and flat ones.
// * Replacement roughness map: linear roughness in R, 0 = mirror, 1 = matte.
// * The game's normal sample is taken as xy * 0.5 + 0.5 in the two channels the patcher passes;
//   its gloss channel as 1 - roughness (define NXR_ENV_STOCK_IS_ROUGHNESS when it stores roughness).
//
// Parallax occlusion mapping (nxr_env_pom, nxr_pom_shift):
// * Where: a G-buffer material. The ray is marched through the height in the replacement normal
//   map's alpha, in the uv of the game's albedo sample, and the albedo, normal and specular samples
//   are then taken again at the uv the ray hits. Nothing else in the shader moves.
// * The view direction is not an input: a G-buffer shader has no eye vector and no position. It is
//   rebuilt per pixel from gl_FragCoord with a known pinhole camera (NXR_POM_VIEW_EXACT 1, the default):
//   the pixel's ray in view space is r = (a (x - W/2), -a (y - H/2), -1), a = 2 tan(fov_y / 2) / H
//   (NXR_POM_TAN_HALF_FOV_Y, NXR_POM_VIEWPORT; upper-left window origin). gl_FragCoord.w is 1 / view
//   depth, so the surface point is P = r / w, and its screen derivatives dP/dx, dP/dy follow from r and
//   the gradient of w; the uv's own derivatives turn those into dP/du and dP/dv. That is the surface's
//   exact tangent frame and the exact eye vector, on the pixel's own ray: near the frame's edges a wall
//   that faces the camera gets the parallax its oblique view calls for. Nothing about the scene's units
//   is needed (the common 1 / w drops out). Only a wrong field of view or viewport makes it approximate,
//   and then by the error in the ray's angle, not by the whole of it.
//   NXR_POM_VIEW_EXACT 0 keeps the camera-free estimate: the two singular values of d(uv)/d(pixel)
//   give cos(view angle) = small / large, the large one's direction is the tilt axis, and the gradient
//   of gl_FragCoord.w says which way along it the eye lies. It assumes square texels (the texture's
//   aspect ratio is corrected for) and measures the tilt against the camera's axis, not the pixel's ray.
//   The footprint estimate gives an orthographic pass (no depth gradient) no parallax; the exact path
//   assumes the G-buffer's camera is a perspective one (a wall square to the view has no depth gradient
//   either, and it is exactly the case the camera term is for).
// * The offset is returned in pixels, not uv, so it can be carried to a sample that uses another
//   uv set of the same surface: nxr_pom_shift moves any coordinate by that many pixels along its
//   own derivatives. For the albedo's own uv this is exactly the ray's uv offset.
// * Gate: get_width() <= 1 (stand-in), NXR_POM_SCALE <= 0, or alpha >= NXR_POM_FLAT in the map's
//   smallest mip level → w = 0 and the caller keeps every stock sample: the shader computes what it
//   did without parallax. The gate reads the smallest level because block compression moves single
//   texels of a real height map as far as 255; the 1x1 level is the map's average.
// * Fade: a ray's sideways travel per unit of depth is capped (NXR_POM_MAX_REACH), so an oblique view
//   gets shallower relief instead of long smears along the view direction (the fur-like fringes on
//   cobble edges). The relief then fades out towards grazing views (NXR_POM_FADE_COS) and where the
//   height map is minified past its own detail (NXR_POM_FADE_LOD, in mip levels of the replacement
//   map): a distant floor would otherwise step its layers through texels a pixel cannot resolve (round
//   cobbles turn to lumps, and it shimmers as the camera moves). Fully faded → w = 0: far and grazing
//   surfaces keep the replacement normal map only, and skip the march.
// * Distance LOD (NXR_POM_LOD_NEAR / MID / FAR, in metres of view depth): 1 / gl_FragCoord.w is the view depth in
//   world units, and FE3H's are centimetres (NXR_POM_UNITS_PER_M 100: the exploration camera's projection has its
//   near plane at 25 to 50 units and its far plane at about 150,000, and the camera sits about 32,000 units from the
//   world origin). Up to NEAR the march is exactly as without the LOD. From NEAR to MID the most layers a ray takes
//   fall linearly to NXR_POM_LOD_LAYERS; from MID to FAR the relief fades smoothly to nothing (no pop line), and at
//   or past FAR the function returns w = 0 before its first sample: the caller keeps the stock samples and takes no
//   resample, so a far pixel costs what it costs without parallax. Self-shadow fades from NEAR to
//   NXR_POM_LOD_SHADOW (default MID), and past that its march is skipped. NXR_POM_LOD_FAR <= 0 turns the LOD off.
// * Self-shadow: a second, short march from the hit point towards the light. With the light argument
//   (a view-space direction towards the light, length > 0) it is that light, carried into the
//   surface's tangent frame; a surface facing away from it gets none (the deferred pass already has it
//   dark). The patcher passes the scene's sun this way when the shader has its world-to-view matrix
//   (FE3H: mWV) and the recipe gives the sun's world direction. Without it, NXR_POM_LIGHT_TS, a fixed
//   tangent-space direction (x along +u, y along +v, z out of the surface): a fixed convention, like
//   baked occlusion. The factor multiplies the albedo.
//
// Tunables:
#ifndef NXR_POM_SCALE
#define NXR_POM_SCALE 0.035           // depth of the relief, in units of the texture's width (u). 0 = off
#endif
#ifndef NXR_POM_STEPS
#define NXR_POM_STEPS 16              // layers at a grazing view; half of it facing the surface (2..32)
#endif
#ifndef NXR_POM_REFINE
#define NXR_POM_REFINE 2              // bisections between the last two layers, before the linear step
#endif
#ifndef NXR_POM_FLAT
#define NXR_POM_FLAT 0.99             // smallest-mip alpha at or above this: no height map
#endif
#ifndef NXR_POM_MIN_COS
#define NXR_POM_MIN_COS 0.18          // the ray stops steepening here (about 80 degrees): it stays 5.5 x scale long at most
#endif
#ifndef NXR_POM_VIEW_EXACT
#define NXR_POM_VIEW_EXACT 1          // 1 = view ray from gl_FragCoord and the camera below, 0 = from the uv footprint alone
#endif
#ifndef NXR_POM_TAN_HALF_FOV_Y
#define NXR_POM_TAN_HALF_FOV_Y 0.4142 // tan(vertical fov / 2) of the camera drawing the G-buffer (0.4142 = 45 degrees)
#endif
#ifndef NXR_POM_VIEWPORT
#define NXR_POM_VIEWPORT float2(3840.0, 2160.0)   // the G-buffer's size in pixels (gl_FragCoord's range)
#endif
#ifndef NXR_POM_FADE_COS
#define NXR_POM_FADE_COS float2(0.15, 0.45)       // cos(view angle): no relief at or below x, full at or above y
#endif
#ifndef NXR_POM_FADE_LOD
#define NXR_POM_FADE_LOD float2(2.0, 4.0)         // height map mip level: full relief at or below x, none at or above y
#endif
#ifndef NXR_POM_MAX_REACH
#define NXR_POM_MAX_REACH 1.5         // most uv a ray moves sideways per unit of depth (tan of the view angle, capped):
#endif                                // past about 56 degrees the relief gets shallower instead of smearing along the view
#ifndef NXR_POM_SHADOW_STRENGTH
#define NXR_POM_SHADOW_STRENGTH 0.35  // 0 = no self-shadow (and no samples spent on it)
#endif
#ifndef NXR_POM_SHADOW_STEPS
#define NXR_POM_SHADOW_STEPS 4
#endif
#ifndef NXR_POM_SHADOW_SOFT
#define NXR_POM_SHADOW_SOFT 0.25      // a blocker this far (in depth) above the light ray shadows fully
#endif
#ifndef NXR_POM_LIGHT_TS
#define NXR_POM_LIGHT_TS float3(-0.42, -0.42, 0.80)
#endif
#ifndef NXR_POM_UNITS_PER_M
#define NXR_POM_UNITS_PER_M 100.0     // world (view depth) units per metre: FE3H's are centimetres
#endif
#ifndef NXR_POM_LOD_NEAR
#define NXR_POM_LOD_NEAR 6.0          // metres: full layers up to here
#endif
#ifndef NXR_POM_LOD_MID
#define NXR_POM_LOD_MID 12.0          // metres: NXR_POM_LOD_LAYERS layers from here; the relief starts to fade
#endif
#ifndef NXR_POM_LOD_FAR
#define NXR_POM_LOD_FAR 18.0          // metres: no parallax from here (no march, no resample). <= 0 = no distance LOD
#endif
#ifndef NXR_POM_LOD_LAYERS
#define NXR_POM_LOD_LAYERS 4          // most layers a ray takes at and past NXR_POM_LOD_MID
#endif
#ifndef NXR_POM_LOD_SHADOW
#define NXR_POM_LOD_SHADOW NXR_POM_LOD_MID   // metres: self-shadow fades from NXR_POM_LOD_NEAR to here, no march past it
#endif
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

// The same two, at a coordinate moved by parallax: gx, gy are the derivatives of the unmoved coordinate, so the mip
// level is the surface's own and does not jump where the offset does.
static inline float2 nxr_env_normal(float2 stock_xy, texture2d<float> normal_map, float2 uv, float2 gx, float2 gy)
{
    if (normal_map.get_width() <= 1) return stock_xy;
    float2 n = normal_map.sample(nxr_env_smp, uv, gradient2d(gx, gy)).xy;
#ifdef NXR_ENV_NORMAL_FLIP_Y
    n.y = 1.0 - n.y;
#endif
    return mix(stock_xy, n, float(NXR_ENV_NORMAL_STRENGTH));
}

// The replacement normal is made from the albedo, so it belongs to the albedo's uv set. Many FE3H materials
// sample their own normal map with another uv set (another tiling, often with u and v swapped), and the
// tangent frame the shader builds belongs to that one. This variant samples the replacement at the albedo's
// (parallax-moved) uv, carries its direction into the normal map's uv set through the two sets' screen
// derivatives, and layers it over the game's normal (whiteout blend) instead of replacing it, so the
// artist's large shapes stay and the replacement adds the fine relief.
//   auv, agx, agy: the albedo's uv and its dfdx / dfdy. ngx, ngy: dfdx / dfdy of the normal map's uv.
#ifndef NXR_ENV_NORMAL_DETAIL
#define NXR_ENV_NORMAL_DETAIL 1       // 1 = whiteout blend over the game's normal, 0 = lerp to the replacement
#endif
static inline float2 nxr_env_normal_at(float2 stock_xy, texture2d<float> normal_map, float2 auv, float2 agx, float2 agy,
                                       float2 ngx, float2 ngy)
{
    if (normal_map.get_width() <= 1) return stock_xy;
    float2 r = normal_map.sample(nxr_env_smp, auv, gradient2d(agx, agy)).xy * 2.0 - 1.0;
#ifdef NXR_ENV_NORMAL_FLIP_Y
    r.y = -r.y;
#endif
    // A slope is a covector: from albedo uv to normal uv it maps by N^-T A^T (A = [agx agy], N = [ngx ngy]).
    float da = agx.x * agy.y - agy.x * agx.y, dn = ngx.x * ngy.y - ngy.x * ngx.y;
    float rl = length(r);
    if (abs(da) > 1e-20 && abs(dn) > 1e-20 && rl > 1e-5)
    {
        float2 t = float2(dot(agx, r), dot(agy, r));                       // A^T r
        float2 d = float2(ngy.y * t.x - ngx.y * t.y, -ngy.x * t.x + ngx.x * t.y) / dn;   // N^-T t
        float dl = length(d);
        if (dl > 1e-12) r = d * (rl / dl);                                  // direction from the map change, slope kept
    }
    r *= float(NXR_ENV_NORMAL_STRENGTH);
#if NXR_ENV_NORMAL_DETAIL
    float2 s = stock_xy * 2.0 - 1.0;
    float sz = sqrt(saturate(1.0 - dot(s, s))), rz = sqrt(saturate(1.0 - dot(r, r)));
    float3 n = normalize(float3(s + r, sz * rz));
    return n.xy * 0.5 + 0.5;
#else
    return r * 0.5 + 0.5;
#endif
}

static inline float nxr_env_gloss(float stock, texture2d<float> rough_map, float2 uv, float2 gx, float2 gy)
{
    if (rough_map.get_width() <= 1) return stock;
    float rough = max(rough_map.sample(nxr_env_smp, uv, gradient2d(gx, gy)).x, float(NXR_ENV_ROUGH_MIN));
#ifdef NXR_ENV_STOCK_IS_ROUGHNESS
    float v = rough;
#else
    float v = 1.0 - rough;
#endif
    return mix(stock, v, float(NXR_ENV_ROUGH_STRENGTH));
}

static inline float nxr_pom_height(texture2d<float> normal_map, float2 uv, float2 dx, float2 dy)
{
    return normal_map.sample(nxr_env_smp, uv, gradient2d(dx, dy)).w;
}

// The world direction towards a light, in view space, through the rows of a world-to-view matrix (their xyz).
static inline float3 nxr_pom_light_view(float3 world, float4 r0, float4 r1, float4 r2)
{
    float3 l = float3(dot(r0.xyz, world), dot(r1.xyz, world), dot(r2.xyz, world));
    float n = length(l);
    return n > 0.0 ? l / n : float3(0.0);
}

// A vector in the surface's plane → its uv coordinates, through the tangent frame pu = dP/du, pv = dP/dv.
static inline float2 nxr_pom_to_uv(float3 d, float3 pu, float3 pv)
{
    float uu = dot(pu, pu), uv = dot(pu, pv), vv = dot(pv, pv);
    float g = uu * vv - uv * uv;
    float2 b = float2(dot(pu, d), dot(pv, d));
    return g > 0.0 ? float2(vv * b.x - uv * b.y, uu * b.y - uv * b.x) / g : float2(0.0);
}

// uv: the albedo sample's coordinate. frag: gl_FragCoord. light: view-space direction towards the light, or 0 for NXR_POM_LIGHT_TS.
// → xy: the parallax offset in pixels, z: self-shadow factor (1 = lit), w: 1 when parallax ran, 0 = keep the stock samples.
static inline float4 nxr_env_pom(texture2d<float> normal_map, float2 uv, float4 frag, float3 light)
{
    const float4 off = float4(0.0, 0.0, 1.0, 0.0);
    float2 dx = dfdx(uv), dy = dfdy(uv);
    float2 gw = float2(dfdx(frag.w), dfdy(frag.w));
    if (float(NXR_POM_SCALE) <= 0.0 || normal_map.get_width() <= 1) return off;
    // Distance LOD: the view depth in metres; past the far distance, no parallax before any sample is taken.
    const bool lod_on = float(NXR_POM_LOD_FAR) > 0.0;
    float dist = frag.w > 0.0 ? 1.0 / (frag.w * float(NXR_POM_UNITS_PER_M)) : 0.0;
    if (lod_on && dist >= float(NXR_POM_LOD_FAR)) return off;
    float last = float(normal_map.get_num_mip_levels() - 1);
    if (normal_map.sample(nxr_env_smp, uv, level(last)).w >= float(NXR_POM_FLAT)) return off;
    float2 asp = float2(1.0, float(normal_map.get_height()) / float(normal_map.get_width()));
    float det = dx.x * dy.y - dy.x * dx.y;
    if (!(abs(det) > 0.0)) return off;

    float2 span, lspan = float2(0.0);                                          // uv travelled over the full depth: view ray, light ray
    float cos_v, lz = 0.0;                                                     // cos(view angle), cos(light angle)
#if NXR_POM_VIEW_EXACT
    // The pixel's ray at view depth 1, P = r / w, and P's screen derivatives without their common 1 / w.
    float pa = 2.0 * float(NXR_POM_TAN_HALF_FOV_Y) / float(NXR_POM_VIEWPORT.y);
    float2 c = frag.xy - 0.5 * float2(NXR_POM_VIEWPORT);
    float3 r = float3(pa * c.x, -pa * c.y, -1.0);
    if (!(frag.w > 0.0)) return off;                                          // (a G-buffer camera is a perspective one)
    float3 ex = float3(pa, 0.0, 0.0) - r * (gw.x / frag.w);
    float3 ey = float3(0.0, -pa, 0.0) - r * (gw.y / frag.w);
    float3 pu = (ex * dy.y - ey * dx.y) / det, pv = (ey * dx.x - ex * dy.x) / det;   // dP/du, dP/dv: the tangent frame
    float3 v = normalize(-r), n = cross(ex, ey);
    float nl = length(n), pul = length(pu);
    if (!(nl > 0.0) || !(pul > 0.0)) return off;
    n = dot(n, v) < 0.0 ? -n / nl : n / nl;                                    // out of the surface, towards the eye
    cos_v = saturate(dot(n, v));
    float3 vt = v - n * dot(n, v);                                             // the eye's side, along the surface
    float vtl = length(vt);
    float cos_c = clamp(cos_v, float(NXR_POM_MIN_COS), 1.0);
    float reach = min(sqrt(1.0 - cos_c * cos_c) / cos_c, float(NXR_POM_MAX_REACH));
    float depth = float(NXR_POM_SCALE) * pul;                                  // the relief's depth, in the frame's units
    span = vtl > 1e-7 ? nxr_pom_to_uv(-vt * (reach * depth / vtl), pu, pv) : float2(0.0);
    if (dot(light, light) > 0.0)
    {
        lz = dot(light, n);
        if (lz > 0.0) lspan = nxr_pom_to_uv((light - n * lz) * (depth / max(lz, 0.2)), pu, pv);
    }
#else
    // The view direction in texture space, from the squeeze of the uv footprint.
    float2 ax = dx * asp, ay = dy * asp;
    float k = max(max(abs(ax.x), abs(ax.y)), max(abs(ay.x), abs(ay.y)));
    if (!(k > 0.0)) return off;
    ax /= k; ay /= k;
    float m00 = ax.x * ax.x + ay.x * ay.x, m01 = ax.x * ax.y + ay.x * ay.y, m11 = ax.y * ax.y + ay.y * ay.y;
    float mean = 0.5 * (m00 + m11);
    float spread = sqrt(max(mean * mean - (m00 * m11 - m01 * m01), 0.0));
    float l1 = mean + spread, l2 = max(mean - spread, 0.0);
    cos_v = sqrt(l2 / l1);
    float cos_c = clamp(cos_v, float(NXR_POM_MIN_COS), 1.0);
    float2 e = (m00 >= m11) ? float2(l1 - m11, m01) : float2(m01, l1 - m00);   // the large axis: where the surface tilts
    float el = length(e);
    e = el > 0.0 ? e / el : float2(1.0, 0.0);
    float toward = dot(e, ax * gw.x + ay * gw.y);                               // > 0: the eye is on the +e side
    float reach = min(sqrt(1.0 - cos_c * cos_c) / cos_c, float(NXR_POM_MAX_REACH));
    span = -e * (reach * (toward > 0.0 ? 1.0 : (toward < 0.0 ? -1.0 : 0.0))) * float(NXR_POM_SCALE) / asp;
    light = float3(0.0);
#endif
    if (!(dot(light, light) > 0.0))
    {
        float3 l = normalize(NXR_POM_LIGHT_TS);
        lz = l.z;
        lspan = (l.xy / max(l.z, 0.2)) * float(NXR_POM_SCALE) / asp;
    }

    // Fade towards grazing views and with the height map's minification (its mip level at this footprint).
    float2 tx = dx * float(normal_map.get_width()), ty = dy * float(normal_map.get_height());
    float lod = 0.5 * log2(max(max(dot(tx, tx), dot(ty, ty)), 1e-12));
    float fade = smoothstep(float(NXR_POM_FADE_COS.x), float(NXR_POM_FADE_COS.y), cos_v)
               * (1.0 - smoothstep(float(NXR_POM_FADE_LOD.x), float(NXR_POM_FADE_LOD.y), lod));
    float lod_t = 0.0, lod_shadow = 1.0;                                       // 0..1 from NEAR to MID; self-shadow's distance factor
    if (lod_on)
    {
        fade *= 1.0 - smoothstep(float(NXR_POM_LOD_MID), max(float(NXR_POM_LOD_FAR), float(NXR_POM_LOD_MID) + 1e-4), dist);
        lod_t = saturate((dist - float(NXR_POM_LOD_NEAR)) / max(float(NXR_POM_LOD_MID) - float(NXR_POM_LOD_NEAR), 1e-4));
        lod_shadow = 1.0 - smoothstep(float(NXR_POM_LOD_NEAR), max(float(NXR_POM_LOD_SHADOW), float(NXR_POM_LOD_NEAR) + 1e-4), dist);
    }
    if (!(fade > 0.0)) return off;
    span *= fade;
    float cos_l = clamp(cos_v, float(NXR_POM_MIN_COS), 1.0);

    // Steep parallax: step the ray down through the layers until it is under the surface. With distance the most
    // layers fall linearly to NXR_POM_LOD_LAYERS (never more than the view angle asks for).
    float most = clamp(float(NXR_POM_STEPS), 2.0, 32.0);
    float layers = ceil(mix(most, max(most * 0.5, 2.0), cos_l));
    layers = max(floor(mix(layers, min(layers, float(NXR_POM_LOD_LAYERS)), lod_t) + 0.5), 2.0);
    float layer = 1.0 / layers;
    float t = 0.0, d = 1.0 - nxr_pom_height(normal_map, uv, dx, dy), t0 = 0.0, d0 = d;
    for (int i = 0; i < 32 && t < d && t < 1.0; ++i)
    {
        t0 = t; d0 = d;
        t = min(t + layer, 1.0);
        d = 1.0 - nxr_pom_height(normal_map, uv + span * t, dx, dy);
    }
    // Refinement: bisect between the last layer above the surface and the first one under it, then
    // take the point where a straight surface between the two would cross the ray.
    for (int i = 0; i < int(NXR_POM_REFINE); ++i)
    {
        float tm = 0.5 * (t0 + t);
        float dm = 1.0 - nxr_pom_height(normal_map, uv + span * tm, dx, dy);
        if (tm >= dm) { t = tm; d = dm; } else { t0 = tm; d0 = dm; }
    }
    float above = max(d0 - t0, 0.0), under = max(t - d, 0.0);
    float hit = (above + under) > 1e-6 ? mix(t0, t, above / (above + under)) : t;
    float2 duv = span * hit;

    // Soft self-shadow: from the hit point up towards the light; the higher the surface stands over the ray, the darker.
    float shadow = 1.0;
    if (float(NXR_POM_SHADOW_STRENGTH) > 0.0 && hit > 0.0 && lz > 0.0 && lod_shadow > 0.0)
    {
        lspan *= fade;
        float occ = 0.0;
        for (int i = 1; i <= int(NXR_POM_SHADOW_STEPS); ++i)
        {
            float f = float(i) / float(NXR_POM_SHADOW_STEPS);
            float rd = hit * (1.0 - f);                                          // the light ray's depth there
            float sd = 1.0 - nxr_pom_height(normal_map, uv + duv + lspan * (hit - rd), dx, dy);
            occ = max(occ, (rd - sd) * (1.0 - 0.5 * f));                        // near blockers count more
        }
        shadow = 1.0 - fade * lod_shadow * float(NXR_POM_SHADOW_STRENGTH) * saturate(occ / float(NXR_POM_SHADOW_SOFT));
    }
    // uv offset → pixels (the inverse of [dx dy]), so another uv set of the same surface can follow.
    float2 px = float2(dy.y * duv.x - dy.x * duv.y, dx.x * duv.y - dx.y * duv.x) / det;
    return float4(px, shadow, 1.0);
}

static inline float4 nxr_env_pom(texture2d<float> normal_map, float2 uv, float4 frag)
{
    return nxr_env_pom(normal_map, uv, frag, float3(0.0));
}

// A texture coordinate moved by the parallax offset. gx, gy: dfdx / dfdy of that coordinate.
static inline float2 nxr_pom_shift(float2 coord, float2 gx, float2 gy, float4 pom)
{
    return pom.w > 0.0 ? coord + gx * pom.x + gy * pom.y : coord;
}
