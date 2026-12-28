// nxr clear_tone: depth in the shadows and clean colour, right after a game's own tone curve (linear light, 0 to 1)
#ifndef NXR_CT_BLACK
#define NXR_CT_BLACK 0.08      // grey veil taken off the dark parts
#endif
#ifndef NXR_CT_CONTRAST
#define NXR_CT_CONTRAST 0.45   // 0 the game's curve, 1 a full S curve
#endif
#ifndef NXR_CT_COLOUR
#define NXR_CT_COLOUR 0.22     // more colour where there is little; strong colours stay as they are, dark places too
#endif
#ifndef NXR_CT_WARM
#define NXR_CT_WARM 0.02       // warm lights and cool shadows
#endif
#ifndef NXR_CT_ROOM
#define NXR_CT_ROOM 0.96       // how much of the game's own distance to white bright parts keep: clouds and bright skies stay drawn
#endif
#ifndef NXR_CT_DARK
#define NXR_CT_DARK float2(0.42, 0.60)    // meter readings of a dark place (no grade) and of daylight (all of it)
#endif
// How bright the picture is, from 16 fixed places of the scene, each held down so that one lamp is not a day. The four
// pixels of a 2x2 block read four each and share them: all 16 in every pixel cost 0.7 ms at 1440p on an M2 Pro.
static inline float nxr_ct_meter(texture2d<float> scene)
{
    constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::linear);
    uint mine = quad_prefix_exclusive_sum(1u);
    float sum = 0.0;
    for (uint i = 0; i < 4; ++i)
    {
        uint n = i * 4 + mine;
        float3 b = scene.sample(s, (float2(n % 4, n / 4) + 0.5) * 0.25, level(0.0)).xyz;
        float y = max(dot(b, float3(0.2126, 0.7152, 0.0722)), 0.0);
        sum += sqrt(y / (y + 0.4));
    }
    return quad_sum(sum) / (4.0 * quad_sum(1.0));
}
static inline float3 nxr_clear_tone(float3 lin, float meter)
{
    float day = smoothstep(NXR_CT_DARK.x, NXR_CT_DARK.y, meter);
    float3 c = sqrt(saturate(lin));                                    // about how bright it looks
    float y = max(dot(c, float3(0.2126, 0.7152, 0.0722)), 1e-4);
    float x = y - day * NXR_CT_BLACK * (1.0 - y) * (1.0 - y) * y * y / (y * y + 0.03);   // hardly moves what is nearly black: caves and nights keep their detail
    float s = x * x * (3.0 - 2.0 * x);
    float to = x + (s - x) * day * NXR_CT_CONTRAST * smoothstep(0.0, 0.3, x);
    c *= to / y;
    float sat = max3(c.x, c.y, c.z) - min3(c.x, c.y, c.z);
    c = to + (c - to) * (1.0 + day * NXR_CT_COLOUR * (1.0 - saturate(sat * 1.6)));
    c *= 1.0 + day * NXR_CT_WARM * float3(1.0, 0.2, -1.0) * (2.0 * to - 0.9);
    // The curve and the colour push bright parts up, and what passes 1 loses its drawing: the brightest channel comes no nearer to white than the game had it
    float top = max3(c.x, c.y, c.z), game = sqrt(saturate(max3(lin.x, lin.y, lin.z))), most = 1.0 - NXR_CT_ROOM * (1.0 - game);
    c *= min(1.0, max(most, 1e-4) / max(top, 1e-4));
    c = saturate(c);
#ifdef NXR_CT_SHOW
    return meter * meter;
#endif
    return c * c;
}
