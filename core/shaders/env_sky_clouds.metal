// NXRemix module: clouds, a golden horizon and sun-aligned silver linings for a procedural sky pass.
//
// For engines that draw the sky as one full-screen quad with an analytic scattering model (KTGL's SKYPLN: Rayleigh +
// Mie from a world view vector and the sun's direction, no texture). The stock colour stays the base of everything:
//
// 1. Golden horizon: near the horizon, more towards the sun's azimuth and more the lower the sun, the sky's chroma is
//    pulled towards a warm tint. Luminance is kept exactly (the tinted colour is rescaled to the stock luminance), so a
//    night, overcast or sunset map keeps its brightness and time of day.
// 2. Cumulus: one layer on a plane above the camera, so it is anchored in the world and has perspective towards the
//    horizon. Its thickness is value-noise FBM (three smooth octaves for the shape, billow octaves carving the edges
//    into rounded lobes) against a coverage threshold. The noise is evaluated with its analytic gradient, and the
//    light comes from that gradient: how the cloud thickens or thins towards the sun gives the optical depth the
//    sunlight crossed (Beer's law with a powder term), and the slope of the lobes towards the sun gives them relief.
//    The side of a cloud away from the sun and the middle of a thick one go dark, the side towards it stays white,
//    and the body reads as a volume rather than a decal. No extra sample is taken for any of it.
//    NXR_SKY_STEPS > 0 replaces the gradient estimate of the optical depth by a real march of that many steps
//    towards the sun (truer shadows across gaps between clouds, two more noise evaluations a step).
// 3. Silver lining: Henyey-Greenstein forward scattering (two lobes) of the sun, on the thin part of a cloud and on
//    the fringe the sun still reaches. It peaks where the view ray passes close to the sun: the bright rim of a backlit
//    cumulus around a dark core.
// 4. Cirrus: one stretched noise layer far above, lit by the same phase function, never opaque.
// 5. Horizon: clouds fade into the stock sky towards the horizon (distance haze along the layer, and a hard end at
//    NXR_SKY_HORIZON), so the stock horizon colour and its fog blend are what the eye meets at the skyline.
//
// Every light term is a multiple of the stock sky's own luminance at that pixel: a cloud is at most
// NXR_SKY_LUMA_MAX times brighter and at least NXR_SKY_LUMA_MIN times as bright as the sky the game drew there. That is
// what keeps a dark sky dark. With NXR_SKY_STRENGTH 0 the function returns its input.
//
// Contract:
// * sky: the colour the stock shader computed (scene-linear HDR). view: the world vector the stock shader normalises
//   for its own scattering (any length, y up). lit_dir: the direction the sun's light travels (KTGL litDir; the sun is
//   at -lit_dir). sun_col: the sun's colour (KTGL litCol). A sun_col of 0 means unknown: the sun is taken as white and
//   the scene as day.
// * drift: an offset of the cloud field in layer units, for wind. A sky shader has no clock: the patcher passes 0 and
//   the clouds stand still until a host gives it one.
// * No texture, no discard. Noise evaluations: 4 in clear sky (3 the cumulus shape, 1 the cirrus), 7 on cloud (3 more
//   for the carve); 2 more for each step when NXR_SKY_STEPS > 0; none below NXR_SKY_HORIZON. That is per pixel, or
//   with NXR_SKY_QUAD 1 two per pixel: the seven are split over the four pixels of a 2x2 quad, taken at the quad's
//   centre and shared (quad_shuffle), and each pixel steps the shape value to its own place along the analytic
//   gradient, so cloud edges stay per-pixel. (The march, when on, is still taken per pixel.)
//   Without NXR_SKY_QUAD the function is safe in any control flow; with it, it must be called at the top level of the
//   fragment function (the whole quad must reach it).
//
// Tunables:
#ifndef NXR_SKY_STRENGTH
#define NXR_SKY_STRENGTH 1.0             // master: 0 returns the stock colour
#endif
#ifndef NXR_SKY_COVER
#define NXR_SKY_COVER 0.40               // fraction of the layer under cumulus
#endif
#ifndef NXR_SKY_SCALE
#define NXR_SKY_SCALE 2.5                // cloud cells per unit of layer height (bigger: smaller clouds)
#endif
#ifndef NXR_SKY_STEPS
#define NXR_SKY_STEPS 0                  // 0: light from the noise gradient. 4 to 6: a march of that many steps towards the sun
#endif
#ifndef NXR_SKY_THICKNESS
#define NXR_SKY_THICKNESS 0.34           // layer thickness as a fraction of its height: how far sideways the sunlight comes through it
#endif
#ifndef NXR_SKY_DENSITY
#define NXR_SKY_DENSITY 6.0              // optical depth of the layer at full thickness, along the view
#endif
#ifndef NXR_SKY_QUAD
#define NXR_SKY_QUAD 0                   // 1: the noise is split over each 2x2 quad and shared (two evaluations a pixel instead of seven). 2: one a pixel:
                                         // the three shape octaves and one billow octave; no finest carve noise, no cirrus.
#endif                                   // Needs the call at the body's top level and gl_FragCoord.xy as `pixel`; the patcher sees to both
#ifndef NXR_SKY_NO_CARVE
#define NXR_SKY_NO_CARVE 0               // 1: no billow carve and no relief (the cheapest clouds: smooth edges, flat bodies)
#endif
#ifndef NXR_SKY_SOFT
#define NXR_SKY_SOFT 0.085               // noise range over which thickness goes 0 to 1 (smaller: harder edges)
#endif
#ifndef NXR_SKY_BILLOW
#define NXR_SKY_BILLOW 0.24              // how deep the billow octaves carve the edges
#endif
#ifndef NXR_SKY_CURVE
#define NXR_SKY_CURVE 0.10               // added to the view's y before the plane projection: bends the layer down at the horizon
#endif
#ifndef NXR_SKY_HORIZON
#define NXR_SKY_HORIZON float2(0.015, 0.16)   // view y where clouds begin and where they are whole
#endif
#ifndef NXR_SKY_AERIAL
#define NXR_SKY_AERIAL 0.16              // haze along the layer: clouds fade to the stock sky by exp(-distance * this)
#endif
#ifndef NXR_SKY_LIGHT
#define NXR_SKY_LIGHT 2.3                // sunlit cloud, as a multiple of the stock sky's luminance
#endif
#ifndef NXR_SKY_AMBIENT
#define NXR_SKY_AMBIENT 0.66             // shaded cloud (sky light only), the same way
#endif
#ifndef NXR_SKY_SHADOW
#define NXR_SKY_SHADOW 2.2               // optical depth towards the sun through a full-thickness cloud
#endif
#ifndef NXR_SKY_LINING
#define NXR_SKY_LINING 4.0               // silver lining at the sun, as a multiple of the stock sky's luminance
#endif
#ifndef NXR_SKY_LINING_G
#define NXR_SKY_LINING_G float2(0.80, 0.45)   // Henyey-Greenstein g of the tight and the wide forward lobe
#endif
#ifndef NXR_SKY_LINING_WIDE
#define NXR_SKY_LINING_WIDE 0.30         // weight of the wide lobe
#endif
#ifndef NXR_SKY_RELIEF
#define NXR_SKY_RELIEF 2.2               // contrast of the lobes inside a cloud (0: flat bodies)
#endif
#ifndef NXR_SKY_WARMTH
#define NXR_SKY_WARMTH 0.25              // warm bias of the sunlight on clouds whatever the sun's height (a low sun adds its own)
#endif
#ifndef NXR_SKY_CIRRUS
#define NXR_SKY_CIRRUS 0.22              // opacity of the high streaks; 0 = none (and none of their cost)
#endif
#ifndef NXR_SKY_GOLD
#define NXR_SKY_GOLD 0.70                // golden horizon strength at a low sun
#endif
#ifndef NXR_SKY_GOLD_HIGH
#define NXR_SKY_GOLD_HIGH 0.30           // fraction of it left with the sun high (sun y from 0.2 to 0.7)
#endif
#ifndef NXR_SKY_GOLD_TINT
#define NXR_SKY_GOLD_TINT float3(1.00, 0.62, 0.30)   // the colour the horizon moves towards (its luminance is not used)
#endif
#ifndef NXR_SKY_GOLD_FALLOFF
#define NXR_SKY_GOLD_FALLOFF 5.0         // how fast the tint leaves the horizon (exp(-view y * this))
#endif
#ifndef NXR_SKY_DAY_LIT
#define NXR_SKY_DAY_LIT float2(0.20, 0.90)    // sun colour luminance from night to day
#endif
#ifndef NXR_SKY_NIGHT
#define NXR_SKY_NIGHT 0.45               // at night: what is left of the cloud opacity (sunlit terms and gold go to 0)
#endif
#ifndef NXR_SKY_LUMA_MAX
#define NXR_SKY_LUMA_MAX 5.0             // a cloud pixel is never brighter than this multiple of the stock sky's luminance
#endif
#ifndef NXR_SKY_LUMA_MIN
#define NXR_SKY_LUMA_MIN 0.35            // nor darker than this multiple
#endif

static inline float nxr_sky_luma(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }

// Value noise with its gradient: (value 0..1, d/dx, d/dy). The four corner hashes are taken together: two fract per
// axis, then one product hash for all four (no sine: the same on every GPU for the coordinate range used, |p| < 4096).
static inline float3 nxr_sky_noised(float2 p)
{
    float2 i = floor(p), f = p - i;
    float2 u = f * f * (3.0 - 2.0 * f), du = 6.0 * f * (1.0 - f);
    float2 hx = 50.0 * fract(float2(i.x, i.x + 1.0) * 0.3183099 + 0.71);
    float2 hy = 50.0 * fract(float2(i.y, i.y + 1.0) * 0.3183099 + 0.113);
    float4 x = hx.xyxy, y = hy.xxyy;
    float4 h = fract(x * y * (x + y));
    float k1 = h.y - h.x, k2 = h.z - h.x, k4 = h.x - h.y - h.z + h.w;
    return float3(h.x + k1 * u.x + k2 * u.y + k4 * u.x * u.y, du.x * (k1 + k4 * u.y), du.y * (k2 + k4 * u.x));
}

static inline float nxr_sky_noise(float2 p) { return nxr_sky_noised(p).x; }

// One octave on: the lattice turned (so octaves do not line up) and scaled. nxr_sky_back takes a gradient from the
// turned frame back to the frame before it.
static inline float2 nxr_sky_turn(float2 p, float lac, float shift) { return float2(0.8 * p.x - 0.6 * p.y, 0.6 * p.x + 0.8 * p.y) * lac + shift; }
static inline float2 nxr_sky_back(float2 g, float lac) { return float2(0.8 * g.x + 0.6 * g.y, -0.6 * g.x + 0.8 * g.y) * lac; }

// FBM of `oct` octaves with its gradient: (value 0..1 with mean 0.5, d/dx, d/dy).
static inline float3 nxr_sky_fbmd(float2 p, int oct)
{
    float3 s = float3(0.0);
    float a = 0.5, n = 0.0;
    for (int k = 0; k < oct; k++)
    {
        float3 v = nxr_sky_noised(p);
        float2 g = v.yz;
        for (int j = 0; j < k; j++) g = nxr_sky_back(g, 2.03);
        s += a * float3(v.x, g); n += a;
        p = nxr_sky_turn(p, 2.03, 11.7);
        a *= 0.5;
    }
    return s / n;
}

static inline float nxr_sky_fbm(float2 p, int oct) { return nxr_sky_fbmd(p, oct).x; }

// Henyey-Greenstein phase, scaled so it is 1 looking straight at the sun.
static inline float nxr_sky_phase(float cos_t, float g)
{
    float k = 1.0 - g;
    float den = max(1.0 + g * g - 2.0 * g * cos_t, 1e-4);
    return k * k * k / (den * sqrt(den));
}

// Billow FBM (folded noise) with its gradient: value 0..1, rounded lobes with creases between them.
static inline float3 nxr_sky_billowd(float2 p, int oct)
{
    float3 s = float3(0.0);
    float a = 0.5, n = 0.0;
    for (int k = 0; k < oct; k++)
    {
        float3 v = nxr_sky_noised(p);
        float sg = v.x > 0.5 ? 2.0 : -2.0;
        float2 g = sg * v.yz;
        for (int j = 0; j < k; j++) g = nxr_sky_back(g, 2.11);
        s += a * float3(sg * v.x - 0.5 * sg, g); n += a;
        p = nxr_sky_turn(p, 2.11, 5.3);
        a *= 0.5;
    }
    return s / n;
}

// Cumulus thickness 0..1 at layer position p from its shape noise n (nxr_sky_fbm(p, 3), or with the billow carve).
static inline float nxr_sky_thick(float n, float cover)
{
    return saturate((n - (1.0 - cover)) / float(NXR_SKY_SOFT));
}

// 1. The stock sky with its horizon pulled warm, at the stock luminance. gold: 0..1 from nxr_sky_gold_amount.
static inline float3 nxr_sky_gold(float3 sky, float gold)
{
    float3 c = max(sky, float3(0.0));
    float l = nxr_sky_luma(c);
    float3 tint = NXR_SKY_GOLD_TINT;
    float3 warm = mix(c, tint * (l / nxr_sky_luma(tint)), gold);        // towards the tint itself: a product would only grey a blue sky
    float lw = nxr_sky_luma(warm);
    return lw > 1e-6 ? warm * (l / lw) : c;
}

// How much gold a view direction gets: v, s unit vectors (view, towards the sun), day 0..1.
static inline float nxr_sky_gold_amount(float3 v, float3 s, float day)
{
    float low = mix(1.0, float(NXR_SKY_GOLD_HIGH), smoothstep(0.2, 0.7, s.y)) * smoothstep(-0.25, 0.0, s.y);
    float az = 0.4 + 0.6 * saturate(dot(v.xz, s.xz) * rsqrt(max(dot(v.xz, v.xz) * dot(s.xz, s.xz), 1e-8)) * 0.5 + 0.5);   // the azimuths' cosine
    float up = exp(-max(v.y, 0.0) * float(NXR_SKY_GOLD_FALLOFF)) * (1.0 - smoothstep(0.30, 0.50, v.y));   // and none at all past view y 0.5
    return saturate(float(NXR_SKY_GOLD) * low * az * day * up);
}

// What a cloud pixel needs from the noise: everything else is cheap arithmetic on these.
struct nxr_sky_field
{
    float n;          // the carved shape value (thickness is nxr_sky_thick of it)
    float2 gn;        // its gradient in the layer, for a neighbour pixel to step from
    float dn;         // how the shape changes on the way to the sun (the self-shadow's estimate)
    float relief;     // 0..1, the lobes' slope towards the sun
    float wisp;       // the cirrus noise
    float march;      // NXR_SKY_STEPS > 0: the marched thickness towards the sun
    float2 p;         // where in the layer it was taken
    float on;         // 1 when filled in
};

// The field from its noise pieces. shape: the three smooth octaves (value, gradient). lobes: the billow octaves (value,
// gradient in the layer). fine: the finest carve noise. wisp: the cirrus noise. p: where they were taken.
static inline nxr_sky_field nxr_sky_combine(float3 shape, float3 lobes, float fine, float wisp, float2 p, float2 slant, float cover)
{
    (void)lobes; (void)fine; (void)cover;                                // NXR_SKY_NO_CARVE leaves them unread
    nxr_sky_field f;
    f.n = shape.x; f.gn = shape.yz; f.p = p; f.on = 1.0; f.relief = 0.5; f.march = 0.0;
    f.wisp = 0.72 * wisp + 0.28 * shape.x;                               // one octave of its own, broken up by the cumulus shape
    f.dn = clamp(dot(shape.yz, slant), -0.3, 0.3);
#if !NXR_SKY_NO_CARVE
    if (f.n > 1.0 - cover - float(NXR_SKY_BILLOW))                       // below this no carve can make a cloud
    {
        float carve = lobes.x + 0.35 * fine;
        float body = saturate((f.n - (1.0 - cover)) / (2.0 * float(NXR_SKY_SOFT)));    // the carve bites the rim, not the core
        float w = float(NXR_SKY_BILLOW) * (1.0 - 0.75 * body);
        f.n += (carve - 0.72) * w;
        f.gn += lobes.yz * w;
        // The lobes as relief: the billow field falls away towards the sun on a lobe's lit flank, rises on its shaded one.
        f.relief = saturate(0.5 - dot(lobes.yz, slant) * (0.07 * float(NXR_SKY_RELIEF)));
    }
#endif
    return f;
}

// Every piece taken at this pixel. p: the view ray's point in the cumulus layer, q: in the cirrus layer.
static inline nxr_sky_field nxr_sky_sample(float2 p, float2 q, float2 slant, float cover)
{
    float3 shape = nxr_sky_fbmd(p, 3);
    float3 lobes = float3(0.5, 0.0, 0.0);
    float fine = 0.5;
#if !NXR_SKY_NO_CARVE
    if (shape.x > 1.0 - cover - float(NXR_SKY_BILLOW))
    {
        lobes = nxr_sky_billowd(p * 3.7 + 9.0, 2) * float3(1.0, 3.7, 3.7);
        fine = nxr_sky_noise(p * 14.0);
    }
#endif
    return nxr_sky_combine(shape, lobes, fine, float(NXR_SKY_CIRRUS) > 0.0 ? nxr_sky_noise(q) : 0.0, p, slant, cover);
}

// The marched thickness towards the sun (NXR_SKY_STEPS > 0).
static inline float nxr_sky_march(float2 p, float2 slant, float cover)
{
    (void)p; (void)slant; (void)cover;                                   // unread without a march
    float m = 0.0;
#if NXR_SKY_STEPS > 0
    for (int k = 1; k <= int(NXR_SKY_STEPS); k++)
    {
        float s = float(k) / float(NXR_SKY_STEPS);
        m += nxr_sky_thick(nxr_sky_fbm(p + slant * (s * s), 2) * 0.93 + 0.035, cover) * (1.0 - 0.5 * s);     // near samples count more
    }
    m *= 1.6 / float(NXR_SKY_STEPS);
#endif
    return m;
}

// The whole module: stock sky colour → sky with clouds. pixel: gl_FragCoord.xy; only NXR_SKY_QUAD reads it.
static inline float3 nxr_sky_clouds(float3 sky, float3 view, float3 lit_dir, float3 sun_col, float2 drift, float2 pixel)
{
    (void)pixel;                                                         // read by NXR_SKY_QUAD only
    float vl = length(view), ll = length(lit_dir);
    bool ok = float(NXR_SKY_STRENGTH) > 0.0 && vl > 1e-6 && all(isfinite(sky));
    float3 v = vl > 1e-6 ? view / vl : float3(0.0, -1.0, 0.0);
    float3 s = ll > 1e-6 ? -lit_dir / ll : float3(0.0, 1.0, 0.0);
    float horizon = smoothstep(NXR_SKY_HORIZON.x, NXR_SKY_HORIZON.y, v.y);

    // The layer: a plane at height 1 above the camera. dir: where the view ray meets it.
    float2 dir = v.xz / (max(v.y, 0.0) + float(NXR_SKY_CURVE));
    // FBM of three octaves keeps to the middle of 0..1: the coverage threshold is taken on the range it fills
    float cover = 0.38 + 0.30 * float(NXR_SKY_COVER);
    float2 p = dir * float(NXR_SKY_SCALE) + drift;
    float2 q = v.xz / (max(v.y, 0.0) + float(NXR_SKY_CURVE) * 0.6) * 0.42 + drift * 0.3;
    q = float2(0.92 * q.x + 0.39 * q.y, (-0.39 * q.x + 0.92 * q.y) * 3.6);           // cirrus: streaks along one wind direction
    // Towards the sun: through the layer's thickness, sideways by the sun's slant.
    float2 slant = s.xz / max(s.y, 0.2) * (float(NXR_SKY_THICKNESS) * float(NXR_SKY_SCALE));
    float sl2 = length(slant); if (sl2 > 1.1) slant *= 1.1 / sl2;

    nxr_sky_field f;
    f.n = 0.0; f.gn = float2(0.0); f.dn = 0.0; f.relief = 0.5; f.wisp = 0.0; f.march = 0.0; f.p = p; f.on = 0.0;
#if NXR_SKY_QUAD
    // The seven noise evaluations of a cloud pixel are split over the four pixels of a 2x2 quad, two each, all taken at
    // the quad's centre; the quad shares them, and each pixel steps the shape value from the centre to its own place in
    // the layer along the gradient. No branch: a quad runs its four pixels together, so a branch one of them takes is
    // paid by all. Reached by the whole quad: no return above this line.
    uint2 px = uint2(pixel);
    uint lane = (px.x & 1u) + 2u * (px.y & 1u);
    float2 hp = float2((px.x & 1u) != 0u ? -0.5 : 0.5, (px.y & 1u) != 0u ? -0.5 : 0.5);
    float2 pc = p + hp.x * dfdx(p) + hp.y * dfdy(p);
    float2 qc = q + hp.x * dfdx(q) + hp.y * dfdy(q);
    float2 t1 = nxr_sky_turn(pc, 2.03, 11.7), b1 = pc * 3.7 + 9.0;
    float2 ca = lane == 0u ? pc : lane == 1u ? t1 : lane == 2u ? nxr_sky_turn(t1, 2.03, 11.7) : b1;
    float2 cb = lane == 0u ? nxr_sky_turn(b1, 2.11, 5.3) : lane == 1u ? pc * 14.0 : qc;
    float4 ra = float4(0.0), rb = float4(0.0);
    if (ok && horizon > 0.0)                                                          // (a quad on the horizon line pays for all four, and gets no cloud)
    {
        ra = float4(nxr_sky_noised(ca), 1.0);
#if NXR_SKY_QUAD < 2
        rb = float4(nxr_sky_noised(cb), 1.0);
#endif
    }
    (void)cb; (void)qc; (void)rb;
    // quad_shuffle's index is the pixel's place in the quad: 0 upper left, 1 upper right, 2 lower left, 3 lower right,
    // which is `lane` (the test that compares this mode with the per-pixel one would fail on any other order).
    float4 a0 = quad_shuffle(ra, 0), a1 = quad_shuffle(ra, 1), a2 = quad_shuffle(ra, 2), a3 = quad_shuffle(ra, 3);
#if NXR_SKY_QUAD < 2
    float4 b0 = quad_shuffle(rb, 0), b1v = quad_shuffle(rb, 1), b2 = quad_shuffle(rb, 2);
#else
    // One evaluation a pixel: the second billow octave, the finest carve noise and the cirrus are left out.
    float4 b0 = float4(0.5, 0.0, 0.0, 1.0), b1v = float4(0.5), b2 = float4(0.0);
#endif
    if (a0.w * a1.w * a2.w * a3.w > 0.5)                                              // every pixel of the quad is sky above the horizon line
    {
        float3 shape = float3(0.5 * a0.x + 0.25 * a1.x + 0.125 * a2.x,
                              0.5 * a0.yz + 0.25 * nxr_sky_back(a1.yz, 2.03) + 0.125 * nxr_sky_back(nxr_sky_back(a2.yz, 2.03), 2.03)) / 0.875;
        float s1 = a3.x > 0.5 ? 2.0 : -2.0, s2 = b0.x > 0.5 ? 2.0 : -2.0;            // billow: |2 x - 1|, and its sign for the gradient
        float3 lobes = float3(0.5 * (s1 * a3.x - 0.5 * s1) + 0.25 * (s2 * b0.x - 0.5 * s2),
                              (0.5 * s1 * a3.yz + 0.25 * s2 * nxr_sky_back(b0.yz, 2.11)) * 3.7) / 0.75;
        f = nxr_sky_combine(shape, lobes, b1v.x, b2.x, pc, slant, cover);
        f.n += dot(f.gn, p - pc);
        f.march = nxr_sky_march(p, slant, cover);
    }
#else
    if (ok && horizon > 0.0)
    {
        f = nxr_sky_sample(p, q, slant, cover);
        f.march = nxr_sky_march(p, slant, cover);
    }
#endif
    if (!ok) return sky;

    float sl = nxr_sky_luma(max(sun_col, float3(0.0)));
    float day = sl > 1e-5 ? smoothstep(NXR_SKY_DAY_LIT.x, NXR_SKY_DAY_LIT.y, sl) : 1.0;
    float low_sun = 1.0 - smoothstep(0.15, 0.6, s.y);

    float3 base = max(sky, float3(0.0));
    float3 warm = sky;
    if (v.y < 0.5) warm = nxr_sky_gold(sky, nxr_sky_gold_amount(v, s, day));         // the gold has faded to nothing by there (30 degrees up)
    if (horizon <= 0.0 || f.on < 0.5) return mix(sky, warm, float(NXR_SKY_STRENGTH));

    float lref = nxr_sky_luma(base);
    float cos_t = dot(v, s);
    float sun_up = smoothstep(-0.12, 0.05, s.y) * day;                   // direct light on the layer at all
    float aerial = exp(-length(dir) * float(NXR_SKY_AERIAL)) * horizon;
    float thick = nxr_sky_thick(f.n, cover);
    float od = thick * float(NXR_SKY_DENSITY);
    float tr = exp(-od), tr_half = sqrt(tr);                             // the view's transmittance, and its root for the two softer falls below
    float alpha = (1.0 - tr) * aerial * mix(float(NXR_SKY_NIGHT), 1.0, day);
    float3 col = warm;
    float wisp = float(NXR_SKY_CIRRUS) > 0.0 ? smoothstep(0.50, 0.84, f.wisp) * (1.0 - alpha) : 0.0;
    float fwd = 0.0;
    float3 sun = float3(1.0);
    if (alpha > 0.002 || wisp > 0.0)                                     // what only a cloud or a wisp needs
    {
        fwd = mix(nxr_sky_phase(cos_t, NXR_SKY_LINING_G.x), nxr_sky_phase(cos_t, NXR_SKY_LINING_G.y), float(NXR_SKY_LINING_WIDE));
        sun = sl > 1e-5 ? clamp(max(sun_col, float3(0.0)) / sl, float3(0.0), float3(2.5)) : float3(1.0);
        sun = mix(sun, sun * float3(1.14, 0.92, 0.68), max(low_sun * 0.75, float(NXR_SKY_WARMTH)));   // the sun's light warms as it sinks
        sun *= 1.0 / max(nxr_sky_luma(sun), 1e-4);
    }
    if (alpha > 0.002)
    {
#if NXR_SKY_STEPS > 0
        float ods = (f.march + thick * 0.25) * float(NXR_SKY_SHADOW);
#else
        // No sample: the shape's gradient says how the cloud thickens or thins on the way to the sun.
        float ods = ((0.6 * nxr_sky_thick(f.n + 0.35 * f.dn, cover) + 0.4 * nxr_sky_thick(f.n + 0.9 * f.dn, cover)) * 1.1 + thick * 0.25) * float(NXR_SKY_SHADOW);
#endif
        float beer = exp(-ods);
        float relief = f.relief;
        float powder = 1.0 - 0.78 * tr * tr_half;                        // 1 - exp(-1.5 od - 0.25)
        float front = saturate(0.5 - 0.5 * cos_t);                       // 0 looking at the sun, 1 with it behind the camera
        float lit = mix(beer, 1.0, 0.10 + 0.70 * front) * powder * sun_up * (1.0 + 0.9 * front) * mix(0.55, 1.30, relief);   // the far side of the sky shows lit faces
        float thin = max(tr_half, 0.7 * beer);                           // exp(-od / 2): where the ray met little cloud; and the fringe the sun still reaches
        float3 amb = mix(base, float3(lref), 0.70) * (float(NXR_SKY_AMBIENT) * mix(1.15, 0.82, saturate(thick)) * mix(0.90, 1.08, relief));
        amb = mix(amb, sun * nxr_sky_luma(amb), 0.5 * low_sun * sun_up);      // under a low sun the shade is warm too
        float3 c = amb + sun * (lref * (float(NXR_SKY_LIGHT) * lit + float(NXR_SKY_LINING) * fwd * thin * sun_up));
        float lc = nxr_sky_luma(c);
        float lim = clamp(lc, lref * float(NXR_SKY_LUMA_MIN), lref * float(NXR_SKY_LUMA_MAX));
        c *= lc > 1e-6 ? lim / lc : 1.0;
        col = mix(warm, c, alpha);
    }
    if (wisp > 0.0)
    {
        float a2 = wisp * float(NXR_SKY_CIRRUS) * horizon * mix(float(NXR_SKY_NIGHT), 1.0, day);
        float3 c2 = mix(base, float3(lref), 0.5) + sun * (lref * (0.9 + float(NXR_SKY_LINING) * 0.6 * fwd) * sun_up);
        float l2 = nxr_sky_luma(c2);
        c2 *= l2 > 1e-6 ? min(l2, lref * float(NXR_SKY_LUMA_MAX)) / l2 : 1.0;
        col = mix(col, c2, a2);
    }
    return mix(sky, col, float(NXR_SKY_STRENGTH));
}
