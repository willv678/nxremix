// NXRemix module: temporal accumulation for a noisy screen-space signal (SSR, GTAO, SSGI, contact shadows).
//
//     nxr_tr_prev()        where this pixel's surface point was on screen last frame, from the camera block alone
//     nxr_tr_valid()       whether last frame saw that point (on screen, and at the depth it should have had)
//     nxr_tr_clip()        last frame's value pulled into this frame's neighbourhood (mean +- gamma * deviation)
//     nxr_tr_resolve()     the running mean of history and this frame, with the history length in alpha
//     nxr_tr_accumulate()  all four, for a signal held in a texture
//
// Camera motion only: FE3H writes no velocity target and no shader of it has last frame's matrices
// (docs/temporal_pipeline_spec.md), so a pixel's motion is that of a static world under a moving camera. What moves
// on its own (characters, cloth, particles) is reprojected wrongly; the depth test and the neighbourhood clip are what
// reject it there, at the price of the noise coming back on those pixels for a few frames.
//
// Contract:
// * nxr_camera (core/shaders/nxr_camera.metal) must be defined before this text: the patcher adds it as a module of
//   its own. cam.flags.y < 0.5 (no usable history: the first frame, a cut, a 2D screen) makes every history weight 0.
// * uv 0..1 top-left; raw depth as the game writes it, reversed (near 1, sky 0), the same in the history depth.
// * A history texture holds the signal in rgb and the number of frames accumulated in alpha (0 = nothing), written by
//   last frame's resolve at the same size as the signal. The host keeps it and binds it (hook H2 of the spec).
// * The signal must be linear and bounded (the HDR units of the composite are fine; clamp fireflies before, not after).
// * Nothing here declares a texture slot or a buffer slot: the caller passes them, so the module works in the
//   composite, in a host kernel (NXR_TR_KERNEL) and in the tests' harness alike.
//
// Tunables (the patcher writes #defines ahead of this text):
#ifndef NXR_TR_MAX_FRAMES
#define NXR_TR_MAX_FRAMES 16.0           // longest history: the weight of a new frame never falls under 1 / (1 + this)
#endif
#ifndef NXR_TR_GAMMA
#define NXR_TR_GAMMA 1.25                // half-width of the neighbourhood box, in standard deviations
#endif
#ifndef NXR_TR_DEPTH_TOL
#define NXR_TR_DEPTH_TOL 0.03            // history is the same surface when its view depth is within this fraction
#endif
#ifndef NXR_TR_CLIP_FORGET
#define NXR_TR_CLIP_FORGET 0.5           // share of the history length dropped when the clip moved the history a whole box width
#endif
#ifndef NXR_TR_SKY_DEPTH
#define NXR_TR_SKY_DEPTH 0.0002          // raw depth at or under which a pixel is sky (no history is kept for it)
#endif
#ifndef NXR_TR_DEPTH_NEAR
#define NXR_TR_DEPTH_NEAR 25.004         // view depth (cm) = NXR_TR_DEPTH_NEAR / (raw + NXR_TR_DEPTH_OFFSET): FE3H exploration camera
#endif
#ifndef NXR_TR_DEPTH_OFFSET
#define NXR_TR_DEPTH_OFFSET 0.0001667
#endif

constexpr sampler nxr_tr_lin(coord::normalized, address::clamp_to_edge, filter::linear, mip_filter::none);
constexpr sampler nxr_tr_pt(coord::normalized, address::clamp_to_edge, filter::nearest, mip_filter::none);

static inline float nxr_tr_z(float raw) { return NXR_TR_DEPTH_NEAR / max(raw + NXR_TR_DEPTH_OFFSET, 1e-7); }

// Last frame's (u, v, raw depth) of the surface point this frame shows at uv with depth raw.
static inline float3 nxr_tr_prev(float2 uv, float raw, constant nxr_camera& cam)
{
    if (cam.flags.z > 0.5) return float3(uv, raw);                              // a still camera: exactly the same texel
    float4 c = cam.reproj * float4(uv.x * 2.0 - 1.0, 1.0 - uv.y * 2.0, raw * 2.0 - 1.0, 1.0);
    float3 n = c.xyz / (abs(c.w) > 1e-12 ? c.w : 1e-12);
    return float3(0.5 + 0.5 * n.x, 0.5 - 0.5 * n.y, 0.5 + 0.5 * n.z);
}

// Screen motion of that point, last frame minus this frame, in uv. In pixels: * the target's size. A motion-vector
// target for MetalFX's temporal scaler holds this (its motionVectorScale takes the sign and the unit; spec, hook H3).
static inline float2 nxr_tr_motion(float2 uv, float raw, constant nxr_camera& cam)
{
    return nxr_tr_prev(uv, raw, cam).xy - uv;
}

// 1 when last frame's depth at prev.xy is the depth the point should have had there (prev.z), 0 when it was off screen,
// behind the camera, or covered by something else then. Without a history depth (a 1x1 stand-in) only the screen test.
static inline float nxr_tr_valid(float3 prev, depth2d<float> prev_depth, constant nxr_camera& cam)
{
    if (cam.flags.y < 0.5) return 0.0;
    if (any(prev.xy < 0.0) || any(prev.xy > 1.0) || prev.z <= 0.0 || prev.z > 1.0) return 0.0;
    if (prev_depth.get_width() <= 1u) return 1.0;
    float2 size = float2(prev_depth.get_width(), prev_depth.get_height());
    float want = nxr_tr_z(prev.z), ok = 0.0;
    float2 base = floor(prev.xy * size - 0.5);
    for (int j = 0; j < 2; j++)                                                 // the four texels a bilinear tap of the history reads
        for (int i = 0; i < 2; i++)
        {
            float z = nxr_tr_z(prev_depth.sample(nxr_tr_pt, (base + float2(float(i), float(j)) + 0.5) / size, level(0)));
            ok = max(ok, abs(z - want) <= NXR_TR_DEPTH_TOL * want ? 1.0 : 0.0);
        }
    return ok;
}

// History pulled towards the neighbourhood's mean until it is inside mean +- gamma * dev (a clip along the line to the
// mean, not a per-channel clamp: the hue of the history is kept). Returns the clipped value in xyz and in w how far it
// was moved, in box half-widths (0 = it was inside).
static inline float4 nxr_tr_clip(float3 history, float3 mean, float3 dev)
{
    float3 half_box = max(dev * NXR_TR_GAMMA, float3(1e-5));
    float3 d = history - mean;
    float3 a = abs(d) / half_box;
    float m = max(a.x, max(a.y, a.z));
    return m > 1.0 ? float4(mean + d / m, m - 1.0) : float4(history, 0.0);
}

// The running mean. history.a = frames accumulated so far (after validity and clipping have had their say); the
// result's alpha is the new count. A new frame weighs 1 / (count + 1), never under 1 / (NXR_TR_MAX_FRAMES + 1).
static inline float4 nxr_tr_resolve(float3 current, float4 history)
{
    float n = clamp(history.a, 0.0, NXR_TR_MAX_FRAMES);
    float3 o = n > 0.0 ? mix(history.xyz, current, 1.0 / (n + 1.0)) : current;      // no history: the frame itself, bit for bit
    o = select(o, current, isnan(o) || isinf(o));
    return float4(o, min(n + 1.0, NXR_TR_MAX_FRAMES));
}

// First and second moments of the signal over the 3x3 around uv → mean (mean) and standard deviation (dev).
static inline void nxr_tr_moments(texture2d<float> signal, float2 uv, thread float3& mean, thread float3& dev)
{
    float2 px = 1.0 / float2(signal.get_width(), signal.get_height());
    float3 m1 = float3(0.0), m2 = float3(0.0);
    for (int j = -1; j <= 1; j++)
        for (int i = -1; i <= 1; i++)
        {
            float3 c = signal.sample(nxr_tr_pt, uv + float2(float(i), float(j)) * px, level(0)).xyz;
            m1 += c; m2 += c * c;
        }
    mean = m1 / 9.0;
    dev = sqrt(max(m2 / 9.0 - mean * mean, float3(0.0)));
}

// One pixel of the resolve: this frame's signal at uv, accumulated with last frame's result.
//   signal      this frame's noisy value (rgb)             depth       this frame's scene depth
//   history     last frame's result of this function       prev_depth  last frame's scene depth (or a 1x1 stand-in)
static inline float4 nxr_tr_accumulate(texture2d<float> signal, texture2d<float> history, depth2d<float> depth, depth2d<float> prev_depth,
                                       constant nxr_camera& cam, float2 uv)
{
    float3 cur = signal.sample(nxr_tr_pt, uv, level(0)).xyz;
    float raw = depth.sample(nxr_tr_pt, uv, level(0));
    if (history.get_width() <= 1u || raw <= NXR_TR_SKY_DEPTH) return float4(cur, 1.0);
    float3 prev = nxr_tr_prev(uv, raw, cam);
    float valid = nxr_tr_valid(prev, prev_depth, cam);
    float4 h = history.sample(nxr_tr_lin, prev.xy, level(0));
    float3 mean, dev;
    nxr_tr_moments(signal, uv, mean, dev);
    float4 c = nxr_tr_clip(h.xyz, mean, dev);
    float n = h.a * valid * (1.0 - NXR_TR_CLIP_FORGET * saturate(c.w));
    return nxr_tr_resolve(cur, float4(c.xyz, n));
}

#ifdef NXR_TR_KERNEL
// The resolve as a compute kernel, in the shape a host pass would run it (spec, hook H2): out has the signal's size.
kernel void nxr_tr_resolve_kernel(texture2d<float> signal [[texture(0)]], texture2d<float> history [[texture(1)]], depth2d<float> depth [[texture(2)]],
                                  depth2d<float> prev_depth [[texture(3)]], texture2d<float, access::write> out [[texture(4)]],
                                  constant nxr_camera& cam [[buffer(0)]], uint2 gid [[thread_position_in_grid]])
{
    if (gid.x >= out.get_width() || gid.y >= out.get_height()) return;
    float2 uv = (float2(gid) + 0.5) / float2(out.get_width(), out.get_height());
    out.write(nxr_tr_accumulate(signal, history, depth, prev_depth, cam, uv), gid);
}

// Camera motion vectors for MetalFX's temporal scaler (spec, hook H3): out is RG16Float at the scene's size and holds
// last frame's position minus this frame's, in pixels of the scene, x right and y down. Sky moves as a point at the far plane.
kernel void nxr_tr_motion_kernel(depth2d<float> depth [[texture(0)]], texture2d<float, access::write> out [[texture(1)]],
                                 constant nxr_camera& cam [[buffer(0)]], uint2 gid [[thread_position_in_grid]])
{
    if (gid.x >= out.get_width() || gid.y >= out.get_height()) return;
    float2 size = float2(out.get_width(), out.get_height());
    float2 uv = (float2(gid) + 0.5) / size;
    float2 m = cam.flags.y > 0.5 ? nxr_tr_motion(uv, depth.sample(nxr_tr_pt, uv, level(0)), cam) * size : float2(0.0);
    out.write(float4(m, 0.0, 0.0), gid);
}
#endif
