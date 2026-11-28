// NXRemix module: light wrap at near silhouettes, for the pre-UI composite (an optional companion of
// char_backlit_rim.metal; works beside sun_post.metal / post_light.metal and reads the same relay and scene depth).
//
// The character shaders cannot see what is behind a character. The composite can: where a near pixel's neighbour,
// a few pixels towards the light, is far behind it and much brighter, a share of that brightness is added to the near
// pixel. A figure against a window or the sky gets a thin warm rim on the side the light comes from; against a dim
// wall nothing happens, so interiors in shade stay as they were.
//
// The composite has no material id that singles out characters, so this is a wrap for every near silhouette (a
// pillar's edge against the sky gets it too). It is kept short (NXR_BLW_RANGE) and thin for that reason, and it is off
// by default in the recipe until it has been looked at live.
//
// Contract (as sun_post.metal): hdr is the scene-linear HDR value the tonemap takes, uv the composite's coordinate of
// the scene sample, exposure the factor the composite multiplies the scene by, scene the HDR scene texture, depth the
// host's scene depth (reversed-Z, sky 0, `depth2d<float> nxr_scene_depth` in fragment texture slot 1; a 1x1 stand-in
// turns the module off), sun the relayed sun (nxr_blw_relay_read of the light-shaft buffer, or float4(0)).
// The direction is towards the relayed sun's screen position; when none is relayed, or the sun is behind the camera,
// from above (NXR_BLW_UP_DIR: sky and high windows) at NXR_BLW_UP of the strength.
//
// Tunables:
#ifndef NXR_BLW_STRENGTH
#define NXR_BLW_STRENGTH 0.35            // share of the background's excess luminance added; 0 = off
#endif
#ifndef NXR_BLW_WIDTH
#define NXR_BLW_WIDTH 2.0                // reach in pixels at 1080p (two taps: this far and twice this far)
#endif
#ifndef NXR_BLW_RANGE
#define NXR_BLW_RANGE float2(1500.0, 4000.0)   // view depth (game units, ~cm) where the wrap fades and where it ends
#endif
#ifndef NXR_BLW_DEPTH_RATIO
#define NXR_BLW_DEPTH_RATIO 0.25         // the neighbour must be this much farther (fraction of the pixel's own distance)
#endif
#ifndef NXR_BLW_THRESHOLD
#define NXR_BLW_THRESHOLD 0.9            // background HDR luminance where the wrap starts
#endif
#ifndef NXR_BLW_CAP
#define NXR_BLW_CAP 1.5                  // most luminance one pixel can receive
#endif
#ifndef NXR_BLW_TINT
#define NXR_BLW_TINT float3(1.00, 0.84, 0.60)
#endif
#ifndef NXR_BLW_UP_DIR
#define NXR_BLW_UP_DIR float2(0.0, -1.0) // uv direction towards the light when no sun is relayed (y down: from above)
#endif
#ifndef NXR_BLW_UP
#define NXR_BLW_UP 0.6
#endif
#ifndef NXR_BLW_DEPTH_NEAR
#define NXR_BLW_DEPTH_NEAR 25.004
#endif
#ifndef NXR_BLW_DEPTH_OFFSET
#define NXR_BLW_DEPTH_OFFSET 0.0001667
#endif
#ifndef NXR_BLW_SKY_DEPTH
#define NXR_BLW_SKY_DEPTH 1e-6
#endif
#ifndef NXR_BLW_RELAY_MARK
#define NXR_BLW_RELAY_MARK 1536.0        // sun_post.metal's NXR_SUN_RELAY_MARK
#endif

constexpr sampler nxr_blw_linear(coord::normalized, address::clamp_to_edge, filter::linear, mip_filter::none);
constexpr sampler nxr_blw_point(coord::normalized, address::clamp_to_edge, filter::nearest, mip_filter::none);

static inline float nxr_blw_luma(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }

// The sun the `sun_relay` patch left in the light-shaft buffer's alpha: (ndc x, ndc y, depth gate, 1), or 0.
static inline float4 nxr_blw_relay_read(texture2d<float> t)
{
    if (t.get_width() < 4u) return float4(0.0);
    if (abs(t.read(uint2(3, 0)).w - NXR_BLW_RELAY_MARK) > 0.5) return float4(0.0);
    return float4(t.read(uint2(0, 0)).w, t.read(uint2(1, 0)).w, t.read(uint2(2, 0)).w, 1.0);
}

// uv direction (unit, in pixels' aspect) from a pixel towards the light, and the strength it allows.
static inline float3 nxr_blw_dir(float4 sun, float2 uv, float aspect)
{
    if (sun.w >= 0.5 && sun.z > 0.0 && sun.z < 1.0)
    {
        float2 d = (float2(0.5 + 0.5 * sun.x, 0.5 - 0.5 * sun.y) - uv) * float2(aspect, 1.0);
        float l = length(d);
        if (l > 1e-4) return float3(d / l, 1.0);
    }
    float2 u = NXR_BLW_UP_DIR;
    return float3(u / max(length(u), 1e-4), float(NXR_BLW_UP));
}

// One tap's light: how far behind and how bright the neighbour is.
static inline float nxr_blw_tap(float2 uv, float z, float own, float exposure, texture2d<float> scene, depth2d<float> depth)
{
    float raw = depth.sample(nxr_blw_point, uv, level(0));
    float zn = NXR_BLW_DEPTH_NEAR / max(raw + NXR_BLW_DEPTH_OFFSET, 1e-7);
    float behind = raw <= NXR_BLW_SKY_DEPTH ? 1.0 : saturate((zn / z - 1.0) / float(NXR_BLW_DEPTH_RATIO) - 1.0);
    if (behind <= 0.0) return 0.0;
    float l = nxr_blw_luma(max(scene.sample(nxr_blw_linear, uv, level(0)).xyz, float3(0.0))) * exposure;
    return behind * max(l - max(own, float(NXR_BLW_THRESHOLD)), 0.0);
}

static inline float3 nxr_blw_wrap(float3 hdr, float2 uv, float exposure, texture2d<float> scene, depth2d<float> depth, float4 sun)
{
    if (float(NXR_BLW_STRENGTH) <= 0.0 || depth.get_width() <= 1u) return hdr;
    float raw = depth.sample(nxr_blw_point, uv, level(0));
    if (raw <= NXR_BLW_SKY_DEPTH) return hdr;
    float z = NXR_BLW_DEPTH_NEAR / max(raw + NXR_BLW_DEPTH_OFFSET, 1e-7);
    float near = 1.0 - smoothstep(NXR_BLW_RANGE.x, NXR_BLW_RANGE.y, z);
    if (near <= 0.0) return hdr;
    float2 size = float2(depth.get_width(), depth.get_height());
    float3 dir = nxr_blw_dir(sun, uv, size.x / size.y);
    float2 step = dir.xy * (float(NXR_BLW_WIDTH) / 1080.0) * float2(size.y / size.x, 1.0);
    float own = nxr_blw_luma(max(hdr, float3(0.0)));
    float got = max(nxr_blw_tap(uv + step, z, own, exposure, scene, depth), 0.6 * nxr_blw_tap(uv + step * 2.0, z, own, exposure, scene, depth));
    if (got <= 0.0) return hdr;
    float3 tint = NXR_BLW_TINT;
    tint /= max(nxr_blw_luma(tint), 1e-4);
    return hdr + tint * min(got * float(NXR_BLW_STRENGTH) * dir.z * near, float(NXR_BLW_CAP));
}
