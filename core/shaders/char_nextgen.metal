// NXRemix module: next-generation stylised character shading for ramp-shaded (cel) characters.
//
// It works on the game's ramp lookup, not on the finished colour. The engine multiplies that lookup by albedo and
// light colour and then fogs it, so everything added here is tinted by the material, follows exposure, sits under
// the fog and dims with the game's own shadow, with no second lighting model on top of the cel one.
//
// Three additions, each with its own strength so any of them can be 0. A pixel's material weights
// (skin, hair, metal; all 0 = cloth, which is left exactly as the game drew it) choose which apply:
// 1. Skin terminator: from the pixel's ramp coordinate the ramp is searched towards its lit end (one far tap, then a
//    five-step bisection) for the cel edge. A pixel on the shadow side within reach of the edge takes a share of the
//    lit ramp that falls off with its distance to the edge, slowest for red (the shape of pre-integrated skin
//    scattering): a warm crimson / peach bleed along the boundary. Lit skin and skin deep in shadow do not change.
// 2. Hair sheen: Kajiya-Kay strand highlight. The strand tangent is the world up axis laid into the surface (hair
//    hangs down), shifted along the normal; sin(T, H) raised to a power gives the lobe, and a threshold turns the lobe
//    into a crisp band with a softer, wider under-sheen. The band is kept to the arc that faces the light (N.H), and
//    fades at the crown (tangent undefined) and at the silhouette (where the rim light lives).
// 3. Metal glint: a GGX lobe normalised to a peak of 1, thresholded into a hard glint, with a faint broad lobe under
//    it. Cloth gets neither.
//
// A last hook (nxr_ng_finish) rolls off the brightest channel of pixels that received a highlight, and only those,
// so the sheen, the glint and char_npr's rim stacked on one pixel stay under NXR_NG_MAX and keep their hue.
//
// Contract:
// * nxr_ng_ramp: right after the shader's ramp sample, on that sample's rgb. tex / smp / uv: the ramp texture, its
//   sampler and the coordinate the shader used (x = lighting term, y = ramp row).
// * n: world normal (any length). eye: from the pixel towards the camera, world (any length). l: world direction
//   towards the key light (any length).
// * w: material weights (skin, hair, metal), each 0..1. From nxr_ng_classify(tag) in a deferred pass, where tag is
//   the value the G-buffer shaders wrote (NXR_NG_TAG_*), or constants in a forward material shader.
// * gain: a float declared 0.0 at the top of the body; the same variable goes to nxr_ng_finish before the return.
//
// Tunables:
#ifndef NXR_NG_UP
#define NXR_NG_UP float3(0.0, 1.0, 0.0)               // world up
#endif
#ifndef NXR_NG_TAG_SCALE
#define NXR_NG_TAG_SCALE 8.0                          // tag = id / scale; ids: 1 skin, 2 hair, 3 metal
#endif

#ifndef NXR_NG_SSS_STRENGTH
#define NXR_NG_SSS_STRENGTH 0.85
#endif
#ifndef NXR_NG_SSS_REACH
#define NXR_NG_SSS_REACH 0.11                         // how far into the shadow the scatter reaches, in ramp coordinate
#endif
#ifndef NXR_NG_SSS_FALLOFF
#define NXR_NG_SSS_FALLOFF float3(1.6, 3.4, 4.8)      // falloff power per channel: red travels farthest
#endif
#ifndef NXR_NG_SSS_MIN_STEP
#define NXR_NG_SSS_MIN_STEP 0.04                      // ramp luminance step that counts as a cel edge
#endif
#ifndef NXR_NG_SSS_COLOR
#define NXR_NG_SSS_COLOR float3(1.00, 0.36, 0.26)     // how much of each channel's scatter is kept: crimson towards peach
#endif

#ifndef NXR_NG_HAIR_STRENGTH
#define NXR_NG_HAIR_STRENGTH 1.00                     // the crisp band, as a multiple of the lit hair colour
#endif
#ifndef NXR_NG_HAIR_SOFT
#define NXR_NG_HAIR_SOFT 0.08                         // the wide under-sheen
#endif
#ifndef NXR_NG_HAIR_COLOR
#define NXR_NG_HAIR_COLOR float3(1.00, 0.96, 0.88)
#endif
#ifndef NXR_NG_HAIR_SHIFT
#define NXR_NG_HAIR_SHIFT -0.10                      // tangent shift along the normal: moves the band up (+) or down (-)
#endif
#ifndef NXR_NG_HAIR_POWER
#define NXR_NG_HAIR_POWER 200.0
#endif
#ifndef NXR_NG_HAIR_EDGE
#define NXR_NG_HAIR_EDGE float2(0.42, 0.58)           // lobe values between which the band switches on: closer = crisper
#endif
#ifndef NXR_NG_HAIR_ARC
#define NXR_NG_HAIR_ARC float2(0.50, 0.86)            // N.H between which the band fades in: keeps the arc facing the light
#endif
#ifndef NXR_NG_HAIR_JITTER
#define NXR_NG_HAIR_JITTER 0.0                        // zigzag of the band per strand (world-anchored, so 0 until judged live)
#endif
#ifndef NXR_NG_HAIR_STRANDS
#define NXR_NG_HAIR_STRANDS 28.0
#endif

#ifndef NXR_NG_METAL_STRENGTH
#define NXR_NG_METAL_STRENGTH 1.60                    // the glint, as a multiple of the lit metal colour
#endif
#ifndef NXR_NG_METAL_SOFT
#define NXR_NG_METAL_SOFT 0.30
#endif
#ifndef NXR_NG_METAL_COLOR
#define NXR_NG_METAL_COLOR float3(1.00, 0.97, 0.92)
#endif
#ifndef NXR_NG_METAL_ROUGH
#define NXR_NG_METAL_ROUGH 0.48
#endif
#ifndef NXR_NG_METAL_EDGE
#define NXR_NG_METAL_EDGE float2(0.30, 0.46)
#endif

#ifndef NXR_NG_SHADE_KEEP
#define NXR_NG_SHADE_KEEP 0.12                        // share of the sheen and glint that survives in the ramp's shadow end
#endif
#ifndef NXR_NG_LIT_RANGE
#define NXR_NG_LIT_RANGE float2(0.45, 0.90)           // ramp luminance between which a pixel counts as lit
#endif
#ifndef NXR_NG_KNEE
#define NXR_NG_KNEE 0.90                              // brightest channel where the roll-off of highlighted pixels starts
#endif
#ifndef NXR_NG_MAX
#define NXR_NG_MAX 1.25                               // value it approaches (under bloom_bright's 1.3 threshold)
#endif

static inline float nxr_ng_luma(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }

// The value a G-buffer shader wrote → (skin, hair, metal) weights.
static inline float3 nxr_ng_classify(float tag)
{
    float id = rint(saturate(tag) * float(NXR_NG_TAG_SCALE));
    return float3(float(id == 1.0), float(id == 2.0), float(id == 3.0));
}

static inline float3 nxr_ng_tap(texture2d<float> tex, sampler smp, float2 uv, float du)
{
    return tex.sample(smp, float2(saturate(uv.x + du), uv.y), level(0.0)).xyz;
}

// 1. Skin: the ramp with a warm scatter on the shadow side of its edge.
static inline float3 nxr_ng_sss(float3 ramp, texture2d<float> tex, sampler smp, float2 uv)
{
    float reach = float(NXR_NG_SSS_REACH);
    float3 lit = nxr_ng_tap(tex, smp, uv, reach);
    float s = nxr_ng_luma(ramp), step_ = nxr_ng_luma(lit) - s;
    if (!(step_ > float(NXR_NG_SSS_MIN_STEP))) return ramp;   // no edge within reach on the lit side
    float mid = s + 0.5 * step_, lo = 0.0, hi = 1.0;          // the edge lies between lo and hi, as fractions of the reach
    for (int i = 0; i < 5; i++) {
        float m = 0.5 * (lo + hi);
        bool over = nxr_ng_luma(nxr_ng_tap(tex, smp, uv, m * reach)) > mid;
        hi = over ? m : hi; lo = over ? lo : m;
    }
    float d = 0.5 * (lo + hi);                                // 0 at the edge, 1 a full reach into the shadow
    float3 fall = pow(float3(1.0 - d), NXR_NG_SSS_FALLOFF);
    return ramp + max(lit - ramp, float3(0.0)) * fall * NXR_NG_SSS_COLOR * float(NXR_NG_SSS_STRENGTH);
}

// 2. Hair: (crisp band, soft sheen), each 0..1. n, v, l normalised; h: the half vector. The cheap gates come first,
//    so most hair pixels (turned from the light, at the silhouette, off the arc) leave before the lobe is evaluated.
static inline float2 nxr_ng_hair(float3 n, float3 v, float3 l, float3 h)
{
    float wrap = smoothstep(-0.25, 0.35, dot(n, l));      // nothing on the side turned away from the light
    float body = smoothstep(0.08, 0.40, dot(n, v));       // keep the silhouette for the rim
    float arc = smoothstep(NXR_NG_HAIR_ARC.x, NXR_NG_HAIR_ARC.y, dot(n, h));   // the near arc of the ring only, tapering at its ends
    float gate = wrap * body * arc;
    if (!(gate > 0.0)) return float2(0.0);
    float3 up = normalize(NXR_NG_UP);
    float3 t = up - n * dot(up, n);                       // the up axis laid into the surface: along the strands
    float len2 = dot(t, t);
    if (len2 < 0.0225) return float2(0.0);                // the crown: no tangent
    float len = sqrt(len2);
    gate *= smoothstep(0.15, 0.55, len);
    float shift = float(NXR_NG_HAIR_SHIFT);
    if (NXR_NG_HAIR_JITTER > 0.0) {
        float3 side = cross(up, float3(0.0, 0.0, 1.0)) + cross(up, float3(1.0, 0.0, 0.0)) * 1e-3;
        float3 e0 = normalize(side), e1 = cross(up, e0);
        float az = atan2(dot(n, e1), dot(n, e0)) * (float(NXR_NG_HAIR_STRANDS) / 6.2831853);
        shift += (abs(fract(az) - 0.5) - 0.25) * 2.0 * float(NXR_NG_HAIR_JITTER);
    }
    float3 ts = t / len + n * shift;
    float th = dot(ts, h) * rsqrt(dot(ts, ts));
    float soft = pow(saturate(1.0 - th * th), 0.25 * float(NXR_NG_HAIR_POWER)) * sqrt(smoothstep(-1.0, 0.0, th));   // sqrt of the lobe
    float2 e = NXR_NG_HAIR_EDGE;
    return float2(smoothstep(e.x, e.y, soft * soft), soft) * gate;
}

// 3. Metal: (hard glint, broad lobe), each 0..1. n, v, l normalised; h: the half vector.
static inline float2 nxr_ng_metal(float3 n, float3 v, float3 l, float3 h)
{
    float facing = smoothstep(0.0, 0.25, dot(n, l)) * smoothstep(0.0, 0.2, dot(n, v));
    if (!(facing > 0.0)) return float2(0.0);
    float ndh = saturate(dot(n, h));
    float a = float(NXR_NG_METAL_ROUGH) * float(NXR_NG_METAL_ROUGH);
    float a2 = a * a;
    float d = a2 / (ndh * ndh * (a2 - 1.0) + 1.0);
    float ggx = d * d;                                    // GGX distribution over its own peak
    float aw = min(a * 2.5, 1.0), aw2 = aw * aw;
    float dw = aw2 / (ndh * ndh * (aw2 - 1.0) + 1.0);
    float2 e = NXR_NG_METAL_EDGE;
    return float2(smoothstep(e.x, e.y, ggx), dw * dw) * facing;
}

// The ramp hook. Returns the ramp value the shader goes on with; gain takes the highlight this pixel received.
static inline float3 nxr_ng_ramp(float3 ramp, texture2d<float> tex, sampler smp, float2 uv, float3 n, float3 eye, float3 l, float3 w, thread float& gain)
{
    w = saturate(w);
    if (w.x + w.y + w.z <= 0.0) return ramp;
    float3 r = ramp;
    if (w.x > 0.0 && NXR_NG_SSS_STRENGTH > 0.0) r = mix(r, nxr_ng_sss(ramp, tex, smp, uv), w.x);
    if (w.y + w.z <= 0.0) return r;
    float nn = dot(n, n), ee = dot(eye, eye), ll = dot(l, l);
    if (!(nn > 1e-8 && ee > 1e-8 && ll > 1e-8)) return r;  // also false for NaN
    float3 nu = n * rsqrt(nn), v = eye * rsqrt(ee), lu = l * rsqrt(ll);
    float3 h = normalize(lu + v);
    float lit = mix(float(NXR_NG_SHADE_KEEP), 1.0, smoothstep(NXR_NG_LIT_RANGE.x, NXR_NG_LIT_RANGE.y, nxr_ng_luma(ramp)));
    float3 add = float3(0.0);
    if (w.y > 0.0) {
        float2 s = nxr_ng_hair(nu, v, lu, h);
        add += NXR_NG_HAIR_COLOR * ((s.x * float(NXR_NG_HAIR_STRENGTH) + s.y * float(NXR_NG_HAIR_SOFT)) * w.y);
    }
    if (w.z > 0.0) {
        float2 s = nxr_ng_metal(nu, v, lu, h);
        add += NXR_NG_METAL_COLOR * ((s.x * float(NXR_NG_METAL_STRENGTH) + s.y * float(NXR_NG_METAL_SOFT)) * w.z);
    }
    add *= lit;
    gain = max(gain, nxr_ng_luma(add));
    return r + add;
}

// The finish hook: the colour the shader is about to write. Pixels with no highlight come back bit for bit.
static inline float3 nxr_ng_finish(float3 c, float gain)
{
    if (!(gain > 0.0)) return c;
    float lum = max(c.x, max(c.y, c.z));
    float k = float(NXR_NG_KNEE), m = float(NXR_NG_MAX);
    if (lum <= k) return c;
    float over = lum - k;
    float rolled = k + over / (1.0 + over / max(m - k, 1e-4));
    return c * mix(1.0, rolled / lum, saturate(gain * 4.0));
}
