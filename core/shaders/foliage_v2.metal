// Foliage V2: clumped, backlit shell grass. A drop-in for shell_grass.metal (the fragment side of nxnative's DM_SHELL_GRASS, branch nxremix-grass2): the same host
// constants (the 48 bytes of nvn_remix_grass.h), the same calls (nxr_grass, nxr_grass_weight, nxr_grass_albedo, nxr_grass_unlit), no host change. Read that file's
// header first for what a shell is and how a blade's length on screen is measured from derivatives; this one says only what is different.
// core/shader_patcher/foliage_v2.py puts it into a G-buffer material shader (patcher `env_pbr_foliage`); core/shaders/preview/foliage_preview.m draws it with no game.
// Not seen live yet: docs/foliage_v2_handoff.md.
//
// The edit to a G-buffer material shader is shell_grass.metal's, with one call changed:
//   - on the albedo the shader samples:   albedo.rgb = nxr_foliage_albedo(nxr_gh, albedo.rgb, light);
//     light: the view-space direction towards the sun (env_pbr's nxr_lv), or float3(0.0) for no backlight. nxr_grass_albedo(hit, rgb) is the same with no light.
// With the constants of mode 0 nxr_grass asks for no discard and both albedo calls return the albedo they were given, bit for bit.
//
// What is new:
//
// 1. Clumps and bare earth. A field over the surface (nxr_fol_field, in the albedo's uv in texture widths, so it stays on the ground as the camera moves and does
//    not repeat with the texture as long as the mesh's uv runs on) gives every place a cover (how many of its cells grow a blade), a height (how tall they are), a
//    bareness and a dryness. Its large shapes are warped sines, its tufts one octave of value noise. Bare patches (NXR_FOL_BALD of the field's range) grow nothing;
//    towards their edge the grass gets short, thin and yellow. Inside the lawn the tuft octave makes dense tall tufts with thin low grass between. The draw's own
//    surface (mode 1) shows the same field from below: brown soil in the bare patches, and under the tufts ground that is darker and browner the denser they are
//    (the root's occlusion). Soil is only made of ground that is green: a stone or a path in the same texture stays what it was.
//
// 2. Blades. One a cell of a jittered grid (smaller cells than shell_grass's: NXR_FOL_DENSITY), each with a tilt, length and width of its own from one hash. A blade
//    is a ribbon with nearly parallel sides that narrows to a point over its upper NXR_FOL_TAPER (never under NXR_FOL_TIP_PX half a pixel wide, never wider than
//    NXR_FOL_SLENDER of its own length), not the blunt strip of shell_grass. NXR_FOL_BLADES 2 or 3 adds a blade tilted to each side by NXR_FOL_SPLAY, looked for in
//    the cell its root would be in (the tilt of its kind undone first), for about a third more time each.
//
// 3. Distance. 1 / gl_FragCoord.w is the view depth (NXR_FOL_UNITS_PER_M of them a metre: Three Houses' are centimetres). From NXR_FOL_LOD_NEAR on blades thin out,
//    get shorter and fade into the game's own albedo, and from NXR_FOL_LOD_FAR (25 m) a shell fragment is discarded by the first test in the function, before any
//    derivative work. The host still rasterises every shell (how many: DM_SHELL_GRASS_LAYERS, 8 to 16 for this module); to draw none past the far distance it would
//    have to cull by draw, which is a host change (the handoff note proposes it).
//
// 4. Light. A G-buffer shader does not light anything, so the blade's light goes into its albedo, which the deferred light pass then multiplies by sun and ambient:
//    - root occlusion: a blade is dark and soil-coloured at its foot (mode 2) and stands on darkened ground (mode 1);
//    - backlight: pow(saturate(dot(-L, V)), NXR_FOL_SSS_POWER), warm (NXR_FOL_SSS_TINT), strongest at the thin tip and none at the foot. L and V are first pressed
//      towards the ground plane (NXR_FOL_SSS_FLATTEN): a blade is an upright sheet, and what counts for light coming through it is whether the eye faces the sun's
//      side, not how high either is. V is the pixel's view ray, rebuilt from gl_FragCoord and the camera (NXR_FOL_VIEWPORT, NXR_FOL_TAN_HALF_FOV_Y, as the parallax
//      module does); the ground's normal comes from the same derivatives. An albedo target clamps at 1, so the glow is what fits under it.
//
// 5. Wind. A gust is a band that travels along NXR_FOL_WIND_DIR (a direction in the albedo's uv): a wave of the distance along the wind, its front bent by a slow
//    wave across it, sharpened into separate bands. Blades lean downwind by the constants' `wind` times the gust, flutter a little while it passes, and catch a
//    little more light (nxr_fol_wind). Between gusts they stand in their own lean.
//
// Cost (docs/foliage_v2_handoff.md has the numbers): about 1.1 times shell_grass's at the same shell count. What keeps it there, in the order a shell fragment meets
// it: the far distance, then too short on screen, then one read of the field (bare earth, and shells above the tallest blade the place can grow, end here), one of
// the wind, and at most NXR_GRASS_SUBSTEPS roots with one hash each. Nothing is looked up for a candidate blade but that hash; the field and the wind are taken
// where the fragment is, which a blade's fragments share to within its lean. The field's and the wind's waves are parabolas (nxr_fol_sin), every hash is one round,
// the albedo is read once, on a hit, and the eye and the ground's normal are worked out only then.
#ifndef NXR_GRASS_SUBSTEPS
#define NXR_GRASS_SUBSTEPS 3          // roots tried between two shells (1..12)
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
#define NXR_GRASS_WIDE_PX 9.0        // ... nor narrower than this: the cells double in size instead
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
#ifndef NXR_GRASS_LEAN
#define NXR_GRASS_LEAN 0.30           // how far a tip leans from its root without wind, as a fraction of the blade's length; neighbours lean together
#endif
#ifndef NXR_GRASS_WIND_SPEED
#define NXR_GRASS_WIND_SPEED 0.10     // radians of gust phase per presented frame
#endif
#ifndef NXR_GRASS_HUE
#define NXR_GRASS_HUE 0.12            // how far a blade's hue goes from its base colour, towards yellow or towards blue-green
#endif
// clumps and bare earth
#ifndef NXR_FOL_MACRO
#define NXR_FOL_MACRO 1.3             // the field's first octave: features across one texture width (bare patches, dry areas)
#endif
#ifndef NXR_FOL_CLUMP
#define NXR_FOL_CLUMP 6.1             // its second: tufts, and what breaks the bare patches' outlines
#endif
#ifndef NXR_FOL_BALD
#define NXR_FOL_BALD 0.25             // the field value below which the ground is bare (0: no bare patches; 0.5: half the lawn)
#endif
#ifndef NXR_FOL_BALD_EDGE
#define NXR_FOL_BALD_EDGE 0.07        // how soft a bare patch's edge is, in field values
#endif
#ifndef NXR_FOL_THIN
#define NXR_FOL_THIN 0.60             // the part of the cells that grows a blade between the tufts (1: an even carpet)
#endif
#ifndef NXR_FOL_SOIL
#define NXR_FOL_SOIL float3(0.46, 0.33, 0.21)   // bare earth, as a factor of the ground's own brightness
#endif
#ifndef NXR_FOL_SOIL_GAIN
#define NXR_FOL_SOIL_GAIN 0.95
#endif
// blades
#ifndef NXR_FOL_BLADES
#define NXR_FOL_BLADES 1              // blades a cell can grow (1..3): 1 is one jittered blade a cell, 2 and 3 add a tilted one to each side (about a third more time each)
#endif
#ifndef NXR_FOL_DENSITY
#define NXR_FOL_DENSITY 1.45          // blade cells across a texture width, as a factor of the constants' density: one blade a cell wants smaller cells than Phase 3's
#endif
#ifndef NXR_FOL_SPLAY
#define NXR_FOL_SPLAY 0.30            // the tilt of a cell's side blades: how far the tip is to the side, as a fraction of the blade's length
#endif
#ifndef NXR_FOL_RADIUS
#define NXR_FOL_RADIUS 0.21           // a blade's half width at the root, in cell widths
#endif
#ifndef NXR_FOL_SLENDER
#define NXR_FOL_SLENDER 0.095         // ... and never more than this part of the blade's own length on screen
#endif
#ifndef NXR_FOL_TAPER
#define NXR_FOL_TAPER 0.55            // the upper part of a blade over which it narrows to its point; below it the sides run nearly parallel
#endif
#ifndef NXR_FOL_TIP_PX
#define NXR_FOL_TIP_PX 0.55           // a blade's half width never falls below this many pixels
#endif
#ifndef NXR_FOL_TIP_LIGHT
#define NXR_FOL_TIP_LIGHT 0.55        // how much lighter and yellower the tip is than the blade's base colour
#endif
#ifndef NXR_FOL_ROOT_AO
#define NXR_FOL_ROOT_AO 1.7           // the constants' `ao` times this is how dark a blade's foot is (capped at 0.92)
#endif
// distance
#ifndef NXR_FOL_UNITS_PER_M
#define NXR_FOL_UNITS_PER_M 100.0     // view depth units per metre: Three Houses' are centimetres
#endif
#ifndef NXR_FOL_LOD_NEAR
#define NXR_FOL_LOD_NEAR 12.0         // metres: blades start to thin out and fade into the ground's own picture
#endif
#ifndef NXR_FOL_LOD_FAR
#define NXR_FOL_LOD_FAR 25.0          // metres: no blade from here on. <= 0: no distance LOD
#endif
// light
#ifndef NXR_FOL_VIEWPORT
#define NXR_FOL_VIEWPORT float2(3840.0, 2160.0)   // the G-buffer's size in pixels (gl_FragCoord's range)
#endif
#ifndef NXR_FOL_TAN_HALF_FOV_Y
#define NXR_FOL_TAN_HALF_FOV_Y 0.36397            // tan(vertical fov / 2) of the camera drawing the G-buffer (Three Houses' exploration camera: 40 degrees)
#endif
#ifndef NXR_FOL_SSS_STRENGTH
#define NXR_FOL_SSS_STRENGTH 1.8      // the backlight's gain at a tip seen straight against the sun (0: none)
#endif
#ifndef NXR_FOL_SSS_POWER
#define NXR_FOL_SSS_POWER 4.0         // k of pow(saturate(dot(-L, V)), k): larger keeps the glow closer to the sun's side
#endif
#ifndef NXR_FOL_SSS_FLATTEN
#define NXR_FOL_SSS_FLATTEN 0.65      // how much of L's and V's height above the ground is taken out before the dot (0: the plain formula)
#endif
#ifndef NXR_FOL_SSS_TINT
#define NXR_FOL_SSS_TINT float3(1.00, 0.64, 0.14)   // light that came through a blade
#endif
// wind
#ifndef NXR_FOL_WIND_DIR
#define NXR_FOL_WIND_DIR float2(0.80, 0.60)   // where the wind goes, in the albedo's uv
#endif
#ifndef NXR_FOL_GUST_FREQ
#define NXR_FOL_GUST_FREQ 4.2         // radians of gust band per texture width along the wind (a band every 1.5 widths)
#endif
#ifndef NXR_FOL_GUST_GAIN
#define NXR_FOL_GUST_GAIN 2.2         // a gust's lean, in units of the constants' `wind`
#endif
#ifndef NXR_FOL_GUST_SHEEN
#define NXR_FOL_GUST_SHEEN 0.16       // how much lighter bent blades are in a gust
#endif

// The host's constants for one draw (nvn_remix_grass.h nxr_grass_params: the same 48 bytes as shell_grass.metal's)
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

constexpr sampler nxr_grass_smp(filter::linear, mip_filter::linear, address::repeat);

// What nxr_grass found for a fragment. kill: the fragment is a shell's and no blade is here; the caller discards it
struct nxr_grass_hit
{
    uint mode;        // the constants' mode; 0 also where the surface is not grass at all
    bool kill;
    float shade;      // mode 1: the factor for the ground's albedo under the blades, where that ground is green
    float soil;       // mode 1: how much of the ground is soil here (bare patches fully, under tufts partly)
    float3 colour;    // mode 2: the blade's colour here, without the backlight. mode 1: the soil's tint
    float blend;      // mode 2: how much of it shows, the rest being the albedo the shader sampled (blades fade into the ground's own picture with distance)
    float thin;       // mode 2: how much light comes through the blade here (0 at its foot, 1 at the tip)
    float3 view;      // mode 2: the unit vector from the fragment towards the eye, in view space
    float3 up;        // mode 2: the ground's normal in view space, on the eye's side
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

// The backlight's factor for a blade's colour: light (view space, towards the sun; 0 for none) seen through a blade from the far side
static inline float3 nxr_foliage_backlight(nxr_grass_hit hit, float3 light)
{
    float ll = dot(light, light);
    if (!(ll > 0.0) || !(hit.thin > 0.0)) return float3(1.0);
    float3 l = light * rsqrt(ll);
    float high = dot(l, hit.up);
    float3 lf = normalize(l - hit.up * (high * float(NXR_FOL_SSS_FLATTEN)));
    float3 vf = normalize(hit.view - hit.up * (dot(hit.view, hit.up) * float(NXR_FOL_SSS_FLATTEN)));
    float back = pow(saturate(dot(-lf, vf)), float(NXR_FOL_SSS_POWER)) * smoothstep(-0.05, 0.12, high);   // nothing from a sun under the ground
    return 1.0 + float3(NXR_FOL_SSS_TINT) * (float(NXR_FOL_SSS_STRENGTH) * back * hit.thin);
}

// The albedo the shader goes on with: its own under mode 0, soil and root shade for the draw's own surface, the blade's colour with its backlight in a shell
static inline float3 nxr_foliage_albedo(nxr_grass_hit hit, float3 albedo, float3 light)
{
    if (hit.mode == 0u) return albedo;
    if (hit.mode == 1u)
    {
        float green = nxr_grass_green(albedo);
        float3 soil = hit.colour * (float(NXR_FOL_SOIL_GAIN) * dot(albedo, float3(0.30, 0.59, 0.11)) / 0.42);   // 0.42: the tint's own brightness, about
        return mix(albedo, soil, hit.soil * green) * mix(1.0, hit.shade, green);
    }
    return mix(albedo, hit.colour * nxr_foliage_backlight(hit, light), hit.blend);
}

// shell_grass.metal's call: no backlight
static inline float3 nxr_grass_albedo(nxr_grass_hit hit, float3 albedo)
{
    return nxr_foliage_albedo(hit, albedo, float3(0.0));
}

// See shell_grass.metal: no blade from a root the level's bake never lit. Modes 0 and 1: false
static inline bool nxr_grass_unlit(nxr_grass_hit hit, float baked)
{
    return hit.mode == 2u && !(baked >= float(NXR_GRASS_DARK));
}

// A lattice point -> three values in 0..1023 / 1023: one round where shell_grass.metal's hash has two. Every hash a shell fragment takes (the field's corners,
// a cell's blade) is this one: they were the larger part of the cost
static inline float3 nxr_fol_lattice(float2 p)
{
    uint2 q = uint2(int2(p));
    uint h = q.x * 0x9E3779B1u + q.y * 0x85EBCA77u;
    h ^= h >> 15; h *= 0x2C1B3C6Du; h ^= h >> 13;
    return float3(float(h & 0x3FFu), float((h >> 10) & 0x3FFu), float((h >> 20) & 0x3FFu)) * (1.0 / 1023.0);
}

// A sine for shapes, not for geometry: the parabola through sin's zeros and peaks (within 0.06 of it), for a fract, an abs and two multiplies. The field and
// the wind take ten of these a shell fragment
static inline float nxr_fol_sin(float x) { float g = fract(x * 0.15915494) - 0.5; return -16.0 * g * (0.5 - abs(g)); }
static inline float2 nxr_fol_sin(float2 x) { float2 g = fract(x * 0.15915494) - 0.5; return -16.0 * g * (0.5 - abs(g)); }

// Three independent smooth values in 0..1 at a place: value noise, one hash a corner
static inline float3 nxr_fol_noise(float2 p)
{
    float2 i = floor(p), f = p - i;
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(nxr_fol_lattice(i), nxr_fol_lattice(i + float2(1.0, 0.0)), f.x),
               mix(nxr_fol_lattice(i + float2(0.0, 1.0)), nxr_fol_lattice(i + float2(1.0, 1.0)), f.x), f.y);
}

// What grows at a place on the surface (a: the albedo's uv in texture widths)
struct nxr_fol_place
{
    float cover;      // the part of the cells that grows a blade: 0 on bare earth, NXR_FOL_THIN between tufts, 1 in one
    float tall;       // the tallest blade here, as a part of the constants' height
    float bare;       // 1 on bare earth, 0 in the lawn
    float dry;        // 0 lush, 1 dry: yellower, shorter
    float earth;      // how much of the ground itself is soil: all of a bare patch, and its trodden edge under the thin grass there
};

static inline nxr_fol_place nxr_fol_field(float2 a)
{
    // The large shapes (bare patches, dry areas) are warped sines, the tufts one octave of value noise: four hashes a shell fragment, where two octaves of noise took eight
    float2 p = a * float(NXR_FOL_MACRO);
    float2 w = nxr_fol_sin(p.yx * float2(2.3, 1.9) + float2(1.3, 4.1));
    float3 n2 = nxr_fol_noise(float2(0.829 * a.x - 0.559 * a.y, 0.559 * a.x + 0.829 * a.y) * float(NXR_FOL_CLUMP) + float2(3.7, 41.9));
    float big = 0.5 + 0.25 * (nxr_fol_sin(p.x * 3.1 + 1.7 * w.x + 0.6) + nxr_fol_sin(p.y * 2.7 + 1.5 * w.y + 2.9) * nxr_fol_sin(p.x * 1.3 - p.y * 0.9 + w.x));
    float m = 0.66 * big + 0.34 * n2.y;
    float edge = max(float(NXR_FOL_BALD_EDGE), 1e-3);
    nxr_fol_place o;
    o.bare = 1.0 - smoothstep(float(NXR_FOL_BALD), float(NXR_FOL_BALD) + edge, m);
    float rim = smoothstep(float(NXR_FOL_BALD) + 0.5 * edge, float(NXR_FOL_BALD) + 0.5 * edge + 0.16, m);   // 0 at a bare patch's edge, 1 well inside the lawn
    float tuft = smoothstep(0.28, 0.68, 0.80 * n2.x + 0.20 * n2.z);
    o.cover = (1.0 - o.bare) * mix(float(NXR_FOL_THIN), 1.0, tuft) * mix(0.45, 1.0, rim);
    o.tall = (1.0 - o.bare) * mix(0.35, 1.0, rim) * mix(0.50, 1.0, 0.65 * tuft + 0.35 * (0.5 + 0.5 * w.y));
    o.earth = saturate(o.bare + 0.60 * (1.0 - rim));
    o.dry = saturate(0.75 * (1.0 - rim) + 0.9 * smoothstep(0.15, 0.85, w.x) * (1.0 - 0.5 * tuft));
    return o;
}

// Which way and how far a blade's tip goes from above its root, as a fraction of the blade's length, at a place on the surface (in texture widths): the lean it has
// without wind (neighbours share it) and the wind's. gust: 0 between gusts, 1 in the middle of one
static inline float2 nxr_fol_wind(float2 a, float phase, float wind, thread float& gust)
{
    float2 dir = normalize(float2(NXR_FOL_WIND_DIR));
    float along = dot(a, dir), across = dot(a, float2(-dir.y, dir.x));
    float f = float(NXR_FOL_GUST_FREQ);
    float2 sw = nxr_fol_sin(float2(across * f * 0.37 + phase * 0.21, along * f * 2.9 + across * f * 1.3 - phase * 2.3));   // sw.x bends the fronts, sw.y is the flutter
    float w = saturate(0.5 + 0.5 * nxr_fol_sin(along * f - phase + 1.2 * sw.x));
    gust = w * w * w * (w * (6.0 * w - 15.0) + 10.0);                                                           // bands with calm between them
    float2 lean = nxr_fol_sin(float2(a.x * 11.0 + a.y * 7.0, a.y * 13.0 - a.x * 5.0 + 1.5708)) * float(NXR_GRASS_LEAN);
    return lean + (dir * (0.15 + float(NXR_FOL_GUST_GAIN) * gust) + float2(-dir.y, dir.x) * (0.25 * gust * sw.y)) * wind;
}

// Call it outside any branch: it takes derivatives. aspect: the albedo texture's width / height. weight: how much of the surface is grass here, 0..1.
// albedo: the texture the surface's colour is read from, at uv
static inline nxr_grass_hit nxr_grass(constant nxr_grass_params& g, float2 uv, float aspect, float4 frag, float weight, texture2d<float> albedo)
{
    nxr_grass_hit o; o.mode = g.mode; o.kill = false; o.shade = 1.0; o.soil = 0.0; o.colour = float3(0.0); o.blend = 0.0; o.thin = 0.0;
    o.view = float3(0.0, 0.0, 1.0); o.up = float3(0.0, 1.0, 0.0);
    float2 gx = dfdx(uv), gy = dfdy(uv);
    float2 gw = float2(dfdx(frag.w), dfdy(frag.w));
    if (g.mode == 0u) return o;
    weight = clamp(weight, 0.0, 1.0);
    if (!(weight > 0.0)) { o.kill = g.mode != 1u; o.mode = 0u; return o; }   // no grass here: the draw's own surface as it was, and nothing of its shells

    // Distance: nothing past the far distance, before any other work
    float near_k = 1.0;
    if (float(NXR_FOL_LOD_FAR) > 0.0 && frag.w > 0.0)
    {
        float dist = 1.0 / (frag.w * float(NXR_FOL_UNITS_PER_M));
        if (dist >= float(NXR_FOL_LOD_FAR)) { o.kill = g.mode != 1u; o.mode = 0u; return o; }
        near_k = 1.0 - smoothstep(min(float(NXR_FOL_LOD_NEAR), float(NXR_FOL_LOD_FAR) - 1e-3), float(NXR_FOL_LOD_FAR), dist);
    }

    // The blade's length on screen along the target's y, in pixels; 0 where the surface gets no blades (shell_grass.metal)
    float2 ax = float2(gx.x * aspect, gx.y), ay = float2(gy.x * aspect, gy.y);   // texture widths in both directions
    float E = dot(ax, ax), G = dot(ay, ay), F = dot(ax, ay);
    float ht = 0.5 * (E + G), det = ax.x * ay.y - ay.x * ax.y;
    float disc = sqrt(max(ht * ht - det * det, 0.0));
    float s2max = ht + disc, s2min = max(ht - disc, 0.0);   // the squares of J's singular values
    float len = 0.0;
    if (s2min > 1e-20 && gw.y * g.up_y < 0.0)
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
    float far = smoothstep(float(NXR_GRASS_MIN_PX), float(NXR_GRASS_FADE_PX), len) * near_k;   // 0: too far (or too flat on) for blades. 1: every cell's blade
    len = min(len, g.reach);
    // Too far or too flat on for blades: the ground as it was and no shell, before the field is read
    if (!(far > 0.0) || abs(det) < 1e-24 || !(len > 0.0)) { o.kill = g.mode != 1u; return o; }
    if (g.mode == 2u && g.shift_lo >= len * (0.55 + 0.60 * near_k)) { o.kill = true; return o; }
    float2 a0 = float2(uv.x * aspect, uv.y);
    nxr_fol_place here = nxr_fol_field(a0);
    here.tall *= 0.40 + 0.60 * near_k;   // shorter as they thin out with distance: the upper shells end early out there
    if (g.mode == 1u)
    {
        // the ground: soil where nothing grows, and under the blades darker and browner the more of them there are; all of it fades in with the blades
        float k = weight * far;
        o.soil = k * saturate(here.earth + 0.38 * here.cover);
        o.shade = 1.0 - k * (0.85 * g.ao * here.cover * (0.5 + 0.5 * here.tall) + 0.12 * here.bare * (1.0 - nxr_fol_noise(a0 * 71.0).x));   // clods in the bare earth
        o.colour = float3(NXR_FOL_SOIL) * mix(0.72, 1.0, here.bare);                                                                      // damp under cover
        return o;
    }
    // Nothing grows here, or nothing this tall: the lowest root this fragment could be on is shift_lo pixels below it
    if (here.cover <= 0.004 || g.shift_lo >= len * (here.tall + 0.15)) { o.kill = true; return o; }

    // Cells: at least CELL_PX deep and WIDE_PX wide on screen
    float density = g.density * float(NXR_FOL_DENSITY);
    float deep = 1.0 / (density * sqrt(s2max)), wide = 1.0 / (density * sqrt(s2min));
    float lod = clamp(ceil(max(log2(float(NXR_GRASS_CELL_PX) / deep), log2(float(NXR_GRASS_WIDE_PX) / wide))), 0.0, 10.0), grow = exp2(lod);
    float dens = density / grow;
    deep *= grow; wide *= grow;
    float present = weight * near_k;
    float mip = clamp(log2(float(albedo.get_height()) / dens) + 0.5, 0.0, float(albedo.get_num_mip_levels() - 1u));   // a texel about a cell
    int blades = clamp(int(NXR_FOL_BLADES), 1, 3);
    if (len < 20.0) blades = 1; else if (len < 36.0) blades = min(blades, 2);   // short on screen: fewer of them

    float gap = g.shift_hi - g.shift_lo;
    int n = clamp(int(ceil(gap / max(0.5 * deep, 0.75))), 1, clamp(int(NXR_GRASS_SUBSTEPS), 1, 12));
    float step_px = gap / float(n);
    float jit = fract(52.9829189 * fract(dot(floor(frag.xy), float2(0.06711056, 0.00583715))));   // interleaved gradient noise: where in its step each pixel starts
    float2 up_uv = gy * g.up_y;   // the uv one pixel up the screen, less this one's
    float phase = g.frame * float(NXR_GRASS_WIND_SPEED);
    float idet = 1.0 / (gx.x * gy.y - gy.x * gx.y);
    float gust0;
    float2 bend0 = nxr_fol_wind(a0, phase, g.wind, gust0);   // the lean and the wind where the fragment is
    for (int k = 0; k < n; k++)   // the largest move first: its root is the nearest to the eye
    {
        float d = step_px * (float(k) + jit * (n > 1 ? 1.0 : 0.0));
        float s = g.shift_hi - d;   // this root is s pixels below the fragment
        float hs = s / len;
        if (hs >= here.tall + 0.15) continue;
        float2 r = uv + up_uv * d;
        float2 a = float2(r.x * aspect, r.y);
        float2 ab = a + bend0 * (g.height * hs * hs);
        for (int b = 0; b < blades; b++)
        {
            // This kind of blade's tilt (0: upright, 1: to the left, 2: to the right), undone to find the cell its root is in
            float tilt = b == 0 ? 0.0 : b == 1 ? -float(NXR_FOL_SPLAY) : float(NXR_FOL_SPLAY);
            float2 q = (ab + ax * (tilt * s)) * dens;
            q = float2(0.8572 * q.x - 0.5150 * q.y, 0.5150 * q.x + 0.8572 * q.y);   // the cells turned 31 degrees: their rows line up with neither the texture's nor, mostly, the screen's
            float2 cell = floor(q);
            float3 rnd = nxr_fol_lattice(cell + float2(float(b) * 37.0, float(b) * 71.0));
            float pick = fract(rnd.x * 5.0 + rnd.z * 3.0);   // this blade's own threshold, for everything that thins the blades out
            if (present * here.cover <= 0.02 + 0.96 * pick) continue;
            // The blade's own root (a point near the middle of its cell: a cell's blades fan out from nearly one place), and where this root is from it on screen,
            // in pixels: e.x across, e.y down the target
            float2 c = cell + 0.5 + (rnd.xy - 0.5) * 0.62;
            c = float2(0.8572 * c.x + 0.5150 * c.y, -0.5150 * c.x + 0.8572 * c.y) / dens;   // back to texture widths
            float2 du = float2((a.x - c.x) / aspect, a.y - c.y);
            float2 e = float2(du.x * gy.y - gy.x * du.y, gx.x * du.y - gx.y * du.x) * idet;
            // The fragment's height on that blade: every root of the cell gives the same one, so the blade is one ribbon and not a stack of them
            float h = (s + g.up_y * e.y) / len;
            if (h < 0.0) continue;
            float own = tilt * (0.70 + 0.60 * rnd.y) + (rnd.x - 0.5) * (blades == 1 ? 0.40 : 0.14);   // its own tilt, about its kind's
            float wide_px = float(NXR_FOL_RADIUS) * wide * (0.75 + 0.5 * rnd.y);
            // What grows here and the wind are taken where the fragment is, not at the blade's root: a blade's fragments have nearly its root's uv (a shell
            // fragment carries the uv of the ground under it), both fields are smooth over a blade, and a lookup for every candidate cost more than all the rest
            float own_len = max(here.tall * (0.50 + 0.50 * rnd.z) * (1.0 - 0.25 * here.dry), 0.06);
            float t = h / own_len;
            if (t >= 1.0) continue;
            float2 bu = bend0 * (g.height * h * h);
            bu.x /= aspect;
            float across = abs(e.x + own * (h * len) + (bu.x * gy.y - gy.x * bu.y) * idet);
            float shape = min((1.0 - t) / max(float(NXR_FOL_TAPER), 0.05), 1.0);   // parallel sides, then a point
            float root_px = min(wide_px, float(NXR_FOL_SLENDER) * own_len * len);   // never a cone: a short blade is a narrow one
            float half_px = max(root_px * (0.25 + 0.75 * shape) * sqrt(shape), float(NXR_FOL_TIP_PX) * min(shape * 4.0, 1.0));
            if (across >= half_px) continue;
            // the blade's base colour: the ground at its root, from the mip level where a texel is about a cell
            float3 base = albedo.sample(nxr_grass_smp, float2(c.x / aspect, c.y), level(mip)).rgb;
            float green = nxr_grass_green(base);
            if (green < 1.0 && green * present <= 0.02 + 0.96 * pick) continue;
            float hue = float(NXR_GRASS_HUE);
            float3 col = base * mix(float3(1.0 + hue, 1.0, 1.0 - 1.6 * hue), float3(1.0 - hue, 1.0, 1.0 + 0.4 * hue), rnd.x);
            col = mix(col, dot(col, float3(0.30, 0.59, 0.11)) * float3(1.42, 1.08, 0.42), 0.55 * here.dry);            // dry grass: straw
            col *= 0.90 + 0.30 * rnd.y;
            float tip = smoothstep(0.40, 1.0, t) * float(NXR_FOL_TIP_LIGHT);
            col = col * (1.0 + 0.6 * tip) + float3(0.55, 0.60, 0.05) * (tip * 0.35 * dot(base, float3(0.3, 0.6, 0.1)));
            // the foot: in its neighbours' shade, darker in a dense tuft, and soil-coloured where it meets the ground
            float foot = 1.0 - smoothstep(0.0, 0.55, t);
            float ao = min(g.ao * float(NXR_FOL_ROOT_AO) * (0.65 + 0.35 * here.cover), 0.92) * weight;
            col = mix(col, dot(col, float3(0.30, 0.59, 0.11)) * float3(NXR_FOL_SOIL) / 0.42, 0.45 * foot * foot) * (1.0 - ao * foot);
            col *= 1.0 + float(NXR_FOL_GUST_SHEEN) * gust0 * t;                                                        // a gust shows as a lighter band
            float x = across / half_px;
            o.colour = col * (1.0 - 0.28 * x * x);   // a little darker towards its edges: it reads as a blade, not a flat sliver
            o.thin = smoothstep(0.12, 0.85, t) * (0.75 + 0.25 * x);
            o.blend = far;
            // The eye and the ground's normal in view space, from the pixel's ray and the depth's derivatives (the parallax module's frame)
            float pa = 2.0 * float(NXR_FOL_TAN_HALF_FOV_Y) / float2(NXR_FOL_VIEWPORT).y;
            float2 pc = frag.xy - 0.5 * float2(NXR_FOL_VIEWPORT);
            float3 ray = float3(pa * pc.x, -pa * pc.y, -1.0);
            o.view = normalize(-ray);
            if (frag.w > 0.0)
            {
                float3 nn = cross(float3(pa, 0.0, 0.0) - ray * (gw.x / frag.w), float3(0.0, -pa, 0.0) - ray * (gw.y / frag.w));
                float nl = length(nn);
                if (nl > 0.0) o.up = dot(nn, o.view) < 0.0 ? -nn / nl : nn / nl;
            }
            return o;
        }
    }
    o.kill = true;
    return o;
}
