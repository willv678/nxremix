// nxr soft_light: light that bounces from one surface to the next, and the shade where little gets in, from the finished light pass. An added pass (docs/added_passes.md).
// Half size, one turning direction a pixel over a 4x4 pattern, a mask of 32 directions filled by what stands around (Therrien et al. 2023, "Screen Space Indirect Lighting with Visibility Bitmask").
#include <metal_stdlib>
using namespace metal;
#ifndef NXR_SL_REACH
#define NXR_SL_REACH 4.0       // how far light and shade reach, in metres
#endif
#ifndef NXR_SL_THICK
#define NXR_SL_THICK 0.35      // how thick things are taken to be, in metres: light gets past a blade of grass
#endif
#ifndef NXR_SL_SHADE
#define NXR_SL_SHADE 1.0       // how strong the shade is: 1 is what the corner really hides, more is allowed. Flat surfaces have none at any strength
#endif
#ifndef NXR_SL_BOUNCE
#define NXR_SL_BOUNCE 5.3      // how strong the bounced light is
#endif
#ifndef NXR_SL_KEEP
#define NXR_SL_KEEP 0          // 1: a surface keeps its own darkness: bounced light is held to a share of the light the surface has already, so a bright neighbour lays no pale veil over dark stone. sl_gather then takes the surface colours as its third texture
#endif
#ifndef NXR_SL_LIFT
#define NXR_SL_LIFT 0.5        // with NXR_SL_KEEP: the most the grey part of bounced light adds, in the light that falls on the surface already
#endif
#ifndef NXR_SL_TINT
#define NXR_SL_TINT 1.0        // the same for its coloured part, what is over grey in it: higher than the other keeps hue and drops the veil
#endif
#ifndef NXR_SL_LAMPS
#define NXR_SL_LAMPS 0         // how many glowing things (lamps, fires, Zonai blue) light what stands around them, 0 to 12: the strongest on the screen. Needs the steps sl_tiles and sl_lamps; sl_gather then takes the lamps as its last texture
#endif
#ifndef NXR_SL_GLOW
#define NXR_SL_GLOW 12.0       // how strong their light is: 1 is what a glowing thing of this size and brightness gives
#endif
#ifndef NXR_SL_GLOW_COOL
#define NXR_SL_GLOW_COOL 8.0   // how much stronger blue and green ones are taken than warm ones: games give lamps and fires a light of their own already, a glowing pattern has none
#endif
#ifndef NXR_SL_GLOW_DARK
#define NXR_SL_GLOW_DARK 0.35  // with NXR_SL_KEEP: a surface with this much light of its own takes half of theirs, a brighter one less. Blue on top of well-lit orange wood would only make it grey
#endif
#ifndef NXR_SL_GLOW_REACH
#define NXR_SL_GLOW_REACH 7.0  // how far it reaches, in metres
#endif
#ifndef NXR_SL_GLOW_FROM
#define NXR_SL_GLOW_FROM 4.0   // a surface glows by itself when it is this many times brighter than its colour: more than the light of a room explains
#endif
#ifndef NXR_SL_GLOW_FROM_OUT
#define NXR_SL_GLOW_FROM_OUT 8.0       // the same outdoors, where the sun does more
#endif
#ifndef NXR_SL_GLOW_OUT
#define NXR_SL_GLOW_OUT 0.4    // how much of it is left outdoors
#endif
#ifndef NXR_SL_GLOW_MOST
#define NXR_SL_GLOW_MOST 0.8   // the most light lamps add to a surface, so that nothing burns out beside one
#endif
#ifndef NXR_SL_DEEP
#define NXR_SL_DEEP 0.0        // with NXR_SL_LAMPS: deeper shade in corners indoors, 0 as outdoors, 1 twice as deep
#endif
#ifndef NXR_SHELTER
#define NXR_SHELTER 0          // 1: a step that asks how enclosed the camera is gets the game's wind block last: row 2 w is the wind in the open (none: a cave, a shrine, no sky), row 1 z what of it is left here (a third in a house, but also under its eaves). 0: the near end is asked, which some games move outdoors too
#endif
#if NXR_SHELTER && NXR_SL_LAMPS
#define SL_WIND , constant sl_cam& wind [[buffer(2)]]
#else
#define SL_WIND
#endif
#ifndef NXR_SL_ROOM
#define NXR_SL_ROOM 14         // the row of the camera block whose x is the near end, in metres: 1 outside, 0.1 in rooms and caves
#endif
#ifndef NXR_SL_FAR
#define NXR_SL_FAR 220.0       // none beyond this distance
#endif
#ifndef NXR_SL_TAPS
#define NXR_SL_TAPS 4          // looks to each side
#endif
#ifndef NXR_SL_WIDE
#define NXR_SL_WIDE 0.14       // the farthest look, as a share of the picture's height
#endif
#ifndef NXR_SL_ASLANT
#define NXR_SL_ASLANT 0.01     // how far off a weight may be when one filtered look stands for four, 0 to always read the four
#endif
#ifndef NXR_SL_SHOW
#define NXR_SL_SHOW 0          // for tuning: 1 the shade, 2 the bounced light, 3 which way surfaces face, 4 distances, 5 on and off by turns, a mark in the corner while on
#endif
#ifndef NXR_SL_SHOWN
#define NXR_SL_SHOWN 1.0       // how bright those are drawn: a game that brightens its picture afterwards turns them white at 1
#endif
// Where the game keeps its camera (rows of four numbers in the watched block); these are Tears of the Kingdom's
#ifndef NXR_CAM_RANGE
#define NXR_CAM_RANGE 14       // x near, y far: what the distances 0 and 1 mean, in metres
#endif
#ifndef NXR_CAM_VIEW
#define NXR_CAM_VIEW 17        // x and y: half the view's width and height at distance 1
#endif
#ifndef NXR_SL_MOST
#define NXR_SL_MOST 4.0        // the brightest a surface counts as a light of its own, in the scene's numbers
#endif
#ifndef NXR_UNIT
#define NXR_UNIT 1.0           // how many metres one of the game's units of length is
#endif
#ifndef NXR_CAM_PROJ
#define NXR_CAM_PROJ -1        // for a game with only a depth buffer: the first row of its projection matrix. NXR_CAM_RANGE and NXR_CAM_VIEW are not used then
#endif
#ifndef NXR_CAM_GL
#define NXR_CAM_GL 0           // 1: that matrix counts depth from -1 to 1, as OpenGL does. Taken for 0 to 1, every distance comes out double
#endif
#ifndef NXR_CAM_ACROSS
#define NXR_CAM_ACROSS 0       // 1: that matrix lies the other way round, its columns are the block's rows (Xenoblade)
#endif
#ifndef NXR_CAM_WORLD
#define NXR_CAM_WORLD 0        // 1: that matrix goes from the world straight to the screen, the view and the projection in one (Three Houses). Everything a pass needs is taken out of it, the turn for NXR_NORMALS 1 and 4 too
#endif
#ifndef NXR_SL_GAMMA
#define NXR_SL_GAMMA 0         // 1: the game's scene is gamma coded and it keeps no surface colours: light and shade scale what is there, in linear light
#endif
#ifndef NXR_SL_DARK
#define NXR_SL_DARK 0.004      // with NXR_SL_GAMMA: a place whose surroundings are darker than this counts as black, not as badly lit
#endif
#ifndef NXR_SL_PALE
#define NXR_SL_PALE 1.0        // with NXR_SL_GAMMA: how much of the grey part of bounced light is kept. Below 1 its hue stays and the pale veil on black clothes and dark stone goes
#endif
#ifndef NXR_NORMALS
#define NXR_NORMALS 0          // 0: Tears of the Kingdom's packed view normals. 3: plain ones, 2 * rgb - 1 (Breath of the Wild). 1: world normals folded into two channels, turned into the view by the rows from NXR_CAM_TURN or by NXR_CAM_WORLD. 4: plain ones in the world, turned the same way. 5: folded into two channels, in the view already (Three Houses). 2: none kept, taken from the depth's slope
#endif
#ifndef NXR_CAM_TURN
#define NXR_CAM_TURN 0
#endif
#if NXR_SL_KEEP
#define SL_COLOUR , texture2d<float> paint [[texture(3)]]
#else
#define SL_COLOUR
#endif
#if NXR_SL_LAMPS
#define SL_LAMPS , texture2d<float, access::read> lamps [[texture(3 + NXR_SL_KEEP)]]
#else
#define SL_LAMPS
#endif
struct nst_params { float4 out_size, in_size; uint frame, prev_ok, pad[2]; };
struct sl_cam { float4 r[64]; };
constexpr sampler sl_near(coord::normalized, address::clamp_to_edge, filter::nearest);
constexpr sampler sl_lin(coord::normalized, address::clamp_to_edge, filter::linear);
#if NXR_CAM_WORLD
// The matrix's rows: across the picture times the zoom, up times the zoom, depth, and forward. Depth is a * distance + b along forward, whatever way it runs
static inline float4 sl_row(constant sl_cam& c, int k) { constant float4* m = c.r + NXR_CAM_PROJ; return NXR_CAM_ACROSS ? float4(m[0][k], m[1][k], m[2][k], m[3][k]) : m[k]; }
static inline float sl_dist(float d, constant sl_cam& c)
{
    float4 z = sl_row(c, 2), w = sl_row(c, 3); float a = dot(z.xyz, w.xyz) / dot(w.xyz, w.xyz), q = (NXR_CAM_GL ? 2.0 * d - 1.0 : d) - a;
    return abs(q) < 1e-7 ? 1e6 : min(abs((z.w - a * w.w) / q), 1e6) * float(NXR_UNIT);
}
static inline bool sl_sky(float d, constant sl_cam& c) { float4 z = sl_row(c, 2), w = sl_row(c, 3); bool turned = (z.w * dot(w.xyz, w.xyz) - dot(z.xyz, w.xyz) * w.w) > 0.0; return turned ? d <= 1e-7 : d >= 1.0 - 1e-7; }     // where nothing was drawn: at the far end
static inline float2 sl_half(constant sl_cam& c) { return 1.0 / float2(length(sl_row(c, 0).xyz), length(sl_row(c, 1).xyz)); }
#elif NXR_CAM_PROJ >= 0
static inline float sl_dist(float d, constant sl_cam& c) { float4 z = c.r[NXR_CAM_PROJ + 2]; if (NXR_CAM_ACROSS) z.w = c.r[NXR_CAM_PROJ + 3].z; float q = (NXR_CAM_GL ? 2.0 * d - 1.0 : d) + z.z; return abs(q) < 1e-7 ? 1e6 : min(abs(z.w / q), 1e6) * float(NXR_UNIT); }
static inline bool sl_sky(float d, constant sl_cam& c) { return sl_dist(d, c) > 20000.0; }
static inline float2 sl_half(constant sl_cam& c) { return 1.0 / float2(c.r[NXR_CAM_PROJ].x, c.r[NXR_CAM_PROJ + 1].y); }
#else
static inline bool sl_sky(float d, constant sl_cam&) { return d >= 0.995; }
static inline float2 sl_half(constant sl_cam& c) { return c.r[NXR_CAM_VIEW].xy; }
static inline float sl_dist(float d, constant sl_cam& c) { return (d * (c.r[NXR_CAM_RANGE].y - c.r[NXR_CAM_RANGE].x) + c.r[NXR_CAM_RANGE].x) * float(NXR_UNIT); }
#endif
static inline float3 sl_pos(float2 uv, float dist, constant sl_cam& c) { float2 v = abs(sl_half(c)); return float3((uv * 2.0 - 1.0) * float2(v.x, -v.y), -1.0) * dist; }
// The small picture all the others look at: the normal folded into x and y, the distance in z
static inline float2 sl_fold(float3 n) { n /= abs(n.x) + abs(n.y) + abs(n.z); return n.z >= 0.0 ? n.xy : (1.0 - abs(n.yx)) * select(float2(-1.0), float2(1.0), n.xy >= 0.0); }
static inline float3 sl_open(float2 e) { float3 n = float3(e, 1.0 - abs(e.x) - abs(e.y)); float t = saturate(-n.z); n.xy += select(float2(t), float2(-t), n.xy >= 0.0); return normalize(n); }
// The game's normal, in view space
#if NXR_NORMALS == 5
static inline float3 sl_normal(float4 g, constant sl_cam&) { return normalize(sl_open(g.xy * 2.0 - 1.0) + float3(0.0, 0.0, 1e-5)); }
#elif NXR_NORMALS == 1 || NXR_NORMALS == 4
static inline float3 sl_normal(float4 g, constant sl_cam& c)
{
    float3 n = NXR_NORMALS == 1 ? sl_open(g.xy * 2.0 - 1.0) : normalize(g.xyz * 2.0 - 1.0 + float3(0.0, 0.0, 1e-5));
#if NXR_CAM_WORLD
    float3 x = normalize(sl_row(c, 0).xyz), z = -normalize(sl_row(c, 3).xyz); return normalize(float3(dot(x, n), dot(cross(z, x), n), dot(z, n)) + float3(0.0, 0.0, 1e-5));
#endif
    constant float4* m = c.r + NXR_CAM_TURN;
    return normalize(float3(dot(m[0].xyz, n), dot(m[1].xyz, n), dot(m[2].xyz, n)) + float3(0.0, 0.0, 1e-5));
}
#elif NXR_NORMALS == 2
// Of the two neighbours each way, the one that goes on straight: across an edge the other side is another surface
static inline float3 sl_slope(texture2d<float> depth, float2 uv, float d, constant sl_cam& c)
{
    float2 px = 1.0 / float2(depth.get_width(), depth.get_height()); float3 P = sl_pos(uv, sl_dist(d, c), c), D[2];
    for (int k = 0; k < 2; k++) {
        float2 s = k ? float2(0.0, px.y) : float2(px.x, 0.0); float a = depth.sample(sl_near, uv - s).x, a2 = depth.sample(sl_near, uv - 2.0 * s).x, b = depth.sample(sl_near, uv + s).x, b2 = depth.sample(sl_near, uv + 2.0 * s).x;
        D[k] = abs(2.0 * a - a2 - d) < abs(2.0 * b - b2 - d) ? P - sl_pos(uv - s, sl_dist(a, c), c) : sl_pos(uv + s, sl_dist(b, c), c) - P;
    }
    float3 n = normalize(cross(D[1], D[0]) + float3(0.0, 0.0, 1e-9)); return dot(n, P) > 0.0 ? -n : n;
}
#else   // the size of x and y, their signs in the third channel's lowest bits
static inline float3 sl_normal(float4 g, constant sl_cam&)
{
#if NXR_NORMALS == 3
    return normalize(g.xyz * 2.0 - 1.0 + float3(0.0, 0.0, 1e-5));
#endif
    uint b = uint(g.z * 255.0 + 0.5); float l = saturate(dot(g.xy, g.xy)); float2 e = g.xy * (2.0 * sqrt(1.0 - l));
    return normalize(float3(b & 2u ? e.x : -e.x, b & 1u ? e.y : -e.y, 1.0 - 2.0 * l) + float3(0.0, 0.0, 1e-5));
}
#endif
#define SL_SKY 24870.0
kernel void sl_small(texture2d<float, access::write> out [[texture(0)]], texture2d<float> depth [[texture(1)]], texture2d<float> normals [[texture(2)]],
                     constant nst_params& p [[buffer(0)]], constant sl_cam& c [[buffer(1)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; float d = depth.sample(sl_near, uv).x;
    #if NXR_NORMALS == 2
    float3 n = sl_slope(depth, (floor(uv * p.in_size.xy) + 0.5) * p.in_size.zw, d, c);
#else
    float3 n = sl_normal(normals.sample(sl_near, uv), c);
#endif
    out.write(float4(sl_fold(n), sl_sky(d, c) ? 60000.0 : sl_dist(d, c), 0.0), q);
}
// The sectors between two directions, 0 and 1 being the surface's own plane on either side. Both ends are held to that before anything is counted: what lies behind the plane covers nothing
static inline uint sl_sectors(float a, float b) { int2 e = int2(rint(saturate(float2(a, b)) * 32.0)); int n = e.y - e.x; return n > 0 ? (0xFFFFFFFFu >> uint(32 - n)) << uint(e.x) : 0u; }
#if NXR_SL_KEEP
// Bounced light, held to what the surface has. The light it has is its picture over its colour; what comes on top of that fades out toward a share of it, the grey part sooner than the coloured one
constant float3 sl_grey = float3(0.2126, 0.7152, 0.0722);
static inline float3 sl_kept(float3 light, float has)
{
    float grey = min(light.x, min(light.y, light.z)); float3 hue = light - grey; float all = dot(light, sl_grey) * float(NXR_SL_BOUNCE) + 1e-5;
    return grey * (float(NXR_SL_LIFT) * has / (float(NXR_SL_LIFT) * has + all)) + hue * (float(NXR_SL_TINT) * has / (float(NXR_SL_TINT) * has + all));
}
#endif
#if NXR_SL_LAMPS
// How enclosed the camera is, 0 outside to 1 in a room, a cave or a shrine: the game brings its near end from 1 m to 0.1 m there, bit by bit
#if !NXR_SHELTER
static inline float sl_room(constant sl_cam& c) { return 1.0 - smoothstep(0.15, 0.5, c.r[NXR_SL_ROOM].x); }
#endif
#if NXR_SHELTER
// 0 in the open to 1 in a room, a cave or a shrine
static inline float sl_shelter(constant sl_cam& w) { float all = w.r[2].w; return 1.0 - smoothstep(0.60, 0.85, all > 0.01 ? w.r[1].z / all : 0.0); }
#endif
#if NXR_SHELTER
#define SL_ROOM_NOW sl_shelter(wind)
#else
#define SL_ROOM_NOW sl_room(c)
#endif
// What glows by itself, in tiles of 16x16 small pixels: the light of a tile, and the distance of what glows in it. Its light is what the surface's own colour cannot explain
kernel void sl_tiles(texture2d<float, access::write> out [[texture(0)]], texture2d<float> small [[texture(1)]], texture2d<float> scene [[texture(2)]], texture2d<float> paint [[texture(3)]],
                     constant nst_params& p [[buffer(0)]], constant sl_cam& c [[buffer(1)]] SL_WIND, uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float from = mix(float(NXR_SL_GLOW_FROM_OUT), float(NXR_SL_GLOW_FROM), SL_ROOM_NOW); float3 sum = 0.0; float far = 0.0, all = 0.0;
    for (int y = 0; y < 12; y++) for (int x = 0; x < 12; x++) {
        float2 u = (float2(q) + (float2(x, y) + 0.5) / 12.0) * p.out_size.zw; if (any(u >= 1.0)) continue;
        u = (floor(u * p.in_size.xy) + 0.5) * p.in_size.zw;                     // where the small distance was taken: beside the sky, a mix of two pixels would glow
        float3 s = min(scene.sample(sl_near, u, level(0)).xyz, 30.0), a = paint.sample(sl_near, u, level(0)).xyz; float most = max(s.x, max(s.y, s.z)), z = small.sample(sl_near, u).z;
        float over = most - from * max(max(a.x, max(a.y, a.z)), 0.04); if (over <= 0.0 || z >= SL_SKY || z > 40.0) continue;
        float2 rim = smoothstep(0.0, 0.05, min(u, 1.0 - u));                    // a lamp that leaves the picture fades out
        s *= mix(1.0, float(NXR_SL_GLOW_COOL), saturate((max(s.y, s.z) - s.x) / most)) * over / most * rim.x * rim.y * min(1.0, 4.0 / most) * saturate(2.0 - z / 20.0); float w = s.x + s.y + s.z; sum += s; far += z * w; all += w;
    }
    out.write(float4(sum / 144.0, all > 0.0 ? far / all : 0.0), q);
}
// The strongest of them, 4x4 tiles taken as one lamp, side by side in the first row: colour times size, then place. The next one after the last is taken off all, so none comes or goes at once
kernel void sl_lamps(texture2d<float, access::write> out [[texture(0)]], texture2d<float, access::read> tiles [[texture(1)]], constant nst_params& p [[buffer(0)]], constant sl_cam& c [[buffer(1)]], uint2 q [[thread_position_in_grid]])
{
    if (q.y > 0 || q.x >= 2 * NXR_SL_LAMPS || q.x >= uint(p.out_size.x)) return;
    float power[NXR_SL_LAMPS + 1]; float3 hue[NXR_SL_LAMPS + 1], place[NXR_SL_LAMPS + 1]; for (int i = 0; i <= NXR_SL_LAMPS; i++) { power[i] = 0.0; hue[i] = 0.0; place[i] = 0.0; }
    uint2 n = uint2(p.in_size.xy); float2 v = abs(sl_half(c)); float size = 4.0 * v.x * v.y * p.in_size.z * p.in_size.w;            // of a tile, one metre away
    for (uint y = 0; y < n.y; y += 4) for (uint x = 0; x < n.x; x += 4) {
        float3 h = 0.0, at = 0.0; float w = 0.0;
        for (uint j = y; j < min(y + 4, n.y); j++) for (uint i = x; i < min(x + 4, n.x); i++) {
            float4 t = tiles.read(uint2(i, j)); t.xyz *= size * t.w * t.w; float k = t.x + t.y + t.z; if (k <= 0.0) continue;
            h += t.xyz; at += sl_pos((float2(i, j) + 0.5) * p.in_size.zw, t.w, c) * k; w += k;
        }
        if (w <= power[NXR_SL_LAMPS]) continue;
        at /= w; int i = NXR_SL_LAMPS; for (; i > 0 && power[i - 1] < w; i--) { power[i] = power[i - 1]; hue[i] = hue[i - 1]; place[i] = place[i - 1]; }
        power[i] = w; hue[i] = h; place[i] = at;
    }
    uint i = q.x / 2; float left = power[i] > 0.0 ? saturate(2.0 - 2.0 * power[NXR_SL_LAMPS] / power[i]) : 0.0;
    out.write(q.x & 1 ? float4(place[i], 0.0) : float4(hue[i] * left, 0.0), q);
}
// Their light on a surface at P that faces n. The strongest one here casts a shadow: a few looks along the way to it
static inline float3 sl_lit(float3 P, float3 n, float j, float room, texture2d<float, access::read> lamps, texture2d<float> small, constant sl_cam& c)
{
    float3 sum = 0.0, best = 0.0, to = 0.0; float top = 0.0;
    for (uint i = 0; i < NXR_SL_LAMPS && 2 * i + 1 < lamps.get_width(); i++) {
        float3 h = lamps.read(uint2(2 * i, 0)).xyz; if (h.x + h.y + h.z <= 0.0) break;
        float3 v = lamps.read(uint2(2 * i + 1, 0)).xyz - P; float d2 = dot(v, v), r = d2 / (float(NXR_SL_GLOW_REACH) * float(NXR_SL_GLOW_REACH)); if (r >= 1.0) continue;
        float f = 1.0 - r * r; h *= f * f * saturate((dot(n, v) / sqrt(d2 + 1e-4) + 0.15) / 1.15) / (M_PI_F * (d2 + 0.12)); float k = h.x + h.y + h.z;
        sum += h; if (k > top) { top = k; best = h; to = v; }
    }
    if (top <= 1e-4) return 0.0;
    float2 half_ = abs(sl_half(c)); float seen = 1.0;
    for (int i = 0; i < 6; i++) {
        float3 a = P + n * 0.03 + to * ((float(i) + j) / 6.0 * 0.85); if (a.z > -0.1) break;
        float2 u = float2(a.x / (-a.z * half_.x), a.y / (a.z * half_.y)) * 0.5 + 0.5; if (any(u != saturate(u))) break;
        float in_front = -a.z - small.sample(sl_near, u).z; if (in_front > 0.04 - 0.015 * a.z && in_front < 0.6) { seen = 0.0; break; }
    }
    sum = max(sum - best * (1.0 - seen), 0.0) * (float(NXR_SL_GLOW) * mix(float(NXR_SL_GLOW_OUT), 1.0, room));
    return sum / (1.0 + max(sum.x, max(sum.y, sum.z)) / float(NXR_SL_GLOW_MOST));
}
#endif

kernel void sl_gather(texture2d<float, access::write> out [[texture(0)]], texture2d<float> scene [[texture(1)]], texture2d<float> small [[texture(2)]] SL_COLOUR SL_LAMPS,
                      constant nst_params& p [[buffer(0)]], constant sl_cam& c [[buffer(1)]] SL_WIND, uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; float4 me = small.read(q); float dist = me.z;
    if (dist > float(NXR_SL_FAR)) { out.write(float4(0.0, 0.0, 0.0, 1.0), q); return; }
    float3 n = sl_open(me.xy), P = sl_pos(uv, dist * 0.998, c), V = normalize(-P);
    const uint bayer[16] = {0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5}; uint k = bayer[(q.y & 3u) * 4u + (q.x & 3u)];
    float turn = (float(k) + 0.5) / 16.0 * M_PI_F, j = fract(float(k) * 0.618034 + 0.37);
    float2 dir = float2(cos(turn), sin(turn)); float shape = p.out_size.x * p.out_size.w;
    float reach = min(float(NXR_SL_REACH) / (2.0 * abs(sl_half(c).y) * dist), float(NXR_SL_WIDE));                       // in picture heights
    float3 S = normalize(float3(dir.x, -dir.y, 0.0)), ax = normalize(cross(S, V)), T = cross(V, ax);   // the slice: seen along V, T to the side
    float3 pn = n - ax * dot(n, ax); float ln = max(length(pn), 1e-3), tilt = sign(dot(pn, T)) * acos(clamp(dot(pn, V) / ln, -1.0, 1.0));
    uint mask = 0; float3 light = 0.0;
    for (int side = -1; side <= 1; side += 2) for (int i = 0; i < NXR_SL_TAPS; i++) {
        float s = (float(i) + j) / float(NXR_SL_TAPS); s = s * s * reach + 1.5 * p.out_size.w;
        float2 u = uv + float(side) * s * dir * float2(1.0 / shape, 1.0); if (any(u != saturate(u))) break;
        uint2 r = min(uint2(u * p.out_size.xy), uint2(p.out_size.xy) - 1u); u = (float2(r) + 0.5) * p.out_size.zw;     // the place that distance belongs to: half a pixel off is a step on ground seen aslant
        float3 there = small.read(r).xyz; if (there.z >= SL_SKY) continue;
        float3 Q = sl_pos(u, there.z, c), v = Q - P; float len = length(v); float fade = saturate(2.0 - 2.0 * len / (1.6 * float(NXR_SL_REACH)));
        if (fade <= 0.0 || dot(n, v) <= 0.05 * len) continue;       // not above the surface's own plane by half a sector: it hides nothing and lights nothing
        float3 b = v - V * (float(NXR_SL_THICK) + 0.02 * dist);
        float a0 = acos(clamp(dot(v, V) / max(len, 1e-4), -1.0, 1.0)), a1 = acos(clamp(dot(b, V) / max(length(b), 1e-4), -1.0, 1.0));
        float2 w = (float(side) * float2(a0, a1) - tilt) / M_PI_F + 0.5; if (side < 0) w = w.yx;
        uint m = sl_sectors(w.x, w.y), fresh = m & ~mask; mask |= m;
        if (fresh) {
            float3 L = v / max(len, 1e-4); float hit = float(popcount(fresh)) / 32.0 * saturate(dot(n, L)) * saturate(dot(sl_open(there.xy), -L) * 2.0);
#if NXR_SL_GAMMA
            if (hit > 0.0) light += min(pow(max(scene.sample(sl_lin, u, level(0)).xyz, 0.0), 2.2), float(NXR_SL_MOST)) * (hit * fade);
#else
            if (hit > 0.0) light += min(scene.sample(sl_lin, u, level(0)).xyz, float(NXR_SL_MOST)) * (hit * fade);
#endif
        }
    }
    float open = 1.0 - float(popcount(mask)) / 32.0, far = smoothstep(0.55, 1.0, dist / float(NXR_SL_FAR));
    light *= 2.0;
#if NXR_SL_KEEP
    float has = dot(min(scene.sample(sl_lin, uv, level(0)).xyz, 65504.0), sl_grey) / max(dot(paint.sample(sl_lin, uv, level(0)).xyz, sl_grey), 0.02); light = sl_kept(light, has);
#endif
#if NXR_SL_LAMPS
    float room = SL_ROOM_NOW; open = pow(open, 1.0 + float(NXR_SL_DEEP) * room);
    float3 lit = sl_lit(P, n, (float(k) + 0.5) / 16.0, room, lamps, small, c) * mix(1.0, open, 0.5);
#if NXR_SL_KEEP
    lit *= float(NXR_SL_GLOW_DARK) / (float(NXR_SL_GLOW_DARK) + has);
#endif
    light += lit / float(NXR_SL_BOUNCE);        // sl_add multiplies it again
#endif
    out.write(float4(light * (1.0 - far), mix(open, 1.0, far)), q);
}
// A 4x4 mean over the pattern, of what lies on the same surface
kernel void sl_smooth(texture2d<float, access::write> out [[texture(0)]], texture2d<float, access::read> in [[texture(1)]], texture2d<float, access::read> small [[texture(2)]],
                      constant nst_params& p [[buffer(0)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float3 me = small.read(q).xyz; float m = me.z; float3 n = sl_open(me.xy); if (m > 1.05 * float(NXR_SL_FAR)) { out.write(float4(0.0, 0.0, 0.0, 1.0), q); return; }
    float4 sum = 0.0; float all = 0.0; int2 e = int2(p.out_size.xy) - 1;
    for (int y = -2; y < 2; y++) for (int x = -2; x < 2; x++) {
        int2 r = clamp(int2(q) + int2(x, y), int2(0), e); float3 o = small.read(uint2(r)).xyz;
        float z = o.z, w = saturate(1.6 - abs(z - m) / (0.02 * m + 0.05)) * (0.15 + saturate(dot(n, sl_open(o.xy)))) + 1e-3;
        sum += in.read(uint2(r)) * w; all += w;
    }
    out.write(sum / all, q);
}
#if NXR_SL_GAMMA
// How bright the picture is around a place, an eighth of the size. A game that keeps no surface colours has them guessed as its picture over this, so a dark corner still takes the light that reaches it
kernel void sl_level(texture2d<float, access::write> out [[texture(0)]], texture2d<float> scene [[texture(1)]], constant nst_params& p [[buffer(0)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float sum = 0.0; for (int y = 0; y < 6; y++) for (int x = 0; x < 6; x++)
        sum += dot(pow(max(scene.sample(sl_lin, (float2(q) + (float2(x, y) - 1.0) / 4.0 + 0.125) * p.out_size.zw, level(0)).xyz, 0.0), 2.2), float3(0.2126, 0.7152, 0.0722));
    out.write(float4(sum / 36.0, 0.0, 0.0, 0.0), q);
}
// Black cloth and stone in the dark look alike up close. The brightness of a wide area tells them apart: beside a lit face the cloth is far below it and stays black
static inline float3 sl_paint(texture2d<float> around, float2 uv, float3 a, float shape)
{
    float m = 0.0;
    for (int i = 0; i < 12; i++) { float t = float(i) * 2.399963; m += around.sample(sl_lin, uv + float2(cos(t) / shape, sin(t)) * (0.03 + 0.018 * float(i))).x; }
    return clamp(a / max(m / 12.0, float(NXR_SL_DARK)) * 0.35, 0.0, 0.6);
}
#endif
fragment float4 sl_add(float4 pos [[position]], texture2d<float> soft [[texture(0)]], texture2d<float> small [[texture(1)]], texture2d<float> depth [[texture(2)]],
#if NXR_SL_GAMMA
                       float4 now [[color(0)]], texture2d<float> around [[texture(3)]],
#else
                       texture2d<float> colour [[texture(3)]],
#endif
                       constant nst_params& p [[buffer(0)]], constant sl_cam& c [[buffer(1)]])
{
    float2 uv = pos.xy * p.out_size.zw; float d = depth.sample(sl_near, uv).x, dist = sl_dist(d, c); if (sl_sky(d, c)) return float4(0.0, 0.0, 0.0, 1.0);
#if NXR_SL_SHOW == 0
    if (dist > 1.05 * float(NXR_SL_FAR)) return float4(0.0, 0.0, 0.0, 1.0);   // the effect has faded out before: nothing to look up
#endif
    // The four small pixels around, those at this pixel's distance first. Their distances come in one look at the corner between them. One filtered look then gives their sum: its place says how the weight
    // lies across and down, and only where that does not say it all (an edge that runs aslant) are the four read one by one. `aslant` is how far off a weight would be
    float2 sz = float2(soft.get_width(), soft.get_height()), g = uv * sz - 0.5, b = floor(g), f = g - b, k = 1.0 - f; float4 v;
    float4 w = (float4(k.x * k.y, f.x * k.y, k.x * f.y, f.x * f.y) + 0.002) / (0.02 + abs(small.gather(sl_near, (b + 1.0) / sz, int2(0), component::z).wzxy - dist) / dist); w /= dot(w, 1.0);
    float aslant = abs(w.x * w.w - w.y * w.z);
    if (aslant < float(NXR_SL_ASLANT)) v = soft.sample(sl_lin, (b + 0.5 + float2(w.y + w.w, w.z + w.w)) / sz, level(0));
    else { int2 r = int2(b), e = int2(sz) - 1; v = 0.0; for (int i = 0; i < 4; i++) v += soft.read(uint2(clamp(r + int2(i & 1, i >> 1), int2(0), e))) * w[i]; }
    float shade = saturate(mix(1.0, v.w, float(NXR_SL_SHADE)));
#if NXR_SL_GAMMA
    float3 a = pow(max(now.xyz, 0.0), 2.2), paint = sl_paint(around, uv, a, p.out_size.x * p.out_size.w);
    v.xyz -= min(v.x, min(v.y, v.z)) * (1.0 - float(NXR_SL_PALE));
#else
    float3 a = colour.sample(sl_near, uv).xyz;
#endif
#if NXR_SL_SHOW == 5
    if ((p.frame & 7u) < 4u) return float4(0.0, 0.0, 0.0, 1.0);
    if (max(pos.x, pos.y) < 24.0) return float4(1.0, 0.0, 1.0, 0.0);
#elif NXR_SL_SHOW == 1
    return float4(float3(shade) * float(NXR_SL_SHOWN), 0.0);
#elif NXR_SL_SHOW == 2
#if NXR_SL_GAMMA
    return float4(pow(v.xyz * paint * float(NXR_SL_BOUNCE), 1.0 / 2.2), 0.0);
#else
    return float4(v.xyz * a * float(NXR_SL_BOUNCE), 0.0);
#endif
#elif NXR_SL_SHOW == 3
    return float4(sl_open(small.sample(sl_near, uv).xy) * 0.5 + 0.5, 0.0) * float(NXR_SL_SHOWN);
#elif NXR_SL_SHOW == 4   // the distance: a band a metre, lighter further away
    return float4(fract(dist), saturate(dist / 20.0), saturate(dist / 200.0), 0.0) * float(NXR_SL_SHOWN);
#endif
#if NXR_SL_GAMMA
    return float4(pow(a * shade + v.xyz * paint * float(NXR_SL_BOUNCE), 1.0 / 2.2), 0.0);
#endif
    return float4(v.xyz * a * float(NXR_SL_BOUNCE), shade);
}
