// nxr showcase: a look for pictures and films. It changes the light so far that it shows on a phone. Three added passes (docs/added_passes.md):
//   sh_key                                   on the lit surfaces, before clouds are drawn: strong sun, deep cool shade, shadows of clouds, sun through leaves, sheen, an edge of light around what is near
//   sh_small, sh_wide, sh_finish             on the finished picture with its sky, before the game's tone curve: coloured distance, a deeper sky, glow, a film curve
//   sh_lens, sh_focus_put                    before those, for a portrait: what is far behind the person in front goes out of focus
// The first takes the game's light apart (sun, light from everywhere else, haze) and puts it together in other shares: it adds no filter, and a dark coat is not taken for shade.
#include <metal_stdlib>
using namespace metal;
#ifndef NXR_SH_KEY
#define NXR_SH_KEY 1.45        // the sun's own light, times this. Mild 1.2, strong 1.8
#endif
#ifndef NXR_SH_FILL
#define NXR_SH_FILL 0.55       // light from everywhere else, times this: the lower, the stronger the sun looks. Mild 0.6, strong 0.28
#endif
#ifndef NXR_SH_COOL
#define NXR_SH_COOL 0.45       // how far that light leans to the blue of the sky, 0 to 1: shade is dark but never grey
#endif
#ifndef NXR_SH_HAZE
#define NXR_SH_HAZE 0.12       // how much of the game's haze stays near and at middle distance
#endif
#ifndef NXR_SH_HAZE_FAR
#define NXR_SH_HAZE_FAR 0.60   // and how much far away
#endif
#ifndef NXR_SH_HAZE_HIGH
#define NXR_SH_HAZE_HIGH 700.0, 1900.0         // metres over the sea: from the first height on far land gets its haze back, at the second it has it
#endif
#ifndef NXR_SH_HAZE_FROM
#define NXR_SH_HAZE_FROM 500.0, 5000.0         // metres: from the first number on it comes back, at the second it is all there
#endif
#ifndef NXR_SH_HAZE_SUN
#define NXR_SH_HAZE_SUN 0.35   // and this much more of it around the sun
#endif
#ifndef NXR_SH_FACE
#define NXR_SH_FACE 0.45       // how much of all this skin gets
#endif
#ifndef NXR_SH_CLOUDS
#define NXR_SH_CLOUDS 0.55     // how dark the shadow of a cloud on the land is, 0 for none
#endif
#ifndef NXR_SH_CLOUD_SIZE
#define NXR_SH_CLOUD_SIZE 170.0        // how wide clouds are, in metres
#endif
#ifndef NXR_SH_CLOUD_WIND
#define NXR_SH_CLOUD_WIND 5.0  // metres a second
#endif
#ifndef NXR_SH_LEAF
#define NXR_SH_LEAF 0.25        // sun that comes through grass and leaves, seen against the sun
#endif
#ifndef NXR_SH_SHEEN
#define NXR_SH_SHEEN 0.5       // sheen of smooth stone, wood and metal in the sun
#endif
#ifndef NXR_SH_RIM
#define NXR_SH_RIM 0.8         // the edge of light around what stands near, on the side of the sun
#endif
#ifndef NXR_SH_AIR
#define NXR_SH_AIR 0.12        // the most that coloured air covers far away
#endif
#ifndef NXR_SH_AIR_FAR
#define NXR_SH_AIR_FAR 1400.0  // metres until most of it is there
#endif
#ifndef NXR_SH_SKY
#define NXR_SH_SKY 0.75        // how much deeper the sky gets toward the top, 0 for the game's own
#endif
#ifndef NXR_SH_BURN
#define NXR_SH_BURN 0.8        // how much of a burnt out sky comes back: 0 the game's, 1 no part of it near white but the sun itself
#endif
#ifndef NXR_SH_GLOW
#define NXR_SH_GLOW 0.30       // light that spreads around what is bright
#endif
#ifndef NXR_SH_GLOW_HOLD
#define NXR_SH_GLOW_HOLD 4.0   // how far glow gives way on dark things in front of it, 0 for not at all
#endif
#ifndef NXR_SH_GLOW_FROM
#define NXR_SH_GLOW_FROM 1.1   // from this brightness on
#endif
#ifndef NXR_SH_CURVE
#define NXR_SH_CURVE 0.40      // the film curve: 0 the game's, 1 all of it
#endif
#ifndef NXR_SH_PIVOT
#define NXR_SH_PIVOT 0.52      // the brightness on the screen that the curve leaves alone
#endif
#ifndef NXR_SH_COLOUR
#define NXR_SH_COLOUR 0.45     // richer colour, most where there is little
#endif
#ifndef NXR_SH_LENS
#define NXR_SH_LENS 0.0        // blur of what is far behind the person in front, in shares of the height at the most: 0 off, 0.008 for a portrait
#endif
#ifndef NXR_SH_FOCUS
#define NXR_SH_FOCUS 0.0       // where it is sharp, in metres; 0 finds what stands in the middle
#endif
#ifndef NXR_SH_FORM
#define NXR_SH_FORM 1.0        // form in the shade: what faces the sky gets more of its light, what faces down less and the ground's warmth. 0 for even light. Mild 0.5, strong 1.3
#endif
#ifndef NXR_SH_OPEN
#define NXR_SH_OPEN 0.56        // in the shade, a cool edge of light on the side where the picture opens to far land or sky
#endif
#ifndef NXR_SH_DAPPLE
#define NXR_SH_DAPPLE 1.2      // spots of sun in the shade of a tree, brighter by this
#endif
#ifndef NXR_SH_RELIEF
#define NXR_SH_RELIEF 1.2      // small relief of rock and ground in the sun, from the drawing of their own colour: the lower the sun, the more. Mild 0.6, strong 1.8
#endif
#ifndef NXR_SH_GREY
#define NXR_SH_GREY 0.8        // how much of the look rain and cloud get: form, less haze, a dark sky with bright breaks. 0 leaves them alone
#endif
#ifndef NXR_SH_WET
#define NXR_SH_WET 1.0        // the sky's sheen on what the rain has wetted
#endif
#ifndef NXR_SH_MOON
#define NXR_SH_MOON 1.0        // the look at night: moonlight with a side it comes from, a deeper sky, lamps that carry. 0 leaves the night alone
#endif
#ifndef NXR_SH_AIR_PIC
#define NXR_SH_AIR_PIC 1       // 0 for a game without a picture of what haze leaves: sh_finish then goes by the distance, and air_left is left out of its list
#endif
#ifndef NXR_SH_HAZE_LAND
#define NXR_SH_HAZE_LAND 1500.0, 12000.0       // metres, without that picture: clear up to the first, all haze at the second
#endif
#ifndef NXR_SH_NEAR_PIC
#define NXR_SH_NEAR_PIC 0      // 1: a last picture with what the game drew in the air near by, colour and what it lets through (clouds among the islands, smoke, sparks)
#endif
#ifndef NXR_SH_CLOUD_PIC
#define NXR_SH_CLOUD_PIC 0     // 1: sh_finish also puts the clouds of clouds.metal on the sky, as its last picture
#endif
#ifndef NXR_SH_SHOW
#define NXR_SH_SHOW 0          // for tuning: 1 the sun alone, 2 the light from everywhere else, 3 the shadows of clouds, 4 the haze, 5 on and off by turns
#endif
#ifndef NXR_CAM_RANGE
#define NXR_CAM_RANGE 14       // the camera's and the sun's rows, as in air_light.metal
#endif
#ifndef NXR_CAM_VIEW
#define NXR_CAM_VIEW 17
#endif
#ifndef NXR_CAM_TO_WORLD
#define NXR_CAM_TO_WORLD 11    // three rows: a view position to its place in the world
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
#ifndef NXR_NORMALS
#define NXR_NORMALS 0          // 0 or 3: see soft_light.metal
#endif
#ifndef NXR_TONE
#define NXR_TONE 1.44          // the game's tone curve is 1 - exp(-this x)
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
#ifndef NXR_SH_SKY_FROM
#define NXR_SH_SKY_FROM 24000.0        // metres from which on the game has nothing but sky
#endif
struct nst_params { float4 out_size, in_size; uint frame, prev_ok; float time; uint pad; };
struct sh_block { float4 r[64]; };
constexpr sampler sh_near(coord::normalized, address::clamp_to_edge, filter::nearest);
constexpr sampler sh_lin(coord::normalized, address::clamp_to_edge, filter::linear);
static inline float sh_y(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }
static inline float sh_max(float3 c) { return max(c.x, max(c.y, c.z)); }
// Where the game keeps these differs; what the rest of this file sees does not: metres, view to world, sunlight's way in view space with its strength
#if NXR_CAM_WORLD
static inline float4 sh_mat(int k, constant sh_block& c) { constant float4* m = c.r + NXR_CAM_PROJ; return NXR_CAM_ACROSS ? float4(m[0][k], m[1][k], m[2][k], m[3][k]) : m[k]; }
static inline float3 sh_row(int i, constant sh_block& c) { float3 x = normalize(sh_mat(0, c).xyz), z = -normalize(sh_mat(3, c).xyz); return float3(x[i], cross(z, x)[i], z[i]); }
static inline float2 sh_angle(constant sh_block& c) { return 1.0 / float2(length(sh_mat(0, c).xyz), length(sh_mat(1, c).xyz)); }
static inline float3 sh_eye(constant sh_block& c) { float4 x = sh_mat(0, c), y = sh_mat(1, c), w = sh_mat(3, c); return -(x.xyz * x.w / dot(x.xyz, x.xyz) + y.xyz * y.w / dot(y.xyz, y.xyz) + w.xyz * w.w / dot(w.xyz, w.xyz)) * float(NXR_UNIT); }
static inline float sh_dist(float d, constant sh_block& c)      // where nothing was drawn: as far as can be
{
    float4 z = sh_mat(2, c), w = sh_mat(3, c); float n = dot(w.xyz, w.xyz), a = dot(z.xyz, w.xyz) / n, b = z.w - a * w.w, q = (NXR_CAM_GL ? 2.0 * d - 1.0 : d) - a;
    return (b > 0.0 ? d <= 1e-7 : d >= 1.0 - 1e-7) ? 1e6 : min(abs(b / (abs(q) < 1e-9 ? 1e-9 : q)) * float(NXR_UNIT), 1e6);
}
#else
static inline float2 sh_angle(constant sh_block& c) { return abs(c.r[NXR_CAM_VIEW].xy); }
static inline float sh_dist(float d, constant sh_block& c) { return (d * (c.r[NXR_CAM_RANGE].y - c.r[NXR_CAM_RANGE].x) + c.r[NXR_CAM_RANGE].x) * float(NXR_UNIT); }
#endif
#if NXR_CAM_WORLD
#elif NXR_CAM_FROM_WORLD >= 0
static inline float3 sh_row(int i, constant sh_block& c) { return float3(c.r[NXR_CAM_FROM_WORLD][i], c.r[NXR_CAM_FROM_WORLD + 1][i], c.r[NXR_CAM_FROM_WORLD + 2][i]); }
static inline float3 sh_eye(constant sh_block& c) { float3 t = -float3(c.r[NXR_CAM_FROM_WORLD].w, c.r[NXR_CAM_FROM_WORLD + 1].w, c.r[NXR_CAM_FROM_WORLD + 2].w); return float3(dot(sh_row(0, c), t), dot(sh_row(1, c), t), dot(sh_row(2, c), t)) * float(NXR_UNIT); }
#else
static inline float3 sh_row(int i, constant sh_block& c) { return c.r[NXR_CAM_TO_WORLD + i].xyz; }
static inline float3 sh_eye(constant sh_block& c) { return float3(c.r[NXR_CAM_TO_WORLD].w, c.r[NXR_CAM_TO_WORLD + 1].w, c.r[NXR_CAM_TO_WORLD + 2].w) * float(NXR_UNIT); }
#endif
#if NXR_SUN_HAZE >= 0
static inline float3 sh_haze(constant sh_block& s) { return s.r[NXR_SUN_HAZE].xyz; }
#else      // a game that keeps no colour of its air: a clear day's, as bright as its sun
static inline float3 sh_haze(constant sh_block& s) { return float3(0.50, 0.62, 0.80) * min(dot(s.r[NXR_SUN_LIGHT].xyz, float3(0.2126, 0.7152, 0.0722)), 1.0); }
#endif
#if NXR_SUN_WORLD
static inline float sh_might(constant sh_block& s) { return 4.0 * float(NXR_SUN_MOON) * smoothstep(float(NXR_SUN_DARK), 2.5 * float(NXR_SUN_DARK), dot(s.r[NXR_SUN_LIGHT].xyz, float3(0.2126, 0.7152, 0.0722))); }
static inline float3 sh_way(constant sh_block& c, constant sh_block& s) { float3 w = normalize(s.r[NXR_SUN_WAY].xyz); return sh_row(0, c) * w.x + sh_row(1, c) * w.y + sh_row(2, c) * w.z; }
static inline float3 sh_sun(constant sh_block& s) { float3 l = s.r[NXR_SUN_LIGHT].xyz; return l / max(sh_max(l), 1e-3) * sh_might(s); }
#elif NXR_SUN_OWN
static inline float sh_might(constant sh_block& s) { return 4.0 * float(NXR_SUN_MOON) * smoothstep(float(NXR_SUN_DARK), 2.5 * float(NXR_SUN_DARK), dot(sh_haze(s), float3(0.2126, 0.7152, 0.0722))); }
static inline float3 sh_way(constant sh_block& c, constant sh_block& s) { return -normalize(c.r[NXR_CAM_SUN].xyz); }
static inline float3 sh_sun(constant sh_block& s) { return float3(NXR_SUN_SET) * sh_might(s); }
#else
static inline float sh_might(constant sh_block& s) { return s.r[NXR_SUN_WAY].w; }
static inline float3 sh_way(constant sh_block& c, constant sh_block& s) { return s.r[NXR_SUN_WAY].xyz; }
static inline float3 sh_sun(constant sh_block& s) { return s.r[NXR_SUN_LIGHT].xyz; }
#endif
static inline float3 sh_ray(float2 uv, constant sh_block& c) { return float3((uv * 2.0 - 1.0) * sh_angle(c) * float2(1.0, -1.0), -1.0); }
static inline float3 sh_up(constant sh_block& c) { return normalize(sh_row(1, c)); }       // up, in view space
// 1 with the sun out, 0 at night, under cloud and in rain
static inline float sh_day(constant sh_block& s) { float w = sh_might(s); return smoothstep(0.65, 0.92, sh_max(sh_sun(s)) / max(w, 1e-3)) * smoothstep(float(NXR_SUN_MOON), 1.75 * float(NXR_SUN_MOON), w); }
// How enclosed the camera is, 0 outside to 1 in a room, a cave or a shrine: the game brings its near end from 1 m to 0.1 m there, bit by bit
#if NXR_SHELTER
// 1 where there is no wind at all: under the ground, with no sky
static inline float sh_under(constant sh_block& w) { return 1.0 - smoothstep(0.05, 0.40, w.r[2].w); }
// 0 in the open to 1 in a room, a cave or a shrine
static inline float sh_shelter(constant sh_block& w) { float all = w.r[2].w; return 1.0 - smoothstep(0.60, 0.85, all > 0.01 ? w.r[1].z / all : 0.0); }
#endif
#if NXR_SHELTER
#define SH_WIND(n) , constant sh_block& wind [[buffer(n)]]
#define SH_ROOM sh_under(wind)
#define SH_NEAR_ROOM sh_shelter(wind)
// What stands around a sheltered player is lit as a room is; the sky and the far land, through a door or past the eaves, stay outdoors
#define SH_HERE(dist) (1.0 - sh_shelter(wind) * (1.0 - smoothstep(15.0, 60.0, dist)))
#else
#define SH_WIND(n)
#define SH_ROOM sh_room(c)
#define SH_NEAR_ROOM sh_room(c)
#define SH_HERE(dist) 1.0
#endif
#if !NXR_SHELTER
static inline float sh_room(constant sh_block& c) { return NXR_CAM_ROOM ? 1.0 - smoothstep(0.15, 0.5, c.r[NXR_CAM_RANGE].x) : 0.0; }
#endif
// Rain and cloud: the sun stands high and gives little. Night: a weak light and yet a haze with colour; the Depths have none
static inline float sh_grey(constant sh_block& s) { float w = sh_might(s); return float(NXR_SH_GREY) * (1.0 - smoothstep(0.65, 0.92, sh_max(sh_sun(s)) / max(w, 1e-3))) * smoothstep(float(NXR_SUN_MOON), 1.75 * float(NXR_SUN_MOON), w); }
// A sun shower: the sun is weak as in rain, but the air, and with it the sky, is as bright as on a clear day
static inline float sh_closed(constant sh_block& s) { return float(NXR_SH_GREY) * smoothstep(float(NXR_SUN_MOON), 1.75 * float(NXR_SUN_MOON), sh_might(s)); }       // the same by day when no sun comes through at all
#if NXR_SUN_OPEN >= 0
#define SH_OPEN smoothstep(0.35, 0.85, weather.r[NXR_SUN_OPEN].z)
#else
#define SH_OPEN 1.0
#endif
static inline float sh_fair(constant sh_block& s) { return smoothstep(0.38, 0.62, sh_y(sh_haze(s))) * smoothstep(float(NXR_SUN_MOON), 1.75 * float(NXR_SUN_MOON), sh_might(s)); }
static inline float sh_moon(constant sh_block& s) { return min(float(NXR_SH_MOON), 1.0) * (1.0 - smoothstep(float(NXR_SUN_MOON), 1.75 * float(NXR_SUN_MOON), sh_might(s))) * smoothstep(0.03, 0.10, sh_y(sh_haze(s))); }
// Where to read a half-size picture: its dot at this pixel's own distance, or a rock takes on the haze of the water behind it in a pale line. Where all four are alike, between them
static inline float2 sh_half(float2 uv, float dist, texture2d<float> depth, texture2d<float> half_size, constant sh_block& c)
{
    float2 sz = float2(half_size.get_width(), half_size.get_height()), b = floor(uv * sz - 0.5) + 0.5, best = uv; float least = 1e9, most = 0.0;
    for (int i = 0; i < 4; i++) { float2 u = (b + float2(i & 1, i >> 1)) / sz; float off = abs(sh_dist(depth.sample(sh_near, u, level(0)).x, c) - dist) + 1e-4 * dist * length(u * sz - uv * sz); most = max(most, off); if (off < least) { least = off; best = u; } }
    return most < 0.06 * dist ? uv : best;
}
static inline float sh_high(constant sh_block& c) { return smoothstep(float2(NXR_SH_HAZE_HIGH).x, float2(NXR_SH_HAZE_HIGH).y, sh_eye(c).y); }     // 1 far up in the sky
static inline bool sh_off(constant nst_params& p) { return NXR_SH_SHOW == 5 && (p.frame & 4u); }
static inline float3 sh_normal(float4 g)
{
#if NXR_NORMALS == 3
    return normalize(g.xyz * 2.0 - 1.0 + float3(0.0, 0.0, 1e-5));
#endif
    uint b = uint(g.z * 255.0 + 0.5); float l = saturate(dot(g.xy, g.xy)); float2 e = g.xy * (2.0 * sqrt(1.0 - l));
    return normalize(float3(b & 2u ? e.x : -e.x, b & 1u ? e.y : -e.y, 1.0 - 2.0 * l) + float3(0.0, 0.0, 1e-5));
}
static inline float sh_hash(float2 p) { float3 q = fract(float3(p.xyx) * 0.1031); q += dot(q, q.yzx + 33.33); return fract((q.x + q.y) * q.z); }
// n: after how many it repeats, a whole number
static inline float sh_noise(float2 p, float n) { float2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f); i -= n * floor(i / n); float2 j = i + 1.0; j -= n * floor(j / n); return mix(mix(sh_hash(i), sh_hash(float2(j.x, i.y)), f.x), mix(sh_hash(float2(i.x, j.y)), sh_hash(j), f.x), f.y); }
constant float2 sh_from = float2(NXR_SH_HAZE_FROM);
static inline float sh_far(float dist) { return smoothstep(log(sh_from.x), log(sh_from.y), log(max(dist, 1.0))); }

// The game lights a surface as (sun + light from everywhere else) * air.w + haze.xyz. This takes the three apart and puts them together again in other shares.
// sun_left.w: what the game's shadow leaves of the sun. haze.xyz and air.w: half-size pictures of its light shaders
fragment float4 sh_key(float4 pos [[position]], float4 now [[color(0)]], texture2d<float> depth [[texture(0)]], texture2d<float> normals [[texture(1)]], texture2d<float> paint [[texture(2)]], texture2d<float> sun_left [[texture(3)]],
                       texture2d<float> air [[texture(4)]], texture2d<float> haze [[texture(5)]], constant nst_params& p [[buffer(0)]], constant sh_block& c [[buffer(1)]], constant sh_block& s [[buffer(2)]], constant sh_block& weather [[buffer(3)]] SH_WIND(4))
{
    const float4 none = float4(0.0, 0.0, 0.0, 1.0); if (sh_off(p)) return none;
    float outside = 1.0 - SH_ROOM, let_in = SH_OPEN, fair = sh_fair(s) * let_in, day = max(sh_day(s) * let_in, fair) * outside, grey = mix(sh_closed(s), sh_grey(s), let_in) * (1.0 - fair) * outside, moon = sh_moon(s) * outside, all_of_it = min(day + grey + moon, 1.0); if (all_of_it <= 0.0) return none;
    float2 uv = pos.xy * p.out_size.zw; float d = depth.sample(sh_near, uv).x; if (d >= 0.995) return none;
    float dist = sh_dist(d, c), here = SH_HERE(dist); if (here <= 0.0) return none;
    day *= here; grey *= here; moon *= here; all_of_it *= here; float3 ray = sh_ray(uv, c), at = ray * dist, look = normalize(ray), l = -normalize(sh_way(c, s));
    float4 g = normals.sample(sh_near, uv), a = paint.sample(sh_near, uv); float3 n = sh_normal(g), sun = sh_sun(s), hue = sun / max(sh_max(sun), 1e-3), up = sh_up(c); float nl = saturate(dot(n, l));
    float2 hv = sh_half(uv, dist, depth, air, c); float w = saturate(air.sample(sh_lin, hv).w), open = saturate(sun_left.sample(sh_lin, hv).w); float3 fog = haze.sample(sh_lin, hv).xyz;
    float3 bare = max(now.xyz - fog, 0.0), full_sun = a.xyz * sun * ((1.0 - a.w) * nl * open), key = min(full_sun, bare / max(w, 0.05));      // no more sun than there is light: a small shadow drawn before this stays
    // What is left is sky light and bounces. Through thick haze it can no longer be told: there it is worked out from the haze's own colour, which is the sky's
    float3 sky_lit = a.xyz * sh_haze(s) * 0.8, rest = mix(sky_lit, max(bare / max(w, 0.05) - key, 0.0), smoothstep(0.15, 0.45, w)); key = mix(full_sun, key, smoothstep(0.15, 0.45, w));
    float has = sh_y(rest) / max(sh_y(a.xyz), 0.02), glows = smoothstep(1.2, 2.2, has / max(sh_y(sun), 1e-3));
    // Skin: rosy, and neither grey nor strong
    float full = (sh_max(a.xyz) - min(a.x, min(a.y, a.z))) / max(sh_max(a.xyz), 1e-3); bool warm = a.x > a.y && a.y > a.z;
    float skin = warm && a.w < 0.1 ? smoothstep(0.30, 0.42, full) * (1.0 - smoothstep(0.62, 0.75, full)) * smoothstep(0.18, 0.32, a.x) * (1.0 - smoothstep(12.0, 25.0, dist)) * (1.0 - smoothstep(0.80, 0.9, a.y / a.x)) : 0.0;
    // Clouds: from the place on the ground toward the sun up to one height, so that their shadows lie as the sun stands
    float cloud = 0.0; if (dist > 18.0 && float(NXR_SH_CLOUDS) > 0.0) {
    float3 o = sh_eye(c) + float3(dot(sh_row(0, c), at), dot(sh_row(1, c), at), dot(sh_row(2, c), at));
    float3 lw = float3(dot(sh_row(0, c), l), dot(sh_row(1, c), l), dot(sh_row(2, c), l));
    float2 q = (o.xz + lw.xz / max(lw.y, 0.25) * (600.0 - o.y) ) / float(NXR_SH_CLOUD_SIZE) + float2(4.0, 3.0) * round(float(NXR_SH_CLOUD_WIND) * 3600.0 / (5.0 * 21.0 * float(NXR_SH_CLOUD_SIZE))) * 21.0 * (p.time / 3600.0);      // the clock starts again every hour and must find the same clouds: the pattern repeats after 21, and an hour is a whole number of times that
    cloud = smoothstep(0.50, 0.66, 0.6 * sh_noise(q, 21.0) + 0.28 * sh_noise(q * 2.0 + 7.0, 42.0) + 0.12 * sh_noise(q * 4.0 + 3.0, 84.0)) * smoothstep(18.0, 60.0, dist) * float(NXR_SH_CLOUDS);     // the person in front keeps the sun
    }
#if NXR_SH_SHOW == 1
    return float4(key, 0.0);
#elif NXR_SH_SHOW == 2
    return float4(rest, 0.0);
#elif NXR_SH_SHOW == 3
    return float4(float3(1.0 - cloud), 0.0);
#elif NXR_SH_SHOW == 4
    return float4(fog, 0.0);
#endif
    // In the shade: how much sun reaches the places around says whether this is a small shadow or the shade of a tree
    float around = 0.0; for (int i = 0; i < 4; i++) { float k = float(i) * 1.5708 + 0.5; around += saturate(sun_left.sample(sh_lin, uv + float2(cos(k) * p.out_size.y * p.out_size.z, sin(k)) * clamp(0.6 / dist, 0.01, 0.12), level(0)).w) / 4.0; }
    float shade = 1.0 - smoothstep(0.15, 0.6, open * smoothstep(0.0, 0.15, nl)), deep = 1.0 - smoothstep(0.1, 0.6, around), rise = dot(n, up);
    // Light from above against dark from below. Under a grey sky everything is shade
    float form = float(NXR_SH_FORM) * max(max(shade * day, grey), 0.6 * moon) * (1.0 - skin * (1.0 - float(NXR_SH_FACE))), above = 0.5 + 0.5 * rise;
    float3 dome = mix(float3(1.0), mix(float3(0.62, 0.52, 0.42), float3(1.35, 1.50, 1.62), above * above), form); dome *= 1.0 + 0.55 * deep * day * float(NXR_SH_FORM);
    // Relief: a dark line in the colour of rock is a crack. Seen from the sun's side, one flank of it is lit and the other not
    float bump = 1.0; if (float(NXR_SH_RELIEF) > 0.0 && dist < 60.0 && nl > 0.02) {
        float3 dx = dfdx(at), dy = dfdy(at);
        // The slope from both sides, each read between pixels. From one pixel to the next (dfdx) fine cloth became a maze of 2 x 2 blocks that flickers as one walks
        #define SH_INK(x, y) log(max(sh_y(paint.sample(sh_lin, uv + float2(x, y) * p.out_size.zw, level(0)).xyz), 0.01))
        float2 dh = clamp(float2(SH_INK(1.5, 0.5) + SH_INK(1.5, -0.5) - SH_INK(-1.5, 0.5) - SH_INK(-1.5, -0.5), SH_INK(0.5, 1.5) + SH_INK(-0.5, 1.5) - SH_INK(0.5, -1.5) - SH_INK(-0.5, -1.5)) / 6.0, -0.6, 0.6);
        #undef SH_INK
        float3 e = cross(dy, n), f = cross(n, dx); float det = dot(dx, e);
        float3 slope = abs(det) > 1e-9 ? (e * dh.x + f * dh.y) / det : float3(0.0); slope *= 0.012 * float(NXR_SH_RELIEF) * (0.4 + dist * 0.12); slope /= max(1.0, length(slope) / 0.6);
        bump = mix(1.0, clamp(saturate(dot(normalize(n - slope), l)) / nl, 0.45, 1.7), (1.0 - smoothstep(25.0, 60.0, dist)) * (1.0 - skin) * (1.0 - glows));
    }
    float low = (1.0 - smoothstep(0.25, 0.65, dot(l, up))) * day; float3 sky = mix(float3(1.0), float3(0.72, 0.95, 1.45), min(float(NXR_SH_COOL) * (1.0 + low), 1.0)); sky /= sh_y(sky);      // a low sun is gold, its shade blue. And it burns out in the game: less of it, in its own colour, since a red sun made cooler turns the sand pink
    float red = day * smoothstep(1.35, 1.8, sun.x / max(sun.z, 1e-3));      // some games colour an evening and leave the sun up
    float3 gild = mix(float3(1.0), float3(0.66, 0.71, 0.45), max(low, red));
    float green = smoothstep(1.02, 1.25, a.y / max(a.x, 1e-3)) * smoothstep(1.1, 1.5, a.y / max(a.z, 1e-3)); sky = mix(sky, float3(1.12, 1.03, 0.62), 0.85 * green);      // blue light on green leaves is teal: they keep their green
    float calm = max(glows, skin * (1.0 - float(NXR_SH_FACE))); float3 to = key * bump * (1.0 + float(NXR_SH_DAPPLE) * deep * day * open) * mix(float(NXR_SH_KEY) * (1.0 - 0.30 * smoothstep(0.30, 0.75, sh_y(a.xyz))) * gild, float3(1.0), calm) * (1.0 - cloud) + rest * mix(float(NXR_SH_FILL) * sky * dome, float3(1.0), calm);
    // Grey weather and night keep their brightness: the sky's light carries form, the moon gets a side it comes from
    if (day < 1.0) {
        float3 dull = (key * 1.7 + rest * dome * 1.15) * float3(1.12, 0.96, 1.22), silver = key * float3(1.55, 1.85, 2.35) * float(NXR_SH_MOON) + rest * dome * mix(float3(0.60, 0.72, 1.0), float3(1.0), calm);
        to = (to * day + mix(dull, now.xyz, calm) * grey + silver * moon) / max(day + grey + moon, 1e-3);
    }
    // What only shows in some places is worked out only there
    float against = saturate(dot(look, l) * 0.5 + 0.5); against *= against * against;
    float2 side = l.xy / max(length(l.xy), 1e-3); float gloss = saturate(g.w), leaf = green * against * float(NXR_SH_LEAF), sheen = 0.0, rim = 0.0;
    if (nl > 0.0 && dist < 200.0 && green < 1.0) sheen = pow(saturate(dot(n, normalize(l - look))), mix(12.0, 90.0, gloss)) * (0.25 + gloss) * nl * (1.0 - green) * (1.0 - skin) * float(NXR_SH_SHEEN) * (1.0 - 0.5 * low) * bump * (1.0 - smoothstep(60.0, 200.0, dist));
    // The edge of light: where the picture falls away behind this place, on the side of the sun. Grass is all edges and gets none
    float turned = smoothstep(-0.1, 0.5, dot(n.xy, side)) * (1.0 - green) * (1.0 - smoothstep(14.0, 40.0, dist));
    // Only where the surface itself turns away: on a flat board the same light is a line drawn around it
    float round_ = smoothstep(0.30, 0.85, 1.0 - saturate(dot(n, -look)));
    if (turned * round_ > 0.0) {
        float px = clamp(0.012 / dist / sh_angle(c).y, p.out_size.w, 0.006), behind = 0.0;
        for (int i = 1; i <= 3; i++) behind += smoothstep(0.5, 1.5, sh_dist(depth.sample(sh_near, uv + float2(side.x * p.out_size.y * p.out_size.z, -side.y) * px * float(i)).x, c) - dist) / 3.0;
        rim = behind * round_ * turned * (0.35 + 0.65 * against) * float(NXR_SH_RIM);
    }
    if (leaf + sheen + rim > 0.002) {
        to += sun * gild / M_PI_F * (open * (1.0 - cloud)) * (a.xyz * float3(1.25, 1.15, 0.45) * leaf + sheen * mix(float3(0.35), a.xyz * 2.0, a.w) + rim * mix(hue, a.xyz * 2.0, 0.35));
    }
    // The open side of a figure in the shade: far land or sky beside it lights its edge
    float3 dome_light = sh_haze(s) * mix(float3(0.75, 0.95, 1.35), float3(1.0), 0.5 * low); float still = max(shade * day, max(0.15 * grey, 0.8 * moon));
    if (float(NXR_SH_OPEN) > 0.0 && dist < 25.0 && still * (1.0 - green) * round_ > 0.02) {
        float edge = 0.0, px = clamp(0.010 / dist / sh_angle(c).y, p.out_size.w, 0.005); const float2 way[3] = {float2(0.0, 1.0), float2(-0.9, 0.3), float2(0.9, 0.3)};
        for (int i = 0; i < 3; i++) { float out = saturate(dot(n.xy, way[i]) * 1.5 - 0.1); if (out <= 0.0) continue;
            float open_air = 0.0; for (int j = 1; j <= 3; j++) open_air += smoothstep(6.0, 25.0, sh_dist(depth.sample(sh_near, uv + float2(way[i].x * p.out_size.y * p.out_size.z, -way[i].y) * px * 0.7 * float(j)).x, c) - dist) / 3.0;      // three steps, so that it fades inward
            edge = max(edge, out * open_air); }
        to += dome_light * (edge * round_ * still * (1.0 - green) * float(NXR_SH_OPEN) * mix(1.0, 0.5, skin)) * (0.25 + a.xyz);
    }
    // Rain on stone, wood and leaves: at a flat angle they show the sky
    float wet = saturate(weather.r[1].w) * grey * float(NXR_SH_WET); if (wet > 0.0) { float side_on = 1.0 - saturate(dot(n, -look)); float flat_ = side_on * side_on; flat_ *= flat_ * side_on; to = to * (1.0 - 0.30 * wet) + dome_light * (wet * (0.02 + 0.55 * flat_) * saturate(0.25 + 0.75 * rise) * (1.0 - smoothstep(40.0, 120.0, dist))); }
    // The haze again, less of it
    float toward = saturate(dot(look, l)); toward *= toward; toward *= toward; float keep = min(mix(float(NXR_SH_HAZE), float(NXR_SH_HAZE_FAR), sh_far(dist)) + float(NXR_SH_HAZE_SUN) * toward * smoothstep(20.0, 300.0, dist), 1.0); keep = mix(max(keep, 0.55), keep, day);      // rain and night keep more of their air
    // From high up all land is far, and it ends in plain view: there the game's haze is what joins it to the sky. Without it the land is raw green with a hard edge
    keep = max(keep, sh_high(c) * smoothstep(600.0, 2400.0, dist) * mix(0.75, 1.0, smoothstep(2400.0, 6500.0, dist)));
    return float4(mix(now.xyz, to * (1.0 - (1.0 - w) * keep) + fog * keep, all_of_it), 0.0);
}

// A quarter of the size: what is bright enough to glow, held down so that one dot does not flicker
kernel void sh_small(texture2d<float, access::write> out [[texture(0)]], texture2d<float> scene [[texture(1)]], constant nst_params& p [[buffer(0)]], constant sh_block& c [[buffer(1)]], constant sh_block& s [[buffer(2)]] SH_WIND(3), uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float from = mix(float(NXR_SH_GLOW_FROM), 0.45, sh_moon(s) * (1.0 - SH_NEAR_ROOM));     // at night a lamp is bright enough
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; float3 sum = 0.0; float all = 0.0;
    for (int i = 0; i < 4; i++) { float3 c = min(scene.sample(sh_lin, uv + (float2(i & 1, i >> 1) - 0.5) * p.out_size.zw * 0.5, level(0)).xyz, 12.0); float w = 1.0 / (1.0 + sh_max(c)); sum += c * w; all += w; }
    float3 b = sum / all; float top = sh_max(b); out.write(float4(b * max(top - from, 0.0) / max(top, 1e-4), 1.0), q);
}
// The soft part of the glow, twice: close around the light, then wide. The first one unsoftened drew a pale line around rock before bright water
kernel void sh_wide(texture2d<float, access::write> out [[texture(0)]], texture2d<float> in [[texture(1)]], constant nst_params& p [[buffer(0)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; float3 sum = 0.0; float all = 0.0;
    for (int y = -2; y <= 2; y++) for (int x = -2; x <= 2; x++) { float w = exp(-0.40 * float(x * x + y * y)); sum += w * in.sample(sh_lin, uv + float2(x, y) * 1.7 * p.out_size.zw, level(0)).xyz; all += w; }     // each look between two dots stands for both
    out.write(float4(sum / all, 1.0), q);
}
static inline float sh_blur(float dist, float focus) { return float(NXR_SH_LENS) * smoothstep(1.3, 6.0, dist / max(focus, 0.5)) * (1.0 - smoothstep(9.0, 14.0, focus)); }       // nobody near: no blur
static inline float sh_focus(texture2d<float> depth, constant sh_block& c)
{
    if (float(NXR_SH_FOCUS) > 0.0) return float(NXR_SH_FOCUS);
    float m = 1e5; for (int i = 0; i < 9; i++) m = min(m, sh_dist(depth.sample(sh_near, float2(0.5 + float(i % 3 - 1) * 0.02, 0.5 + float(i / 3) * 0.08), level(0)).x, c)); return m;
}
// Half size: the picture behind, out of focus; w is how much
kernel void sh_lens(texture2d<float, access::write> out [[texture(0)]], texture2d<float> scene [[texture(1)]], texture2d<float> depth [[texture(2)]], constant nst_params& p [[buffer(0)]], constant sh_block& c [[buffer(1)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy)) || float(NXR_SH_LENS) <= 0.0) return;
    float2 uv = (float2(q) + 0.5) * p.out_size.zw; float f = sh_focus(depth, c), mine = sh_blur(sh_dist(depth.sample(sh_near, uv, level(0)).x, c), f); float3 sum = scene.sample(sh_lin, uv, level(0)).xyz; float all = 1.0;
    if (mine > 0.0005) for (int i = 0; i < 24; i++) {
        float r = sqrt((float(i) + 0.5) / 24.0), t = float(i) * 2.39996; float2 u = uv + float2(cos(t) * p.out_size.y * p.out_size.z, sin(t)) * r * mine; float theirs = sh_blur(sh_dist(depth.sample(sh_near, u, level(0)).x, c), f);
        float3 e = min(scene.sample(sh_lin, u, level(0)).xyz, 8.0); float w = smoothstep(0.0, 0.5 * r * mine + 1e-5, theirs) * (1.0 + sh_max(e)); sum += e * w; all += w;      // bright dots become discs, and nobody in front bleeds back
    }
    out.write(float4(sum / all, saturate(mine / max(float(NXR_SH_LENS) * 0.25, 1e-5))), q);
}
fragment float4 sh_focus_put(float4 pos [[position]], texture2d<float> lens [[texture(0)]], constant nst_params& p [[buffer(0)]])
{
    if (sh_off(p) || float(NXR_SH_LENS) <= 0.0) return float4(0.0, 0.0, 0.0, 1.0);
    float4 b = lens.sample(sh_lin, pos.xy * p.out_size.zw); return float4(b.xyz * b.w, 1.0 - b.w);
}
// The sky: deeper and bluer toward the top and away from the sun
static inline float3 sh_sky(float3 x, float to, float rise, float high_sun, float day, float aloft)
{
    // First its exposure: a cream veil is a coloured sky that lies past the end of the tone curve. The sun's own disc stays
    float y = sh_y(x), held = y / (1.0 + float(NXR_SH_BURN) * day * 1.6 * max(y - 0.25, 0.0)); x *= mix(held / max(y, 1e-4), 1.0, smoothstep(6.0, 14.0, y));
    // Then its colour, from the hour: blue overhead, and with a low sun gold and rose along the ground. Clouds are what has little colour of its own by day: they stay bright, and gain by the contrast
    float low = 1.0 - smoothstep(0.25, 0.65, high_sun), top = sh_max(x), full = (top - min(x.x, min(x.y, x.z))) / max(top, 1e-4), clear = smoothstep(0.10, 0.35, full);
    float high = smoothstep(0.03, 0.55, rise); float3 day_sky = mix(float3(0.80, 0.95, 1.08), float3(0.34, 0.66, 1.15), high); x *= mix(float3(1.0), mix(float3(0.95, 0.97, 1.02), day_sky, clear), float(NXR_SH_SKY) * day * (1.0 - low));
    // From high up a broad cream band lies over the horizon, and held down it is a dull grey: there it is pale blue air, which gives way to the land's own blue further down
    float band = aloft * day * (1.0 - low) * (1.0 - smoothstep(0.03, 0.32, rise)); float3 pale = float3(0.66, 0.98, 1.42); x = mix(x, pale / sh_y(pale) * sh_y(x) * 1.2, 0.85 * band);
    // With a low sun the game's sky is one cream: its colour is set by height and by the way to the sun, its brightness, and so every cloud, stays the game's
    float3 eve = mix(mix(float3(1.00, 0.50, 0.52), float3(1.45, 0.80, 0.30), pow(to, 5.0)), mix(float3(0.16, 0.36, 0.95), float3(0.55, 0.45, 0.80), pow(to, 8.0)), smoothstep(0.02, 0.38, rise)); y = sh_y(x);
    x = mix(x, eve / sh_y(eve) * y * mix(0.70, 0.30, smoothstep(0.02, 0.45, rise) * (1.0 - 0.7 * pow(to, 8.0))), 0.85 * float(NXR_SH_SKY) * day * low);
    return x;
}
fragment float4 sh_finish(float4 pos [[position]], float4 now [[color(0)]], texture2d<float> near_glow [[texture(0)]], texture2d<float> far_glow [[texture(1)]], texture2d<float> depth [[texture(2)]],
#if NXR_SH_AIR_PIC
                          texture2d<float> air_left [[texture(3)]],
#endif
#if NXR_SH_CLOUD_PIC
                          texture2d<float> clouds [[texture(3 + NXR_SH_AIR_PIC)]],
#endif
#if NXR_SH_NEAR_PIC
                          texture2d<float> near_by [[texture(3 + NXR_SH_AIR_PIC + NXR_SH_CLOUD_PIC)]],
#endif
                          constant nst_params& p [[buffer(0)]], constant sh_block& c [[buffer(1)]], constant sh_block& s [[buffer(2)]]
#if NXR_SUN_OPEN >= 0
                          , constant sh_block& weather [[buffer(3)]]
#endif
                          SH_WIND(3 + (NXR_SUN_OPEN >= 0))
                          )
{
    const float4 none = float4(0.0, 0.0, 0.0, 1.0); if (sh_off(p) || NXR_SH_SHOW > 0 && NXR_SH_SHOW < 5) return none;
    float2 uv = pos.xy * p.out_size.zw; float outside = 1.0 - SH_ROOM, let_in = SH_OPEN, fair = sh_fair(s) * let_in, day = max(sh_day(s) * let_in, fair) * outside, grey = mix(sh_closed(s), sh_grey(s), let_in) * (1.0 - fair) * outside, moon = sh_moon(s) * outside; float3 x = now.xyz;
#if NXR_SH_NEAR_PIC
    // What hangs in the air near by is taken off and put back at the end: a cloud around the player veils the deeper sky and our clouds as it veils the trees
    // Two things in it belong to the sky and are graded with it: far shapes as blue as the sky they stand in, and the closed cover of a grey day, which our clouds take the place of
    float4 veil_near = near_by.sample(sh_lin, uv); float own = (1.0 - grey) * (1.0 - smoothstep(0.12, 0.40, (veil_near.z - veil_near.x) / max(sh_max(veil_near.xyz), 1e-4)));
    float through = mix(1.0, saturate(veil_near.w), own); x = max(x - veil_near.xyz * own, 0.0) / max(through, 0.05); const float3 before = x;
#endif
    float dist = sh_dist(depth.sample(sh_near, uv).x, c), here = SH_HERE(dist); day *= here; grey *= here; moon *= here;
    if (day + grey + moon > 0.0) {
        float3 look = normalize(sh_ray(uv, c)), l = -normalize(sh_way(c, s)), sun = sh_sun(s), haze = sh_haze(s);
        float to = saturate(dot(look, l) * 0.5 + 0.5), rise = saturate(dot(look, sh_up(c))); float level = max(sh_y(haze), 0.05);
        float3 blue = float3(0.55, 0.90, 1.75) * level, gold = sun / max(sh_max(sun), 1e-3) * float3(1.0, 0.88, 0.70) * level * 2.6; float3 air = mix(blue, gold, pow(to, 6.0));
        // How much of what is seen here is haze: the sky is all of it, a far island most of it. The haze is graded as the sky behind it is, or the far land would stand before a deep sky as pale paper
#if NXR_SH_AIR_PIC
        float w = dist >= float(NXR_SH_SKY_FROM) ? 0.0 : saturate(air_left.sample(sh_lin, uv).w); if (w > 0.0 && w < 0.97) w = saturate(air_left.sample(sh_lin, sh_half(uv, dist, depth, air_left, c)).w);
#else
        float w = 1.0 - smoothstep(float2(NXR_SH_HAZE_LAND).x, float2(NXR_SH_HAZE_LAND).y, dist);      // no such picture: haze grows with the distance alone
#endif
        float veil = dist >= float(NXR_SH_SKY_FROM) ? 1.0 : smoothstep(0.05, 0.85, 1.0 - w);
        if (veil < 1.0) { float part = float(NXR_SH_AIR) * day * (1.0 - exp(-max(dist - 80.0, 0.0) / float(NXR_SH_AIR_FAR) * 2.0)); x = mix(x, air, part * (1.0 - veil)); }
        if (veil > 0.0) {
            float3 graded = sh_sky(x, to, rise, dot(l, sh_up(c)), day, sh_high(c) * (1.0 - smoothstep(0.0, 0.16, -dot(look, sh_up(c)))) * (1.0 - smoothstep(1.15, 1.40, sun.x / max(sun.z, 1e-3))));
            // A grey sky: its own light and dark pulled apart around its mean, darker overhead, so that breaks in the cloud shine. At night deeper, and blue
            if (grey > 0.0) { float y = max(sh_y(graded), 1e-4), mean = max(sh_y(haze) * 0.32, 0.02), k = clamp(pow(y / mean, 1.1), 0.5, 2.6) * mix(1.25, 0.70, smoothstep(0.05, 0.6, rise)); graded = mix(graded, mix(float3(y), graded, 1.15) * float3(1.02, 0.97, 1.28) * k, grey * (dist >= float(NXR_SH_SKY_FROM) ? 1.0 : 0.6)); }
            if (moon > 0.0) graded *= mix(float3(1.0), mix(float3(0.80, 0.92, 1.20), float3(0.42, 0.55, 0.95), smoothstep(0.03, 0.6, rise)), moon);
            x = mix(x, graded, veil);
        }
#if NXR_SH_CLOUD_PIC
        if (dist >= float(NXR_SH_SKY_FROM)) { float4 heaps = clouds.sample(sh_lin, uv); if (NXR_SHELTER) heaps = mix(float4(0.0, 0.0, 0.0, 1.0), heaps, outside); x = x * heaps.w + heaps.xyz; }      // behind all land, in front of the sky, and not graded with it
#endif
    }
#if NXR_SH_NEAR_PIC
    x = max(now.xyz + (x - before) * through, 0.0);      // only the change goes on: where the small layer and the full picture do not meet exactly, nothing shows
#endif
    // Glow gives way on what is much darker than it: a rock before bright water keeps its edge and gets no pale line
    float3 glow = (0.45 * near_glow.sample(sh_lin, uv).xyz + 0.55 * far_glow.sample(sh_lin, uv).xyz) * (float(NXR_SH_GLOW) * (1.0 + 1.5 * moon)); float under = sh_y(x) + 0.02 + 0.3 * moon; x += glow * (under / (under + float(NXR_SH_GLOW_HOLD) * sh_y(glow)));
    // The film curve, worked out on the screen's brightness and taken back through the game's own tone curve
    float how = max(mix(0.25, 1.0, day), 0.3 * grey), y = max(sh_y(x), 1e-5), on = sqrt(1.0 - exp(-float(NXR_TONE) * y)), k = on < float(NXR_SH_PIVOT) ? float(NXR_SH_PIVOT) * pow(on / float(NXR_SH_PIVOT), 1.0 + 0.9 * float(NXR_SH_CURVE) * how) : 1.0 - (1.0 - float(NXR_SH_PIVOT)) * pow((1.0 - on) / (1.0 - float(NXR_SH_PIVOT)), 1.0 + 0.7 * float(NXR_SH_CURVE) * how);
    k = min(k, max(on, 0.965)); x *= -log(max(1.0 - k * k, 1e-4)) / float(NXR_TONE) / y;
    float y2 = sh_y(x), top = sh_max(x), full = (top - min(x.x, min(x.y, x.z))) / max(top, 1e-4); x = max(y2 + (x - y2) * (1.0 + float(NXR_SH_COLOUR) * how * (1.0 - full) * smoothstep(0.02, 0.12, full) * (x.x > x.y && x.y > x.z ? 0.35 : 1.0)), 0.0);      // richer colour alone turns an evening orange: warm parts get a third
    return float4(x, 0.0);
}
