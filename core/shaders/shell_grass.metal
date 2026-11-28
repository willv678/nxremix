// The fragment side of nxnative's DM_SHELL_GRASS (the host side: nvn_remix.inc "Shell grass", docs/nxremix_hooks_proposal.md; branch nxremix-grass2). The host does not
// compile this file: it is the text the env_pbr patcher (core/shader_patcher/patchers.py, grass=True) puts into a G-buffer material shader, so that the draws the host
// repeats as shells come out as blades of grass. It began as a copy of nxnative's dm/gfx/nvn/nvn_remix_grass.metal (a69686e2) and has since changed: what the two must still
// share is the constants struct below (the host's 48 bytes, nvn_remix_grass.h) and nothing else. core/shaders/preview/grass_preview.m draws it with no game.
//
// The edit to a G-buffer material shader, three lines:
//   - on each fragment entry point:   constant nxr_grass_params& nxr_grass_c [[buffer(27)]]
//   - where the albedo's uv is known, before anything costly and outside any branch:
//         nxr_grass_hit nxr_gh = nxr_grass(nxr_grass_c, uv, float(tex.get_width()) / float(tex.get_height()), gl_FragCoord, nxr_grass_weight(nxr_grass_c, reg), tex);
//         if (nxr_gh.kill) discard_fragment();
//   - on the albedo the shader samples:   albedo.rgb = nxr_grass_albedo(nxr_gh, albedo.rgb);
//   - optionally, where the baked light it writes is known: nxr_grass_unlit (below).
// uv is the one the game samples its albedo with, before any parallax moves it; tex is that albedo's texture. gl_FragCoord is the [[position]] input (w = 1 / clip w).
// reg is the NVN texture register of that albedo (the translator names its argument-buffer member fp_t_tcb_<8 + 2 * reg, in hex>): the draw binds a tagged texture
// somewhere among its 2D textures, and only where it is the one this albedo is read from is the surface grass. weight (0..1) is how much of the surface is: a shader
// that blends its albedo with other layers multiplies its blend weight in. Blades thin out as it falls and none is left at 0; the ground is darkened in proportion.
// A terrain shader (no one albedo: land layers under a blend map) calls nxr_grass with its one layer's share of the colour as the weight, or nxr_grass2 with two
// layers, where the shares are known, and passes its whole colour target through nxr_grass_albedo at the end of its body.
// With the constants of mode 0 (every draw that gets no shells) nxr_grass asks for no discard and nxr_grass_albedo returns the albedo it was given, bit for bit.
//
// The shader must run only on a host started with at least one of the hook switches (DM_EXPOSE_SCENE_DEPTH, DM_TEX_DUMP_DIR, DM_TEX_OVERRIDE_DIR): such a host keeps
// constants of mode 0 in buffer 27 for every draw that gets no shells. Without one, buffer 27 is not bound.
//
// What a shell is: the host draws the same triangles again, s = shift_hi whole pixels further up the screen, s growing from shell to shell. Such a fragment has the uv
// and derivatives of the surface point s pixels below it: the root of a blade that passes through this pixel if the blade is long enough on screen. How long a blade
// is on screen is measured here, from derivatives alone (the G-buffer shaders have no eye vector and no known projection):
//   - J = d(uv)/d(pixel) has two singular values. A surface seen at an angle has its texture squeezed along the tilt direction, so the small one, s_min, is the
//     texture's true scale (uv per pixel) and s_min / s_max = cos(view angle).
//   - A blade of length `height` (in uv, that is in texture widths) standing on the surface is height / s_min pixels long, seen side on, and sin(view angle) of that
//     at the angle it is seen at. It points along the squeezed direction; a shell moves along the target's y only, so the surface must be tilted about the screen's
//     horizontal (the ground under an upright camera) and the length counts by that direction's y part.
//   - The surface must face up the screen: 1 / depth (gl_FragCoord.w) grows down the screen. A ceiling, or a wall seen side on, gets no blades.
// This assumes square texels on the surface (the texture's aspect ratio is corrected for) and a perspective camera, as the parallax module of the same shaders does.
//
// The blades. The uv is cut into cells (`density` across a texture width, doubled in size until a cell is NXR_GRASS_CELL_PX deep and NXR_GRASS_WIDE_PX wide on screen,
// so there are fewer and thicker blades, never thinner ones). A cell has one blade or none. A fragment walks the roots between its shell's move and the one before
// (shift_lo) in steps of half a cell's depth at most, up to NXR_GRASS_SUBSTEPS of them, the first step shortened by a per-pixel amount so that what the steps miss
// is not the same row of every blade; at each root it finds the cell's blade, and it is on that blade if, measured in pixels across the screen (J's inverse), it is
// within the blade's half width at that height: a ribbon with a soft taper that never gets thinner than NXR_GRASS_TIP_PX, not a disc in the cell.
//
// The colour. A blade is not the ground's picture pulled up the screen (the first version multiplied the albedo sampled at the shell's own uv: every blade carried
// whatever texel its fragments landed on, in streaks). A blade has one base colour, the albedo at its own root's cell from the mip level where a texel is about a cell,
// so the lawn's painted patches still show through the grass, and from that: darker towards the root, a lighter, yellower tip, and a hue and brightness of its own.
// Where the ground's own colour is not green (a bare patch, a stone) fewer cells have a blade. Blades shorter than NXR_GRASS_FADE_PX on screen thin out and stop at
// NXR_GRASS_MIN_PX: far grass is the game's own.
#ifndef NXR_GRASS_SUBSTEPS
#define NXR_GRASS_SUBSTEPS 8          // roots tried between two shells (1..12)
#endif
#ifndef NXR_GRASS_MIN_PX
#define NXR_GRASS_MIN_PX 5.0          // where a full blade is shorter than this on screen none is drawn
#endif
#ifndef NXR_GRASS_FADE_PX
#define NXR_GRASS_FADE_PX 14.0        // ... and from this length on every cell's blade is
#endif
#ifndef NXR_GRASS_CELL_PX
#define NXR_GRASS_CELL_PX 2.0         // a blade cell is never less deep than this on screen (the squeezed direction)
#endif
#ifndef NXR_GRASS_WIDE_PX
#define NXR_GRASS_WIDE_PX 11.0        // ... nor narrower than this: the cells double in size instead
#endif
#ifndef NXR_GRASS_RADIUS
#define NXR_GRASS_RADIUS 0.30         // a blade's half width at the root, in cell widths
#endif
#ifndef NXR_GRASS_TIP_PX
#define NXR_GRASS_TIP_PX 0.7          // a blade's half width never falls below this many pixels: the tip is a pixel and a half wide, then ends
#endif
#ifndef NXR_GRASS_EMPTY
#define NXR_GRASS_EMPTY 0.22          // the part of the cells that has no blade
#endif
#ifndef NXR_GRASS_LEAN
#define NXR_GRASS_LEAN 0.35           // how far a tip leans from its root without wind, as a fraction of the blade's length; neighbours lean together
#endif
#ifndef NXR_GRASS_WIND_SPEED
#define NXR_GRASS_WIND_SPEED 0.06     // radians of sway per presented frame
#endif
#ifndef NXR_GRASS_TIP_LIGHT
#define NXR_GRASS_TIP_LIGHT 0.60      // how much lighter and yellower the tip is than the blade's base colour
#endif
#ifndef NXR_GRASS_HUE
#define NXR_GRASS_HUE 0.14            // how far a blade's hue goes from its base colour, towards yellow or towards blue-green
#endif
#ifndef NXR_GRASS_DARK
#define NXR_GRASS_DARK 0.06           // a root whose baked light (nxr_grass_unlit) is below this grows no blade
#endif
#ifndef NXR_GRASS_GREEN_LO
#define NXR_GRASS_GREEN_LO -0.02      // (green - the larger of red and blue) / green of the ground under a cell: no blades at or below this,
#endif
#ifndef NXR_GRASS_GREEN_HI
#define NXR_GRASS_GREEN_HI 0.14       // every cell's blade from this on. Set both below -100 to grow blades whatever the ground's colour
#endif

// The host's constants for one draw (nvn_remix_grass.h nxr_grass_params: the same 48 bytes)
struct nxr_grass_params
{
    uint mode;        // 0: not a grass draw. 1: a grass draw's own ground. 2: one of its shells
    float shift_hi;   // a shell: how many pixels up the screen it was moved
    float shift_lo;   // a shell: the same of the shell before it (0 for the first)
    float up_y;       // the screen's up along the target's y: -1 towards row 0, 1 away from it
    float height;     // a blade's length in uv (texture widths)
    float density;    // blade cells across one texture width
    float reach;      // the last shell's move in pixels: the longest a blade is drawn on screen
    float frame;      // the present counter (wraps at 2^20)
    float wind;       // sway of the tip, as a fraction of the blade's length
    float ao;         // how much darker the root is than the tip
    float layer;      // a shell: its number / the number of shells
    uint tex;         // bit r: the 2D texture in the fragment stage's texture register r is one grass.tsv names (registers 0 to 31)
};


// A cell -> three values in 0..1023 / 1023. Integer arithmetic only: the same blades on every GPU and in every frame
static inline float3 nxr_grass_hash(float2 cell)
{
    uint2 q = uint2(int2(cell));
    uint h = (q.x * 0x9E3779B1u) ^ (q.y * 0x85EBCA77u + 0xC2B2AE3Du);
    h ^= h >> 15; h *= 0x2C1B3C6Du; h ^= h >> 12; h *= 0x297A2D39u; h ^= h >> 15;
    return float3(float(h & 0x3FFu), float((h >> 10) & 0x3FFu), float((h >> 20) & 0x3FFu)) * (1.0 / 1023.0);
}

constexpr sampler nxr_grass_smp(filter::linear, mip_filter::linear, address::repeat);

// What nxr_grass found for a fragment. kill: the fragment is a shell's and no blade is here; the caller discards it
struct nxr_grass_hit
{
    uint mode;        // the constants' mode; 0 also where the surface is not grass at all
    bool kill;
    float shade;      // mode 1: the factor for the ground's albedo under the blades, where that ground is green
    float3 colour;    // mode 2: the blade's colour here
    float blend;      // mode 2: how much of it shows, the rest being the albedo the shader sampled (blades fade into the ground's own picture with distance)
};

// 0 for a ground colour that is not grass (a bare patch, a stone), 1 for one that is
static inline float nxr_grass_green(float3 c)
{
    return smoothstep(float(NXR_GRASS_GREEN_LO), float(NXR_GRASS_GREEN_HI), (c.g - max(c.r, c.b)) / max(c.g, 0.004));
}

// 1 when the texture in register reg is a tagged one, else 0: the weight of a shader whose albedo is that texture alone
static inline float nxr_grass_weight(constant nxr_grass_params& g, uint reg)
{
    return reg < 32u && (g.tex >> reg & 1u) != 0u ? 1.0 : 0.0;
}

// The albedo the shader goes on with: its own under mode 0, darkened under the blades for the draw's own surface, the blade's colour in a shell
static inline float3 nxr_grass_albedo(nxr_grass_hit hit, float3 albedo)
{
    if (hit.mode == 0u) return albedo;
    if (hit.mode == 1u) return albedo * mix(1.0, hit.shade, nxr_grass_green(albedo));
    return mix(albedo, hit.colour, hit.blend);
}

// A fourth line of the edit, for a shader that writes the surface's baked light (a light map or baked occlusion term, 0 = unlit) to its G-buffer, at the end of its body:
//         if (nxr_grass_unlit(nxr_gh, baked)) discard_fragment();
// A shell fragment has its root's varyings, the light map's uv among them, so `baked` as the shell computes it is its root's. Where it is near black the ground is one
// the level's bake never lit: geometry the artists buried (Three Houses' lawn meshes run on under the paving and show at a step's edge). The light pass would paint a
// blade there black whatever its albedo, so it is not drawn. Modes 0 and 1: false
static inline bool nxr_grass_unlit(nxr_grass_hit hit, float baked)
{
    return hit.mode == 2u && !(baked >= float(NXR_GRASS_DARK));
}

// Which way and how far a blade's tip goes from above its root, as a fraction of the blade's length, at a place on the surface (in texture widths): a lean that is
// there without wind, the same for neighbours, and the wind's sway
static inline float2 nxr_grass_bend(float2 a, float phase, float wind)
{
    return float2(sin(a.x * 23.0 + a.y * 17.0), cos(a.y * 29.0 - a.x * 13.0)) * float(NXR_GRASS_LEAN)
         + float2(sin(phase + a.x * 9.0 + a.y * 4.0), cos(phase * 0.83 + a.y * 7.0 - a.x * 3.0)) * wind;
}

// nxr_grass with the derivatives it takes handed in (gx, gy: d(uv)/d(pixel) along the target's x and y; wy: dfdy(frag.w)), so a caller that chooses its uv per
// pixel (nxr_grass2) can take them outside the choice. It takes none itself and may be called inside a branch
static inline nxr_grass_hit nxr_grass_at(constant nxr_grass_params& g, float2 uv, float2 gx, float2 gy, float wy, float aspect, float4 frag, float weight, texture2d<float> albedo)
{
    nxr_grass_hit o; o.mode = g.mode; o.kill = false; o.shade = 1.0; o.colour = float3(0.0); o.blend = 0.0;
    if (g.mode == 0u) return o;
    weight = clamp(weight, 0.0, 1.0);
    if (!(weight > 0.0)) { o.kill = g.mode != 1u; o.mode = 0u; return o; }   // no grass here: the draw's own surface as it was, and nothing of its shells

    // The blade's length on screen along the target's y, in pixels; 0 where the surface gets no blades
    float2 ax = float2(gx.x * aspect, gx.y), ay = float2(gy.x * aspect, gy.y);   // texture widths in both directions
    float E = dot(ax, ax), G = dot(ay, ay), F = dot(ax, ay);
    float ht = 0.5 * (E + G), det = ax.x * ay.y - ay.x * ax.y;
    float disc = sqrt(max(ht * ht - det * det, 0.0));
    float s2max = ht + disc, s2min = max(ht - disc, 0.0);   // the squares of J's singular values
    float len = 0.0;
    if (s2min > 1e-20 && wy * g.up_y < 0.0)
    {
        float2 v = E > G ? float2(s2max - G, F) : float2(F, s2max - E);   // the squeezed direction on screen: the eigenvector of J^T J for s2max
        float vl = length(v);
        if (vl > 1e-20)
        {
            float vy = abs(v.y) / vl;
            float sin_view = sqrt(max(1.0 - s2min / s2max, 0.0));
            len = g.height / sqrt(s2min) * sin_view * vy * smoothstep(0.5, 0.8, vy);
        }
    }
    float far = smoothstep(float(NXR_GRASS_MIN_PX), float(NXR_GRASS_FADE_PX), len);   // 0: too far (or too flat on) for blades. 1: every cell's blade
    len = min(len, g.reach);
    if (g.mode == 1u) { o.shade = 1.0 - 0.7 * g.ao * weight * far * far; return o; }   // the ground under the blades: as dark as their roots, fading in with them
    if (!(far > 0.0) || abs(det) < 1e-24) { o.kill = true; return o; }

    // Cells: at least CELL_PX deep and WIDE_PX wide on screen
    float deep = 1.0 / (g.density * sqrt(s2max)), wide = 1.0 / (g.density * sqrt(s2min));
    float lod = clamp(ceil(max(log2(float(NXR_GRASS_CELL_PX) / deep), log2(float(NXR_GRASS_WIDE_PX) / wide))), 0.0, 10.0), grow = exp2(lod);
    float dens = g.density / grow;
    deep *= grow; wide *= grow;
    float present = weight;
    float mip = clamp(log2(float(albedo.get_height()) / dens) + 0.5, 0.0, float(albedo.get_num_mip_levels() - 1u));   // a texel about a cell

    float gap = g.shift_hi - g.shift_lo;
    int n = clamp(int(ceil(gap / max(0.5 * deep, 0.75))), 1, clamp(int(NXR_GRASS_SUBSTEPS), 1, 12));
    float step_px = gap / float(n);
    float jit = fract(52.9829189 * fract(dot(floor(frag.xy), float2(0.06711056, 0.00583715))));   // interleaved gradient noise: where in its step each pixel starts
    float2 up_uv = gy * g.up_y;   // the uv one pixel up the screen, less this one's
    float phase = g.frame * float(NXR_GRASS_WIND_SPEED);
    float idet = 1.0 / (gx.x * gy.y - gy.x * gx.y);
    for (int k = 0; k < n; k++)   // the largest move first: its root is the nearest to the eye
    {
        float d = step_px * (float(k) + jit * (n > 1 ? 1.0 : 0.0));
        float s = g.shift_hi - d;   // this root is s pixels below the fragment
        float hs = s / len;
        if (hs >= 1.0) continue;
        float2 r = uv + up_uv * d;
        float2 a = float2(r.x * aspect, r.y);
        // The tip's move: a lean that neighbours share, and the wind; both grow with the square of the height. The cell is looked up where the blade's root would be
        // if this root were on it at this height
        float2 q = (a + nxr_grass_bend(a, phase, g.wind) * (g.height * hs * hs)) * dens;
        q = float2(0.8572 * q.x - 0.5150 * q.y, 0.5150 * q.x + 0.8572 * q.y);   // the cells turned 31 degrees: their rows line up with neither the texture's nor, mostly, the screen's
        float2 cell = floor(q);
        float3 rnd = nxr_grass_hash(cell);
        float pick = fract(rnd.x * 5.0 + rnd.z * 3.0);   // this cell's own threshold, for everything that thins the blades out
        if (pick < float(NXR_GRASS_EMPTY)) continue;
        float keep = (pick - float(NXR_GRASS_EMPTY)) / (1.0 - float(NXR_GRASS_EMPTY));
        if (present < 1.0 && present <= 0.02 + 0.96 * keep) continue;
        // The blade's own root (a point in its cell), and where this root is from it on screen, in pixels: e.x across, e.y down the target
        float2 c = cell + 0.5 + (rnd.xy - 0.5) * 0.3;
        c = float2(0.8572 * c.x + 0.5150 * c.y, -0.5150 * c.x + 0.8572 * c.y) / dens;   // back to texture widths
        float2 du = float2((a.x - c.x) / aspect, a.y - c.y);
        float2 e = float2(du.x * gy.y - gy.x * du.y, gx.x * du.y - gx.y * du.x) * idet;
        // The fragment's height on that blade: every root of the cell gives the same one, so the blade is one ribbon and not a stack of them
        float h = (s + g.up_y * e.y) / len;
        float t = h / (0.45 + 0.55 * rnd.z);   // this blade's own length: 0.45 to 1 of the full one
        if (t < 0.0 || t >= 1.0) continue;
        float2 bu = nxr_grass_bend(c, phase, g.wind) * (g.height * h * h);
        bu.x /= aspect;
        float across = abs(e.x + (bu.x * gy.y - gy.x * bu.y) * idet);
        float half_px = max(float(NXR_GRASS_RADIUS) * wide * (1.0 - t * t), float(NXR_GRASS_TIP_PX));
        if (across >= half_px) continue;
        // the blade's base colour: the ground at its root, from the mip level where a texel is about a cell
        float3 base = albedo.sample(nxr_grass_smp, float2(c.x / aspect, c.y), level(mip)).rgb;
        float green = nxr_grass_green(base);
        if (green < 1.0 && green * present <= 0.02 + 0.96 * keep) continue;
        float3 col = base * mix(float3(1.0 + float(NXR_GRASS_HUE), 1.0, 1.0 - 1.6 * float(NXR_GRASS_HUE)), float3(1.0 - float(NXR_GRASS_HUE), 1.0, 1.0 + 0.4 * float(NXR_GRASS_HUE)), rnd.x);
        col *= 0.92 + 0.28 * rnd.y;
        col *= mix(1.0 - g.ao * weight, 1.0, smoothstep(0.0, 0.5, t));
        float tip = smoothstep(0.45, 1.0, t) * float(NXR_GRASS_TIP_LIGHT);
        col = col * (1.0 + 0.6 * tip) + float3(0.55, 0.60, 0.05) * (tip * 0.35 * dot(base, float3(0.3, 0.6, 0.1)));
        o.colour = col * (1.0 - 0.25 * (across / half_px) * (across / half_px));   // a little darker towards its edges: it reads as a blade, not a flat sliver
        o.blend = far;
        return o;
    }
    o.kill = true;
    return o;
}

// Call it outside any branch: it takes derivatives. aspect: the albedo texture's width / height. weight: how much of the surface is grass here, 0..1.
// albedo: the texture the surface's colour is read from, at uv
static inline nxr_grass_hit nxr_grass(constant nxr_grass_params& g, float2 uv, float aspect, float4 frag, float weight, texture2d<float> albedo)
{
    return nxr_grass_at(g, uv, dfdx(uv), dfdy(uv), dfdy(frag.w), aspect, frag, weight, albedo);
}

// The same for a surface whose colour is two layers under a per-pixel blend (terrain: two land textures and a blend map), each layer with its own uv and texture.
// w0, w1: each layer's share of the colour here (0..1) times its nxr_grass_weight, so a layer whose texture is not a tagged one counts 0. The surface is grass
// by their sum; the blades stand in the uv of the layer with the larger share, and take their colour from its texture. Call it outside any branch
static inline nxr_grass_hit nxr_grass2(constant nxr_grass_params& g, float4 frag, float2 uv0, float w0, texture2d<float> albedo0, float2 uv1, float w1, texture2d<float> albedo1)
{
    float2 gx0 = dfdx(uv0), gy0 = dfdy(uv0), gx1 = dfdx(uv1), gy1 = dfdy(uv1);
    float wy = dfdy(frag.w);
    float weight = max(w0, 0.0) + max(w1, 0.0);
    if (w1 > w0) return nxr_grass_at(g, uv1, gx1, gy1, wy, float(albedo1.get_width()) / float(max(albedo1.get_height(), 1u)), frag, weight, albedo1);
    return nxr_grass_at(g, uv0, gx0, gy0, wy, float(albedo0.get_width()) / float(max(albedo0.get_height(), 1u)), frag, weight, albedo0);
}
