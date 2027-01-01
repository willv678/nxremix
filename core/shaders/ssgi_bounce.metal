// NXRemix module: screen-space diffuse bounce (one bounce of coloured indirect light), in the pre-UI composite's HDR.
//
//     nxr_ssgi_bounce(hdr) = hdr + albedo * E * gates
//
// E is the cosine-weighted mean of the radiance a pixel's hemisphere sees on screen: for each ray a direction drawn with
// density cos / pi about the surface normal, marched in view space over the scene depth; where the ray first goes behind
// the scene, the scene point there is taken as what the ray sees if it lies within a narrow cone about the ray, and its
// lit colour is what arrives. A ray that leaves the frame, runs to the end of its reach, or goes behind a point outside
// that cone (something nearer the camera hides the ray: the depth buffer knows nothing behind it) brings nothing. So a shaded wall beside a sunlit floor takes the floor's colour, and a corner that sees no
// lit surface stays as dark as the game left it.
//
// Energy: with that density the Lambert integral (albedo / pi) * integral(L cos) is albedo * mean(L) exactly, and a
// miss counts as 0 in the mean (never renormalised by the number of hits). Every other factor is in 0..1 (source gate,
// end-of-reach fade, edge fade, facing, receiver gate, sky gate), the albedo estimate is at most NXR_SSGI_ALBEDO, and
// the result is capped. So with NXR_SSGI_STRENGTH <= 1, per channel:
//
//     0 <= bounce <= NXR_SSGI_ALBEDO * (largest radiance any ray found)     and luminance(bounce) <= NXR_SSGI_MAX
//
// The module can only add light, never more than a Lambert surface of that albedo would reflect of what it gathered
// (core/tests/test_ssgi_bounce.py checks this on the shader itself, run on a synthetic scene).
//
// What keeps it from washing a frame out:
// * source gate: only radiance above NXR_SSGI_SRC (soft, on luminance) is a source: sunlit ground and walls, a lit
//   window. An evenly dim interior has no sources, so it does not light itself;
// * receiver gate: the bounce fades out on pixels that are already bright (NXR_SSGI_RECV): it goes to shade;
// * sky gate: scaled to NXR_SSGI_INDOOR where the frame shows no sky (post_light's sky fraction);
// * parallel planes: a source whose G-buffer normal is the receiver's own (the same floor, the next stair tread) is
//   skipped; with the camera's view matrix a source seen from behind is skipped too.
//
// Sharing: with NXR_SSGI_QUAD each pixel of a 2x2 quad marches NXR_SSGI_RAYS rays in its own quarter of the azimuths
// and elevations (the quad shares one noise value), and the quad averages the four results by depth and normal
// (quad_shuffle): 4 * NXR_SSGI_RAYS stratified rays for the taps of NXR_SSGI_RAYS. It must then be called from the
// fragment function's top-level control flow. A ray costs at most NXR_SSGI_STEPS + NXR_SSGI_REFINE depth taps, and on a
// hit one scene tap and one G-buffer tap.
//
// Contract:
// * hdr, uv, exposure, depth: as post_light.metal (hdr in the composite's HDR units, uv 0..1 top-left, exposure the
//   composite's adapted exposure, depth fragment texture slot 1, reversed). With the depth stand-in: hdr unchanged.
// * scene: the lit scene the composite reads (FE3H smplScene), so radiance = scene * exposure, in hdr's units. The
//   game's bloom texture is no use here: its bright pass keeps only what is above 1.3 (bloom_bright), not sunlit floors.
// * gbuf: slot 4 (nxnative DM_EXPOSE_SCENE_GBUF=1): the world normal, octahedral in xy. With the stand-in
//   (get_width() <= 1) the parallel-plane test is off and the rest works: normals come from the depth.
// * view: the world-to-view rotation as nxr_ssgi_view() makes it from the game's mWV rows, and has_view = 1; or any
//   matrix and has_view = 0. The composite has no camera matrix of its own (docs/temporal_pipeline_spec.md): until a
//   host hook hands it one, pass has_view = 0 and the receiver's normal is rebuilt from the depth (4 more taps).
// * sky: nxr_pl_sky_frac() of post_light.metal, or 1.0.
//
// Tunables (the patcher writes #defines ahead of this text; the default leaves the frame unchanged):
#ifndef NXR_SSGI_STRENGTH
#define NXR_SSGI_STRENGTH 0.0            // 0 = off. 1 = the physical single bounce; above 1 the energy bound no longer holds
#endif
#ifndef NXR_SSGI_ALBEDO
#define NXR_SSGI_ALBEDO 0.6              // reflectance given to the receiver's brightest channel (its hue comes from hdr)
#endif
#ifndef NXR_SSGI_RAYS
#define NXR_SSGI_RAYS 1                  // rays a pixel marches (quad mode: four times that many reach each pixel)
#endif
#ifndef NXR_SSGI_STEPS
#define NXR_SSGI_STEPS 5                 // depth taps along a ray
#endif
#ifndef NXR_SSGI_REFINE
#define NXR_SSGI_REFINE 1                // bisections of the step that crossed the scene
#endif
#ifndef NXR_SSGI_QUAD
#define NXR_SSGI_QUAD 1
#endif
#ifndef NXR_SSGI_QUAD_DEPTH
#define NXR_SSGI_QUAD_DEPTH 0.03         // a quad neighbour counts fully within this fraction of the pixel's distance
#endif
#ifndef NXR_SSGI_REACH
#define NXR_SSGI_REACH 500.0             // longest ray, view units (cm)
#endif
#ifndef NXR_SSGI_REACH_Z
#define NXR_SSGI_REACH_Z 0.6             // and at most this fraction of the pixel's view depth
#endif
#ifndef NXR_SSGI_BIAS
#define NXR_SSGI_BIAS 0.004              // the ray starts this fraction of the view depth off the surface
#endif
#ifndef NXR_SSGI_CONE
#define NXR_SSGI_CONE 0.9                // a hit: the scene point the ray went behind lies within this cosine of the ray's direction
#endif
#ifndef NXR_SSGI_SRC
#define NXR_SSGI_SRC float2(0.30, 0.75)  // radiance luminance over which a surface becomes a source (composite HDR units)
#endif
#ifndef NXR_SSGI_CLAMP
#define NXR_SSGI_CLAMP 3.0               // largest luminance one ray may bring: no fireflies from the sun's disk or a lamp
#endif
#ifndef NXR_SSGI_RECV
#define NXR_SSGI_RECV float2(0.45, 1.10) // receiver luminance over which the bounce fades out
#endif
#ifndef NXR_SSGI_INDOOR
#define NXR_SSGI_INDOOR 0.5              // share of the bounce kept where the frame shows no sky
#endif
#ifndef NXR_SSGI_MAX
#define NXR_SSGI_MAX 0.35                // largest luminance the bounce may add
#endif
#ifndef NXR_SSGI_EDGE
#define NXR_SSGI_EDGE 0.04               // uv margin over which a hit fades at the frame edge
#endif
#ifndef NXR_SSGI_MAXZ
#define NXR_SSGI_MAXZ 12000.0            // no bounce past this view depth (cm); fades from 70% of it
#endif
#ifndef NXR_SSGI_GBUF
#define NXR_SSGI_GBUF 1                  // 0: `gbuf` is not the G-buffer (the patcher passes the scene texture when slot 4 is not there)
#endif
#ifndef NXR_SSGI_DEBUG
#define NXR_SSGI_DEBUG 0                 // 1: the frame shows the bounce alone
#endif
#ifndef NXR_SSGI_SKY_DEPTH
#define NXR_SSGI_SKY_DEPTH 0.0002        // raw depth at or under which a pixel is sky
#endif
#ifndef NXR_SSGI_TAN_HALF_FOV_Y
#define NXR_SSGI_TAN_HALF_FOV_Y 0.36397  // FE3H exploration camera, 40 degrees
#endif
#ifndef NXR_SSGI_DEPTH_NEAR
#define NXR_SSGI_DEPTH_NEAR 25.004
#endif
#ifndef NXR_SSGI_DEPTH_OFFSET
#define NXR_SSGI_DEPTH_OFFSET 0.0001667
#endif

constexpr sampler nxr_gi_lin(coord::normalized, address::clamp_to_edge, filter::linear, mip_filter::none);
constexpr sampler nxr_gi_pt(coord::normalized, address::clamp_to_edge, filter::nearest, mip_filter::none);

static inline float nxr_gi_luma(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }
static inline float nxr_gi_ign(float2 p) { return fract(52.9829189 * fract(dot(p, float2(0.06711056, 0.00583715)))); }
static inline float nxr_gi_z(float raw) { return NXR_SSGI_DEPTH_NEAR / max(raw + NXR_SSGI_DEPTH_OFFSET, 1e-7); }   // view depth, cm

// View space as post_light.metal: x right, y down, z forward, cm.
static inline float3 nxr_gi_pos(float2 uv, float z, float aspect)
{
    float2 ndc = uv * 2.0 - 1.0;
    return float3(ndc.x * NXR_SSGI_TAN_HALF_FOV_Y * aspect * z, ndc.y * NXR_SSGI_TAN_HALF_FOV_Y * z, z);
}
static inline float2 nxr_gi_uv(float3 p, float aspect)
{
    return float2(p.x / (p.z * NXR_SSGI_TAN_HALF_FOV_Y * aspect), p.y / (p.z * NXR_SSGI_TAN_HALF_FOV_Y)) * 0.5 + 0.5;
}
static inline float3 nxr_gi_pos_at(depth2d<float> d, float2 uv, float aspect)
{
    return nxr_gi_pos(uv, nxr_gi_z(d.sample(nxr_gi_pt, uv, level(0))), aspect);
}
// Normal facing the camera from the nearer neighbour on each axis.
static inline float3 nxr_gi_normal(depth2d<float> d, float2 uv, float3 p, float aspect, float2 px)
{
    float3 l = nxr_gi_pos_at(d, uv - float2(px.x, 0.0), aspect), r = nxr_gi_pos_at(d, uv + float2(px.x, 0.0), aspect);
    float3 u = nxr_gi_pos_at(d, uv - float2(0.0, px.y), aspect), b = nxr_gi_pos_at(d, uv + float2(0.0, px.y), aspect);
    float3 dx = abs(l.z - p.z) < abs(r.z - p.z) ? p - l : r - p;
    float3 dy = abs(u.z - p.z) < abs(b.z - p.z) ? p - u : b - p;
    float3 n = normalize(cross(dx, dy));
    return dot(n, p) > 0.0 ? -n : n;
}
// The G-buffer's world normal: octahedral in xy (FE3H ENV_WORLD deferred_light decodes it so).
// Found on 30 Dec 2026: Three Houses keeps it in the view, not in the world (findings.json, gbuffer-directions). With has_view 1 this module turns it twice; no look does that now.
static inline float3 nxr_gi_oct(float2 e)
{
    float2 f = e * 2.0 - 1.0;
    float3 n = float3(f.x, f.y, 1.0 - abs(f.x) - abs(f.y));
    if (n.z < 0.0) n.xy = (1.0 - abs(n.yx)) * select(float2(-1.0), float2(1.0), n.xy >= 0.0);
    return normalize(n);
}

// The game's world-to-view rows (KTGL mWV: view x right, y up, z towards the viewer) as the matrix this module takes:
// its columns are the rows of world to this module's view space, so a world normal n becomes `n * view`.
static inline float3x3 nxr_ssgi_view(float4 wv0, float4 wv1, float4 wv2)
{
    return float3x3(wv0.xyz, -wv1.xyz, -wv2.xyz);
}

// Direction with density cos / pi about n. u1: azimuth 0..1, u2: 0..1 (sin^2 of the angle from n).
static inline float3 nxr_gi_dir(float3 n, float u1, float u2)
{
    float3 a = abs(n.y) < 0.9 ? float3(0.0, 1.0, 0.0) : float3(1.0, 0.0, 0.0);
    float3 t = normalize(cross(a, n)), b = cross(n, t);
    float phi = 6.2831853 * u1, s = sqrt(u2);
    return t * (cos(phi) * s) + b * (sin(phi) * s) + n * sqrt(1.0 - u2);
}

// March parameter of step i (0..1 along the reach): quadratic, so the taps are dense near the surface.
static inline float nxr_gi_t(float i, float jit)
{
    float u = (i + 0.35 + 0.65 * jit) / float(NXR_SSGI_STEPS);
    return u * u;
}

// One ray: the radiance arriving along dir (all of its gates in), or 0.
static inline float3 nxr_gi_trace(float3 p, float3 n, float3 dir, float reach, float jit, float aspect, float3 n_world, float has_gbuf,
                                  float3x3 view, float has_view, float exposure, texture2d<float> scene, depth2d<float> depth, texture2d<float> gbuf)
{
    float3 o = p + n * (NXR_SSGI_BIAS * p.z);
    float t_prev = 0.0;
    for (int i = 0; i < NXR_SSGI_STEPS; i++)
    {
        float t = nxr_gi_t(float(i), jit);
        float3 q = o + dir * (reach * t);
        if (q.z < NXR_SSGI_DEPTH_NEAR * 2.0) break;
        float2 s = nxr_gi_uv(q, aspect);
        if (any(s < 0.0) || any(s > 1.0)) break;
        float zs = nxr_gi_z(depth.sample(nxr_gi_pt, s, level(0)));
        float d = q.z - zs;                                                     // > 0: the ray is behind the scene
        if (d <= 0.0) { t_prev = t; continue; }
        float lo = t_prev, hi = t;
        float2 hs = s;
        for (int k = 0; k < NXR_SSGI_REFINE; k++)
        {
            float m = 0.5 * (lo + hi);
            float3 qm = o + dir * (reach * m);
            float2 sm = nxr_gi_uv(qm, aspect);
            float zm = nxr_gi_z(depth.sample(nxr_gi_pt, sm, level(0)));
            if (qm.z > zm) { hi = m; hs = sm; zs = zm; } else lo = m;
        }
        float3 v = nxr_gi_pos(hs, zs, aspect) - o;                              // the scene point the ray went behind
        float len = length(v);
        if (dot(v, dir) < NXR_SSGI_CONE * len || len > reach * 1.1) break;      // not what the ray points at: the ray is hidden behind it
        float3 L = max(scene.sample(nxr_gi_lin, hs, level(0)).xyz * exposure, float3(0.0));
        float lum = nxr_gi_luma(L);
        L *= min(1.0, NXR_SSGI_CLAMP / max(lum, 1e-6));
        float w = smoothstep(NXR_SSGI_SRC.x, NXR_SSGI_SRC.y, lum);
        w *= 1.0 - smoothstep(0.75, 1.0, len / reach);                          // the far end of the reach
        float2 e = min(hs, 1.0 - hs);
        w *= smoothstep(0.0, NXR_SSGI_EDGE, min(e.x, e.y));
        if (has_gbuf > 0.5)
        {
            float3 ne = nxr_gi_oct(gbuf.sample(nxr_gi_pt, hs, level(0)).xy);
            if (has_view > 0.5) w *= saturate(dot(ne * view, -dir) * 4.0);      // seen from its front
            else w *= 1.0 - smoothstep(0.7, 0.95, dot(ne, n_world));            // not the receiver's own plane
        }
        return L * w;
    }
    return float3(0.0);
}

// The quad-shared mean of the gathered radiance (E above). Quad mode: must be reached by the whole quad.
static inline float3 nxr_ssgi_gather(float2 uv, float exposure, texture2d<float> scene, depth2d<float> depth, texture2d<float> gbuf,
                                     float3x3 view, float has_view)
{
    float2 size = float2(depth.get_width(), depth.get_height());
    float aspect = size.x / size.y;
    uint2 px = uint2(uv * size);
    float lane = NXR_SSGI_QUAD ? float((px.x & 1u) + 2u * (px.y & 1u)) : 0.0;
    float2 cell = NXR_SSGI_QUAD ? floor(uv * size * 0.5) : floor(uv * size);
    float j1 = nxr_gi_ign(cell), j2 = nxr_gi_ign(cell + float2(17.0, 43.0)), j3 = nxr_gi_ign(cell + float2(71.0, 5.0));
    float raw = depth.sample(nxr_gi_pt, uv, level(0));
    float z = nxr_gi_z(raw);
    float has_gbuf = NXR_SSGI_GBUF && gbuf.get_width() > 1u ? 1.0 : 0.0;
    float3 nw = has_gbuf > 0.5 ? nxr_gi_oct(gbuf.sample(nxr_gi_pt, uv, level(0)).xy) : float3(0.0, 1.0, 0.0);
    float3 n = float3(0.0, 0.0, -1.0), acc = float3(0.0);
    bool on = raw > NXR_SSGI_SKY_DEPTH && z < NXR_SSGI_MAXZ;
    if (on)
    {
        float3 p = nxr_gi_pos(uv, z, aspect);
        n = has_gbuf > 0.5 && has_view > 0.5 ? normalize(nw * view) : nxr_gi_normal(depth, uv, p, aspect, 1.0 / size);
        float reach = min(NXR_SSGI_REACH, NXR_SSGI_REACH_Z * z);
        const float lanes = NXR_SSGI_QUAD ? 4.0 : 1.0;
        for (int k = 0; k < NXR_SSGI_RAYS; k++)
        {
            float slot = lane + lanes * float(k), total = lanes * float(NXR_SSGI_RAYS);
            float u1 = (slot + j1) / total;                                     // azimuth: one stratum a ray
            float u2 = (fmod(slot * 2.0 + 1.0, total) + j2) / total;            // elevation: the strata in another order
            float3 dir = nxr_gi_dir(n, u1, min(u2, 0.999));
            acc += nxr_gi_trace(p, n, dir, reach, j3, aspect, nw, has_gbuf, view, has_view, exposure, scene, depth, gbuf);
        }
        acc *= 1.0 / float(NXR_SSGI_RAYS);
    }
    if (!NXR_SSGI_QUAD) return acc;
    float3 sum = float3(0.0);
    float ws = 0.0;
    for (ushort i = 0; i < 4; i++)
    {
        float zi = quad_shuffle(z, i);
        float3 ni = float3(quad_shuffle(n.x, i), quad_shuffle(n.y, i), quad_shuffle(n.z, i));
        float3 ai = float3(quad_shuffle(acc.x, i), quad_shuffle(acc.y, i), quad_shuffle(acc.z, i));
        float w = max(1.0 - abs(zi - z) / (NXR_SSGI_QUAD_DEPTH * z), 0.0) * saturate(dot(ni, n) * 4.0 - 3.0);
        sum += ai * w; ws += w;
    }
    return on && ws > 0.0 ? sum / ws : float3(0.0);
}

// The receiver's side: an albedo from its own hue, the gates, the cap.
static inline float3 nxr_ssgi_apply(float3 hdr, float3 gathered, float z, float sky)
{
    float3 c = max(hdr, float3(0.0));
    float top = max(c.x, max(c.y, c.z));
    float3 albedo = (top > 1e-4 ? c / top : float3(1.0)) * min(NXR_SSGI_ALBEDO, 1.0);
    float k = NXR_SSGI_STRENGTH;
    k *= 1.0 - smoothstep(NXR_SSGI_RECV.x, NXR_SSGI_RECV.y, nxr_gi_luma(c));
    k *= mix(NXR_SSGI_INDOOR, 1.0, smoothstep(0.02, 0.25, sky));
    k *= 1.0 - smoothstep(NXR_SSGI_MAXZ * 0.7, NXR_SSGI_MAXZ, z);
    float3 b = albedo * max(gathered, float3(0.0)) * k;
    b *= min(1.0, NXR_SSGI_MAX / max(nxr_gi_luma(b), 1e-6));
    return select(b, float3(0.0), isnan(b) || isinf(b));
}

// All of it. Quad mode: call from the fragment function's top level.
static inline float3 nxr_ssgi_bounce(float3 hdr, float2 uv, float exposure, texture2d<float> scene, depth2d<float> depth, texture2d<float> gbuf,
                                     float sky, float3x3 view, float has_view)
{
    if (NXR_SSGI_STRENGTH <= 0.0 || depth.get_width() <= 1u) return hdr;
    float3 g = nxr_ssgi_gather(uv, exposure, scene, depth, gbuf, view, has_view);
    float3 b = nxr_ssgi_apply(hdr, g, nxr_gi_z(depth.sample(nxr_gi_pt, uv, level(0))), sky);
    if (NXR_SSGI_DEBUG == 1) return b;
    return hdr + b;
}

// The same with the gather done by the host at half size (nxnative DM_HALF_RES_SSGI, fragment texture slot 7, read with
// core/shaders/half_gi_read.metal): `gathered` is that read times the composite's exposure, so it is in the units
// nxr_ssgi_gather returns (the host reads the lit scene as it is and does not know the adapted exposure). The receiver's
// side is nxr_ssgi_apply, unchanged: the same gates, albedo and cap, so NXR_SSGI_STRENGTH <= 1 keeps its energy bound.
static inline float3 nxr_ssgi_bounce_from(float3 hdr, float3 gathered, float2 uv, depth2d<float> depth, float sky)
{
    if (NXR_SSGI_STRENGTH <= 0.0 || depth.get_width() <= 1u) return hdr;
    float3 b = nxr_ssgi_apply(hdr, gathered, nxr_gi_z(depth.sample(nxr_gi_pt, uv, level(0))), sky);
    if (NXR_SSGI_DEBUG == 1) return b;
    return hdr + b;
}
