// NXRemix module: scene-adaptive grade for a game's pre-UI composite. One set of numbers for every scene: the
// module reads what kind of place the frame shows and blends three grades by it.
//
//     nxr_ag_env_t e = nxr_ag_env(adapted, sky)     the weights, from two numbers the composite already holds
//     hdr            = nxr_ag_grade(pre, hdr, ...)  in HDR, after sun_post / post_light, before the tonemap
//     display        = nxr_ag_guard(display, white) after the tonemap: no pure white, no pure black
//
// * environment. Per-pixel taps cannot pay for this: 24 scene and depth taps a quad cost 2 ms at 4K (measured with
//   core/shaders/preview/grade_cal.m), so the two measurements arrive for free instead:
//       key    log2 of the frame's mean scene luminance. The game measures it every frame for its eye adaptation
//              (FE3H: the quarter-size scene, log2(lum + 1) averaged down to 1x1; 4096 samples, so it moves smoothly
//              with the camera). The `grade_key` patch on the game's adaptation pass packs it into the low bits of
//              the 1x1 adapted exposure the composite already samples (nxr_ag_relay_pack: the exposure in steps of
//              1/1024, the key in the fraction, so a shader that does not unpack is off by 0.05% at most), low-passed
//              from frame to frame (nxr_ag_relay_smooth) so it cannot flicker.
//       sky    the share of the frame that is sky: post_light's nxr_pl_sky_frac (12 depth taps it has already paid
//              for), or 0 when the composite has none.
//   From them three weights that always sum to 1:
//       outdoor    = lit + open - lit * open        lit = smoothstep(NXR_AG_KEY_LIT, key), open = smoothstep(sky)
//       w_exterior = outdoor * sunny                sunny = smoothstep(NXR_AG_KEY_SUN, key)
//       w_shaded   = outdoor * (1 - sunny)
//       w_interior = 1 - outdoor
//   plus dark = 1 - smoothstep(key in the composite's units): how much the frame needs its toe protected (interiors,
//   night maps). Light level is what a photographer's exposure table goes by: direct sun, open shade and a candlelit
//   room are stops apart, and a game with a fixed exposure (FE3H clamps its own to 1.0) keeps them apart. Every
//   step is a smoothstep of a full-frame average, so a doorway is a ramp, not a switch.
//   Without the relay (nxr_ag_relay_key says so) the key is NXR_AG_KEY_DEFAULT. nxr_ag_env_taps measures the same
//   statistic in the composite itself for a game with no such pass (24 points, quad-shared; 2 ms at 4K).
// * grade, on luminance in stops around NXR_AG_PIVOT (chromaticity kept):
//       exterior   shadows between -0.5 and -6 stops deepened (back to nothing at black), highlights rolled off with
//                  a golden tint, aerial haze past NXR_AG_HAZE_START, bloom held back
//       interior   no haze, highlights rolled off earlier and kept warm (candles and stained glass keep their colour
//                  instead of burning to white), what post_light added on polished floors (reflections) amplified
//       shaded     more slope around the frame's own key (shadow / midtone separation, no brightening: the key maps
//                  to itself), no local filter, so no halo and no sharpened grain
//       dark       deep shadows lifted (a toe), whatever the weights
// * guard, on the tonemapped display value: the largest channel is bent under NXR_AG_CEIL (below the last 8-bit
//   code after sRGB encoding) and black gets NXR_AG_FLOOR (the first code), so a frame has no pixel with every
//   channel at 255 and none with every channel at 0.
//
// Contract: as sun_post / post_light. pre: the HDR before post_light (pass `post` again when there is none);
// post: the composite's HDR as the tonemap would take it; uv 0..1 top-left; exposure: the composite's adapted
// exposure (nxr_ag_relay_exposure of the sample, or 1.0); depth: slot 1, reversed (near 1, sky 0), or the 1x1
// stand-in (no haze); bloom: the game's bloom texture with has_bloom 1, or any texture with 0; gbuf: slot 4
// (normal + gloss) or any 1x1 texture (no reflection boost). UI is drawn after the composite and never passes
// through this.
//
// Tunables (the patcher writes #defines ahead of this text; these defaults are the calibrated grade):
#ifndef NXR_AG_MIX
#define NXR_AG_MIX 1.0                    // 0 = the frame as it was (guard included), 1 = the grade
#endif
// ---- environment
#ifndef NXR_AG_KEY_LIT
#define NXR_AG_KEY_LIT float2(-3.4, -2.9)  // key (log2 mean scene luminance) from a dim interior to daylight
#endif
#ifndef NXR_AG_KEY_SUN
#define NXR_AG_KEY_SUN float2(-2.8, -2.2)  // key from open shade to direct sun
#endif
#ifndef NXR_AG_KEY_DEFAULT
#define NXR_AG_KEY_DEFAULT -2.85           // key when nothing measured it
#endif
#ifndef NXR_AG_SKY
#define NXR_AG_SKY float2(0.0, 0.8)        // sky share from none to open: wide, since post_light's share moves in twelfths
#endif
#ifndef NXR_AG_DARK
#define NXR_AG_DARK float2(-3.7, -3.0)     // key (composite units) from fully dark to not dark
#endif
#ifndef NXR_AG_RELAY_Q
#define NXR_AG_RELAY_Q 1024.0              // the packed exposure's steps per unit
#endif
#ifndef NXR_AG_RELAY_RANGE
#define NXR_AG_RELAY_RANGE float2(-10.0, 4.0)   // keys the relay can carry
#endif
#ifndef NXR_AG_KEY_RATE
#define NXR_AG_KEY_RATE 0.08               // grade_key: share of the way the relayed key moves to this frame's measurement (1 = no smoothing)
#endif
#ifndef NXR_AG_LUM_DELTA
#define NXR_AG_LUM_DELTA 1.0               // nxr_ag_env_taps: the game's fLumDelta (it averages log2(lum + delta))
#endif
#ifndef NXR_AG_SKY_DEPTH
#define NXR_AG_SKY_DEPTH 0.0002            // raw depth at or under which a pixel is sky
#endif
// ---- grade
#ifndef NXR_AG_PIVOT
#define NXR_AG_PIVOT 0.18                 // HDR luminance that is 0 stops
#endif
#ifndef NXR_AG_TOE
#define NXR_AG_TOE 0.45                   // dark: stops of lift at the bottom of the toe
#endif
#ifndef NXR_AG_TOE_RANGE
#define NXR_AG_TOE_RANGE float2(-6.5, -2.5)  // stops: full lift below x, none above y
#endif
#ifndef NXR_AG_SHADOW
#define NXR_AG_SHADOW 0.22                // exterior: stops the shadows go down
#endif
#ifndef NXR_AG_SHADOW_RANGE
#define NXR_AG_SHADOW_RANGE float2(-3.2, 2.8)   // stops: where the shadows go down most, and how far either side it reaches (nothing at black)
#endif
#ifndef NXR_AG_CLARITY
#define NXR_AG_CLARITY 0.20               // shaded: added slope at the frame's key (0.2 = 20% more midtone contrast)
#endif
#ifndef NXR_AG_CLARITY_WIDTH
#define NXR_AG_CLARITY_WIDTH 1.6          // stops either side of the key over which it acts
#endif
#ifndef NXR_AG_CLARITY_KEY
#define NXR_AG_CLARITY_KEY float2(-2.5, 0.5)  // the key it turns around is kept within these stops of the pivot
#endif
#ifndef NXR_AG_ROLL_EXT
#define NXR_AG_ROLL_EXT 0.30              // exterior: share of the slope the highlights lose
#endif
#ifndef NXR_AG_ROLL_INT
#define NXR_AG_ROLL_INT 0.32              // interior
#endif
#ifndef NXR_AG_ROLL_START
#define NXR_AG_ROLL_START float2(1.25, 1.0)  // stops where the roll-off begins: exterior, interior
#endif
#ifndef NXR_AG_ROLL_SOFT
#define NXR_AG_ROLL_SOFT 1.0              // stops over which it eases in
#endif
#ifndef NXR_AG_TINT_RANGE
#define NXR_AG_TINT_RANGE 2.5             // stops above the roll-off's start over which the highlight tint comes in
#endif
#ifndef NXR_AG_GOLD
#define NXR_AG_GOLD float3(1.0, 0.90, 0.70)  // exterior highlight tint
#endif
#ifndef NXR_AG_GOLD_STRENGTH
#define NXR_AG_GOLD_STRENGTH 0.10
#endif
#ifndef NXR_AG_WARM
#define NXR_AG_WARM float3(1.0, 0.86, 0.66)  // interior highlight tint
#endif
#ifndef NXR_AG_WARM_STRENGTH
#define NXR_AG_WARM_STRENGTH 0.08
#endif
// ---- haze
#ifndef NXR_AG_HAZE
#define NXR_AG_HAZE float3(0.10, 0.0, 0.04)  // largest blend towards the air light: exterior, interior, shaded
#endif
#ifndef NXR_AG_HAZE_START
#define NXR_AG_HAZE_START 4500.0          // view depth where it begins (game units, about cm: 45 m)
#endif
#ifndef NXR_AG_HAZE_END
#define NXR_AG_HAZE_END 20000.0
#endif
#ifndef NXR_AG_HAZE_AIR
#define NXR_AG_HAZE_AIR 0.55              // HDR luminance of the air light at exposure 1
#endif
#ifndef NXR_AG_HAZE_SKY
#define NXR_AG_HAZE_SKY 0.3               // share of the haze on sky pixels
#endif
#ifndef NXR_AG_HAZE_TINT
#define NXR_AG_HAZE_TINT float3(1.0, 0.86, 0.64)
#endif
#ifndef NXR_AG_DEPTH_NEAR
#define NXR_AG_DEPTH_NEAR 25.004
#endif
#ifndef NXR_AG_DEPTH_OFFSET
#define NXR_AG_DEPTH_OFFSET 0.0001667
#endif
// ---- bloom (only with has_bloom 1: the recipe then sets post_light's own bloom strength to 0)
#ifndef NXR_AG_BLOOM
#define NXR_AG_BLOOM float3(0.24, 0.45, 0.30)   // weight of the game's bloom texture: exterior, interior, shaded
#endif
#ifndef NXR_AG_BLOOM_RESTRAIN
#define NXR_AG_BLOOM_RESTRAIN 1.2         // the added bloom b becomes b / (1 + this * luminance(b)): a window or pond that floods gets less of it
#endif
#ifndef NXR_AG_BLOOM_R1
#define NXR_AG_BLOOM_R1 8.0               // ring radius, bloom-texture texels (as post_light)
#endif
#ifndef NXR_AG_BLOOM_TINT
#define NXR_AG_BLOOM_TINT float3(1.0, 0.93, 0.80)
#endif
// ---- reflections
#ifndef NXR_AG_SSR_BOOST
#define NXR_AG_SSR_BOOST 0.5              // interior: what post_light added on a polished floor, times 1 + this
#endif
#ifndef NXR_AG_GLOSS
#define NXR_AG_GLOSS float2(0.55, 0.80)   // G-buffer gloss over which a pixel counts as polished
#endif
#ifndef NXR_AG_GLOSS_CH
#define NXR_AG_GLOSS_CH z
#endif
#ifndef NXR_AG_TAG_MAX
#define NXR_AG_TAG_MAX 0.4375             // as post_light's NXR_PL_TAG_MAX: at or under it the channel is a character material id, not gloss
#endif
#ifndef NXR_AG_UP
#define NXR_AG_UP float2(0.75, 0.92)      // world normal y (octahedral xy) over which it counts as a floor
#endif
// ---- guard
#ifndef NXR_AG_PEAK
#define NXR_AG_PEAK 1.0                   // the tonemap's output scale (NXR_AGX_PEAK)
#endif
#ifndef NXR_AG_CEIL
#define NXR_AG_CEIL 0.985                 // largest display value, share of the peak (sRGB code 253)
#endif
#ifndef NXR_AG_KNEE
#define NXR_AG_KNEE 0.80                  // display value where the bend towards the ceiling starts
#endif
#ifndef NXR_AG_FLOOR
#define NXR_AG_FLOOR 0.00025              // display value black is lifted to (sRGB code 1)
#endif
#ifndef NXR_AG_DEBUG
#define NXR_AG_DEBUG 0                    // 1: a bar along the top shows w_exterior (red), w_interior (blue), w_shaded (green)
#endif

constexpr sampler nxr_ag_lin(coord::normalized, address::clamp_to_edge, filter::linear, mip_filter::none);
constexpr sampler nxr_ag_pt(coord::normalized, address::clamp_to_edge, filter::nearest, mip_filter::none);

struct nxr_ag_env_t
{
    float w_ext, w_int, w_shd;   // sum to 1
    float dark;                  // 0..1
    float key;                   // the frame's key in the composite's units, in stops from the pivot
};

static inline float nxr_ag_luma(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }
static inline float3 nxr_ag_unit(float3 t) { return t / max(nxr_ag_luma(t), 1e-4); }

// ---- the key relay -------------------------------------------------------------------------------
// Writer, in the game's adaptation pass: its exposure output and the frame's mean scene luminance in one float.
static inline float nxr_ag_relay_pack(float exposure, float lum)
{
    float n = floor(exposure * NXR_AG_RELAY_Q + 0.5);
    if (!(n >= 0.0 && n <= 65535.0)) return exposure;                           // out of the packing's reach: as the game wrote it
    float k = saturate((log2(max(lum, 1e-6)) - NXR_AG_RELAY_RANGE.x) / (NXR_AG_RELAY_RANGE.y - NXR_AG_RELAY_RANGE.x));
    return (n + 0.5 * (1.0 / 64.0 + (62.0 / 64.0) * k)) / NXR_AG_RELAY_Q;
}
// The luminance to pack this frame: last frame's packed key moved NXR_AG_KEY_RATE of the way to the new measurement (in
// stops), so the key the composite reads is low-passed over about a fifth of a second and cannot flicker or jump.
static inline float nxr_ag_relay_smooth(float last_packed, float lum)
{
    float f = 2.0 * fract(last_packed * NXR_AG_RELAY_Q);
    float now = clamp(log2(max(lum, 1e-6)), NXR_AG_RELAY_RANGE.x, NXR_AG_RELAY_RANGE.y);
    if (!(f >= 1.0 / 128.0)) return exp2(now);                                  // nothing packed last frame: start here
    float last = mix(NXR_AG_RELAY_RANGE.x, NXR_AG_RELAY_RANGE.y, saturate((f - 1.0 / 64.0) * (64.0 / 62.0)));
    return exp2(mix(last, now, float(NXR_AG_KEY_RATE)));
}
// Readers. The exposure, in steps of 1 / NXR_AG_RELAY_Q:
static inline float nxr_ag_relay_exposure(float packed) { return floor(packed * NXR_AG_RELAY_Q) / NXR_AG_RELAY_Q; }
// (key, 1) or (NXR_AG_KEY_DEFAULT, 0) when nothing was packed:
static inline float2 nxr_ag_relay_key(float packed)
{
    float f = 2.0 * fract(packed * NXR_AG_RELAY_Q);
    if (!(f >= 1.0 / 128.0)) return float2(NXR_AG_KEY_DEFAULT, 0.0);
    float k = saturate((f - 1.0 / 64.0) * (64.0 / 62.0));
    return float2(mix(NXR_AG_RELAY_RANGE.x, NXR_AG_RELAY_RANGE.y, k), 1.0);
}

// ---- environment ---------------------------------------------------------------------------------
// key: log2 of the frame's mean scene luminance (before the exposure). sky: the frame's sky share, 0..1.
static inline nxr_ag_env_t nxr_ag_classify(float key, float sky, float exposure)
{
    nxr_ag_env_t e;
    float lit = smoothstep(NXR_AG_KEY_LIT.x, NXR_AG_KEY_LIT.y, key);
    float open = smoothstep(NXR_AG_SKY.x, NXR_AG_SKY.y, sky);
    float outdoor = lit + open - lit * open;
    float sunny = smoothstep(NXR_AG_KEY_SUN.x, NXR_AG_KEY_SUN.y, key);
    e.w_ext = outdoor * sunny;
    e.w_shd = outdoor * (1.0 - sunny);
    e.w_int = 1.0 - outdoor;
    float key_c = exposure == 1.0 ? key : key + log2(max(exposure, 1e-4));       // FE3H holds its exposure at 1: no logarithm then
    e.dark = 1.0 - smoothstep(NXR_AG_DARK.x, NXR_AG_DARK.y, key_c);
    e.key = key_c - log2(NXR_AG_PIVOT);
    return e;
}

// adapted: the composite's sample of the 1x1 adapted exposure, as sampled (packed by `grade_key`, or not).
static inline nxr_ag_env_t nxr_ag_env(float adapted, float sky)
{
    float2 k = nxr_ag_relay_key(adapted);
    return nxr_ag_classify(k.x, sky, k.y > 0.5 ? nxr_ag_relay_exposure(adapted) : adapted);
}

// The same key measured here, for a composite whose game has no luminance pass: 24 fixed points (an R2 sequence, the
// same texels for every pixel; six a pixel, summed over the 2x2 quad), log2(lum + delta) averaged as the game does,
// and the sky share from the depth at the same points. Must be reached by the whole quad (top-level control flow).
// 2 ms at 4K: not for FE3H.
static inline nxr_ag_env_t nxr_ag_env_taps(texture2d<float> scene, depth2d<float> depth, float2 uv, float exposure)
{
    float2 size = float2(max(scene.get_width(), 1u), max(scene.get_height(), 1u));
    uint2 px = uint2(uv * size);
    uint lane = (px.x & 1u) + 2u * (px.y & 1u);
    bool has_depth = depth.get_width() > 1u;
    float2 acc = float2(0.0);                                                   // log2(lum + delta), sky
    for (uint k = 0u; k < 6u; k++)
    {
        float2 g = 0.04 + 0.92 * fract(float2(0.5) + float(lane * 6u + k) * float2(0.7548776662, 0.5698402910));
        float l = nxr_ag_luma(max(scene.sample(nxr_ag_lin, g, level(0)).xyz, float3(0.0)));
        acc.x += log2(min(isfinite(l) ? l : 0.0, 64.0) + NXR_AG_LUM_DELTA);
        if (has_depth) acc.y += depth.sample(nxr_ag_pt, g, level(0)) <= NXR_AG_SKY_DEPTH ? 1.0 : 0.0;
    }
    acc = quad_shuffle(acc, 0) + quad_shuffle(acc, 1) + quad_shuffle(acc, 2) + quad_shuffle(acc, 3);
    float mean = exp2(acc.x * (1.0 / 24.0)) - NXR_AG_LUM_DELTA;
    return nxr_ag_classify(log2(max(mean, 1e-6)), acc.y * (1.0 / 24.0), exposure);
}

// ---- the tone curve ------------------------------------------------------------------------------
// x: luminance in stops from the pivot. Returns the graded stops in x and the highlight tint's weights (exterior,
// interior) in yz. Monotonic in x for every mix of weights (core/tests/test_adaptive_grade.py).
static inline float3 nxr_ag_curve(float x, nxr_ag_env_t e)
{
    x = clamp(x, -16.0, 16.0);
    float y = x;
    // dark: a toe
    y += NXR_AG_TOE * e.dark * (1.0 - smoothstep(NXR_AG_TOE_RANGE.x, NXR_AG_TOE_RANGE.y, x));
    // exterior: deeper shadows, nothing at black
    float s = (x - NXR_AG_SHADOW_RANGE.x) * (1.0 / NXR_AG_SHADOW_RANGE.y);
    s = max(1.0 - s * s, 0.0);
    y -= NXR_AG_SHADOW * e.w_ext * s * s;
    // shaded: more slope around the frame's key
    float u = (x - clamp(e.key, NXR_AG_CLARITY_KEY.x, NXR_AG_CLARITY_KEY.y)) * (1.0 / NXR_AG_CLARITY_WIDTH);
    float u2 = 1.0 + u * u;
    y += NXR_AG_CLARITY * e.w_shd * NXR_AG_CLARITY_WIDTH * u / (u2 * u2);
    // exterior and interior: highlight roll-off
    float he = max(x - NXR_AG_ROLL_START.x, 0.0), hi = max(x - NXR_AG_ROLL_START.y, 0.0);
    y -= NXR_AG_ROLL_EXT * e.w_ext * he * he / (he + NXR_AG_ROLL_SOFT);
    y -= NXR_AG_ROLL_INT * e.w_int * hi * hi / (hi + NXR_AG_ROLL_SOFT);
    return float3(y, e.w_ext * min(he * (1.0 / NXR_AG_TINT_RANGE), 1.0), e.w_int * min(hi * (1.0 / NXR_AG_TINT_RANGE), 1.0));
}

// 2^d for the small shifts the curve makes, without the exponential: a cubic, exact to 0.1% within half a stop and
// monotonic; d is held to -1.6..1 stops (the roll-off passes -1.6 only above the tonemap's own range).
static inline float nxr_ag_exp2(float d)
{
    d = clamp(d, -1.6, 1.0);
    return 1.0 + d * (0.693147 + d * (0.240227 + d * 0.0555041));
}

static inline float3 nxr_ag_tone(float3 c, nxr_ag_env_t e)
{
    c = max(c, float3(0.0));
    float x = clamp(log2(max(nxr_ag_luma(c), 1e-7) * (1.0 / NXR_AG_PIVOT)), -16.0, 16.0);
    float3 y = nxr_ag_curve(x, e);
    float3 tint = float3(1.0) + (NXR_AG_GOLD_STRENGTH * y.y) * (nxr_ag_unit(NXR_AG_GOLD) - 1.0) + (NXR_AG_WARM_STRENGTH * y.z) * (nxr_ag_unit(NXR_AG_WARM) - 1.0);
    return c * (nxr_ag_exp2(y.x - x) * tint);
}

// ---- haze ----------------------------------------------------------------------------------------
static inline float3 nxr_ag_haze(float3 c, float2 uv, float exposure, depth2d<float> depth, nxr_ag_env_t e)
{
    float k = NXR_AG_HAZE.x * e.w_ext + NXR_AG_HAZE.y * e.w_int + NXR_AG_HAZE.z * e.w_shd;
    if (k <= 0.0 || depth.get_width() <= 1u) return c;
    float raw = depth.sample(nxr_ag_pt, uv, level(0));
    float z = NXR_AG_DEPTH_NEAR / max(raw + NXR_AG_DEPTH_OFFSET, 1e-7);
    float f = k * smoothstep(NXR_AG_HAZE_START, NXR_AG_HAZE_END, z);
    if (raw <= NXR_AG_SKY_DEPTH) f *= NXR_AG_HAZE_SKY;
    return mix(c, (NXR_AG_HAZE_AIR * exposure) * nxr_ag_unit(NXR_AG_HAZE_TINT), f);
}

// ---- bloom from the game's chain (post_light's centre and ring of six), held back where there is a lot of it ----
static inline float3 nxr_ag_bloom(texture2d<float> b, float2 uv, nxr_ag_env_t e)
{
    float k = NXR_AG_BLOOM.x * e.w_ext + NXR_AG_BLOOM.y * e.w_int + NXR_AG_BLOOM.z * e.w_shd;
    if (k <= 0.0) return float3(0.0);
    float2 px = 1.0 / float2(max(b.get_width(), 1u), max(b.get_height(), 1u));
    float3 c = b.sample(nxr_ag_lin, uv, level(0)).xyz * 0.45, r1 = float3(0.0);
    for (int i = 0; i < 6; i++)
    {
        float a = float(i) * 1.04719755 + 0.5;
        r1 += b.sample(nxr_ag_lin, uv + float2(cos(a), sin(a)) * px * NXR_AG_BLOOM_R1, level(0)).xyz;
    }
    c = max(c + r1 * (0.55 / 6.0), float3(0.0)) * k;
    return c * (nxr_ag_unit(NXR_AG_BLOOM_TINT) / (1.0 + NXR_AG_BLOOM_RESTRAIN * nxr_ag_luma(c)));
}

// ---- reflections: what post_light added on a polished floor, amplified indoors ---------------------
static inline float nxr_ag_floor_gate(texture2d<float> gbuf, float2 uv)
{
    if (gbuf.get_width() <= 1u) return 0.0;
    float4 gb = gbuf.sample(nxr_ag_pt, uv, level(0));
    float2 f = gb.xy * 2.0 - 1.0;
    float3 n = float3(f.x, f.y, 1.0 - abs(f.x) - abs(f.y));
    if (n.z < 0.0) n.xy = (1.0 - abs(n.yx)) * select(float2(-1.0), float2(1.0), n.xy >= 0.0);
    if (gb.NXR_AG_GLOSS_CH <= NXR_AG_TAG_MAX) return 0.0;                        // a tagged character pixel is never a polished floor
    return smoothstep(NXR_AG_GLOSS.x, NXR_AG_GLOSS.y, gb.NXR_AG_GLOSS_CH) * smoothstep(NXR_AG_UP.x, NXR_AG_UP.y, normalize(n).y);
}

// ---- the grade -----------------------------------------------------------------------------------
static inline float3 nxr_ag_grade(float3 pre, float3 post, float2 uv, float exposure, texture2d<float> bloom, float has_bloom,
                                  depth2d<float> depth, texture2d<float> gbuf, nxr_ag_env_t e)
{
    if (NXR_AG_MIX <= 0.0) return post;
    float3 c = post;
    if (NXR_AG_SSR_BOOST > 0.0 && e.w_int > 0.0)
        c = max(pre + (post - pre) * (1.0 + NXR_AG_SSR_BOOST * e.w_int * nxr_ag_floor_gate(gbuf, uv)), float3(0.0));
    c = nxr_ag_haze(c, uv, exposure, depth, e);
    if (has_bloom > 0.5) c += nxr_ag_bloom(bloom, uv, e);
    c = nxr_ag_tone(c, e);
    if (NXR_AG_DEBUG == 1 && uv.y < 0.012)
        c = uv.x < e.w_ext ? float3(2.0, 0.1, 0.1) : uv.x < e.w_ext + e.w_shd ? float3(0.1, 1.5, 0.1) : float3(0.1, 0.1, 2.0);
    c = mix(post, c, float(NXR_AG_MIX));
    return select(c, post, isnan(c) || isinf(c));
}

// ---- guard ---------------------------------------------------------------------------------------
// d: linear display light, 0..NXR_AG_PEAK. The largest channel m becomes m - (1 - ceil) t^2 with t = 0 at the knee
// and 1 at the peak, so it never passes NXR_AG_CEIL (hue kept); black becomes NXR_AG_FLOOR.
static inline float3 nxr_ag_guard_display(float3 d)
{
    d = clamp(d * (1.0 / NXR_AG_PEAK), float3(0.0), float3(1.0));
    float m = max(d.x, max(d.y, d.z));
    float t = max(m - NXR_AG_KNEE, 0.0) * (1.0 / (1.0 - NXR_AG_KNEE));
    // 1 / m between the knee and 1, as the line through both ends: exact at m = 1, where the ceiling is met
    d *= 1.0 - (1.0 - NXR_AG_CEIL) * t * t * (1.0 + (1.0 - m) * (1.0 / NXR_AG_KNEE));
    float lift = saturate(1.0 - m * 64.0);
    d += NXR_AG_FLOOR * lift * lift;
    return d * NXR_AG_PEAK;
}

// For a composite that computes `curve(hdr) * white`: v is the value in place of curve(hdr) (nxr_agx_for_curve's
// result, or the stock curve's), white the scale the game applies later.
static inline float3 nxr_ag_guard(float3 v, float white)
{
    if (NXR_AG_MIX <= 0.0) return v;
    float w = abs(white) > 1e-6 ? white : 1.0;
    float3 o = nxr_ag_guard_display(v * w) * (1.0 / w);
    return select(o, v, isnan(o));
}
