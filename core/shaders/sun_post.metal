// NXRemix module: sun bloom, sun shafts and warm aerial haze, in the pre-UI composite's HDR.
//
// FE3H's own bloom does nothing in daylight: its bright pass (fThreshold 1.7 to fMaxLum 2.0) keeps
// almost nothing and the composite weights the result by 0.1. This module works on the composite's
// HDR value (the input of the game's tonemap curve, which AgX replaces) and returns
//
//     haze(hdr) + bloom + shafts
//
// * bloom: the scene texture, thresholded on HDR luminance with a soft knee, gathered over two
//   golden-angle (Vogel) disks: a core and a wide filmic halo. Gaussian falloff, warm tint. The disks
//   turn per pixel (interleaved gradient noise) so a small bright source spreads as fine grain, not as
//   ghost copies of itself.
// * shafts: a march from the pixel towards the sun's screen position over the game's own light-shaft
//   buffer (smplLightShaftLinWork2: the scene beyond the game's far-depth mask, at a quarter size).
//   A tap emits only where the scene depth is the sky (raw depth <= NXR_SUN_SHAFT_SKY_DEPTH) and the
//   sky is brighter than NXR_SUN_SHAFT_THRESHOLD. The sun position is the game's own
//   vLightShaftLightPos, which the composite does not have: the `sun_relay` patch writes it into the
//   alpha of the first four texels of that buffer in the game's last radial-blur pass (the composite
//   reads only rgb of it), and nxr_sun_relay_read() takes it back. Fades out as the sun leaves the
//   frame, and is off when the relay is missing or the game's own mask is off (sun behind the camera).
// * haze: by view depth from the scene depth (slot 1), only past NXR_SUN_HAZE_START: the colour moves a
//   little towards a warm air light (a lift of the darks, a small loss of contrast), more towards the sun.
//
// Contract:
// * hdr is the composite's HDR colour (scene * adapted exposure + the game's bloom and shafts), in the
//   units its curve and AgX take. exposure is the composite's adapted exposure (the smplAdaptedLumLast
//   sample it multiplies the scene by), so taps of the raw scene land in the same units.
// * uv: 0..1 across the frame, origin top-left (the composite's scene coordinate).
// * depth: fragment texture slot 1, `depth2d<float> nxr_scene_depth [[texture(1)]]` (nxnative
//   DM_EXPOSE_SCENE_DEPTH=1), reversed (near 1, sky 0). With the 1x1 stand-in (get_width() <= 1) the
//   haze and the shafts are off and only the bloom is added (it needs no depth).
// * View depth (game units, about centimetres) = NXR_SUN_DEPTH_NEAR / (raw + NXR_SUN_DEPTH_OFFSET):
//   the exploration camera's projection (near 25, far 150000) from the constant-buffer dumps.
// * UI is drawn after the composite, so UI pixels never see any of this.
//
// Tunables (the patcher writes #defines ahead of this text; these are the defaults):
#ifndef NXR_SUN_BLOOM_STRENGTH
#define NXR_SUN_BLOOM_STRENGTH 0.18       // 0 = no bloom
#endif
#ifndef NXR_SUN_BLOOM_THRESHOLD
#define NXR_SUN_BLOOM_THRESHOLD 0.9       // HDR luminance where bloom starts (composite units)
#endif
#ifndef NXR_SUN_BLOOM_KNEE
#define NXR_SUN_BLOOM_KNEE 0.5            // soft knee half-width around the threshold
#endif
#ifndef NXR_SUN_BLOOM_CLAMP
#define NXR_SUN_BLOOM_CLAMP 6.0           // most a tap may contribute (HDR luminance after the threshold): no flood from the sun disk
#endif
#ifndef NXR_SUN_BLOOM_RADIUS
#define NXR_SUN_BLOOM_RADIUS 0.05         // wide halo radius, fraction of the frame height
#endif
#ifndef NXR_SUN_BLOOM_CORE
#define NXR_SUN_BLOOM_CORE 0.25           // core radius, fraction of NXR_SUN_BLOOM_RADIUS
#endif
#ifndef NXR_SUN_BLOOM_CORE_SHARE
#define NXR_SUN_BLOOM_CORE_SHARE 0.55     // share of the bloom energy in the core
#endif
#ifndef NXR_SUN_BLOOM_TAPS
#define NXR_SUN_BLOOM_TAPS 12             // wide halo taps
#endif
#ifndef NXR_SUN_BLOOM_CORE_TAPS
#define NXR_SUN_BLOOM_CORE_TAPS 6         // core taps
#endif
#ifndef NXR_SUN_BLOOM_NOISE
#define NXR_SUN_BLOOM_NOISE 1.0           // per-pixel turn of the disks: 1 = grain, 0 = fixed pattern (ghosts)
#endif
#ifndef NXR_SUN_BLOOM_TINT
#define NXR_SUN_BLOOM_TINT float3(1.0, 0.93, 0.80)
#endif
#ifndef NXR_SUN_SHAFT_STRENGTH
#define NXR_SUN_SHAFT_STRENGTH 0.25       // 0 = no shafts
#endif
#ifndef NXR_SUN_SHAFT_THRESHOLD
#define NXR_SUN_SHAFT_THRESHOLD 0.6       // HDR luminance where sky starts to emit
#endif
#ifndef NXR_SUN_SHAFT_TAPS
#define NXR_SUN_SHAFT_TAPS 8
#endif
#ifndef NXR_SUN_SHAFT_LENGTH
#define NXR_SUN_SHAFT_LENGTH 0.6          // fraction of the way to the sun a pixel looks
#endif
#ifndef NXR_SUN_SHAFT_MAX
#define NXR_SUN_SHAFT_MAX 0.45            // longest march, frame heights
#endif
#ifndef NXR_SUN_SHAFT_DECAY
#define NXR_SUN_SHAFT_DECAY 0.92          // weight kept per tap along the march
#endif
#ifndef NXR_SUN_SHAFT_REACH
#define NXR_SUN_SHAFT_REACH 1.1           // shafts fade to nothing this far from the sun, frame heights
#endif
#ifndef NXR_SUN_SHAFT_EDGE
#define NXR_SUN_SHAFT_EDGE 0.5            // NDC margin past the frame edge over which they fade as the sun leaves
#endif
#ifndef NXR_SUN_SHAFT_SKY_DEPTH
#define NXR_SUN_SHAFT_SKY_DEPTH 0.0002    // raw depth at or under which a pixel is sky (0.0002 = past ~700 m)
#endif
#ifndef NXR_SUN_SHAFT_TINT
#define NXR_SUN_SHAFT_TINT float3(1.0, 0.84, 0.60)
#endif
#ifndef NXR_SUN_HAZE_STRENGTH
#define NXR_SUN_HAZE_STRENGTH 0.10        // largest blend towards the air light, at NXR_SUN_HAZE_END; 0 = no haze
#endif
#ifndef NXR_SUN_HAZE_START
#define NXR_SUN_HAZE_START 1500.0         // view depth where haze begins (game units, ~cm: 15 m)
#endif
#ifndef NXR_SUN_HAZE_END
#define NXR_SUN_HAZE_END 15000.0          // view depth of full haze (150 m)
#endif
#ifndef NXR_SUN_HAZE_AIR
#define NXR_SUN_HAZE_AIR 0.55             // HDR luminance of the air light
#endif
#ifndef NXR_SUN_HAZE_SKY
#define NXR_SUN_HAZE_SKY 0.3              // share of the haze on sky pixels
#endif
#ifndef NXR_SUN_HAZE_SUN
#define NXR_SUN_HAZE_SUN 0.4              // extra air light towards the sun (forward scattering), needs the relay
#endif
#ifndef NXR_SUN_HAZE_TINT
#define NXR_SUN_HAZE_TINT float3(1.0, 0.86, 0.64)
#endif
#ifndef NXR_SUN_HAZE_INDOOR
#define NXR_SUN_HAZE_INDOOR 1.0           // share of the haze kept when the frame shows no sky (an interior); 1 = no gate
#endif
#ifndef NXR_SUN_HAZE_SKY_LO
#define NXR_SUN_HAZE_SKY_LO 0.02          // sky fraction (post_light's 12-tap grid) where the outdoor haze starts to return
#endif
#ifndef NXR_SUN_HAZE_SKY_HI
#define NXR_SUN_HAZE_SKY_HI 0.25          // and where it is whole
#endif
#ifndef NXR_SUN_DEPTH_NEAR
#define NXR_SUN_DEPTH_NEAR 25.004
#endif
#ifndef NXR_SUN_DEPTH_OFFSET
#define NXR_SUN_DEPTH_OFFSET 0.0001667
#endif
#ifndef NXR_SUN_RELAY_MARK
#define NXR_SUN_RELAY_MARK 1536.0         // exact in half precision; tells a relayed sun from anything else in the alpha
#endif

constexpr sampler nxr_sun_linear(coord::normalized, address::clamp_to_edge, filter::linear, mip_filter::none);
constexpr sampler nxr_sun_point(coord::normalized, address::clamp_to_edge, filter::nearest, mip_filter::none);

static inline float nxr_sun_luma(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }

static inline float3 nxr_sun_unit_tint(float3 t) { return t / max(nxr_sun_luma(t), 1e-4); }

static inline float nxr_sun_ign(float2 pixel)   // interleaved gradient noise, 0..1
{
    return fract(52.9829189 * fract(dot(pixel, float2(0.06711056, 0.00583715))));
}

// The part of c above threshold t, with a soft knee of half-width k, capped at NXR_SUN_BLOOM_CLAMP luminance.
static inline float3 nxr_sun_bright(float3 c, float t, float k)
{
    c = max(c, float3(0.0));
    float l = nxr_sun_luma(c);
    float soft = clamp(l - t + k, 0.0, 2.0 * k);
    soft = soft * soft / (4.0 * k + 1e-5);
    float kept = max(soft, l - t);
    float w = kept / max(l, 1e-4);
    float cap = kept > NXR_SUN_BLOOM_CLAMP ? NXR_SUN_BLOOM_CLAMP / kept : 1.0;
    return c * (w * cap);
}

// ---- relay of the game's sun position ---------------------------------------------------------
// Writer, in the game's last light-shaft pass: alpha of texels (0,0) (1,0) (2,0) (3,0) of its target
// gets vLightShaftLightPos x, y, z and the mark. Every other texel and every rgb is the game's.
static inline float nxr_sun_relay_write(float alpha, float2 frag, float4 light_pos)
{
    uint2 p = uint2(frag);
    if (p.y != 0u || p.x > 3u) return alpha;
    float4 v = float4(clamp(light_pos.xyz, float3(-60000.0), float3(60000.0)), NXR_SUN_RELAY_MARK);
    return p.x == 0u ? v.x : p.x == 1u ? v.y : p.x == 2u ? v.z : v.w;
}

// Reader, in the composite: (ndc x, ndc y, the game's shaft depth gate, 1) or 0 when nothing was relayed.
static inline float4 nxr_sun_relay_read(texture2d<float> t)
{
    if (t.get_width() < 4u) return float4(0.0);
    if (abs(t.read(uint2(3, 0)).w - NXR_SUN_RELAY_MARK) > 0.5) return float4(0.0);
    return float4(t.read(uint2(0, 0)).w, t.read(uint2(1, 0)).w, t.read(uint2(2, 0)).w, 1.0);
}

// The sun's uv and how much of the shaft / sun-haze effect it allows (0 when not relayed, behind the
// camera by the game's own test, or past NXR_SUN_SHAFT_EDGE outside the frame).
static inline float3 nxr_sun_screen(float4 sun)
{
    if (sun.w < 0.5 || !(sun.z > 0.0 && sun.z < 1.0)) return float3(0.0);
    float edge = max(abs(sun.x), abs(sun.y));
    float on = 1.0 - smoothstep(1.0, 1.0 + NXR_SUN_SHAFT_EDGE, edge);
    return float3(0.5 + 0.5 * sun.x, 0.5 - 0.5 * sun.y, on);
}

// ---- bloom ---------------------------------------------------------------------------------------
static inline float3 nxr_sun_bloom(texture2d<float> scene, float2 uv, float exposure)
{
    if (NXR_SUN_BLOOM_STRENGTH <= 0.0) return float3(0.0);
    float2 size = float2(max(scene.get_width(), 1u), max(scene.get_height(), 1u));
    float2 r = float2(NXR_SUN_BLOOM_RADIUS * size.y / size.x, NXR_SUN_BLOOM_RADIUS);     // round in pixels
    float turn = nxr_sun_ign(uv * size) * 6.2831853 * NXR_SUN_BLOOM_NOISE;
    float3 core = float3(0.0), wide = float3(0.0);
    float wc = 0.0, ww = 0.0;
    const float knee = NXR_SUN_BLOOM_KNEE;
    for (int i = 0; i < NXR_SUN_BLOOM_CORE_TAPS; i++)
    {
        float t = (float(i) + 0.5) / float(NXR_SUN_BLOOM_CORE_TAPS);
        float a = float(i) * 2.39996323 + turn;
        float2 o = float2(cos(a), sin(a)) * (sqrt(t) * NXR_SUN_BLOOM_CORE) * r;
        float w = exp(-2.0 * t);
        core += nxr_sun_bright(scene.sample(nxr_sun_linear, uv + o, level(0)).xyz * exposure, NXR_SUN_BLOOM_THRESHOLD, knee) * w;
        wc += w;
    }
    for (int i = 0; i < NXR_SUN_BLOOM_TAPS; i++)
    {
        float t = (float(i) + 0.5) / float(NXR_SUN_BLOOM_TAPS);
        float a = float(i) * 2.39996323 + turn + 1.3;
        float rr = mix(NXR_SUN_BLOOM_CORE, 1.0, sqrt(t));
        float2 o = float2(cos(a), sin(a)) * rr * r;
        float w = exp(-2.5 * rr * rr);
        wide += nxr_sun_bright(scene.sample(nxr_sun_linear, uv + o, level(0)).xyz * exposure, NXR_SUN_BLOOM_THRESHOLD, knee) * w;
        ww += w;
    }
    float3 b = mix(wide / max(ww, 1e-5), core / max(wc, 1e-5), float(NXR_SUN_BLOOM_CORE_SHARE));
    return b * (NXR_SUN_BLOOM_STRENGTH * nxr_sun_unit_tint(NXR_SUN_BLOOM_TINT));
}

// ---- shafts --------------------------------------------------------------------------------------
static inline float3 nxr_sun_shafts(float2 uv, float3 sun_uv, float exposure, texture2d<float> shaft, depth2d<float> depth)
{
    if (NXR_SUN_SHAFT_STRENGTH <= 0.0 || sun_uv.z <= 0.0 || depth.get_width() <= 1u) return float3(0.0);
    float2 size = float2(depth.get_width(), depth.get_height());
    float aspect = size.x / size.y;
    float2 d = sun_uv.xy - uv;
    float dist = length(d * float2(aspect, 1.0));                                           // frame heights
    float fall = 1.0 - smoothstep(0.0, NXR_SUN_SHAFT_REACH, dist);
    if (fall <= 0.0) return float3(0.0);
    float2 step = d * NXR_SUN_SHAFT_LENGTH;
    float len = length(step * float2(aspect, 1.0));
    if (len > NXR_SUN_SHAFT_MAX) step *= NXR_SUN_SHAFT_MAX / len;
    step /= float(NXR_SUN_SHAFT_TAPS);
    float2 d_px = dist > 1e-5 ? (d * float2(aspect, 1.0)) / dist : float2(0.0, 1.0);
    float2 perp = float2(-d_px.y / aspect, d_px.x) * (1.5 / size.y);
    float ign = nxr_sun_ign(floor(uv * size));
    float3 acc = float3(0.0);
    float wsum = 0.0;
    for (int i = 0; i < NXR_SUN_SHAFT_TAPS; i++)
    {
        float ti = float(i) + ign;
        float jit_side = ((i & 1) == 0 ? 1.0 : -1.0) * (ign - 0.5);
        float2 p = uv + step * ti + perp * jit_side;
        float w = pow(float(NXR_SUN_SHAFT_DECAY), ti);
        float sky = depth.sample(nxr_sun_point, p, level(0)) <= NXR_SUN_SHAFT_SKY_DEPTH ? 1.0 : 0.0;
        float3 c = shaft.sample(nxr_sun_linear, p, level(0)).xyz * exposure;
        acc += nxr_sun_bright(c, NXR_SUN_SHAFT_THRESHOLD, NXR_SUN_SHAFT_THRESHOLD * 0.5) * (sky * w);
        wsum += w;
    }
    return acc / wsum * (fall * fall * sun_uv.z * NXR_SUN_SHAFT_STRENGTH) * nxr_sun_unit_tint(NXR_SUN_SHAFT_TINT);
}

// ---- haze ----------------------------------------------------------------------------------------
// sky: the frame's sky fraction (1 when unknown): an interior keeps NXR_SUN_HAZE_INDOOR of the haze.
static inline float3 nxr_sun_haze(float3 hdr, float2 uv, float3 sun_uv, depth2d<float> depth, float sky = 1.0)
{
    if (NXR_SUN_HAZE_STRENGTH <= 0.0 || depth.get_width() <= 1u) return hdr;
    float raw = depth.sample(nxr_sun_point, uv, level(0));
    float z = NXR_SUN_DEPTH_NEAR / max(raw + NXR_SUN_DEPTH_OFFSET, 1e-7);
    float f = smoothstep(NXR_SUN_HAZE_START, NXR_SUN_HAZE_END, z) * NXR_SUN_HAZE_STRENGTH;
    f *= mix(float(NXR_SUN_HAZE_INDOOR), 1.0, smoothstep(NXR_SUN_HAZE_SKY_LO, NXR_SUN_HAZE_SKY_HI, sky));
    if (raw <= NXR_SUN_SHAFT_SKY_DEPTH) f *= NXR_SUN_HAZE_SKY;
    if (f <= 0.0) return hdr;
    float aspect = float(depth.get_width()) / float(depth.get_height());
    float toward = sun_uv.z > 0.0 ? sun_uv.z * pow(1.0 - smoothstep(0.0, NXR_SUN_SHAFT_REACH, length((sun_uv.xy - uv) * float2(aspect, 1.0))), 2.0) : 0.0;
    float3 air = (NXR_SUN_HAZE_AIR * (1.0 + NXR_SUN_HAZE_SUN * toward)) * nxr_sun_unit_tint(NXR_SUN_HAZE_TINT);
    return mix(hdr, air, f);
}

// ---- all three -----------------------------------------------------------------------------------
// shaft: the game's light-shaft buffer (any texture when the composite has none: sun is then 0).
// sky: the frame's sky fraction (post_light's nxr_pl_sky_frac), or 1 when the composite has no post_light.
static inline float3 nxr_sun_post(float3 hdr, float2 uv, float exposure, texture2d<float> scene, texture2d<float> shaft, float4 sun, depth2d<float> depth, float sky = 1.0)
{
    float3 sun_uv = nxr_sun_screen(sun);
    float3 add = nxr_sun_bloom(scene, uv, exposure) + nxr_sun_shafts(uv, sun_uv, exposure, shaft, depth);
    return nxr_sun_haze(hdr, uv, sun_uv, depth, sky) + add;
}
