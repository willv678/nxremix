// env_water_p6: ripples, Fresnel, sun glitter and depth absorption for an engine's river / pond water.
//
// Injected by core/shader_patcher/water.py at two places (KTGL names; FE3H: SRIVER-GbNPtRrSt and PBDS-CllHfLpvOfRr):
//
// 1. The water surface's G-buffer shader (patcher `water_surface`). Stock: one scrolling normal map sample added
//    to the vertex normal. Here: nxr_water_ripple() adds analytic ripple octaves in two layers (three octaves by
//    default, up to eight). Layer A runs on the normal map's own scrolling uv, layer B on the surface's second
//    scrolling uv set, so the two layers move as the game moves its two uv sets (two directions when the game
//    scrolls them differently; no time uniform reaches this shader). Each octave is a periodic polynomial profile,
//    (1 - 4 x^2)^3 with x the turns from the nearest crest (a peaked crest and a long flat trough), differentiated
//    analytically, with its crest line pushed by the crossing octave before it (short, wandering crests). No
//    trigonometry, exponential, root or division in the ripples. An octave is faded by the phase it covers in one
//    pixel, per direction (a compact weight that stays under a wave averaged over a Gaussian pixel,
//    exp(-s^2 f^2 / 2)), so the fine octaves leave before they can alias and the surface is smooth in the distance.
//    The slope variance that was filtered out is given back as roughness: nxr_water_gloss() lowers the G-buffer
//    gloss by a fit to Toksvig's rule on the lighting pass's own specular power, 2^(10 gloss + 1).
//
// 2. The water's deferred lighting pass with refraction (patcher `water_light`). Stock: the reflection probe is
//    weighted by gloss * (1 - N.V)^5 (F0 = 0), the lit albedo is mixed to the refracted scene by one grey
//    exp2(-thickness / transparency), and specular does not fade at the shore. Here:
//    * nxr_water_fresnel(): Schlick with F0 = 0.02 for the probe reflection (dark looking down, a mirror at
//      grazing angles);
//    * nxr_water_body(): absorption per channel (red goes first, so deep water turns emerald / teal while shallow
//      water stays clear), the game's deep colour tinted by NXR_WATER_DEEP (luma 1), the body scaled by 1 - F, a
//      GGX sun glitter (from three cosines the pass already has, one division; its lobe from the gloss the surface
//      shader lowered where it filtered; capped), and an edge factor from the water's thickness that takes
//      reflection, glitter and the game's own specular to zero at the shoreline, where the water becomes the
//      refracted scene alone: no seam along the polygon edge.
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
#define NXR_WATER_OCTAVES 3               // 2, 3, 4, 6 or 8, dealt between the two layers: the cost is about linear in it (docs/water_handoff.md).
                                          // 3 and 4 add the second octave to layer A, then B; 6 adds a finer pair; 8 one in between
#endif
#ifndef NXR_WATER_LACUNARITY
#define NXR_WATER_LACUNARITY 2.3          // frequency of each layer's second octave over its first
#endif
#ifndef NXR_WATER_WANDER
#define NXR_WATER_WANDER 0.45             // how far an octave's crest line is pushed by the crossing octave before it, in wavelengths
#endif
#ifndef NXR_WATER_AA
#define NXR_WATER_AA 1.0                  // pixel footprint (Gaussian sigma, pixels) of the octave filter: an octave at 4.4 pixels a wave is gone, at 8 it keeps 0.69
#endif
#ifndef NXR_WATER_TOKSVIG
#define NXR_WATER_TOKSVIG 1.0             // filtered-out slope variance to roughness
#endif

struct nxr_water_rip { float2 xz; float lost; };

// The pixel's footprint in a uv, as the quadratic form that gives the squared uv length a direction covers in one pixel:
// (d.x, d.y) -> d.x^2 q.x + 2 d.x d.y q.y + d.y^2 q.z. ux, uy: the uv's screen derivatives.
static inline __attribute__((unused)) float3 nxr_water_footprint(float2 ux, float2 uy)
{
    return float3(fma(ux.x, ux.x, uy.x * uy.x), fma(ux.x, ux.y, uy.x * uy.y), fma(ux.y, ux.y, uy.y * uy.y));
}

// One octave. u: the layer's (bent) uv, q: the pixel's footprint in the uv, d: unit direction, freq: cycles per uv unit.
// d, freq and slope are literals at every call, so their products fold; what is left is two dot products, a floor and a few multiplies.
static inline __attribute__((always_inline, unused)) void nxr_water_octave(float2 u, float3 q, float2 d, float freq, float slope, thread float2& grad, thread float& kept, thread float& push)
{
    float k = 6.2831853 * freq * float(NXR_WATER_AA);
    float sw = slope * max(1.0 - dot(q, (k * k / 2.0) * float3(d.x * d.x, 2.0 * d.x * d.y, d.y * d.y)), 0.0);   // the weight, 1 - AA^2 f^2 / 2 with f the
                                                                    // octave's phase per pixel, stays under exp(-AA^2 f^2 / 2) and is exactly 0 from 4.4 pixels a wave down
    float x = fract(fma(push, float(NXR_WATER_WANDER), dot(u, d * freq))) - 0.5;   // turns from the nearest crest, -0.5..0.5; the crest line is pushed by the octave before
    float m = fma(-4.0 * x, x, 1.0);
    push = m * m;                                                   // 0 in this octave's trough, 1 on its crest, smooth: what pushes the next octave
    grad += (d * -6.98771) * (sw * x * push);                       // slope of the profile (1 - 4 x^2)^3 (a peaked crest, a long flat trough), peak 1
    kept = fma(sw, sw, kept);
}

// uvn: the normal map's uv. uvs: the surface's second uv set (the patcher passes uvn turned a quarter when the shader has
// none; a set the game leaves constant switches layer B off). stock_xz: the stock normal's x and z before it is normalized
// (vertex normal + map). tex_xz: the map's part of it, -1..1.
// What keeps the crests from running in straight rows, for one multiply-add an octave: each octave's crest line is pushed
// by the octave before it, which belongs to the other layer and crosses it (NXR_WATER_WANDER turns from trough to crest),
// and the first by a slow wave. An octave's slope is the analytic derivative of its profile along its direction; the
// derivative of the push (a small cross term) is left out.
static inline __attribute__((unused)) nxr_water_rip nxr_water_ripple(float2 uvn, float2 uvs, float2 stock_xz, float2 tex_xz)
{
    float s = float(NXR_WATER_SLOPE), fa = float(NXR_WATER_FREQ_A), fb = float(NXR_WATER_FREQ_B);
    float3 qa = nxr_water_footprint(dfdx(uvn), dfdy(uvn)), qb = nxr_water_footprint(dfdx(uvs), dfdy(uvs));
    float2 ga = float2(0.0), gb = float2(0.0);
    float kept = 0.0;
    float x0 = fract(dot(uvs, float2(0.6, -0.8) * (0.31 * fb))) - 0.5, m0 = fma(-4.0 * x0, x0, 1.0);
    float push = m0 * m0;                                           // the first octave is pushed by a slow wave three wavelengths long
    // directions: eight axes an eighth of a half turn apart (from 0.30 radians), dealt between the layers so no two crests run parallel;
    // three are turned round.
    // In ascending frequency, so an octave is only ever pushed by a coarser one, which the pixel still resolves
    nxr_water_octave(uvn, qa, float2(0.95534, 0.29552), fa, s, ga, kept, push);
    nxr_water_octave(uvs, qb, float2(-0.29552, 0.95534), fb, s * 0.9, gb, kept, push);
    float total = s * s * (1.0 + 0.9 * 0.9);
#if NXR_WATER_OCTAVES >= 8
    nxr_water_octave(uvn, qa, float2(0.76953, 0.63862), fa * (NXR_WATER_LACUNARITY * 0.61), s * 0.8, ga, kept, push);
    nxr_water_octave(uvs, qb, float2(0.63862, -0.76953), fb * (NXR_WATER_LACUNARITY * 0.61), s * 0.72, gb, kept, push);
    total += s * s * (0.8 * 0.8 + 0.72 * 0.72);
#endif
#if NXR_WATER_OCTAVES >= 3
    nxr_water_octave(uvn, qa, float2(0.88449, -0.46656), fa * NXR_WATER_LACUNARITY, s * 0.62, ga, kept, push);
    total += s * s * (0.62 * 0.62);
#endif
#if NXR_WATER_OCTAVES >= 4
    nxr_water_octave(uvs, qb, float2(0.46656, 0.88449), fb * NXR_WATER_LACUNARITY, s * 0.56, gb, kept, push);
    total += s * s * (0.56 * 0.56);
#endif
#if NXR_WATER_OCTAVES >= 6
    nxr_water_octave(uvn, qa, float2(0.09257, 0.99571), fa * (NXR_WATER_LACUNARITY * NXR_WATER_LACUNARITY * 0.93), s * 0.40, ga, kept, push);
    nxr_water_octave(uvs, qb, float2(0.99571, -0.09257), fb * (NXR_WATER_LACUNARITY * NXR_WATER_LACUNARITY * 0.93), s * 0.36, gb, kept, push);
    total += s * s * (0.40 * 0.40 + 0.36 * 0.36);
#endif
    float2 grad = ga + gb * step(1e-14, qb.x + qb.z);
    nxr_water_rip r;
    r.xz = stock_xz - float(NXR_WATER_RIPPLE) * (grad + (1.0 - float(NXR_WATER_TEX_KEEP)) * tex_xz);
    r.lost = max(total - kept, 0.0) * (0.45 * float(NXR_WATER_RIPPLE));   // 0.45: the variance of an octave's slope over a wave, peak 1
    return r;
}

// The G-buffer gloss with the filtered-out slope variance added as roughness. Toksvig's rule on the lighting pass's
// specular power p = 2^(10 gloss + 1) is p / (1 + p lost), a gloss lower by 0.1 log2(1 + p lost). That costs an exp2 and a
// log2 a pixel, so this is its rational fit around gloss 0.85: 0.66 gloss lost / (lost + 0.0085), within 0.025 of it there
// for lost up to 0.03, and stronger than it on duller water.
static inline __attribute__((unused)) float nxr_water_gloss(float gloss, float lost)
{
    return gloss * (1.0 - (0.66 * float(NXR_WATER_TOKSVIG)) * lost / (lost + 0.0085));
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
#define NXR_WATER_DEEP float3(0.54, 1.10, 0.93)    // tint on the game's own deep colour (its lit albedo), luma 1: towards emerald
#endif
#ifndef NXR_WATER_EDGE
#define NXR_WATER_EDGE 0.14               // thickness (world units) over which reflection and specular fade in from the shore
#endif
#ifndef NXR_WATER_SUN
#define NXR_WATER_SUN 0.3                 // GGX sun glitter, 0: off
#endif
#ifndef NXR_WATER_SUN_TIGHT
#define NXR_WATER_SUN_TIGHT 0.35          // its GGX alpha^2 as a fraction of what the lighting pass's specular power p gives (2 / (p + 2)): under 1 is a crisper glint
#endif
#ifndef NXR_WATER_SUN_ROUGH
#define NXR_WATER_SUN_ROUGH 0.11          // and the floor of its roughness
#endif
#ifndef NXR_WATER_SUN_EPS
#define NXR_WATER_SUN_EPS 0.002           // a highlight that cannot reach this (in units of the sun's colour) is not computed; 0: always computed
#endif
#ifndef NXR_WATER_SUN_MAX
#define NXR_WATER_SUN_MAX 16.0            // cap, in units of the sun's colour
#endif

static inline __attribute__((unused)) float nxr_water_schlick(float c)
{
    float m = saturate(1.0 - c), m2 = m * m;
    return fma(1.0 - float(NXR_WATER_F0), m2 * m2 * m, float(NXR_WATER_F0));
}

// The reflection weight: stock is the game's own, f = nxr_water_schlick(clamped N.V), made once by the patcher's line.
static inline __attribute__((unused)) float nxr_water_fresnel(float stock, float f)
{
    return mix(stock, f * float(NXR_WATER_REFLECT), float(NXR_WATER_FRESNEL) * float(NXR_WATER_STRENGTH));
}

// GGX sun highlight in units of the sun's colour, from three cosines, with no vector work and one division. With H the half
// vector of V and L: |V + L|^2 = hh = 2 + 2 V.L, V.H^2 = hh / 4, N.H^2 = (N.V + N.L)^2 / hh. With alpha^2 = c / p (p the
// specular power + 2, c = 2 NXR_WATER_SUN_TIGHT, p capped so alpha stays above NXR_WATER_SUN_ROUGH^2), the GGX term
// D = alpha^2 / (pi (N.H^2 (alpha^2 - 1) + 1)^2) is c p hh^2 / (pi m^2) with m = (N.V + N.L)^2 (c - p) + hh p; times
// Schlick's F at V.H, Kelemen's V = 1 / (4 V.H^2) and N.L.
// nv, nl: the pass's clamped N.V and sun N.L. vl: V.L. power: the pass's specular power, 2^(10 gloss + 1), from the G-buffer
// gloss the surface shader has already lowered where ripples were filtered out.
static inline __attribute__((unused)) float nxr_water_glitter(float nv, float nl, float vl, float power)
{
    float r = float(NXR_WATER_SUN_ROUGH), c = 2.0 * float(NXR_WATER_SUN_TIGHT);
    float p = min(power + 2.0, c / (r * r * r * r));
    float hh = max(2.0 + 2.0 * vl, 1e-4), s = nv + nl;
    float m = fma(s * s, c - p, hh * p);
    if (m * m > (c * 1.59155 / float(NXR_WATER_SUN_EPS)) * p * (hh * hh)) return 0.0;   // under NXR_WATER_SUN_EPS whatever F and N.L are: most of the water, most of the time
    float vh2 = hh * 0.25;
    return min((c * 0.0795775) * p * nxr_water_schlick(sqrt(vh2)) * nl * (hh * hh) / (m * m * max(vh2, 0.05)), float(NXR_WATER_SUN_MAX));
}

// The water's colour before the game adds its specular, fog and scattering.
//   body:  the stock value (lit albedo mixed to the refracted scene)      lit: the lit albedo alone
//   refr:  the refracted scene sample       od: thickness / transparency, the game's optical depth (< 0: no refraction was taken)
//   transp: the game's transparency (world units)        nv: clamped N.V        fnv: nxr_water_schlick(nv)
//   vl: V.L for the sun        nl: the sun's clamped N.L        sun: the sun's colour
//   spec:  the specular the game adds after this (probe reflection, already weighted by nxr_water_fresnel, and its own highlights)
//   power: the pass's specular power, 2^(10 gloss + 1)
static inline __attribute__((unused)) float3 nxr_water_body(float3 body, float3 lit, float3 refr, float od, float transp, float nv, float fnv, float vl, float nl, float3 sun, float3 spec, float power)
{
    float3 b = body;
    float edge = 1.0;
    if (od >= 0.0)
    {
        float3 t = max(1.0 - (od * 0.0866434) * NXR_WATER_ABSORB, 0.0);          // exp2(-od absorb) as (1 - x / 8)^8, x = od absorb ln 2: within 0.04 of it,
        t *= t; t *= t; t *= t;                                                 // no exponential and no division, and exactly 0 past x = 8
        b = mix(lit * NXR_WATER_DEEP, refr, t);
        edge = smoothstep(0.0, float(NXR_WATER_EDGE), od * transp);
    }
    float f = fnv * float(NXR_WATER_FRESNEL);
    float3 glit = sun * (nxr_water_glitter(nv, nl, vl, power) * float(NXR_WATER_SUN));
    float3 total = b * (1.0 - f * edge) + (spec + glit) * edge;
    return mix(body, total - spec, float(NXR_WATER_STRENGTH));
}
