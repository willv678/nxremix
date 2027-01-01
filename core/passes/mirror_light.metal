// nxr mirror_light: in the rain the ground gets wet: darker and richer, with puddles that show the lamps, walls and sky around them. In any weather smooth floors and
// metal reflect the scene. From the finished light pass, before haze. An added pass (docs/added_passes.md).
// Half size, one look a pixel along the reflected ray through the picture of distances. What the ray does not find on the screen keeps the game's own shine.
#include <metal_stdlib>
using namespace metal;
#ifndef NXR_ML_STRENGTH
#define NXR_ML_STRENGTH 1.0    // how much of what a real surface would reflect
#endif
#ifndef NXR_ML_SMOOTH0
#define NXR_ML_SMOOTH0 0.25    // from this smoothness (0 to 1, the normals' fourth channel) on a surface reflects
#endif
#ifndef NXR_ML_SMOOTH1
#define NXR_ML_SMOOTH1 0.75    // and from this one it does fully
#endif
#ifndef NXR_ML_STONE
#define NXR_ML_STONE 0.06      // what anything but metal reflects seen straight on
#endif
#ifndef NXR_ML_REACH
#define NXR_ML_REACH 40.0      // how far a ray goes, in metres
#endif
#ifndef NXR_ML_STEPS
#define NXR_ML_STEPS 14
#endif
#ifndef NXR_ML_FAR
#define NXR_ML_FAR 90.0        // no reflections beyond this distance
#endif
#ifndef NXR_ML_MOST
#define NXR_ML_MOST 6.0        // the brightest thing a surface shows, in the scene's numbers
#endif
#ifndef NXR_ML_SHOW
#define NXR_ML_SHOW 0          // for tuning: 1 what is reflected, 2 how smooth surfaces are, 3 the game's own gloss and metal, 4 where surfaces face (up green), 5 on and off by turns, a mark in the corner while on
#endif
#ifndef NXR_ML_GLOSS
#define NXR_ML_GLOSS 1.0       // 0 when the normals' alpha is not how smooth a surface is
#endif
#ifndef NXR_ML_METAL
#define NXR_ML_METAL 1.0       // 0 when the colour's alpha is not the game's metal (look with NXR_ML_SHOW 3)
#endif
#ifndef NXR_ML_WET
#define NXR_ML_WET 1.0         // how wet rain makes the ground, 0 for not at all
#endif
#ifndef NXR_ML_PUDDLES
#define NXR_ML_PUDDLES 0.45    // the share of flat ground under puddles in full rain
#endif
#ifndef NXR_ML_WATER
#define NXR_ML_WATER 0.28     // what a puddle reflects seen straight on. Real water has 0.02 and the eye makes up for it
#endif
#ifndef NXR_ML_DARK
#define NXR_ML_DARK 1.0       // how far wet ground turns to its darker, richer colour
#endif
// Where the game keeps the weather and the camera's turn (rows of four numbers); these are Tears of the Kingdom's
#ifndef NXR_WEATHER_WET
#define NXR_WEATHER_WET 1      // in the block `weather`: w how wet the world is, x 1 where no rain falls: on dry days and under a roof
#endif
#ifndef NXR_CAM_TO_WORLD
#define NXR_CAM_TO_WORLD 11    // three rows from the view to the world, the camera's place in w
#endif
#ifndef NXR_SUN_HAZE
#define NXR_SUN_HAZE 26        // the haze's colour in the block `sun`: what a puddle shows where the screen has no answer
#endif
#ifndef NXR_ML_BEYOND
#define NXR_ML_BEYOND 0.6      // how much of what stands beyond the ray's reach a puddle shows, 0 for only the haze's colour
#endif
#ifndef NXR_ML_RINGS
#define NXR_ML_RINGS 1.0       // the rings raindrops make in puddles, 0 for none. They need the host's clock: with an older host puddles lie still
#endif
#ifndef NXR_ML_SKY
#define NXR_ML_SKY 0.6         // how bright the sky is in a puddle, against the haze: all of it looks like milk
#endif
#ifndef NXR_ML_RAIN
#define NXR_ML_RAIN -1.0       // for tuning, with NXR_ML_SHOW 5 (on and off in turn) or 6 (always on): this wet whatever the weather, to look at dry places
#endif
#ifndef NXR_ML_ASLANT
#define NXR_ML_ASLANT 0.01     // how far off a weight may be when one filtered look stands for four, 0 to always read the four
#endif
#ifndef NXR_CAM_RANGE
#define NXR_CAM_RANGE 14       // the camera's rows, as in soft_light.metal
#endif
#ifndef NXR_CAM_VIEW
#define NXR_CAM_VIEW 17
#endif
#ifndef NXR_UNIT
#define NXR_UNIT 1.0
#endif
struct nst_params { float4 out_size, in_size; uint frame, prev_ok; float time; uint pad; };
struct ml_cam { float4 r[64]; };
constexpr sampler ml_near(coord::normalized, address::clamp_to_edge, filter::nearest);
constexpr sampler ml_lin(coord::normalized, address::clamp_to_edge, filter::linear);
static inline float ml_dist(float d, constant ml_cam& c) { return (d * (c.r[NXR_CAM_RANGE].y - c.r[NXR_CAM_RANGE].x) + c.r[NXR_CAM_RANGE].x) * float(NXR_UNIT); }
static inline float3 ml_pos(float2 uv, float dist, constant ml_cam& c) { float2 v = abs(c.r[NXR_CAM_VIEW].xy); return float3((uv * 2.0 - 1.0) * float2(v.x, -v.y), -1.0) * dist; }
static inline float2 ml_uv(float3 P, constant ml_cam& c) { float2 v = abs(c.r[NXR_CAM_VIEW].xy); return P.xy / (-P.z) / float2(v.x, -v.y) * 0.5 + 0.5; }
#ifndef NXR_NORMALS
#define NXR_NORMALS 0          // 0: the size of x and y, their signs in the third channel's lowest bits. 3: plain, 2 * rgb - 1
#endif
static inline float3 ml_normal(float4 g)
{
#if NXR_NORMALS == 3
    return normalize(g.xyz * 2.0 - 1.0 + float3(0.0, 0.0, 1e-5));
#endif
    uint b = uint(g.z * 255.0 + 0.5); float l = saturate(dot(g.xy, g.xy)); float2 e = g.xy * (2.0 * sqrt(1.0 - l));
    return normalize(float3(b & 2u ? e.x : -e.x, b & 1u ? e.y : -e.y, 1.0 - 2.0 * l) + float3(0.0, 0.0, 1e-5));
}
// The small picture the smoothing and the last step look at: the normal folded into x and y, the distance in z, the game's gloss in w
static inline float2 ml_fold(float3 n) { n /= abs(n.x) + abs(n.y) + abs(n.z); return n.z >= 0.0 ? n.xy : (1.0 - abs(n.yx)) * select(float2(-1.0), float2(1.0), n.xy >= 0.0); }
static inline float3 ml_open(float2 e) { float3 n = float3(e, 1.0 - abs(e.x) - abs(e.y)); float t = saturate(-n.z); n.xy += select(float2(t), float2(-t), n.xy >= 0.0); return normalize(n); }
static inline float ml_shine(float s) { return smoothstep(float(NXR_ML_SMOOTH0), float(NXR_ML_SMOOTH1), s); }

// One surface: which way it faces (in the view), how smooth it is, how much water lies on it (film) and in it (pool)
struct ml_face { float3 n; float smooth, film, pool, tilt; };
static inline float ml_hash(float2 p) { float3 q = fract(float3(p.xyx) * 0.1031); q += dot(q, q.yzx + 33.33); return fract((q.x + q.y) * q.z); }
static inline float ml_noise(float2 p) { float2 i = floor(p), f = p - i; f = f * f * (3.0 - 2.0 * f); return mix(mix(ml_hash(i), ml_hash(i + float2(1, 0)), f.x), mix(ml_hash(i + float2(0, 1)), ml_hash(i + 1.0), f.x), f.y); }
// The slope of the water where drops fall: a drop now and then in every cell of two grids, its ring growing and dying inside the cell. w in metres
static inline float2 ml_rings(float2 w, float time)
{
    float2 sum = 0.0;
    for (int k = 0; k < 2; k++) {
        float2 g = w * (k ? 3.0 : 4.2) + float(k) * 17.37, i = floor(g); float beat = time * (k ? 1.25 : 1.6) + ml_hash(i + 5.1) * 7.0, n = fmod(floor(beat), 61.0), age = fract(beat);
        if (ml_hash(i + n * 1.37) > 0.75) continue;
        float2 o = g - i - 0.5 - (float2(ml_hash(i + n * 2.11 + 3.0), ml_hash(i + n * 3.17 + 9.0)) - 0.5) * 0.3; float d = length(o), x = (d - age * 0.33) / 0.04, y = x + 3.0;
        sum += o / max(d, 1e-3) * (x * exp(-x * x) + 0.6 * y * exp(-y * y) * step(0.1, age)) * (1.0 - age) * (1.0 - age);
    }
    return sum;
}
static inline float ml_wetness(constant ml_cam& weather) {
    if (NXR_ML_SHOW >= 5 && float(NXR_ML_RAIN) >= 0.0) return float(NXR_ML_RAIN);
    float4 w = weather.r[NXR_WEATHER_WET]; return saturate(w.w * 1.3) * saturate(1.0 - w.x) * float(NXR_ML_WET); }
// Nothing to do at all: dry, in a game that does not say what is smooth
// The same for the host, which then leaves out every step (core/added_passes.py `idle`): not wet, or inside. Change it with ml_wetness
// idle with NXR_ML_GLOSS 0, NXR_ML_METAL 0: weather[NXR_WEATHER_WET].w <= 0
// idle with NXR_ML_GLOSS 0, NXR_ML_METAL 0: 1 <= weather[NXR_WEATHER_WET].x
static inline bool ml_idle(constant ml_cam& weather) { return float(NXR_ML_GLOSS) == 0.0 && float(NXR_ML_METAL) == 0.0 && ml_wetness(weather) <= 0.0; }
static inline ml_face ml_surface(texture2d<float> depth, float2 uv, float2 px, float dist, float4 g, float wet, float time, constant ml_cam& c)
{
    ml_face s = {ml_normal(g), saturate(g.w * float(NXR_ML_GLOSS)), 0.0, 0.0, 0.0}; if (wet <= 0.0) return s;
    constant float4* m = c.r + NXR_CAM_TO_WORLD; float3 up = float3(m[1].xyz); float rise = dot(up, s.n);   // the world's up as the view sees it
    if (rise < 0.2) return s;
    // Grass and leaves are a mess of distances, ground and planks are not. On a plane 1 / distance is a straight line on the screen
    float bend = 0.0, calm = 0.0; float3 D[2];
    for (int k = 0; k < 2; k++) {
        float2 o = k ? float2(0.0, 2.5 * px.y) : float2(2.5 * px.x, 0.0); float a = ml_dist(depth.sample(ml_near, uv - o).x, c), b = ml_dist(depth.sample(ml_near, uv + o).x, c);
        bend = max(bend, abs(dist / a + dist / b - 2.0)); D[k] = ml_pos(uv + o, b, c) - ml_pos(uv - o, a, c);
    }
    // A blade of grass is lit as if it faced up, and stands upright: water lies only where the shape itself is level
    float level = abs(dot(up, normalize(cross(D[0], D[1]) + float3(0.0, 0.0, 1e-9))));
    if (bend < 0.03 && level > 0.70) {   // one blade is flat, a field of them is not: look wide too, unless it is settled that no water lies here
        // Grass is uneven whichever way one looks, the floor beside a person only across their outline: the calmer of the two ways counts.
        // With the worse one, floors were dry in the shape of whoever stood on them, a pale ghost to each side
        for (int k = 0; k < 2; k++) {
            float far = k ? 24.0 : 9.0; float2 way;
            for (int w = 0; w < 2; w++) { float2 o = w ? float2(0.0, far * px.y) : float2(far * px.x, 0.0); way[w] = abs(dist / ml_dist(depth.sample(ml_near, uv - o).x, c) + dist / ml_dist(depth.sample(ml_near, uv + o).x, c) - 2.0); }
            float less = min(way.x, way.y), more = max(way.x, way.y);   // a small unevenness across still counts: blades laid flat by the wind. A person is a large one
            bend = max(bend, (k ? 0.35 : 0.6) * (more < 0.30 ? max(less, 0.5 * more) : less));
        }
        calm = smoothstep(0.03, 0.008, bend) * smoothstep(0.70, 0.90, level);
    }
    s.film = wet * smoothstep(0.2, 0.75, rise) * mix(0.55, 1.0, calm); s.pool = wet * smoothstep(0.90, 0.975, rise) * calm; s.smooth = max(s.smooth, s.film * 0.62);
    if (s.pool <= 0.0) return s;
    float3 P = ml_pos(uv, dist, c); float2 w = float2(dot(m[0], float4(P, 1.0)), dot(m[2], float4(P, 1.0)));
    float lie = ml_noise(w * 0.55) * 0.65 + ml_noise(w * 1.7 + 7.3) * 0.25 + ml_noise(w * 6.1 + 3.1) * 0.10;
    s.pool *= smoothstep(1.0 - float(NXR_ML_PUDDLES), 1.0 - float(NXR_ML_PUDDLES) + 0.10, lie * 1.25 - 0.12); if (s.pool <= 0.0) return s;
    s.n = normalize(mix(s.n, up, s.pool * 0.94)); s.smooth = mix(s.smooth, 0.97, s.pool);
    float rings = float(NXR_ML_RINGS) * s.pool * smoothstep(0.3, 0.6, wet) * smoothstep(12.0, 5.0, dist);   // they end with the rain, and before they are finer than the picture
    if (rings > 0.01 && time > 0.0) { float2 r = ml_rings(w, time) * rings; float3 t = m[0].xyz * r.x + m[2].xyz * r.y; s.tilt = dot(t, -normalize(P)); s.n = normalize(s.n + 1.1 * t); }
    return s;
}

kernel void ml_small(texture2d<float, access::write> out [[texture(0)]], texture2d<float> depth [[texture(1)]], texture2d<float> normals [[texture(2)]],
                     constant nst_params& p [[buffer(0)]], constant ml_cam& c [[buffer(1)]], constant ml_cam& weather [[buffer(2)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy)) || ml_idle(weather)) return;   // idle: nothing looks at it
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; float4 g = normals.sample(ml_near, uv);
    out.write(float4(ml_fold(ml_normal(g)), min(ml_dist(depth.sample(ml_near, uv).x, c), 60000.0), g.w), q);
}
// Colour of what the ray meets, and how sure it is
kernel void ml_trace(texture2d<float, access::write> out [[texture(0)]], texture2d<float> scene [[texture(1)]], texture2d<float> depth [[texture(2)]], texture2d<float> normals [[texture(3)]],
                     constant nst_params& p [[buffer(0)]], constant ml_cam& c [[buffer(1)]], constant ml_cam& weather [[buffer(2)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy)) || ml_idle(weather)) return;   // idle: ml_add does not look either
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; float d = depth.sample(ml_near, uv).x, dist = ml_dist(d, c); float4 g = normals.sample(ml_near, uv);
    out.write(float4(0.0), q);
    if (d >= 0.995 || dist > float(NXR_ML_FAR)) return;
    ml_face f = ml_surface(depth, uv, p.in_size.zw, dist, g, ml_wetness(weather), p.time, c); if (ml_shine(f.smooth) <= 0.0 || (dist > 25.0 && f.pool < 0.02 && ml_shine(g.w * float(NXR_ML_GLOSS)) <= 0.0)) return;   // far off, ground that is only damp shows nothing worth a ray
    const uint bayer[16] = {0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5}; uint k = bayer[(q.y & 3u) * 4u + (q.x & 3u)];
    float j = (float(k) + 0.5) / 16.0, turn = float(k) * 2.399963, rough = (1.0 - f.smooth) * 0.22;
    float3 P = ml_pos(uv, dist, c), V = normalize(P), n = f.n, side = normalize(cross(n, abs(n.y) < 0.9 ? float3(0, 1, 0) : float3(1, 0, 0)));
    n = normalize(n + (side * cos(turn) + cross(n, side) * sin(turn)) * (sqrt(j) * rough));   // a rough surface scatters: each of 16 neighbours looks a little elsewhere
    float3 R = reflect(V, n); if (dot(R, f.n) <= 0.0 || R.z > 0.75) return;                   // rays that come back at the camera find nothing on the screen
    P += f.n * (0.01 + 0.003 * dist);
    float t0 = 0.0, hit = 0.0; float2 at = 0.0;
    for (int i = 0; i < NXR_ML_STEPS; i++) {
        float s = (float(i) + 0.35 + 0.65 * j) / float(NXR_ML_STEPS), t = s * s * mix(1.0, s, f.pool) * float(NXR_ML_REACH);   // water is a sharp mirror: small steps first, for the grass at its edge
         float3 Q = P + R * t; if (Q.z > -0.05) break;
        float2 u = ml_uv(Q, c); if (any(u != saturate(u))) break;
        float z = ml_dist(depth.sample(ml_near, u).x, c), behind = -Q.z - z;
        if (behind > 0.0) {
            float lo = t0, hi = t; for (int b = 0; b < 5; b++) { float m = (lo + hi) * 0.5; float3 M = P + R * m; if (-M.z > ml_dist(depth.sample(ml_near, ml_uv(M, c)).x, c)) hi = m; else lo = m; }
            float3 H = P + R * hi; at = ml_uv(H, c); float over = -H.z - ml_dist(depth.sample(ml_near, at).x, c);
            if (over < 0.12 + 0.03 * -H.z + 0.25 * (hi - lo)) { t0 = hi; hit = 1.0; break; }   // else it passed behind something: go on
        }
        t0 = t;
    }
    if (hit == 0.0) {                                                                           // nothing within reach: what stands far off that way, a cliff or a hill
        if (float(NXR_ML_BEYOND) <= 0.0 || f.pool < 0.05 || R.z > -0.08) return;
        float2 u = ml_uv(P + R * 400.0, c), in = clamp(u, 0.02, 0.98); float out_by = length(u - in), sum = 0.0; float3 far = 0.0;
        for (int i = 0; i < 6; i++) {                                                           // a wide, soft look: the place is a guess
            float a = turn + float(i) * 2.399963; float2 at2 = clamp(in + float2(cos(a) * p.out_size.w / p.out_size.z * 1.0, sin(a)) * (0.012 + 0.012 * float(i)) * float2(p.out_size.z / p.out_size.w, 1.0), 0.01, 0.99);
            float raw = depth.sample(ml_near, at2).x, z = ml_dist(raw, c); if (raw >= 0.995 || z < dist + 6.0) continue; far += min(scene.sample(ml_lin, at2, level(0)).xyz, float(NXR_ML_MOST)); sum += 1.0;
        }
        float sure = sum / 6.0 * exp(-3.0 * out_by) * float(NXR_ML_BEYOND) * smoothstep(1.0, 0.7, dist / float(NXR_ML_FAR)); if (sum > 0.0) out.write(float4(far / sum * sure, sure), q);
        return;
    }
    if (dot(ml_normal(normals.sample(ml_near, at)), R) > 0.15) return;                          // the back of a thing, which is not on the screen
    float2 e = smoothstep(0.0, 0.12, at) * smoothstep(0.0, 0.12, 1.0 - at); hit *= e.x * e.y * smoothstep(1.0, 0.6, t0 / float(NXR_ML_REACH)) * smoothstep(0.75, 0.35, R.z) * smoothstep(1.0, 0.7, dist / float(NXR_ML_FAR));
    out.write(float4(min(scene.sample(ml_lin, at, level(0)).xyz, float(NXR_ML_MOST)) * hit, hit), q);
}
// The 16 looks of a neighbourhood put together, on the same surface
kernel void ml_smooth(texture2d<float, access::write> out [[texture(0)]], texture2d<float, access::read> in [[texture(1)]], texture2d<float, access::read> small [[texture(2)]],
                      constant nst_params& p [[buffer(0)]], constant ml_cam& weather [[buffer(1)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy)) || ml_idle(weather)) return;   // idle: ml_add does not look either
    float4 g = small.read(q); float m = g.z; float3 n = ml_open(g.xy);
    if (m > float(NXR_ML_FAR) || (ml_shine(g.w * float(NXR_ML_GLOSS)) <= 0.0 && ml_wetness(weather) <= 0.0)) { out.write(float4(0.0), q); return; }
    float4 sum = 0.0; float all = 0.0; int2 e = int2(p.out_size.xy) - 1;
    for (int y = -2; y < 2; y++) for (int x = -2; x < 2; x++) {
        int2 r = clamp(int2(q) + int2(x, y), int2(0), e); float4 s = small.read(uint2(r)), v = in.read(uint2(r));
        float w = saturate(1.5 - abs(s.z - m) / (0.02 * m + 0.05)) * saturate(dot(n, ml_open(s.xy)) * 2.0 - 1.0) / (1.0 + max(v.x, max(v.y, v.z))) + 1e-4;
        sum += v * w; all += w;
    }
    out.write(sum / all, q);
}
fragment float4 ml_add(float4 pos [[position]], float4 now [[color(0)]], texture2d<float> mirror [[texture(0)]], texture2d<float> small [[texture(1)]], texture2d<float> depth [[texture(2)]], texture2d<float> normals [[texture(3)]],
                       texture2d<float> colour [[texture(4)]], constant nst_params& p [[buffer(0)]], constant ml_cam& c [[buffer(1)]], constant ml_cam& weather [[buffer(2)]], constant ml_cam& sun [[buffer(3)]])
{
#if NXR_ML_SHOW == 5
    if ((p.frame & 7u) < 4u) return float4(0.0, 0.0, 0.0, 1.0);
    if (max(pos.x, pos.y) < 24.0) return float4(1.0, 0.0, 1.0, 0.0);
#endif
    if (NXR_ML_SHOW == 0 && ml_idle(weather)) discard_fragment();
    if (NXR_ML_SHOW == 0 && ml_idle(weather)) return float4(0.0, 0.0, 0.0, 1.0);
    float2 uv = pos.xy * p.out_size.zw; float d = depth.sample(ml_near, uv).x, dist = ml_dist(d, c); if (d >= 0.995 || dist > float(NXR_ML_FAR)) return float4(0.0, 0.0, 0.0, 1.0);
    float4 g = normals.sample(ml_near, uv); float wet = ml_wetness(weather) * smoothstep(1.0, 0.6, dist / float(NXR_ML_FAR));
    ml_face s = ml_surface(depth, uv, p.out_size.zw, dist, g, wet, p.time, c); float shine = ml_shine(s.smooth);
#if NXR_ML_SHOW == 3
    return float4(g.w, colour.sample(ml_near, uv).w, 0.0, 0.0) * 0.5;   // what the game says: gloss red, metal green
#endif
#if NXR_ML_SHOW == 4
    { float3 n = ml_normal(g); constant float4* m = c.r + NXR_CAM_TO_WORLD; return float4(saturate(float3(dot(m[0].xyz, n), dot(m[1].xyz, n), dot(m[2].xyz, n))), 0.0) * 0.5; }   // east red, up green, south blue
#endif
#if NXR_ML_SHOW == 2
    return float4(s.smooth, s.pool, s.film, 0.0) * 0.5;
#endif
    if (shine <= 0.0 && s.film <= 0.0) return float4(0.0, 0.0, 0.0, 1.0);
    float4 a = colour.sample(ml_near, uv); float metal = saturate(a.w) * float(NXR_ML_METAL);
    float3 soak = mix(float3(1.0), clamp(sqrt(max(a.xyz, 0.0)), 0.36, 1.0), s.film * float(NXR_ML_DARK) * (1.0 - metal));   // water in a rough surface keeps light inside it
#if NXR_ML_SHOW != 1
    if (shine <= 0.0) return float4(now.xyz * soak, 0.0);   // damp, and too rough to mirror anything
#endif
    // The four small pixels around: distances in one look at the corner between them, their sum in one filtered look, or four where an edge runs aslant (see sl_add in soft_light.metal)
    float2 sz = float2(mirror.get_width(), mirror.get_height()), h = uv * sz - 0.5, b = floor(h), f = h - b, k = 1.0 - f; float4 v;
    float4 w = (float4(k.x * k.y, f.x * k.y, k.x * f.y, f.x * f.y) + 0.002) / (0.02 + abs(small.gather(ml_near, (b + 1.0) / sz, int2(0), component::z).wzxy - dist) / dist); w /= dot(w, 1.0);
    if (abs(w.x * w.w - w.y * w.z) < float(NXR_ML_ASLANT)) v = mirror.sample(ml_lin, (b + 0.5 + float2(w.y + w.w, w.z + w.w)) / sz, level(0));
    else { v = 0.0; for (int i = 0; i < 4; i++) v += mirror.sample(ml_near, (b + float2(i & 1, i >> 1) + 0.5) / sz, level(0)) * w[i]; }
#if NXR_ML_SHOW == 1
    return float4(v.xyz, 0.0);
#endif
    float3 V = -normalize(ml_pos(uv, dist, c)), f0 = mix(float3(NXR_ML_STONE), a.xyz, metal); f0 = mix(max(f0, s.film * 0.10), float3(NXR_ML_WATER), s.pool); float aside = 1.0 - saturate(dot(s.n, V)), graze = aside * aside; graze *= graze * aside;
    float3 F = (f0 + (max(float3(s.smooth), f0) - f0) * graze) * (shine * float(NXR_ML_STRENGTH));
    float water = max(s.film * 0.35, s.pool); float3 seen = v.xyz + (1.0 - v.w) * water * float(NXR_ML_SKY) * max(sun.r[NXR_SUN_HAZE].xyz, 0.0); float sure = v.w + (1.0 - v.w) * water;
    seen *= clamp(1.0 + 7.0 * s.tilt, 0.2, 4.0);   // the side of a ring that leans to the eye catches the light
    return float4(now.xyz * soak * (1.0 - F * sure) + seen * F, 0.0);
}
