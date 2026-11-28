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
#ifndef NXR_GTAO_QUAD
#define NXR_GTAO_QUAD 0             // 1: each pixel of a 2x2 quad marches one of four slice directions and the quad shares
#endif                              // the results (quad_shuffle, depth-weighted): four directions for the cost of one
#ifndef NXR_GTAO_HALF_SLICES
#define NXR_GTAO_HALF_SLICES NXR_GTAO_SLICES   // slices a half-size texel takes in the host's kernel
#endif
#ifndef NXR_GTAO_QUAD_DEPTH
#define NXR_GTAO_QUAD_DEPTH 0.03    // a quad neighbour counts fully within this fraction of the pixel's distance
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

// Visibility 0..1 at uv. lane >= 0 (quad mode): only slice `lane` of four, with the quad's shared noise, and the
// visibility is returned before NXR_GTAO_POWER (nxr_gtao_quad applies it after the quad's average).
static inline float nxr_gtao(depth2d<float> depth, float2 uv, float lane = -1.0)   // lane -2: all slices, before the power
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
    float noise_dir = lane >= 0.0 ? nxr_ign(floor(pixel * 0.5)) : nxr_ign(pixel);   // lane -2: the half-size kernel
    float noise_step = nxr_ign(pixel + float2(17.0, 43.0));
    const float pi = 3.14159265;
    float visibility = 0.0;
    const int slices = lane >= 0.0 ? 1 : lane < -1.5 ? NXR_GTAO_HALF_SLICES : NXR_GTAO_SLICES;
    for (int s = 0; s < slices; s++)
    {
        float phi = lane >= 0.0 ? (lane + noise_dir) * 0.25 * pi : (float(s) + noise_dir) / float(slices) * pi;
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
    visibility = saturate(visibility / float(slices));
    return lane >= 0.0 || lane < -1.5 ? visibility : pow(visibility, float(NXR_GTAO_POWER));
}

// Quad mode: must be reached by all four pixels of the quad (top-level control flow of the fragment function).
static inline float nxr_gtao_quad(depth2d<float> depth, float2 uv)
{
    float2 size = float2(max(depth.get_width(), 1u), max(depth.get_height(), 1u));
    uint2 px = uint2(uv * size);
    float lane = float((px.x & 1u) + 2u * (px.y & 1u));
    float v = nxr_gtao(depth, uv, lane);
    float z = nxr_linear_z(nxr_raw_depth(depth, uv));
    float acc = 0.0, ws = 0.0;
    for (ushort i = 0; i < 4; i++)
    {
        float vi = quad_shuffle(v, i), zi = quad_shuffle(z, i);
        float w = max(1.0 - abs(zi - z) / (NXR_GTAO_QUAD_DEPTH * z), 0.0);
        acc += vi * w; ws += w;
    }
    float vis = ws > 0.0 ? acc / ws : v;
    return pow(saturate(vis), float(NXR_GTAO_POWER));
}

// Half-resolution mode (nxnative DM_NXR_HALF_KERNEL, fragment texture slot 5): the host ran `nxr_half` (below, in the
// kernel file core/shader_patcher/half_kernel.py writes) on the scene depth before the lighting pass, so `hres` holds
// (visibility before NXR_GTAO_POWER, linear z) at half size. The composite takes the four nearest half-size texels,
// weighted bilinearly and by how close their depth is to the pixel's own (no AO bleeding across edges).
#ifndef NXR_GTAO_HALF_DEPTH
#define NXR_GTAO_HALF_DEPTH 0.03    // a half-size texel counts fully within this fraction of the pixel's distance
#endif
static inline float nxr_gtao_from_half(texture2d<float> hres, depth2d<float> depth, float2 uv)
{
    float z = nxr_linear_z(nxr_raw_depth(depth, uv));
    float2 hs = float2(hres.get_width(), hres.get_height());
    float2 p = uv * hs - 0.5;
    int2 b = int2(round(p));
    float acc = 0.0, ws = 0.0;
    for (int j = -1; j <= 1; j++)                                              // 3x3 around the nearest texel: the kernel's
        for (int i = -1; i <= 1; i++)                                          // noise averages out, edges keep by depth
        {
            int2 q = clamp(b + int2(i, j), int2(0), int2(hs) - 1);
            float2 t = hres.read(uint2(q)).xy;
            float2 dd = float2(q) - p;
            float w = exp(-0.8 * dot(dd, dd)) * max(1.0 - abs(t.y - z) / (NXR_GTAO_HALF_DEPTH * z), 0.0);
            acc += t.x * w; ws += w;
        }
    float v = ws > 1e-3 ? acc / ws : nxr_gtao(depth, uv, 0.0);                 // no matching texel: one slice here
    return pow(saturate(v), float(NXR_GTAO_POWER));
}

// The host's kernel: one half-size texel = full GTAO (all slices) at its centre, before the power, and its linear z.
static inline void nxr_gtao_half_texel(depth2d<float> depth, texture2d<float, access::write> out, uint2 gid)
{
    if (gid.x >= out.get_width() || gid.y >= out.get_height()) return;
    float2 uv = (float2(gid) * 2.0 + 1.0) / float2(depth.get_width(), depth.get_height());
    float raw = nxr_raw_depth(depth, uv);
    float v = nxr_gtao(depth, uv, -2.0);
    out.write(float4(v, nxr_linear_z(raw), 0.0, 1.0), gid);
}

// Visibility for a pixel, computed once: `cached` below 0 means not computed yet.
static inline float nxr_gtao_once(float cached, depth2d<float> depth, float2 uv)
{
    if (cached >= 0.0) return cached;
    if (NXR_GTAO_STRENGTH <= 0.0) return 1.0;
    if (NXR_GTAO_QUAD) return nxr_gtao_quad(depth, uv);
    return nxr_gtao(depth, uv);
}

// The same with the host's half-size result in `hres` (slot 5): used when it is real, else as nxr_gtao_once.
static inline float nxr_gtao_once_h(float cached, depth2d<float> depth, texture2d<float> hres, float2 uv)
{
    if (cached >= 0.0) return cached;
    if (NXR_GTAO_STRENGTH <= 0.0) return 1.0;
    if (hres.get_width() > 1u) return nxr_gtao_from_half(hres, depth, uv);    // the same for the whole frame: uniform
    if (NXR_GTAO_QUAD) return nxr_gtao_quad(depth, uv);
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
