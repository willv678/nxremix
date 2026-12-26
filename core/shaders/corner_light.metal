// nxr corner_light: corner shading in a light pass that knows the distance and the view ray of its pixel
#ifndef NXR_CL_RADIUS
#define NXR_CL_RADIUS 1.2      // how far a corner reaches, in the game's units (metres)
#endif
#ifndef NXR_CL_POWER
#define NXR_CL_POWER 1.0       // over 1: darker corners
#endif
#ifndef NXR_CL_FLOOR
#define NXR_CL_FLOOR 0.2      // the darkest a corner gets
#endif
#ifndef NXR_CL_DIRS
#define NXR_CL_DIRS 1          // directions a pixel; the 2x2 block has four times as many
#endif
#ifndef NXR_CL_FAR
#define NXR_CL_FAR 150.0       // no effect beyond this distance
#endif
#ifndef NXR_CL_TINT
#define NXR_CL_TINT 0.6       // light that bounces in a corner keeps the surface's colour: 0 grey, 1 strong
#endif
struct nxr_cl_view { float2 uv, ray, per_uv; float2 lin; };   // ray: view x, y at depth 1; per_uv: its change over the picture; lin: depth texture to distance
static inline float nxr_cl_z(texture2d<float> t, thread const nxr_cl_view& v, float2 uv)
{
    constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::nearest);
    return t.sample(s, uv, level(0.0)).x * v.lin.x + v.lin.y;
}
static inline float3 nxr_cl_pos(texture2d<float> t, thread const nxr_cl_view& v, float2 uv)
{
    float z = nxr_cl_z(t, v, uv); return float3((v.ray + (uv - v.uv) * v.per_uv) * z, -z);
}
// Visibility, 0 to 1: horizons in NXR_CL_DIRS directions, four steps each way (Jimenez et al. 2016, GTAO).
// Each pixel of a 2x2 block looks in other directions, and the block shares what it found: smooth, with no pattern of dots and no second pass
static inline float nxr_cl_corner(texture2d<float> t, thread const nxr_cl_view& v, float2 pix)
{
    float3 p = nxr_cl_pos(t, v, v.uv); float dist = -p.z;
    if (dist > NXR_CL_FAR) return 1.0;
    float2 px = 1.0 / float2(t.get_width(), t.get_height());
    float3 l = p - nxr_cl_pos(t, v, v.uv - float2(px.x, 0)), r = nxr_cl_pos(t, v, v.uv + float2(px.x, 0)) - p;     // the nearer neighbour on each axis: no false edge at a silhouette
    float3 u = p - nxr_cl_pos(t, v, v.uv - float2(0, px.y)), d = nxr_cl_pos(t, v, v.uv + float2(0, px.y)) - p;
    float3 n = normalize(cross(abs(l.z) < abs(r.z) ? l : r, abs(u.z) < abs(d.z) ? u : d)), e = normalize(-p);
    if (dot(n, e) < 0.0) n = -n;
    float2 reach = min(NXR_CL_RADIUS / (abs(v.per_uv) * dist), float2(0.10, 0.17));
    if (reach.x < 2.0 * px.x) return 1.0;
    uint2 q2 = uint2(pix) & 1u; float a0 = 0.25 * float(q2.x ^ q2.y ? 2u - q2.y : 3u * q2.y) + 0.06, j = 0.5, vis = 0.0;
    for (int i = 0; i < NXR_CL_DIRS; i++) {
        float a = (float(i) + a0) * (M_PI_F / float(NXR_CL_DIRS)); float2 dir = float2(cos(a), sin(a));
        float3 dv = normalize(float3(dir * sign(v.per_uv), 0.0)), ax = normalize(cross(dv, e)), pn = n - ax * dot(n, ax);
        float3 od = dv - e * dot(dv, e); float len = length(pn), g = sign(dot(od, pn)) * acos(clamp(dot(pn, e) / max(len, 1e-4), -1.0, 1.0));
        float2 h = float2(cos(g - M_PI_F / 2.0), cos(g + M_PI_F / 2.0));   // start at the surface's own plane
        for (int k = 0; k < 4; k++) {
            float s = (float(k) + 0.25 + 0.75 * j) / 4.0; float2 o = dir * reach * s * s + dir * px;
            for (int q = 0; q < 2; q++) {
                float3 w = nxr_cl_pos(t, v, v.uv + (q ? -o : o)) - p; float m = length(w);
                float c = dot(w, e) / max(m, 1e-4), f = saturate(1.25 - 1.25 * m / NXR_CL_RADIUS);
                if (q) h.x = max(h.x, mix(h.x, c, f)); else h.y = max(h.y, mix(h.y, c, f));
            }
        }
        float2 b = float2(-acos(clamp(h.x, -1.0, 1.0)), acos(clamp(h.y, -1.0, 1.0)));
        b = g + clamp(b - g, -M_PI_F / 2.0, M_PI_F / 2.0);
        vis += len * 0.25 * dot(-cos(2.0 * b - g) + cos(g) + 2.0 * b * sin(g), float2(1.0));
    }
    vis = saturate(vis / float(NXR_CL_DIRS));
    float sum = vis, w = 1.0;
    for (ushort k = 1; k < 4; k++) {                                            // the other three pixels of the block, if they lie on the same thing
        float vk = quad_shuffle_xor(vis, k), zk = quad_shuffle_xor(dist, k), f = saturate(1.5 - abs(zk - dist) / (0.012 * dist + 0.02));
        sum += vk * f; w += f;
    }
    vis = max(NXR_CL_FLOOR, pow(sum / w, NXR_CL_POWER));
    return mix(vis, 1.0, smoothstep(0.6, 1.0, dist / NXR_CL_FAR));
}
static inline float3 nxr_cl_shade(float3 lit, float vis)
{
#ifdef NXR_CL_SHOW
    return float3(vis);
#else
    float3 hue = lit / max(max(lit.x, max(lit.y, lit.z)), 1e-4);                 // the brighter a channel is in the surface's own colour, the less it darkens
    return lit * mix(float3(vis), pow(float3(vis), 1.5 - hue), NXR_CL_TINT);
#endif
}
