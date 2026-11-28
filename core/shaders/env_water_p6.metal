// env_water_p6: ripples, Fresnel, sun glitter and depth absorption for an engine's river / pond water.
//
// Injected by core/shader_patcher/water.py at two places (KTGL names; FE3H: SRIVER-GbNPtRrSt and PBDS-CllHfLpvOfRr):
//
// 1. The water surface's G-buffer shader (patcher `water_surface`). Stock: one scrolling normal map sample added
//    to the vertex normal. Here: nxr_water_ripple() adds eight analytic ripple octaves in two layers. Layer A runs
//    on the normal map's own scrolling uv, layer B on the surface's second scrolling uv set, so the two layers move
//    as the game moves its two uv sets (two directions when the game scrolls them differently; no time uniform
//    reaches this shader). Each octave is a periodic polynomial profile, (1 - 4 x^2)^3 with x the
//    turns from the nearest crest (a peaked crest and a long flat trough), differentiated analytically, on a uv bent
//    by one slow wave each way (short, wandering crests); no trigonometry. An octave is faded by the phase it covers
//    in one pixel (a compact stand-in for a wave averaged over a Gaussian pixel, exp(-s^2 f^2 / 2)), so the
//    fine octaves leave before they can alias and the surface is smooth in the distance. The slope variance that
//    was filtered out is given back as roughness: nxr_water_gloss() lowers the G-buffer gloss by Toksvig's rule on
//    the lighting pass's own specular power, 2^(10 gloss + 1).
//
// 2. The water's deferred lighting pass with refraction (patcher `water_light`). Stock: the reflection probe is
//    weighted by gloss * (1 - N.V)^5 (F0 = 0), the lit albedo is mixed to the refracted scene by one grey
//    exp2(-thickness / transparency), and specular does not fade at the shore. Here:
//    * nxr_water_fresnel(): Schlick with F0 = 0.02 for the probe reflection (dark looking down, a mirror at
//      grazing angles);
//    * nxr_water_body(): absorption per channel (red goes first, so deep water turns emerald / teal while shallow
//      water stays clear), the deep colour pulled towards NXR_WATER_DEEP at the game's own brightness, the body
//      scaled by 1 - F, a GGX sun glitter (specular anti-aliased by the normal's screen derivatives, capped), and
//      an edge factor from the water's thickness that takes reflection, glitter and the game's own specular to
//      zero at the shoreline, where the water becomes the refracted scene alone: no seam along the polygon edge.
//
// Every strength at 0 gives back the stock values. Units: linear HDR light buffer, before exposure and tonemap;
// thickness in the game's world units (FE3H: metres).

#ifndef NXR_WATER_STRENGTH
#define NXR_WATER_STRENGTH 1.0            // the whole lighting part (Fresnel, absorption, edge, glitter)
#endif

// ---- surface ---------------------------------------------------------------------------------
#ifndef NXR_WATER_RIPPLE
#define NXR_WATER_RIPPLE 1.0              // 0: the stock normal and gloss
#endif
#ifndef NXR_WATER_TEX_KEEP
#define NXR_WATER_TEX_KEEP 0.35           // how much of the game's own normal map stays under the ripples
#endif
#ifndef NXR_WATER_SLOPE
#define NXR_WATER_SLOPE 0.10              // slope of the first octave (rise over run)
#endif
#ifndef NXR_WATER_FREQ_A
#define NXR_WATER_FREQ_A 14.0             // first octave of layer A, cycles per repeat of the normal map (0.57 m waves on an 8 m repeat)
#endif
#ifndef NXR_WATER_FREQ_B
#define NXR_WATER_FREQ_B 19.0             // first octave of layer B, cycles per unit of the surface uv
#endif
#ifndef NXR_WATER_OCTAVES
#define NXR_WATER_OCTAVES 8               // 8, 6, 4 or 2 (half in each layer); the finest pair goes first. The cost is about linear in it
#endif
#ifndef NXR_WATER_DRAG
#define NXR_WATER_DRAG 0.055              // each octave pushes the next ones along its slope, as a fraction of its wavelength
#endif
#ifndef NXR_WATER_BEND
#define NXR_WATER_BEND 1.3                // how far a first-octave crest wanders along its length, radians of phase (finer octaves wander more)
#endif
#ifndef NXR_WATER_AA
#define NXR_WATER_AA 1.0                  // pixel footprint (Gaussian sigma, pixels) of the octave filter: an octave at 2.6 pixels a wave is gone, at 8 it keeps 0.72
#endif
#ifndef NXR_WATER_TOKSVIG
#define NXR_WATER_TOKSVIG 1.0             // filtered-out slope variance to roughness
#endif

struct nxr_water_rip { float2 xz; float lost; };

// The pixel's footprint in a uv, as the quadratic form that gives the squared uv length a direction covers in one pixel:
// (d.x, d.y) -> d.x^2 q.x + 2 d.x d.y q.y + d.y^2 q.z. ux, uy: the uv's screen derivatives.
static inline float3 nxr_water_footprint(float2 ux, float2 uy)
{
    return float3(fma(ux.x, ux.x, uy.x * uy.x), fma(ux.x, ux.y, uy.x * uy.y), fma(ux.y, ux.y, uy.y * uy.y));
}

// One octave. u: the layer's (bent) uv, q: the pixel's footprint in the uv, d: unit direction, freq: cycles per uv unit.
static inline __attribute__((always_inline)) void nxr_water_octave(float2 u, float3 q, float2 d, float freq, float slope,
                                                                   thread float2& grad, thread float2& drag, thread float& lost)
{
    float k = 6.2831853 * freq * float(NXR_WATER_AA);
    float w = saturate(1.0 - dot(q, (k * k / 6.0) * float3(d.x * d.x, 2.0 * d.x * d.y, d.y * d.y)));   // 1 - AA^2 f^2 / 6, f: the octave's phase per pixel
    w = w * w * w;                                                  // close to exp(-AA^2 f^2 / 2), and exactly 0 from 2.6 pixels a wave down
    float t = freq * dot(d, u + drag);
    float x = t - floor(t + 0.5);                                   // turns from the nearest crest, -0.5..0.5
    float m = fma(-4.0 * x, x, 1.0);
    float g = -6.98771 * x * m * m;                                 // slope of the profile (1 - 4 x^2)^3 (a peaked crest, a long flat trough), peak 1
    grad += d * (slope * w * g);
    drag += d * (g * w * float(NXR_WATER_DRAG) / freq);
    lost += slope * slope * 0.45 * (1.0 - w * w);                   // 0.45: the variance of g over a wave
}

// A layer's uv bent by one slow wave each way, so crests wander and end instead of running in rows. freq: the layer's first
// octave. jac: d(bend.x)/du.y and d(bend.y)/du.x, to carry a gradient taken in the bent uv back to the straight one.
// The wave is the parabola sine 4 z (1 - |z|), z in half turns: no trigonometry in the module's surface part.
static inline __attribute__((always_inline)) float2 nxr_water_bend(float2 u, float freq, thread float2& jac)
{
    float2 fw = freq * float2(0.37, 0.4847), t = fw * u.yx + float2(0.27, 0.05);
    float2 z = 2.0 * (t - floor(t + 0.5));
    float a = float(NXR_WATER_BEND) / (6.2831853 * freq);
    jac = (a * 8.0) * fw * (1.0 - 2.0 * abs(z));
    return u + (a * 4.0) * z * (1.0 - abs(z));
}

// uvn: the normal map's uv. uvs: the surface's other uv set (constant when the game does not feed it: layer B then
// runs on uvn turned a quarter). stock_xz: the stock normal's x and z before it is normalized (vertex normal + map).
// tex_xz: the map's part of it, -1..1.
static inline nxr_water_rip nxr_water_ripple(float2 uvn, float2 uvs, float2 stock_xz, float2 tex_xz)
{
    float2 ax = dfdx(uvn), ay = dfdy(uvn), bx = dfdx(uvs), by = dfdy(uvs);
    float2 ub = uvs;
    if (dot(bx, bx) + dot(by, by) < 1e-14) { ub = float2(-uvn.y, uvn.x) * 1.37; bx = float2(-ax.y, ax.x) * 1.37; by = float2(-ay.y, ay.x) * 1.37; }
    float s = float(NXR_WATER_SLOPE), fa = float(NXR_WATER_FREQ_A), fb = float(NXR_WATER_FREQ_B);
    float2 ja, jb, ga = float2(0.0), gb = float2(0.0), da = float2(0.0), db = float2(0.0);
    float lost = 0.0;
    float3 qa = nxr_water_footprint(ax, ay), qb = nxr_water_footprint(bx, by);
    float2 ua = nxr_water_bend(uvn, fa, ja);
    ub = nxr_water_bend(ub, fb, jb);
    // directions: eight axes an eighth of a half turn apart (from 0.30 radians), dealt between the layers so no two crests run parallel;
    // three are turned round so their steep fronts face the other way
    nxr_water_octave(ua, qa, float2(0.95534, 0.29552), fa, s, ga, da, lost);
    nxr_water_octave(ub, qb, float2(-0.29552, 0.95534), fb, s * 0.9, gb, db, lost);
#if NXR_WATER_OCTAVES >= 4
    nxr_water_octave(ua, qa, float2(0.09257, 0.99571), fa * 1.83, s * 0.72, ga, da, lost);
    nxr_water_octave(ub, qb, float2(0.99571, -0.09257), fb * 1.71, s * 0.66, gb, db, lost);
#endif
#if NXR_WATER_OCTAVES >= 6
    nxr_water_octave(ua, qa, float2(0.88449, -0.46656), fa * 3.1, s * 0.5, ga, da, lost);
    nxr_water_octave(ub, qb, float2(0.46656, 0.88449), fb * 2.9, s * 0.46, gb, db, lost);
#endif
#if NXR_WATER_OCTAVES >= 8
    nxr_water_octave(ua, qa, float2(0.76953, 0.63862), fa * 5.3, s * 0.36, ga, da, lost);
    nxr_water_octave(ub, qb, float2(0.63862, -0.76953), fb * 4.9, s * 0.33, gb, db, lost);
#endif
    float2 grad = float2(fma(ga.y, ja.y, ga.x), fma(ga.x, ja.x, ga.y)) + float2(fma(gb.y, jb.y, gb.x), fma(gb.x, jb.x, gb.y));
    nxr_water_rip r;
    r.xz = stock_xz - float(NXR_WATER_RIPPLE) * (grad + (1.0 - float(NXR_WATER_TEX_KEEP)) * tex_xz);
    r.lost = lost * float(NXR_WATER_RIPPLE);
    return r;
}

// The G-buffer gloss with the filtered-out slope variance added as roughness (Toksvig on the power 2^(10 gloss + 1)).
static inline float nxr_water_gloss(float gloss, float lost)
{
    float g = max(gloss - 0.1 * log2(fma(exp2(fma(gloss, 10.0, 1.0)), lost * float(NXR_WATER_TOKSVIG), 1.0)), 0.0);
    return lost > 0.0 ? g : gloss;
}

// ---- lighting --------------------------------------------------------------------------------
#ifndef NXR_WATER_FRESNEL
#define NXR_WATER_FRESNEL 1.0             // 0: the stock reflection weight
#endif
#ifndef NXR_WATER_F0
#define NXR_WATER_F0 0.02                 // water, index 1.33
#endif
#ifndef NXR_WATER_REFLECT
#define NXR_WATER_REFLECT 1.0             // gain on the probe reflection
#endif
#ifndef NXR_WATER_ABSORB
#define NXR_WATER_ABSORB float3(2.4, 0.72, 0.95)   // per channel, times the game's own thickness / transparency; stock is 1 for all three
#endif
#ifndef NXR_WATER_DEEP
#define NXR_WATER_DEEP float3(0.24, 1.17, 0.88)    // hue of deep water, luma 1: emerald towards teal
#endif
#ifndef NXR_WATER_DEEP_MIX
#define NXR_WATER_DEEP_MIX 0.6            // how far the game's deep colour is pulled to that hue
#endif
#ifndef NXR_WATER_EDGE
#define NXR_WATER_EDGE 0.14               // thickness (world units) over which reflection and specular fade in from the shore
#endif
#ifndef NXR_WATER_SUN
#define NXR_WATER_SUN 0.3                 // GGX sun glitter, 0: off
#endif
#ifndef NXR_WATER_SUN_TIGHT
#define NXR_WATER_SUN_TIGHT 0.35          // its GGX alpha^2 as a fraction of what the G-buffer gloss gives (2 / (2^(10 gloss + 1) + 2)): under 1 is a crisper glint
#endif
#ifndef NXR_WATER_SUN_ROUGH
#define NXR_WATER_SUN_ROUGH 0.11          // and the floor of its roughness
#endif
#ifndef NXR_WATER_SUN_MAX
#define NXR_WATER_SUN_MAX 16.0            // cap, in units of the sun's colour
#endif
#ifndef NXR_WATER_SUN_AA
#define NXR_WATER_SUN_AA 0.25             // normal derivative variance to roughness (specular anti-aliasing)
#endif

static inline float nxr_water_schlick(float c)
{
    float m = saturate(1.0 - c), m2 = m * m;
    return fma(1.0 - float(NXR_WATER_F0), m2 * m2 * m, float(NXR_WATER_F0));
}

// The reflection weight: stock is the game's own, nv the clamped N.V.
static inline float nxr_water_fresnel(float stock, float nv)
{
    return mix(stock, nxr_water_schlick(nv) * float(NXR_WATER_REFLECT), float(NXR_WATER_FRESNEL) * float(NXR_WATER_STRENGTH));
}

// GGX sun highlight in units of the sun's colour. n, v, l: unit world normal, direction to the eye, direction to the sun.
// gloss: the G-buffer's, which the surface shader has already lowered where ripples were filtered out.
static inline float nxr_water_glitter(float3 n, float3 v, float3 l, float gloss)
{
    float3 h = normalize(v + l);
    float nl = saturate(dot(n, l)), nh = saturate(dot(n, h)), vh = saturate(dot(v, h));
    float3 nx = dfdx(n), ny = dfdy(n);
    float r = float(NXR_WATER_SUN_ROUGH);
    float a2 = max(float(NXR_WATER_SUN_TIGHT) * 2.0 / (exp2(fma(gloss, 10.0, 1.0)) + 2.0), r * r * r * r);
    a2 = min(a2 + min(float(NXR_WATER_SUN_AA) * (dot(nx, nx) + dot(ny, ny)), 0.012), 1.0);
    float d = fma(nh * nh, a2 - 1.0, 1.0);
    float ggx = a2 / (3.14159265 * d * d);
    float vis = 0.25 / max(vh * vh, 0.05);                          // Kelemen
    return min(ggx * vis * nxr_water_schlick(vh) * nl, float(NXR_WATER_SUN_MAX));
}

// The water's colour before the game adds its specular, fog and scattering.
//   body:  the stock value (lit albedo mixed to the refracted scene)      lit: the lit albedo alone
//   refr:  the refracted scene sample       od: thickness / transparency, the game's optical depth (< 0: no refraction was taken)
//   transp: the game's transparency (world units)        nv: clamped N.V        sun: the sun's colour        gloss: the G-buffer's
//   spec:  the specular the game adds after this (probe reflection, already weighted by nxr_water_fresnel, and its own highlights)
static inline float3 nxr_water_body(float3 body, float3 lit, float3 refr, float od, float transp, float3 n, float3 v, float nv, float3 l, float3 sun, float3 spec, float gloss)
{
    float3 b = body;
    float edge = 1.0;
    if (od >= 0.0)
    {
        float3 t = exp2(-od * NXR_WATER_ABSORB);
        float3 deep = mix(lit, dot(lit, float3(0.2126, 0.7152, 0.0722)) * NXR_WATER_DEEP, float(NXR_WATER_DEEP_MIX));
        b = mix(deep, refr, t);
        edge = smoothstep(0.0, float(NXR_WATER_EDGE), od * transp);
    }
    float f = nxr_water_schlick(nv) * float(NXR_WATER_FRESNEL);
    float3 glit = sun * (nxr_water_glitter(n, v, l, gloss) * float(NXR_WATER_SUN));
    float3 total = b * (1.0 - f * edge) + (spec + glit) * edge;
    return mix(body, total - spec, float(NXR_WATER_STRENGTH));
}
