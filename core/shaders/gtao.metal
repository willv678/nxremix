// NXRemix module: ground-truth ambient occlusion (GTAO) from the scene depth buffer alone.
//
// View-space positions and normals are rebuilt from depth, then each pixel integrates the visible
// arc between its two horizons over a few screen-space slices (Jimenez et al. 2016, in the form
// XeGTAO uses). Returns visibility: 1 = open, 0 = fully occluded.
//
// Contract:
// * depth: the scene's depth attachment as the game wrote it, reversed-Z (near = 1, far/sky = 0;
//   define NXR_DEPTH_FORWARD_Z for a 0 = near buffer). It must be a texture the pass can sample,
//   so in a post pass it comes from nxnative's DM_EXPOSE_SCENE_DEPTH hook: fragment texture slot 1,
//   declared `depth2d<float> nxr_scene_depth [[texture(1)]]` (the scene depth, or the host's copy of
//   it for a pass that has it attached).
// * uv: 0..1 across that buffer, origin top-left.
// * Scale-free: linear depth is taken as 1/d, and the search radius is a fraction of the pixel's
//   own distance, so no near plane or world unit is needed. Only the vertical field of view
//   matters (NXR_TAN_HALF_FOV_Y), and only for the shape of the rebuilt normals.
// * The slot always holds a texture: a 1x1 stand-in when there is no scene depth. get_width() <= 1
//   → visibility 1 (no occlusion), the frame as it was. The shader must still only run on a host
//   started with one of the hook switches, which is what makes slot 1 exist.
//
// Tunables:
#ifndef NXR_TAN_HALF_FOV_Y
#define NXR_TAN_HALF_FOV_Y 0.4142   // tan(vertical fov / 2); 0.4142 = 45 degrees
#endif
#ifndef NXR_GTAO_SLICES
#define NXR_GTAO_SLICES 2
#endif
#ifndef NXR_GTAO_STEPS
#define NXR_GTAO_STEPS 4
#endif
#ifndef NXR_GTAO_RADIUS
#define NXR_GTAO_RADIUS 0.06        // search radius as a fraction of the pixel's distance from the camera
#endif
#ifndef NXR_GTAO_FALLOFF
#define NXR_GTAO_FALLOFF 0.6        // occluders start to fade at this fraction of the radius
#endif
#ifndef NXR_GTAO_POWER
#define NXR_GTAO_POWER 1.4          // contrast of the result
#endif
#ifndef NXR_GTAO_STRENGTH
#define NXR_GTAO_STRENGTH 0.8       // 0 = off, 1 = full
#endif
#ifndef NXR_GTAO_BRIGHT_PROTECT
#define NXR_GTAO_BRIGHT_PROTECT 0.5 // scene luminance at which AO is half released (emissives, sky glow)
#endif

constexpr sampler nxr_point_clamp(coord::normalized, address::clamp_to_edge, filter::nearest, mip_filter::none);

static inline float nxr_raw_depth(depth2d<float> depth, float2 uv)
{
    return depth.sample(nxr_point_clamp, uv, level(0));
}

// Raw depth → a linear distance in arbitrary units (larger = farther). Sky maps to a large value.
static inline float nxr_linear_z(float d)
{
#ifdef NXR_DEPTH_FORWARD_Z
    return 1.0 / max(1.0 - d, 1e-6);
#else
    return 1.0 / max(d, 1e-6);
#endif
}

// View-space position: x right, y down (as uv), z forward. aspect = width / height.
static inline float3 nxr_view_pos(float2 uv, float z, float aspect)
{
    float2 ndc = uv * 2.0 - 1.0;
    return float3(ndc.x * NXR_TAN_HALF_FOV_Y * aspect * z, ndc.y * NXR_TAN_HALF_FOV_Y * z, z);
}

static inline float3 nxr_view_pos_at(depth2d<float> depth, float2 uv, float aspect)
{
    return nxr_view_pos(uv, nxr_linear_z(nxr_raw_depth(depth, uv)), aspect);
}

// View-space normal facing the camera, from the nearer neighbour on each axis (keeps edges sharp).
static inline float3 nxr_view_normal(depth2d<float> depth, float2 uv, float3 p, float aspect)
{
    float2 px = 1.0 / float2(depth.get_width(), depth.get_height());
    float3 l = nxr_view_pos_at(depth, uv - float2(px.x, 0.0), aspect);
    float3 r = nxr_view_pos_at(depth, uv + float2(px.x, 0.0), aspect);
    float3 u = nxr_view_pos_at(depth, uv - float2(0.0, px.y), aspect);
    float3 d = nxr_view_pos_at(depth, uv + float2(0.0, px.y), aspect);
    float3 dx = abs(l.z - p.z) < abs(r.z - p.z) ? p - l : r - p;
    float3 dy = abs(u.z - p.z) < abs(d.z - p.z) ? p - u : d - p;
    float3 n = normalize(cross(dx, dy));
    return dot(n, p) > 0.0 ? -n : n;
}

static inline float nxr_ign(float2 pixel)   // interleaved gradient noise, 0..1
{
    return fract(52.9829189 * fract(dot(pixel, float2(0.06711056, 0.00583715))));
}

// Visibility 0..1 at uv.
static inline float nxr_gtao(depth2d<float> depth, float2 uv)
{
    if (depth.get_width() <= 1) return 1.0;
    float raw = nxr_raw_depth(depth, uv);
#ifdef NXR_DEPTH_FORWARD_Z
    if (raw >= 1.0) return 1.0;
#else
    if (raw <= 0.0) return 1.0;
#endif
    float2 size = float2(depth.get_width(), depth.get_height());
    float aspect = size.x / size.y;
    float3 p = nxr_view_pos(uv, nxr_linear_z(raw), aspect);
    float3 n = nxr_view_normal(depth, uv, p, aspect);
    float3 v = normalize(-p);
    float radius = NXR_GTAO_RADIUS * p.z;                                   // view units
    float2 radius_uv = float2(NXR_GTAO_RADIUS / (2.0 * NXR_TAN_HALF_FOV_Y * aspect), NXR_GTAO_RADIUS / (2.0 * NXR_TAN_HALF_FOV_Y));
    float falloff_from = radius * NXR_GTAO_FALLOFF;
    float falloff_mul = -1.0 / max(radius - falloff_from, 1e-6);
    float falloff_add = radius / max(radius - falloff_from, 1e-6);
    float2 pixel = uv * size;
    float noise_dir = nxr_ign(pixel);
    float noise_step = nxr_ign(pixel + float2(17.0, 43.0));
    const float pi = 3.14159265;
    float visibility = 0.0;
    for (int s = 0; s < NXR_GTAO_SLICES; s++)
    {
        float phi = (float(s) + noise_dir) / float(NXR_GTAO_SLICES) * pi;
        float2 omega = float2(cos(phi), sin(phi));
        float3 dir = float3(omega, 0.0);
        float3 ortho = dir - dot(dir, v) * v;
        float3 axis = normalize(cross(ortho, v));
        float3 pn = n - axis * dot(n, axis);
        float pn_len = max(length(pn), 1e-5);
        float cos_n = saturate(dot(pn, v) / pn_len);
        float ang_n = sign(dot(ortho, pn)) * acos(cos_n);
        float low0 = cos(ang_n + pi * 0.5);
        float low1 = cos(ang_n - pi * 0.5);
        float hc0 = low0;
        float hc1 = low1;
        for (int i = 0; i < NXR_GTAO_STEPS; i++)
        {
            float t = (float(i) + noise_step) / float(NXR_GTAO_STEPS);
            float2 off = omega * (t * t) * radius_uv + omega / size;        // quadratic steps, at least one pixel out
            float3 d0 = nxr_view_pos_at(depth, uv + off, aspect) - p;
            float3 d1 = nxr_view_pos_at(depth, uv - off, aspect) - p;
            float l0 = max(length(d0), 1e-6);
            float l1 = max(length(d1), 1e-6);
            float c0 = mix(low0, dot(d0 / l0, v), saturate(l0 * falloff_mul + falloff_add));
            float c1 = mix(low1, dot(d1 / l1, v), saturate(l1 * falloff_mul + falloff_add));
            hc0 = max(hc0, c0);
            hc1 = max(hc1, c1);
        }
        float h0 = ang_n + clamp(-acos(clamp(hc1, -1.0, 1.0)) - ang_n, -pi * 0.5, pi * 0.5);
        float h1 = ang_n + clamp(acos(clamp(hc0, -1.0, 1.0)) - ang_n, -pi * 0.5, pi * 0.5);
        float arc0 = (cos_n + 2.0 * h0 * sin(ang_n) - cos(2.0 * h0 - ang_n)) * 0.25;
        float arc1 = (cos_n + 2.0 * h1 * sin(ang_n) - cos(2.0 * h1 - ang_n)) * 0.25;
        visibility += pn_len * (arc0 + arc1);
    }
    visibility = saturate(visibility / float(NXR_GTAO_SLICES));
    return pow(visibility, float(NXR_GTAO_POWER));
}

// Visibility for a pixel, computed once: `cached` below 0 means not computed yet.
static inline float nxr_gtao_once(float cached, depth2d<float> depth, float2 uv)
{
    if (cached >= 0.0) return cached;
    if (NXR_GTAO_STRENGTH <= 0.0) return 1.0;
    return nxr_gtao(depth, uv);
}

// Applies a visibility to a scene-linear HDR colour. Bright pixels keep their light.
static inline float3 nxr_gtao_shade(float3 hdr, float ao)
{
    if (NXR_GTAO_STRENGTH <= 0.0) return hdr;
    float luma = dot(max(hdr, float3(0.0)), float3(0.2126, 0.7152, 0.0722));
    float keep = luma / (luma + NXR_GTAO_BRIGHT_PROTECT);
    ao = mix(ao, 1.0, keep);
    return hdr * mix(1.0, ao, float(NXR_GTAO_STRENGTH));
}
