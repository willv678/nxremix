// nxr sun_rays: sunlight in the air, between things that stand before the sun, in a light pass that knows the distance and the view ray of its pixel
#ifndef NXR_SR_STRENGTH
#define NXR_SR_STRENGTH 0.45   // share of the sun's light that the air sends on
#endif
#ifndef NXR_SR_AIR
#define NXR_SR_AIR 40.0        // metres of air until most of it is there: Link and the ground at his feet stay clear
#endif
#ifndef NXR_SR_WIDE
#define NXR_SR_WIDE 5.0        // how close to the sun one has to look: higher is closer
#endif
#ifndef NXR_SR_LENGTH
#define NXR_SR_LENGTH 0.45     // the longest a shaft gets, as a share of the picture's height
#endif
#ifndef NXR_SR_CLEAR
#define NXR_SR_CLEAR 0.25      // the share of open sky on the way to the sun where a shaft begins
#endif
#ifndef NXR_SR_STEPS
#define NXR_SR_STEPS 14
#endif
// ray, per_uv: as in corner_light (view x, y at depth 1, and its change over the picture). sun_way: the way sunlight travels, view space
static inline float3 nxr_sr_rays(float3 lit, texture2d<float> t, float2 uv, float2 ray, float2 per_uv, float2 lin, float3 sun_way, float3 sun, float2 pix)
{
    constexpr sampler near(coord::normalized, address::clamp_to_edge, filter::nearest);
    float3 l = -sun_way; float ll = length(l);
    if (!(ll > 0.5) || l.z > -0.05 * ll) return lit;                      // no sun, or behind the camera
    l /= ll;
    float3 look = -normalize(float3(ray, 1.0)); float c = saturate(dot(look, l));
    float phase = pow(c, NXR_SR_WIDE), dist = t.sample(near, uv, level(0.0)).x * lin.x + lin.y;
    float air = 1.0 - exp(-dist / NXR_SR_AIR);
    if (phase * air < 0.004) return lit;
    float2 way = (l.xy / l.z - ray) / per_uv, shape = float2(float(t.get_width()) / float(t.get_height()), 1.0);
    float len = length(way * shape); way *= min(1.0, NXR_SR_LENGTH / max(len, 1e-4));
    uint2 q2 = uint2(pix) & 1u; float j = 0.25 * float(q2.x ^ q2.y ? 2u - q2.y : 3u * q2.y) + 0.25 * fract(52.9829189 * fract(dot(floor(pix * 0.5), float2(0.06711056, 0.00583715)))), open = 0.0, all = 0.0;
    for (int i = 0; i < NXR_SR_STEPS; i++) {
        float s = (float(i) + j) / float(NXR_SR_STEPS); float2 u = uv + way * s;
        if (any(u != saturate(u))) break;                                         // what lies beyond the picture is not known
        float w = 1.0 - 0.7 * s; open += w * dot(step(0.995, t.gather(near, u)), float4(0.25)); all += w;
    }
    float r = open / max(all, 0.35 * float(NXR_SR_STEPS)), sum = r;
    for (ushort k = 1; k < 4; k++) sum += quad_shuffle_xor(r, k);                  // each pixel of a 2x2 block looked at other places
    r = smoothstep(NXR_SR_CLEAR, 1.0, 0.25 * sum);                                // mostly covered: nothing. This is what makes shafts and not a veil
#ifdef NXR_SR_SHOW
    return float3(r * phase * air);
#else
    float3 add = sun * (NXR_SR_STRENGTH * r * phase * air);
    return lit + add * exp(-1.2 * lit);                                           // what is bright already gains little
#endif
}
