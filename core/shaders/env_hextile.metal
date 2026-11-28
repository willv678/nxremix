// NXRemix module: stochastic hex-tiling for tiling ground materials (cobbles, dirt, paving), on top of
// env_pbr_sample.metal. It breaks the mid-distance grid a repeating texture makes: the uv plane is cut into a
// triangle lattice, every lattice vertex owns a hexagon of texture with its own random offset (and rotation), and
// a pixel blends the three hexagons around it (Mikkelsen, "Practical Real-Time Hex-Tiling", JCGT 2022; blending
// after Heitz and Neyret, "High-Performance By-Example Noise using a Histogram-Preserving Blending Operator", 2018).
//
// Include after env_pbr_sample.metal (it uses nothing of it but the two NXR_ENV_* strengths and
// NXR_POM_UNITS_PER_M, and has its own defaults for those, so it also compiles alone).
//
// What it replaces, and where:
// * The albedo (the game's own texture, through the game's own sampler), the replacement normal + height map
//   (slot 2) and the replacement roughness map (slot 3). All three are read at the same three hexagon coordinates
//   with the same three weights, so a stone's colour, relief and gloss stay together.
// * Everything else the shader samples (the game's normal and specular maps, light maps, occlusion) keeps the stock
//   layout. Where hex-tiling is fully on, the normal is the replacement map's alone: the game's own normal map
//   belongs to the stock layout and would bring the grid back in the lighting.
//
// Opt-in contract (strict: a texture nobody tagged is never touched):
// * The tag is data, one texel: the blue channel of the replacement normal map's smallest (1x1) mip level.
//     B >= 0.5            off. Every map written before this module has B = z or 1.0 there (the host's stand-in is
//                         1x1 and is told apart by get_width() <= 1), so nothing changes until a map is tagged.
//     0.31 <= B < 0.5     offset only (write 102). Each hexagon is the texture shifted, never turned: for masonry,
//                         bricks, planks, anything with a direction.
//     0.11 <= B < 0.31    quarter turns (write 56): shifted and turned by 0, 90, 180 or 270 degrees. For square
//                         paving that has no single direction.
//     B < 0.11            free rotation (write 0): for organic ground (dirt, gravel, cobbles, grass, sand).
//   Only the 1x1 level is read, so the other levels may keep z in blue. The asset builder writes the tag for the
//   texture classes the recipe names as tiling ground; trim sheets, door frames, arches, props and atlases are
//   never tagged, and an untagged draw through the same shader takes the early return below: it costs one fetch of
//   a 1x1 level and computes exactly what env_pbr does.
// * The texture must repeat (a repeat-addressed sampler, a seamless picture) and the mesh's uv must be continuous
//   across the surface: the hexagons do not repeat, so a uv seam that jumps by a whole number of tiles, invisible
//   with the stock layout, becomes a visible line (docs/hextile_handoff.md, first thing to check live).
// * NXR_HEX_FORCE_MODE (0, 1 or 2) skips the tag and turns that mode on for every draw of the shader that has
//   replacement maps. It is for previews and tests, or for a shader key known to draw one ground material only.
//
// Derivatives: the caller passes dfdx / dfdy of the continuous uv, taken before any hexagon transform. Every sample
// here is taken with gradient2d(M gx, M gy), M being the hexagon's own 2x2 transform, so the mip level is the
// surface's own on both sides of a hexagon border. Implicit derivatives of the transformed coordinate would jump
// there and draw a one-pixel line of the smallest mip along every border.
//
// Normals: a tangent-space normal's xy is a slope, a covector of the texture plane. A hexagon read at
// st = M (uv - c) + c + o returns the slope in st; M transposed carries it back to uv (for a rotation that is the
// inverse turn). The map is y-up while v runs down, hence the sign flips around the product.
//
// Distance (works with the parallax of env_pbr_sample.metal, not against it):
// * The weight rises from 0 at NXR_HEX_NEAR to 1 at NXR_HEX_FULL metres of view depth. The patcher sets those to the
//   parallax's MID and FAR, the span over which the relief fades out: nearer than MID the pixel is exactly env_pbr's
//   (full parallax, no hex samples, stock layout: up close a camera sees a tile or two and no grid), past FAR it is
//   hex-tiled and takes no parallax march at all. Between the two the parallax is already at its fewest layers and
//   the two results cross-fade. The march never runs on the hexagons: it would cost three height fetches a step.
// * It falls back to 0 where one texture repeat is smaller on screen than NXR_HEX_TILE_PX pixels: the tile is then
//   its own average colour and there is no grid left to break.
// * Weight 0 → nxr_hex_setup returns before any sample but the tag, and the caller's `if (h.w > 0.0)` keeps every
//   stock value.
//
// Cost where it is on: at most 3 fetches each of the normal, albedo and roughness maps. A hexagon whose share of the
// blend is under NXR_HEX_CUT is not fetched at all (its weight is taken down to zero smoothly first, so there is
// no step); with the default exponent 57 percent of the pixels fetch one hexagon only.
//
// Tunables:
#ifndef NXR_HEX_FORCE_MODE
#define NXR_HEX_FORCE_MODE -1         // -1 = the tag in the normal map decides. 0 offset only, 1 quarter turns, 2 free rotation
#endif
#ifndef NXR_HEX_SCALE
#define NXR_HEX_SCALE 3.4641          // lattice vertices per texture repeat along u (2 sqrt 3: a hexagon is 0.29 of the tile across, rows 0.25 apart)
#endif
#ifndef NXR_HEX_EXP
#define NXR_HEX_EXP 6.0               // sharpness of the hexagon borders: weight = barycentric ^ this
#endif
#ifndef NXR_HEX_HEIGHT
#define NXR_HEX_HEIGHT 3.0            // how much the higher surface wins a border (weight *= height ^ this). 0 = geometry alone
#endif
#ifndef NXR_HEX_CUT
#define NXR_HEX_CUT 0.03              // a hexagon with less than this share is not sampled
#endif
#ifndef NXR_HEX_VARIANCE
#define NXR_HEX_VARIANCE 1            // 1 = the albedo keeps its contrast inside a border (variance-preserving blend)
#endif
#ifndef NXR_HEX_NEAR
#define NXR_HEX_NEAR 7.0              // metres of view depth: no hex-tiling up to here
#endif
#ifndef NXR_HEX_FULL
#define NXR_HEX_FULL 12.0             // metres: all hex-tiling from here. <= NXR_HEX_NEAR: a hard step at this distance
#endif
#ifndef NXR_HEX_FADE_HEIGHT
#define NXR_HEX_FADE_HEIGHT 0.8       // inside the cross-fade from NEAR to FULL, how much the height decides which layout shows. 0 = a plain mix
#endif
#ifndef NXR_HEX_FADE_SOFT
#define NXR_HEX_FADE_SOFT 0.1         // and how soft that choice is (FADE_HEIGHT + FADE_SOFT must stay under 1)
#endif
#ifndef NXR_HEX_TILE_PX
#define NXR_HEX_TILE_PX float2(6.0, 14.0)   // one texture repeat's long side on screen, in pixels: none at or below x, all at or above y
#endif
#ifndef NXR_HEX_STRENGTH
#define NXR_HEX_STRENGTH 1.0          // 0 = off (and no samples spent)
#endif
#ifndef NXR_HEX_ANISO
#define NXR_HEX_ANISO 1               // anisotropy of the replacement maps' sampler here (env_pbr's own is 1)
#endif
#ifndef NXR_HEX_DEBUG
#define NXR_HEX_DEBUG 0               // 1 = nxr_hex_sample returns the three weights as red, green, blue
#endif
#ifndef NXR_POM_UNITS_PER_M
#define NXR_POM_UNITS_PER_M 100.0
#endif
#ifndef NXR_ENV_NORMAL_STRENGTH
#define NXR_ENV_NORMAL_STRENGTH 1.0
#endif
#ifndef NXR_ENV_ROUGH_STRENGTH
#define NXR_ENV_ROUGH_STRENGTH 1.0
#endif
#ifndef NXR_ENV_ROUGH_MIN
#define NXR_ENV_ROUGH_MIN 0.08
#endif

constexpr sampler nxr_hex_smp(filter::linear, mip_filter::linear, address::repeat, max_anisotropy(NXR_HEX_ANISO));

struct nxr_hex_t
{
    float w;                // 0 = off: keep every stock value. 1 = hex-tiled alone
    float3 W;               // the three hexagons' weights, sum 1; 0 = not sampled
    float2 st0, st1, st2;   // their texture coordinates
    float2 gx0, gx1, gx2;   // and derivatives (the surface's own, through each hexagon's transform)
    float2 gy0, gy1, gy2;
    float2 n;               // blended replacement normal xy (-1..1, y up), in the frame of the uv passed to nxr_hex_setup
    float height;           // blended height (the normal map's alpha)
#if NXR_HEX_DEBUG
    float3 dbg;
#endif
};

// Two random numbers and a random angle for a lattice vertex: integer arithmetic only, so every pixel around the
// vertex gets the same bits.
static inline float3 nxr_hex_rand(int2 v)
{
    uint3 x = uint3(uint(v.x), uint(v.y), 0x9E3779B9u);
    x = x * 1664525u + 1013904223u;
    x.x += x.y * x.z; x.y += x.z * x.x; x.z += x.x * x.y;
    x ^= x >> 16u;
    x.x += x.y * x.z; x.y += x.z * x.x; x.z += x.x * x.y;
    return float3(x >> 8u) * (1.0 / 16777216.0);
}

// The mode the map is tagged with: -1 off, 0 offset only, 1 quarter turns, 2 free rotation.
static inline int nxr_hex_mode(texture2d<float> normal_map)
{
    if (normal_map.get_width() <= 1) return -1;
    if (int(NXR_HEX_FORCE_MODE) >= 0) return int(NXR_HEX_FORCE_MODE);
    float b = normal_map.sample(nxr_hex_smp, float2(0.5), level(float(normal_map.get_num_mip_levels() - 1))).z;
    return b >= 0.5 ? -1 : (b >= 0.31 ? 0 : (b >= 0.11 ? 1 : 2));
}

// The weight from distance and from the size of one repeat on screen (no texture is read).
static inline float nxr_hex_fade(float2 gx, float2 gy, float4 frag)
{
    float dist = frag.w > 0.0 ? 1.0 / (frag.w * float(NXR_POM_UNITS_PER_M)) : 0.0;
    float wd = float(NXR_HEX_FULL) > float(NXR_HEX_NEAR) ? smoothstep(float(NXR_HEX_NEAR), float(NXR_HEX_FULL), dist)
                                                         : (dist >= float(NXR_HEX_FULL) ? 1.0 : 0.0);
    // Pixels one repeat covers along its long axis on screen (the smaller singular value of d(uv)/d(pixel)): a floor seen
    // at a grazing angle is squeezed along the view only, and its grid still shows as lines running away from the camera.
    float m00 = gx.x * gx.x + gy.x * gy.x, m01 = gx.x * gx.y + gy.x * gy.y, m11 = gx.y * gx.y + gy.y * gy.y;
    float mean = 0.5 * (m00 + m11);
    float px = rsqrt(max(mean - sqrt(max(mean * mean - (m00 * m11 - m01 * m01), 0.0)), 1e-20));
    return wd * smoothstep(float(NXR_HEX_TILE_PX.x), float(NXR_HEX_TILE_PX.y), px) * saturate(float(NXR_HEX_STRENGTH));
}

// A lattice vertex's hexagon: m = the 2x2 transform's rows (m.xy, m.zw), o = its offset; st = m (uv - c) + c + o.
static inline void nxr_hex_cell(int2 v, int mode, float aspect, float2 uv, float2 gx, float2 gy,
                                thread float2& st, thread float2& sgx, thread float2& sgy, thread float4& m)
{
    float3 r = nxr_hex_rand(v);
    float2 c = float2(float(v.x) + 0.5 * float(v.y), 0.8660254 * float(v.y)) / float(NXR_HEX_SCALE);   // the vertex, in uv
    float cs = 1.0, sn = 0.0;
    if (mode == 1)
    {
        int q = int(r.z * 4.0) & 3;
        cs = q == 0 ? 1.0 : (q == 2 ? -1.0 : 0.0);
        sn = q == 1 ? 1.0 : (q == 3 ? -1.0 : 0.0);
    }
    else if (mode == 2)
    {
        float a = r.z * 6.2831853;
        cs = cos(a); sn = sin(a);
    }
    // A turn in texels, not in uv: on a texture that is not square a turn in uv would stretch the picture.
    m = float4(cs, -sn * aspect, sn / aspect, cs);
    float2 d = uv - c;
    st = float2(dot(m.xy, d), dot(m.zw, d)) + c + r.xy;
    sgx = float2(dot(m.xy, gx), dot(m.zw, gx));
    sgy = float2(dot(m.xy, gy), dot(m.zw, gy));
}

// A sampled normal xy (-1..1, y up) of a hexagon → the same slope in the frame of the untransformed uv.
static inline float2 nxr_hex_unturn(float2 n, float4 m)
{
    float2 p = float2(n.x, -n.y);                                              // the slope as a covector of st (t runs down)
    float2 q = float2(m.x * p.x + m.z * p.y, m.y * p.x + m.w * p.y);           // M^T p
    float pl = length(p), ql = length(q);
    if (ql > 1e-12) q *= pl / ql;                                              // (a turn keeps the length; an aspect ratio must not change it)
    return float2(q.x, -q.y);
}

// uv, gx, gy: the albedo's coordinate and its dfdx / dfdy. frag: gl_FragCoord.
static inline nxr_hex_t nxr_hex_setup(texture2d<float> normal_map, float2 uv, float2 gx, float2 gy, float4 frag)
{
    nxr_hex_t h;
    h.w = 0.0; h.W = float3(0.0); h.n = float2(0.0); h.height = 1.0;
#if NXR_HEX_DEBUG
    h.dbg = float3(0.0);
#endif
    h.st0 = h.st1 = h.st2 = uv; h.gx0 = h.gx1 = h.gx2 = gx; h.gy0 = h.gy1 = h.gy2 = gy;
    if (!(float(NXR_HEX_STRENGTH) > 0.0)) return h;
    float w = nxr_hex_fade(gx, gy, frag);
    if (!(w > 0.0)) return h;
    int mode = nxr_hex_mode(normal_map);
    if (mode < 0) return h;

    // The triangle lattice: skewed coordinates, the triangle the pixel is in, its three vertices and barycentrics.
    float2 p = uv * float(NXR_HEX_SCALE);
    float2 sk = float2(p.x - 0.5773503 * p.y, 1.1547005 * p.y);
    float2 base = floor(sk), f = sk - base;
    float t = 1.0 - f.x - f.y;
    bool up = t < 0.0;                                                         // the triangle's far half
    float3 b = up ? float3(-t, 1.0 - f.y, 1.0 - f.x) : float3(t, f.x, f.y);
    int2 ib = int2(base);
    int2 v0 = ib + (up ? int2(1, 1) : int2(0, 0)), v1 = ib + int2(1, 0), v2 = ib + int2(0, 1);

    float aspect = float(normal_map.get_height()) / float(normal_map.get_width());
    float4 m0, m1, m2;
    nxr_hex_cell(v0, mode, aspect, uv, gx, gy, h.st0, h.gx0, h.gy0, m0);
    nxr_hex_cell(v1, mode, aspect, uv, gx, gy, h.st1, h.gx1, h.gy1, m1);
    nxr_hex_cell(v2, mode, aspect, uv, gx, gy, h.st2, h.gx2, h.gy2, m2);

    // Geometric weights, the small ones cut to zero (smoothly: the cut is subtracted, not thresholded).
    float3 g = pow(saturate(b), float3(float(NXR_HEX_EXP)));
    g /= max(g.x + g.y + g.z, 1e-12);
    g = max(g - float(NXR_HEX_CUT), 0.0);
    // The normal + height of the hexagons that are left; the higher surface takes more of the border.
    float4 n0 = float4(0.5, 0.5, 1.0, 1.0), n1 = n0, n2 = n0;
    if (g.x > 0.0) n0 = normal_map.sample(nxr_hex_smp, h.st0, gradient2d(h.gx0, h.gy0));
    if (g.y > 0.0) n1 = normal_map.sample(nxr_hex_smp, h.st1, gradient2d(h.gx1, h.gy1));
    if (g.z > 0.0) n2 = normal_map.sample(nxr_hex_smp, h.st2, gradient2d(h.gx2, h.gy2));
    float3 W = g;
    if (float(NXR_HEX_HEIGHT) > 0.0) W *= pow(max(float3(n0.w, n1.w, n2.w), 1e-3), float3(float(NXR_HEX_HEIGHT)));
    W /= max(W.x + W.y + W.z, 1e-12);
    float2 a0 = n0.xy * 2.0 - 1.0, a1 = n1.xy * 2.0 - 1.0, a2 = n2.xy * 2.0 - 1.0;
#ifdef NXR_ENV_NORMAL_FLIP_Y
    a0.y = -a0.y; a1.y = -a1.y; a2.y = -a2.y;
#endif
    h.n = W.x * nxr_hex_unturn(a0, m0) + W.y * nxr_hex_unturn(a1, m1) + W.z * nxr_hex_unturn(a2, m2);
    h.height = dot(W, float3(n0.w, n1.w, n2.w));
    h.W = W;
#if NXR_HEX_DEBUG
    // One colour a lattice vertex (x + 2 y mod 3 colours the lattice so that no two neighbours share one): a hexagon
    // keeps its colour across all six triangles around it, and a seam would show as a step inside a colour.
    int rot = ((ib.x + 2 * ib.y) % 3 + 3) % 3;
    h.dbg = rot == 0 ? W : (rot == 1 ? W.zxy : W.yzx);
#endif
    // Inside the cross-fade the higher of the two surfaces shows (the stock layout's, or the hexagons'): whole stones of
    // one layout or the other, not a double exposure of both. At w = 0 and w = 1 this changes nothing.
    if (w < 1.0 && float(NXR_HEX_FADE_HEIGHT) > 0.0)
    {
        float hs = normal_map.sample(nxr_hex_smp, uv, gradient2d(gx, gy)).w;
        float a = (1.0 - w) + float(NXR_HEX_FADE_HEIGHT) * hs, c = w + float(NXR_HEX_FADE_HEIGHT) * h.height;
        float top = max(a, c) - float(NXR_HEX_FADE_SOFT);
        float ba = max(a - top, 0.0), bc = max(c - top, 0.0);
        w = bc / (ba + bc);
    }
    h.w = w;
    return h;
}

// Any texture of the albedo's uv set through the hexagons: the blend of up to three samples.
static inline float4 nxr_hex_sample(texture2d<float> t, sampler s, nxr_hex_t h)
{
#if NXR_HEX_DEBUG
    return float4(h.dbg, 1.0);
#else
    float4 c = float4(0.0);
    if (h.W.x > 0.0) c += h.W.x * t.sample(s, h.st0, gradient2d(h.gx0, h.gy0));
    if (h.W.y > 0.0) c += h.W.y * t.sample(s, h.st1, gradient2d(h.gx1, h.gy1));
    if (h.W.z > 0.0) c += h.W.z * t.sample(s, h.st2, gradient2d(h.gx2, h.gy2));
    return c;
#endif
}

// The albedo through the hexagons. A plain blend of three unrelated samples is greyer than any of them (its
// variance falls by the sum of the squared weights); the difference from the texture's mean (its smallest mip) is
// scaled back up, so a border has the contrast of the texture on either side of it. The result is kept inside the
// range of the samples that made it: scaling up a blend of three dark joints would otherwise draw the border as a
// black line. Alpha is blended plainly.
static inline float4 nxr_hex_albedo(texture2d<float> t, sampler s, nxr_hex_t h)
{
#if NXR_HEX_VARIANCE && !NXR_HEX_DEBUG
    float4 c = float4(0.0);
    float3 lo = float3(1e9), hi = float3(-1e9);
    if (h.W.x > 0.0) { float4 x = t.sample(s, h.st0, gradient2d(h.gx0, h.gy0)); c += h.W.x * x; lo = min(lo, x.xyz); hi = max(hi, x.xyz); }
    if (h.W.y > 0.0) { float4 x = t.sample(s, h.st1, gradient2d(h.gx1, h.gy1)); c += h.W.y * x; lo = min(lo, x.xyz); hi = max(hi, x.xyz); }
    if (h.W.z > 0.0) { float4 x = t.sample(s, h.st2, gradient2d(h.gx2, h.gy2)); c += h.W.z * x; lo = min(lo, x.xyz); hi = max(hi, x.xyz); }
    float q = dot(h.W, h.W);
    if (q < 0.999)
    {
        float3 mean = t.sample(s, float2(0.5), level(float(t.get_num_mip_levels() - 1))).xyz;
        c.xyz = clamp(mean + (c.xyz - mean) * rsqrt(max(q, 1.0 / 3.0)), lo, hi);
    }
    return c;
#else
    return nxr_hex_sample(t, s, h);
#endif
}

// The encoded normal xy (0..1) the shader holds at this point (the game's, or env_pbr's blend) → the hexagons'
// replacement normal by the weight h.w. agx, agy: dfdx / dfdy of the albedo's uv; ngx, ngy: of the uv the game samples
// its own normal map with (the shader's tangent frame belongs to that one; see nxr_env_normal_at).
static inline float2 nxr_hex_normal_at(float2 cur_xy, nxr_hex_t h, float2 agx, float2 agy, float2 ngx, float2 ngy)
{
    if (!(h.w > 0.0)) return cur_xy;
    float2 r = h.n;
    float da = agx.x * agy.y - agy.x * agx.y, dn = ngx.x * ngy.y - ngy.x * ngx.y;
    float rl = length(r);
    if (abs(da) > 1e-20 && abs(dn) > 1e-20 && rl > 1e-5)
    {
        float2 t = float2(dot(agx, r), dot(agy, r));
        float2 d = float2(ngy.y * t.x - ngx.y * t.y, -ngy.x * t.x + ngx.x * t.y) / dn;
        float dl = length(d);
        if (dl > 1e-12) r = d * (rl / dl);
    }
    r *= float(NXR_ENV_NORMAL_STRENGTH);
    return mix(cur_xy, r * 0.5 + 0.5, h.w);
}

// The same without a second uv set: the normal map is sampled with the albedo's uv.
static inline float2 nxr_hex_normal(float2 cur_xy, nxr_hex_t h)
{
    if (!(h.w > 0.0)) return cur_xy;
    return mix(cur_xy, h.n * float(NXR_ENV_NORMAL_STRENGTH) * 0.5 + 0.5, h.w);
}

// The gloss (or roughness) the shader holds → the hexagons' replacement roughness by the weight h.w.
static inline float nxr_hex_gloss(float cur, texture2d<float> rough_map, nxr_hex_t h)
{
    if (!(h.w > 0.0) || rough_map.get_width() <= 1) return cur;
    float rough = max(nxr_hex_sample(rough_map, nxr_hex_smp, h).x, float(NXR_ENV_ROUGH_MIN));
#ifdef NXR_ENV_STOCK_IS_ROUGHNESS
    float v = rough;
#else
    float v = 1.0 - rough;
#endif
    return mix(cur, mix(cur, v, float(NXR_ENV_ROUGH_STRENGTH)), h.w);
}
