// nxr clouds: a sky of real volume. Heaped clouds that stand kilometres high, marched through and lit by the game's own sun, behind everything the game draws (docs/added_passes.md).
//   cl_camera            this frame's camera, kept for the next one
//   cl_march             the march, at a part of the size and with an offset that changes with every frame
//   cl_keep              joins it with the frames before, found again through the camera's turn: soft without a blur
//   cl_add               puts it on the sky. A look that grades the sky does this itself: sh_finish with NXR_SH_CLOUD_PIC 1
// Only the open sky is drawn on, and nothing nearer than NXR_CL_NEAR: whoever stands among the islands has clouds around, not fog on the lens.
#include <metal_stdlib>
using namespace metal;
#ifndef NXR_CL_COVER
#define NXR_CL_COVER 0.45      // how much of a dry sky has clouds, 0 to 1
#endif
#ifndef NXR_CL_COVER_GREY
#define NXR_CL_COVER_GREY 0.62 // and of a rainy one
#endif
#ifndef NXR_CL_BASE
#define NXR_CL_BASE 1000.0     // metres over the sea where they begin
#endif
#ifndef NXR_CL_TALL
#define NXR_CL_TALL 5600.0     // and how high the tallest stand
#endif
#ifndef NXR_CL_SIZE
#define NXR_CL_SIZE 6200.0     // metres across a large one
#endif
#ifndef NXR_CL_HEAD
#define NXR_CL_HEAD 8          // how often the board of heads fits along the map, a whole number: 7750 metres each
#endif
#ifndef NXR_CL_NEAR
#define NXR_CL_NEAR 4500.0, 9000.0     // metres: none before the first, all there at the second
#endif
#ifndef NXR_CL_FAR
#define NXR_CL_FAR 60000.0     // metres until they are lost in the haze
#endif
#ifndef NXR_CL_WIND
#define NXR_CL_WIND 1          // how often an hour the whole map goes by, a whole number: the clock starts again every hour and must find the same sky. 1 is 17 metres a second
#endif
#ifndef NXR_CL_THICK
#define NXR_CL_THICK 0.0045    // how fast light is lost in them, per metre
#endif
#ifndef NXR_CL_SUN
#define NXR_CL_SUN 1.0         // light of the sun on them
#endif
#ifndef NXR_CL_SHADE
#define NXR_CL_SHADE 1.0       // light of the sky in their shade
#endif
#ifndef NXR_CL_STEPS
#define NXR_CL_STEPS 96       // looks along a ray at the most
#endif
#ifndef NXR_CL_SKY
#define NXR_CL_SKY 24000.0     // metres from which on the game has nothing but sky
#endif
#ifndef NXR_CAM_RANGE
#define NXR_CAM_RANGE 14       // the camera's and the sun's rows, as in showcase.metal
#endif
#ifndef NXR_CAM_VIEW
#define NXR_CAM_VIEW 17
#endif
#ifndef NXR_CAM_TO_WORLD
#define NXR_CAM_TO_WORLD 11
#endif
#ifndef NXR_SUN_WAY
#define NXR_SUN_WAY 0
#endif
#ifndef NXR_SUN_LIGHT
#define NXR_SUN_LIGHT 1
#endif
#ifndef NXR_SUN_HAZE
#define NXR_SUN_HAZE 26
#endif
#ifndef NXR_SUN_MOON
#define NXR_SUN_MOON 2.0
#endif
#ifndef NXR_UNIT
#define NXR_UNIT 1.0           // metres in one unit of the game's world
#endif
#ifndef NXR_CAM_FROM_WORLD
#define NXR_CAM_FROM_WORLD -1  // for a camera block that only has the way from the world to the view: the first of its three rows. NXR_CAM_TO_WORLD is not used then
#endif
#ifndef NXR_SHELTER
#define NXR_SHELTER 0          // 1: a step that asks how enclosed the camera is gets the game's wind block last: row 2 w is the wind in the open (none: a cave, a shrine, no sky), row 1 z what of it is left here (a third in a house, but also under its eaves). 0: the near end is asked, which some games move outdoors too
#endif
#ifndef NXR_CAM_ROOM
#define NXR_CAM_ROOM 1         // 0 for a game whose near end says nothing about being indoors
#endif
#ifndef NXR_CAM_WORLD
#define NXR_CAM_WORLD 0        // 1: the camera's block has one matrix from the world straight to the screen, from row NXR_CAM_PROJ on (NXR_CAM_ACROSS, NXR_CAM_GL as in soft_light.metal). No other row of the camera is used then
#endif
#ifndef NXR_CAM_PROJ
#define NXR_CAM_PROJ 0
#endif
#ifndef NXR_CAM_ACROSS
#define NXR_CAM_ACROSS 0
#endif
#ifndef NXR_CAM_GL
#define NXR_CAM_GL 0
#endif
#ifndef NXR_SUN_OPEN
#define NXR_SUN_OPEN -1        // the row of the weather block (the last one a step gets) whose z says how much of the sun comes through, 1 to 0. -1: the weather is told from the sun's colour, which a thunderstorm can leave as it is
#endif
#ifndef NXR_SUN_WORLD
#define NXR_SUN_WORLD 0        // 1: the way of the sun's light is kept in the world, not in the view, and says nothing about its strength: that is worked out from its colour
#endif
#ifndef NXR_SUN_OWN
#define NXR_SUN_OWN 0          // 1 for a game without a block for the sun: the way to it is the camera's row NXR_CAM_SUN, its colour NXR_SUN_SET, and the step's last block has only the haze (NXR_SUN_HAZE)
#endif
#ifndef NXR_CAM_SUN
#define NXR_CAM_SUN 21         // the way to the sun, in view space
#endif
#ifndef NXR_SUN_SET
#define NXR_SUN_SET 1.0, 0.94, 0.84     // the colour of that sun
#endif
#ifndef NXR_SUN_DARK
#define NXR_SUN_DARK 0.06      // haze no brighter than this means night
#endif
#ifndef NXR_CL_WHITE
#if NXR_SUN_OWN
#define NXR_CL_WHITE 0.0       // how bright the game's picture is, 1 as in the two Zelda games. 0: worked out from its haze, for a game whose places each have their own exposure
#else
#define NXR_CL_WHITE 1.0
#endif
#endif
struct nst_params { float4 out_size, in_size; uint frame, prev_ok; float time; uint pad; };
struct cl_block { float4 r[64]; };
constexpr sampler cl_near(coord::normalized, address::clamp_to_edge, filter::nearest);
constexpr sampler cl_lin(coord::normalized, address::clamp_to_edge, filter::linear);
constant float cl_round = 400000.0;     // metres to the middle of a small earth: clouds sink behind the edge of the sea at some 45 km
constant float2 cl_from = float2(NXR_CL_NEAR);
static inline float cl_max(float3 c) { return max(c.x, max(c.y, c.z)); }
// Where the game keeps these differs; what the rest of this file sees does not: metres, view to world, sunlight's way in view space with its strength
#if NXR_CAM_WORLD
static inline float4 cl_mat(int k, constant cl_block& c) { constant float4* m = c.r + NXR_CAM_PROJ; return NXR_CAM_ACROSS ? float4(m[0][k], m[1][k], m[2][k], m[3][k]) : m[k]; }
static inline float3 cl_row(int i, constant cl_block& c) { float3 x = normalize(cl_mat(0, c).xyz), z = -normalize(cl_mat(3, c).xyz); return float3(x[i], cross(z, x)[i], z[i]); }
static inline float2 cl_half(constant cl_block& c) { return 1.0 / float2(length(cl_mat(0, c).xyz), length(cl_mat(1, c).xyz)); }
static inline float3 cl_eye(constant cl_block& c) { float4 x = cl_mat(0, c), y = cl_mat(1, c), w = cl_mat(3, c); return -(x.xyz * x.w / dot(x.xyz, x.xyz) + y.xyz * y.w / dot(y.xyz, y.xyz) + w.xyz * w.w / dot(w.xyz, w.xyz)) * float(NXR_UNIT); }
static inline float cl_dist(float d, constant cl_block& c)      // where nothing was drawn: as far as can be
{
    float4 z = cl_mat(2, c), w = cl_mat(3, c); float n = dot(w.xyz, w.xyz), a = dot(z.xyz, w.xyz) / n, b = z.w - a * w.w, q = (NXR_CAM_GL ? 2.0 * d - 1.0 : d) - a;
    return (b > 0.0 ? d <= 1e-7 : d >= 1.0 - 1e-7) ? 1e6 : min(abs(b / (abs(q) < 1e-9 ? 1e-9 : q)) * float(NXR_UNIT), 1e6);
}
#else
static inline float2 cl_half(constant cl_block& c) { return abs(c.r[NXR_CAM_VIEW].xy); }
static inline float cl_dist(float d, constant cl_block& c) { return (d * (c.r[NXR_CAM_RANGE].y - c.r[NXR_CAM_RANGE].x) + c.r[NXR_CAM_RANGE].x) * float(NXR_UNIT); }
#endif
#if NXR_CAM_WORLD
#elif NXR_CAM_FROM_WORLD >= 0
static inline float3 cl_row(int i, constant cl_block& c) { return float3(c.r[NXR_CAM_FROM_WORLD][i], c.r[NXR_CAM_FROM_WORLD + 1][i], c.r[NXR_CAM_FROM_WORLD + 2][i]); }
static inline float3 cl_eye(constant cl_block& c) { float3 t = -float3(c.r[NXR_CAM_FROM_WORLD].w, c.r[NXR_CAM_FROM_WORLD + 1].w, c.r[NXR_CAM_FROM_WORLD + 2].w); return float3(dot(cl_row(0, c), t), dot(cl_row(1, c), t), dot(cl_row(2, c), t)) * float(NXR_UNIT); }
#else
static inline float3 cl_row(int i, constant cl_block& c) { return c.r[NXR_CAM_TO_WORLD + i].xyz; }
static inline float3 cl_eye(constant cl_block& c) { return float3(c.r[NXR_CAM_TO_WORLD].w, c.r[NXR_CAM_TO_WORLD + 1].w, c.r[NXR_CAM_TO_WORLD + 2].w) * float(NXR_UNIT); }
#endif
#if NXR_SUN_HAZE >= 0
static inline float3 cl_haze(constant cl_block& s) { return s.r[NXR_SUN_HAZE].xyz; }
#else      // a game that keeps no colour of its air: a clear day's, as bright as its sun
static inline float3 cl_haze(constant cl_block& s) { return float3(0.50, 0.62, 0.80) * min(dot(s.r[NXR_SUN_LIGHT].xyz, float3(0.2126, 0.7152, 0.0722)), 1.0); }
#endif
#if NXR_SUN_WORLD
static inline float cl_might(constant cl_block& s) { return 4.0 * float(NXR_SUN_MOON) * smoothstep(float(NXR_SUN_DARK), 2.5 * float(NXR_SUN_DARK), dot(s.r[NXR_SUN_LIGHT].xyz, float3(0.2126, 0.7152, 0.0722))); }
static inline float3 cl_way(constant cl_block& c, constant cl_block& s) { float3 w = normalize(s.r[NXR_SUN_WAY].xyz); return cl_row(0, c) * w.x + cl_row(1, c) * w.y + cl_row(2, c) * w.z; }
static inline float3 cl_sun(constant cl_block& s) { float3 l = s.r[NXR_SUN_LIGHT].xyz; return l / max(cl_max(l), 1e-3) * cl_might(s); }
#elif NXR_SUN_OWN
static inline float cl_might(constant cl_block& s) { return 4.0 * float(NXR_SUN_MOON) * smoothstep(float(NXR_SUN_DARK), 2.5 * float(NXR_SUN_DARK), dot(cl_haze(s), float3(0.2126, 0.7152, 0.0722))); }
static inline float3 cl_way(constant cl_block& c, constant cl_block& s) { return -normalize(c.r[NXR_CAM_SUN].xyz); }
static inline float3 cl_sun(constant cl_block& s) { return float3(NXR_SUN_SET) * cl_might(s); }
#else
static inline float cl_might(constant cl_block& s) { return s.r[NXR_SUN_WAY].w; }
static inline float3 cl_way(constant cl_block& c, constant cl_block& s) { return s.r[NXR_SUN_WAY].xyz; }
static inline float3 cl_sun(constant cl_block& s) { return s.r[NXR_SUN_LIGHT].xyz; }
#endif
static inline float3 cl_ray(float2 uv, constant cl_block& c) { return float3((uv * 2.0 - 1.0) * cl_half(c) * float2(1.0, -1.0), -1.0); }
static inline float3 cl_turn(float3 v, constant cl_block& c) { return float3(dot(cl_row(0, c), v), dot(cl_row(1, c), v), dot(cl_row(2, c), v)); }
static inline float cl_hash(int3 p) { uint h = uint(p.x) * 0x8da6b343u ^ uint(p.y) * 0xd8163841u ^ uint(p.z) * 0xcb1ab31fu; h = (h ^ (h >> 13)) * 0x5bd1e995u; return float((h ^ (h >> 15)) & 0xffffffu) * (1.0 / 16777215.0); }
// The drawing board, made once and handed on from frame to frame: 64 x 64 x 64 dots of round heads as 14 by 5 slices with a rim of one dot, and under them 200 x 200 dots of map. All of it repeats without a seam
constant int cl_n = 64, cl_across = 14, cl_map_at = 332, cl_map_n = 200, cl_cells = 10;
static inline int cl_wrap(int a, int n) { a %= n; return a < 0 ? a + n : a; }
static inline float cl_apart(float3 p, int n, int seed)     // how far to the nearest of the points strewn about, 0 on one: a head stands on each
{
    int3 b = int3(floor(p)); float3 f = p - floor(p); float m = 9.0;
    for (int z = -1; z <= 1; z++) for (int y = -1; y <= 1; y++) for (int x = -1; x <= 1; x++) {
        int3 c = b + int3(x, y, z), w = int3(cl_wrap(c.x, n), cl_wrap(c.y, n), cl_wrap(c.z, n)) + seed; float3 v = float3(x, y, z) + 0.15 + 0.7 * float3(cl_hash(w), cl_hash(w + 131), cl_hash(w + 277)) - f; m = min(m, dot(v, v));
    }
    return min(sqrt(m) * 1.15, 1.0);
}
static inline float cl_flat(float2 p, int n, int seed)
{
    float2 b = floor(p), f = p - b; int2 i = int2(b); f = f * f * f * (f * (f * 6.0 - 15.0) + 10.0); auto h = [&](int x, int y) { return cl_hash(int3(cl_wrap(i.x + x, n), cl_wrap(i.y + y, n), seed)); };
    return mix(mix(h(0, 0), h(1, 0), f.x), mix(h(0, 1), h(1, 1), f.x), f.y);
}
constant float2 cl_mark = float2(0.3125, 0.8125);     // on every finished dot of the board
kernel void cl_board(texture2d<float, access::write> out [[texture(0)]], texture2d<float> like [[texture(1)]], texture2d<float> was [[texture(2)]], constant nst_params& p [[buffer(0)]], uint2 px [[thread_position_in_grid]])
{
    if (px.x >= uint((cl_n + 2) * cl_across) || px.y >= uint(cl_map_at + cl_map_n + 2) || any(px >= uint2(p.out_size.xy))) return;
    // Kept from the frame before, dot by dot. A game that changes its resolution as it runs makes this picture bigger and smaller: what was cut off or never there lacks the mark, and is made again
    if (p.prev_ok && all(px < uint2(was.get_width(), was.get_height()))) { float4 h = was.read(px); if (h.z == cl_mark.x && h.w == cl_mark.y) { out.write(h, px); return; } }
    if (int(px.y) >= cl_map_at) {
        if (px.x >= uint(cl_map_n + 2)) return; float2 m = (float2(px) - float2(1.0, float(cl_map_at) + 1.0) + 0.5) / float(cl_map_n) * float(cl_cells);
        out.write(float4(0.58 * cl_flat(m, cl_cells, 3) + 0.27 * cl_flat(m * 2.0, 2 * cl_cells, 4) + 0.15 * cl_flat(m * 4.0, 4 * cl_cells, 5), cl_flat(m * 0.6, 6, 6), cl_mark), px); return;
    }
    int2 s = int2(px) / (cl_n + 2), in = int2(px) % (cl_n + 2) - 1; int z = s.y * cl_across + s.x; if (z >= cl_n) return; float3 q = (float3(cl_wrap(in.x, cl_n), cl_wrap(in.y, cl_n), z) + 0.5) / float(cl_n);
    float a = cl_apart(q * 4.0, 4, 1), b = cl_apart(q * 8.0, 8, 57), c = cl_apart(q * 16.0, 16, 91); out.write(float4(0.60 * a * a + 0.27 * b * b + 0.13 * c, 0.65 * b + 0.35 * c, cl_mark), px);
}
static inline float2 cl_heads(float3 p, texture2d<float> board)     // p in turns of the board
{
    p = fract(p) * float(cl_n); float z = p.z - 0.5, z0 = floor(z); int a = cl_wrap(int(z0), cl_n), b = cl_wrap(int(z0) + 1, cl_n); float2 sz = float2(board.get_width(), board.get_height());
    float2 u = (float2(a % cl_across, a / cl_across) * float(cl_n + 2) + 1.0 + p.xy) / sz, v = (float2(b % cl_across, b / cl_across) * float(cl_n + 2) + 1.0 + p.xy) / sz;
    return mix(board.sample(cl_lin, u, level(0)).xy, board.sample(cl_lin, v, level(0)).xy, z - z0);
}

struct cl_sky { float cover; float2 wind, eye; };
// The rough body: where on the map a cloud stands, how high it gets there, a flat foot. Below 0 there is none
static inline float cl_body(float3 q, float h, thread const cl_sky& k, texture2d<float> board)
{
    float2 m = fract((q.xz + k.wind) / (float(NXR_CL_SIZE) * float(cl_cells))) * float(cl_map_n), map = board.sample(cl_lin, (m + float2(1.0, float(cl_map_at) + 1.0)) / float2(board.get_width(), board.get_height()), level(0)).xy;
    float at = saturate((map.x + 0.16 * (map.y - 0.5) - (0.80 - 0.55 * k.cover) - 0.34 * (1.0 - smoothstep(0.0, 17000.0, length(q.xz - k.eye)))) * 4.0);   // smaller the nearer, not thinner: a cloud does not turn to smoke; from its rim to its middle
    float top = 0.10 + 0.90 * sqrt(at) * (0.20 + 0.80 * smoothstep(0.35, 0.68, map.y));    // heaps are low, some stand high
    float up = h / top; return at > 0.0 && up < 1.15 ? min(at * 1.7, 1.02) * smoothstep(0.0, 0.03, h) - up * up * 0.55 : -1.0;
}
static inline float cl_dense(float3 q, float h, float fine, thread const cl_sky& k, texture2d<float> board)
{
    float b = cl_body(q, h, k, board); if (b <= 0.0) return 0.0;
    float3 p = (q + float3(k.wind.x, 0.0, k.wind.y)) * (float(NXR_CL_HEAD) / (float(NXR_CL_SIZE) * float(cl_cells))); float cut = cl_heads(p, board).x * 1.75;
    b -= cut * mix(0.75, 1.0, saturate(h * 6.0)); if (b <= 0.0) return 0.0; if (fine > 0.0) b -= cl_heads(p * 5.0 + 0.37, board).y * 0.34 * fine * (1.0 - saturate(b * 1.1)); else b -= 0.07;
    return saturate(b * 7.0);
}
static inline float cl_lobe(float x, float g) { return (1.0 - g * g) / pow(max(1.0 + g * g - 2.0 * g * x, 1e-3), 1.5); }    // 1 for even light

// a kept camera: half the view, then the turn, one number a dot
kernel void cl_camera(texture2d<float, access::write> out [[texture(0)]], constant nst_params& p [[buffer(0)]], constant cl_block& c [[buffer(1)]], uint2 q [[thread_position_in_grid]])
{
    if (q.y > 0 || q.x > 10) return;
    float v = q.x == 0 ? cl_half(c).x : q.x == 1 ? cl_half(c).y : cl_row(int(q.x - 2) / 3, c)[(q.x - 2) % 3]; out.write(float4(v), q);
}

#if NXR_SHELTER
// 1 where there is no wind at all: under the ground, with no sky
static inline float cl_under(constant cl_block& w) { return 1.0 - smoothstep(0.05, 0.40, w.r[2].w); }
#endif
#if NXR_SHELTER
#define CL_WIND constant cl_block& wind [[buffer(3 + (NXR_SUN_OPEN >= 0))]],
#define CL_ROOM (cl_under(wind) > 0.99)
#else
#define CL_WIND
#define CL_ROOM (NXR_CAM_ROOM && c.r[NXR_CAM_RANGE].x < 0.3)
#endif
#if NXR_SUN_OPEN >= 0
#define CL_WEATHER constant cl_block& weather [[buffer(3)]],
#else
#define CL_WEATHER
#endif
// xyz light that comes from the clouds, w what they leave of the sky behind
kernel void cl_march(texture2d<float, access::write> out [[texture(0)]], texture2d<float> depth [[texture(1)]], texture2d<float> board [[texture(2)]], constant nst_params& p [[buffer(0)]], constant cl_block& c [[buffer(1)]], constant cl_block& s [[buffer(2)]], CL_WEATHER CL_WIND uint2 px [[thread_position_in_grid]])
{
    if (any(px >= uint2(p.out_size.xy))) return;
    const float4 none = float4(0.0, 0.0, 0.0, 1.0); float2 uv = (float2(px) + 0.5) * p.out_size.zw;
    float sky = 0.0; for (int i = 0; i < 5; i++) { float2 o = i == 4 ? float2(0.0) : (float2(i & 1, i >> 1) * 2.0 - 1.0) * 1.5; sky = max(sky, cl_dist(depth.sample(cl_near, uv + o * p.out_size.zw, level(0)).x, c)); }
    if (CL_ROOM || sky < float(NXR_CL_SKY)) { out.write(none, px); return; }        // a room, or land all around
    float3 d = normalize(cl_turn(cl_ray(uv, c), c)), o = cl_eye(c), l = normalize(cl_turn(-cl_way(c, s), c));
    // The light: the sun out, a grey day, or the moon
    float3 sun = cl_sun(s), haze = cl_haze(s), hue = sun / max(cl_max(sun), 1e-3); float way = cl_might(s);
    float is_sun = smoothstep(float(NXR_SUN_MOON), 1.75 * float(NXR_SUN_MOON), way), dry = smoothstep(0.65, 0.92, cl_max(sun) / max(way, 1e-3));
    dry = max(dry, smoothstep(0.38, 0.62, dot(haze, float3(0.2126, 0.7152, 0.0722))));      // a sun shower: a weak sun under a bright sky
#if NXR_SUN_OPEN >= 0
    dry *= smoothstep(0.35, 0.85, weather.r[NXR_SUN_OPEN].z);
#endif
    float day = is_sun * dry, grey = is_sun * (1.0 - dry), moon = 1.0 - is_sun;
    if (moon > 0.99 && dot(haze, float3(0.2126, 0.7152, 0.0722)) < 0.03) { out.write(none, px); return; }        // the Depths
    float low = max(1.0 - smoothstep(0.20, 0.60, l.y), smoothstep(1.35, 2.0, hue.x / max(hue.z, 1e-3))); cl_sky k;      // some games colour an evening and leave the sun up
    k.eye = o.xz; float air_y = max(dot(haze, float3(0.2126, 0.7152, 0.0722)), 1e-3); float3 dull = mix(float3(0.96, 1.00, 0.99), haze / air_y, 0.6) * (NXR_SUN_OWN ? 1.0 : clamp(air_y / 0.26, 0.2, 1.15)); /* a grey sky lights its clouds with its own colour: rain has haze of 0.26, snow and storms less */ hue = mix(hue, dull, grey); k.cover = mix(float(NXR_CL_COVER), float(NXR_CL_COVER_GREY), grey); k.wind = float2(p.time / 3600.0 * float(NXR_CL_WIND) * float(NXR_CL_SIZE) * float(cl_cells), 0.0);
    // Where the ray is between the two shells
    float r = cl_round + o.y, a = r * d.y, lo = cl_round + float(NXR_CL_BASE), hi = lo + float(NXR_CL_TALL), in = a * a + (lo - r) * (lo + r), ex = a * a + (hi - r) * (hi + r), t0 = 0.0, t1;
    if (ex <= 0.0) { out.write(none, px); return; }
    if (r < lo) { t0 = -a + sqrt(max(in, 0.0)); t1 = -a + sqrt(ex); } else { t1 = -a + sqrt(ex); if (d.y < 0.0 && in > 0.0) t1 = -a - sqrt(in); if (r > hi) t0 = max(-a - sqrt(ex), 0.0); }
    t0 = max(t0, cl_from.x); t1 = min(t1, float(NXR_CL_FAR) * 1.25); if (t1 <= t0) { out.write(none, px); return; }
    float x = dot(d, l), ring = 0.75 * cl_lobe(x, 0.62) * 0.55 + 0.45 * cl_lobe(x, -0.18), soft = cl_lobe(x, 0.25);
    float3 key = mix(hue, mix(hue, float3(1.15, 0.74, 0.38), 0.8), low * is_sun) * float(NXR_CL_SUN) * (day * mix(1.32, 1.30, low) + grey * 0.24 + moon * 0.085 * float3(0.75, 0.9, 1.25));
    float3 above = float(NXR_CL_SHADE) * (day * mix(float3(0.27, 0.40, 0.66), float3(0.42, 0.31, 0.40), low) + grey * dull * float3(0.120, 0.130, 0.141) + moon * float3(0.018, 0.026, 0.050));
    float3 below = float(NXR_CL_SHADE) * (day * mix(float3(0.12, 0.18, 0.29), float3(0.23, 0.14, 0.19), low) + grey * dull * float3(0.047, 0.052, 0.059) + moon * float3(0.008, 0.011, 0.020));
    float dot_ = fract(52.9829189 * fract(dot(float2(px), float2(0.06711056, 0.00583715))) + 0.61803399 * float(p.frame & 1023u)), dot2 = fract(cl_hash(int3(int2(px), 7)) + 0.75487767 * float(p.frame & 1023u)), t = t0, left = 1.0, seen = 0.0, sum_t = 0.0; float3 light = 0.0;
    float ds = clamp((t1 - t0) / float(NXR_CL_STEPS) * 1.1, 60.0, 330.0); float step0 = ds; ds = step0 * clamp(t / 14000.0, 0.4, 1.6); t += ds * dot_; int empty = 0; bool leapt = false;        // every look lies on one grid that the offset moves: anything else draws lines
    for (int i = 0; i < NXR_CL_STEPS && t < t1 && left > 0.02; i++) {
        ds = step0 * clamp(t / 14000.0, 0.4, 1.6); float3 q = o + d * t; float2 off = d.xz * t; float h = (q.y + dot(off, off) / (2.0 * cl_round) - float(NXR_CL_BASE)) / float(NXR_CL_TALL);      // the earth falls away under a far place
        if (h < 0.0 || h > 1.0 || cl_body(q, h, k, board) <= 0.0) { empty++; leapt = empty > 2; t += leapt ? 2.0 * ds : ds; continue; }
        empty = 0; if (leapt) { leapt = false; t -= ds; continue; }
        float n = cl_dense(q, h, 1.0 - smoothstep(12000.0, 30000.0, t), k, board);
        if (n > 0.002) {
            float deep = 0.0, to = 70.0 * (0.55 + 0.9 * fract(dot2 + float(i) * 0.618))      /* its own chance: with the step's it draws lines */; for (int j = 0; j < 5; j++) { float3 u = q + l * to; float hu = h + l.y * to / float(NXR_CL_TALL); if (hu > 1.0) break; deep += cl_dense(u, hu, 0.0, k, board) * to * 0.8; to *= 2.1; }
            // Light that is thrown on many times gets further and has no side: two more rounds of it, each weaker
            float e = deep * float(NXR_CL_THICK), lit = exp(-e) * ring + 0.38 * exp(-0.30 * e) * soft + 0.13 * exp(-0.07 * e), edge = 1.0 - 0.55 * exp(-n * 3.0) * saturate(0.6 - 0.6 * x);
            float3 c_ = key * lit * 0.95 * edge + mix(below, above, saturate(h * 1.5 + 0.12)) * (0.55 + 0.45 * n);
            float gone = exp(-n * ds * float(NXR_CL_THICK) * 1.6), part = left * (1.0 - gone); light += c_ * part; seen += part; sum_t += t * part; left *= gone;
        }
        t += ds;
    }
    if (seen > 0.0) {
        float far = sum_t / seen, air = 1.0 - exp(-pow(far / float(NXR_CL_FAR), 1.6) * 1.7), full = seen / max(1.0 - left, 1e-3); (void)full;
        left = 1.0 - (1.0 - left) * (1.0 - air); light *= 1.0 - air;
    }
    light *= float(NXR_CL_WHITE) > 0.0 ? float(NXR_CL_WHITE) : max(dot(haze, float3(0.2126, 0.7152, 0.0722)) / 0.8, 0.05);
    out.write(float4(light, left), px);
}

kernel void cl_keep(texture2d<float, access::write> out [[texture(0)]], texture2d<float> now [[texture(1)]], texture2d<float> was [[texture(2)]], texture2d<float> cam [[texture(3)]], constant nst_params& p [[buffer(0)]], constant cl_block& c [[buffer(1)]], uint2 px [[thread_position_in_grid]])
{
    if (any(px >= uint2(p.out_size.xy))) return;
    float2 uv = (float2(px) + 0.5) * p.out_size.zw; float4 x = now.read(px), least = x, most = x, mean = x;
    for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++) if (i || j) { float4 n = now.read(uint2(clamp(int2(px) + int2(i, j), int2(0), int2(p.out_size.xy) - 1))); least = min(least, n); most = max(most, n); mean += n; }
    mean /= 9.0; float4 r = mean;
    if (p.prev_ok) {
        float v[11]; for (uint i = 0; i < 11; i++) v[i] = cam.read(uint2(i, 0)).x;
        float3 d = cl_turn(cl_ray(uv, c), c), e = float3(v[2] * d.x + v[5] * d.y + v[8] * d.z, v[3] * d.x + v[6] * d.y + v[9] * d.z, v[4] * d.x + v[7] * d.y + v[10] * d.z);
        float2 u = float2(e.x / max(-e.z, 1e-4) / max(v[0], 1e-4), -e.y / max(-e.z, 1e-4) / max(v[1], 1e-4)) * 0.5 + 0.5;
        if (e.z < 0.0 && all(u > 0.0) && all(u < 1.0)) { float4 h = was.sample(cl_lin, u, level(0)), room = (most - least) * 0.8 + 0.02; h = clamp(h, least - room, most + room); r = mix(h, x, 0.07); }
    }
    out.write(r, px);
}
fragment float4 cl_add(float4 pos [[position]], texture2d<float> clouds [[texture(0)]], texture2d<float> depth [[texture(1)]], constant nst_params& p [[buffer(0)]], constant cl_block& c [[buffer(1)]])
{
    float2 uv = pos.xy * p.out_size.zw; return cl_dist(depth.sample(cl_near, uv).x, c) < float(NXR_CL_SKY) ? float4(0.0, 0.0, 0.0, 1.0) : clouds.sample(cl_lin, uv);
}
