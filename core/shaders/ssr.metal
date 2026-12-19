// NXRemaster module: screen-space reflections (linear ray march + binary refinement).
//
// Engine-agnostic lighting/composite module: reflects a view-space ray about a view-space
// surface normal, marches in screen space using the scene depth buffer (texture(1)), rejects
// behind-surface hits past NXR_SSR_THICKNESS, refines the crossing with binary search, and
// fades smoothly by screen borders, roughness, and Schlick Fresnel.
//
// Contract:
//   - View space is right-handed with camera looking down -Z (view_pos.z < 0 in front of eye).
//   - `proj_xy` = (proj[0][0], proj[1][1]) focal lengths for projecting view_pos to NDC.
//   - `depth_to_vz(d)` converts NDC depth to positive view-space distance (reversed-Z default).
//   - Returns float4(reflection_rgb, alpha) with alpha in [0, 1]; NaN/Inf-safe.
#ifndef NXR_SSR_STEPS
#define NXR_SSR_STEPS 24
#endif
#ifndef NXR_SSR_REFINE
#define NXR_SSR_REFINE 4
#endif
#ifndef NXR_SSR_MAX_DIST
#define NXR_SSR_MAX_DIST 18.0
#endif
#ifndef NXR_SSR_THICKNESS
#define NXR_SSR_THICKNESS 0.65
#endif
#ifndef NXR_SSR_MAX_ROUGH
#define NXR_SSR_MAX_ROUGH 0.55
#endif
#ifndef NXR_SSR_EDGE_FADE
#define NXR_SSR_EDGE_FADE 0.12
#endif

constexpr sampler nxr_ssr_lin(coord::normalized, address::clamp_to_edge, filter::linear, mip_filter::none);
constexpr sampler nxr_ssr_pt(coord::normalized, address::clamp_to_edge, filter::nearest, mip_filter::none);

static inline float nxr_ssr_linear_z(float d, float z_near, float z_far)
{
#ifdef NXR_SSR_FORWARD_Z
    // Forward depth [0..1] (near=0, far=1)
    return (z_near * z_far) / max(z_far - d * (z_far - z_near), 1e-5);
#else
    // Reversed depth [1..0] (near=1, far=0)
    return (z_near * z_far) / max(z_near + d * (z_far - z_near), 1e-5);
#endif
}

static inline float2 nxr_ssr_project(float3 view_pos, float2 proj_xy)
{
    float inv_z = 1.0 / max(-view_pos.z, 1e-4);
    float2 ndc = view_pos.xy * proj_xy * inv_z;
    return float2(ndc.x * 0.5 + 0.5, 0.5 - ndc.y * 0.5);
}

static inline float4 nxr_ssr(
    texture2d<float> scene,
    depth2d<float> depth,
    float3 view_pos,
    float3 view_normal,
    float roughness,
    float2 proj_xy,
    float z_near,
    float z_far,
    float f0 = 0.04,
    float intensity = 1.0)
{
    if (scene.get_width() <= 1 || depth.get_width() <= 1 || intensity <= 0.0 || roughness >= NXR_SSR_MAX_ROUGH) {
        return float4(0.0);
    }
    float3 N = normalize(view_normal);
    float3 V = normalize(-view_pos);
    float NoV = saturate(dot(N, V));
    float3 R = reflect(-V, N);
    // Skip rays heading straight back behind the camera plane where screen march cannot project.
    if (R.z >= 0.0 && (-view_pos.z) < z_near * 2.0) {
        return float4(0.0);
    }

    float step_len = NXR_SSR_MAX_DIST / float(NXR_SSR_STEPS);
    float3 prev_p = view_pos + N * 0.04;
    bool hit = false;
    float3 hit_p = prev_p;
    float2 hit_uv = float2(0.0);

    for (int i = 1; i <= NXR_SSR_STEPS; ++i) {
        float3 p = view_pos + N * 0.04 + R * (step_len * float(i));
        if (-p.z <= z_near || -p.z >= z_far) {
            break;
        }
        float2 uv = nxr_ssr_project(p, proj_xy);
        if (uv.x < 0.0 || uv.x > 1.0 || uv.y < 0.0 || uv.y > 1.0) {
            break;
        }
        float scene_z = nxr_ssr_linear_z(depth.sample(nxr_ssr_pt, uv), z_near, z_far);
        float ray_z = -p.z;
        float diff = ray_z - scene_z;
        if (diff > 0.0 && diff < NXR_SSR_THICKNESS + step_len * 0.5) {
            // Binary refinement between prev_p (in front) and p (behind).
            float3 lo = prev_p, hi = p;
            for (int r = 0; r < NXR_SSR_REFINE; ++r) {
                float3 mid = 0.5 * (lo + hi);
                float2 muv = nxr_ssr_project(mid, proj_xy);
                float mz = nxr_ssr_linear_z(depth.sample(nxr_ssr_pt, clamp(muv, float2(0.0), float2(1.0))), z_near, z_far);
                if ((-mid.z) > mz) {
                    hi = mid;
                } else {
                    lo = mid;
                }
            }
            hit_p = 0.5 * (lo + hi);
            hit_uv = nxr_ssr_project(hit_p, proj_xy);
            hit = true;
            break;
        }
        prev_p = p;
    }

    if (!hit || hit_uv.x < 0.0 || hit_uv.x > 1.0 || hit_uv.y < 0.0 || hit_uv.y > 1.0) {
        return float4(0.0);
    }

    float border_x = smoothstep(0.0, NXR_SSR_EDGE_FADE, min(hit_uv.x, 1.0 - hit_uv.x));
    float border_y = smoothstep(0.0, NXR_SSR_EDGE_FADE, min(hit_uv.y, 1.0 - hit_uv.y));
    float edge_fade = border_x * border_y;
    float rough_fade = saturate(1.0 - roughness / NXR_SSR_MAX_ROUGH);
    rough_fade = rough_fade * rough_fade;
    float dist_fade = saturate(1.0 - length(hit_p - view_pos) / NXR_SSR_MAX_DIST);
    float fresnel = f0 + (1.0 - f0) * pow(1.0 - NoV, 5.0);

    float alpha = saturate(edge_fade * rough_fade * dist_fade * fresnel * intensity);
    float3 rgb = max(scene.sample(nxr_ssr_lin, hit_uv).rgb, float3(0.0));
    float4 out = float4(rgb, alpha);
    return select(out, float4(0.0), isnan(out) || isinf(out));
}
