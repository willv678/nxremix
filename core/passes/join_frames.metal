// nxr join_frames: several frames put together into one picture, for edges without stairs and fine things that do not flicker. An added pass (docs/added_passes.md).
// The host moves the game's view by a part of a pixel each frame (`"jitter": true` at the step jf_keep), so eight frames in a row see eight places inside every pixel. jf_keep takes that shift out again,
// finds where each pixel was in the frame before from its distance and the two cameras, and mixes a little of the new frame into what is kept. Things that move by themselves (people, grass, cloth) have no
// such way back: what is kept must stay within the colours around the pixel in the new frame, so nothing is drawn where it no longer is.
//   jf_camera   this frame's camera, kept for the next one
//   jf_keep     the joined picture; it is its own next input
//   jf_put      puts it in place of the game's own smoothed picture, with the sharpness that joining takes away and the last stairs smoothed: do not add `finish` for edges beside it
// The picture is taken to be tone-mapped and gamma-coded, 0 to 1. Put it before the game draws its HUD.
#include <metal_stdlib>
using namespace metal;
#ifndef NXR_CAM_RANGE
#define NXR_CAM_RANGE 14       // the camera's rows, as in clouds.metal
#endif
#ifndef NXR_CAM_VIEW
#define NXR_CAM_VIEW 17
#endif
#ifndef NXR_CAM_TO_WORLD
#define NXR_CAM_TO_WORLD 11
#endif
#ifndef NXR_JF_NEW
#define NXR_JF_NEW 0.08        // how much of the new frame goes in, standing still
#endif
#ifndef NXR_JF_FAST
#define NXR_JF_FAST 0.20       // and where the picture moves 20 pixels a frame or more
#endif
#ifndef NXR_JF_ROOM
#define NXR_JF_ROOM 1.25       // how far from the mean of the pixels around the kept colour may be, in their spread. Lower: fewer trails, more flicker
#endif
#ifndef NXR_JF_LIVE
#define NXR_JF_LIVE 0.75       // how much of the new frame goes in where things move by themselves (grass in the wind): what was kept there is of little use and would smear
#endif
#ifndef NXR_JF_SHARP
#define NXR_JF_SHARP 0.35      // sharpness given back at the end, never past what the pixels around hold
#endif
#ifndef NXR_JF_EDGE
#define NXR_JF_EDGE 0.06       // the last smoothing: how much of the brighter side two pixels must differ to be an edge
#endif
#ifndef NXR_JF_DARK
#define NXR_JF_DARK 0.012      // and by how much at least
#endif
#ifndef NXR_JF_THIN
#define NXR_JF_THIN 0.4        // smoothing of single pixels: ropes, far railings
#endif
struct nst_params { float4 out_size, in_size; uint frame, prev_ok; float time; uint shake; };
struct jf_block { float4 r[64]; };
constexpr sampler jf_near(coord::normalized, address::clamp_to_edge, filter::nearest);
constexpr sampler jf_lin(coord::normalized, address::clamp_to_edge, filter::linear);
constant float2 jf_places[9] = {float2(0), float2(0, -1.0/6), float2(-.25, 1.0/6), float2(.25, -7.0/18), float2(-.375, -1.0/18), float2(.125, 5.0/18), float2(-.125, -5.0/18), float2(.375, 1.0/18), float2(-.4375, 7.0/18)};   // nst_places of the host, 0: not moved
static inline float2 jf_half(constant jf_block& c) { return abs(c.r[NXR_CAM_VIEW].xy); }
static inline float3 jf_row(int i, constant jf_block& c) { return c.r[NXR_CAM_TO_WORLD + i].xyz; }
static inline float3 jf_eye(constant jf_block& c) { return float3(c.r[NXR_CAM_TO_WORLD].w, c.r[NXR_CAM_TO_WORLD + 1].w, c.r[NXR_CAM_TO_WORLD + 2].w); }
static inline float3 jf_in(float3 c) { return float3(dot(c, float3(0.25, 0.5, 0.25)), 0.5 * (c.r - c.b), dot(c, float3(-0.25, 0.5, -0.25))); }
static inline float3 jf_out(float3 c) { return float3(c.x + c.y - c.z, c.x + c.z, c.x - c.y - c.z); }

kernel void jf_camera(texture2d<float, access::write> out [[texture(0)]], constant nst_params& p [[buffer(0)]], constant jf_block& c [[buffer(1)]], uint2 q [[thread_position_in_grid]])
{
    if (q.y > 0 || q.x > 13) return;
    float v = q.x < 2 ? jf_half(c)[q.x] : q.x < 11 ? jf_row(int(q.x - 2) / 3, c)[(q.x - 2) % 3] : jf_eye(c)[q.x - 11]; out.write(float4(v), q);
}
// Catmull-Rom in five samples: a plain linear one would blur a little more every frame
static inline float4 jf_past(texture2d<half> t, float2 uv, float2 size)
{
    float2 at = uv * size, mid = floor(at - 0.5) + 0.5, f = at - mid, w0 = f * (-0.5 + f * (1.0 - 0.5 * f)), w1 = 1.0 + f * f * (-2.5 + 1.5 * f), w2 = f * (0.5 + f * (2.0 - 1.5 * f)), w3 = f * f * (-0.5 + 0.5 * f), w12 = w1 + w2;
    float2 a = (mid - 1.0) / size, b = (mid + w2 / w12) / size, d = (mid + 2.0) / size;
    half4 r = t.sample(jf_lin, float2(b.x, a.y), level(0)) * (half) (w12.x * w0.y) + t.sample(jf_lin, float2(a.x, b.y), level(0)) * (half)(w0.x * w12.y) + t.sample(jf_lin, b, level(0)) * (half)(w12.x * w12.y)
             + t.sample(jf_lin, float2(d.x, b.y), level(0)) * (half)(w3.x * w12.y) + t.sample(jf_lin, float2(b.x, d.y), level(0)) * (half)(w12.x * w3.y);
    return float4(r) / (w12.x * w0.y + w0.x * w12.y + w12.x * w12.y + w3.x * w12.y + w12.x * w3.y);
}
// how far a kept colour is outside what the pixels around hold
static inline float jf_miss(float3 off, float3 half_) { float3 past = max(abs(off) - half_, 0.0); return max(past.x, 2.0 * max(past.y, past.z)); }
kernel void jf_keep(texture2d<float, access::write> out [[texture(0)]], texture2d<half> now [[texture(1)]], texture2d<half> was [[texture(2)]], texture2d<float> depth [[texture(3)]], texture2d<float> cam [[texture(4)]],
                    constant nst_params& p [[buffer(0)]], constant jf_block& c [[buffer(1)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float2 uv = (float2(q) + 0.5) * p.out_size.zw, j = jf_places[min(p.shake, 8u)]; int2 end = int2(p.out_size.xy) - 1;
    float3 x = 0.0, crisp = 0.0, mean = 0.0, sq = 0.0, least = 1e3, most = -1e3; float all_w = 0.0, all_c = 0.0, d = 1.0; float2 at = uv;
    for (int b = -1; b <= 1; b++) for (int a = -1; a <= 1; a++) {
        float3 n = jf_in((float3)now.read(uint2(clamp(int2(q) + int2(a, b), int2(0), end))).rgb); float2 o = float2(a, b) - j; float w = exp(-2.3 * dot(o, o)), v = exp(-6.0 * dot(o, o));
        x += n * w; all_w += w; crisp += n * v; all_c += v; mean += n; sq += n * n; least = min(least, n); most = max(most, n);
        if (abs(a) == abs(b)) { float2 u = uv + float2(a, b) * p.out_size.zw; float e = depth.sample(jf_near, u, level(0)).x; if (e < d) { d = e; at = u; } }     // the nearest thing around: an edge moves with what is in front
    }
    x /= all_w; crisp /= all_c; mean /= 9.0; float3 r = x; float live = 0.0;
    if (p.prev_ok) {
        float v[14]; for (uint i = 0; i < 14; i++) v[i] = cam.read(uint2(i, 0)).x;
        float z = d * (c.r[NXR_CAM_RANGE].y - c.r[NXR_CAM_RANGE].x) + c.r[NXR_CAM_RANGE].x; float2 h = jf_half(c);
        float3 see = float3((at * 2.0 - 1.0) * h * float2(1.0, -1.0), -1.0) * z, far = float3(dot(jf_row(0, c), see), dot(jf_row(1, c), see), dot(jf_row(2, c), see)) + (jf_eye(c) - float3(v[11], v[12], v[13]));
        float3 e = float3(v[2] * far.x + v[5] * far.y + v[8] * far.z, v[3] * far.x + v[6] * far.y + v[9] * far.z, v[4] * far.x + v[7] * far.y + v[10] * far.z);
        float2 u = float2(e.x / max(-e.z, 1e-4) / max(v[0], 1e-4), -e.y / max(-e.z, 1e-4) / max(v[1], 1e-4)) * 0.5 + 0.5, way = u - at; u = uv + way;
        if (e.z < 0.0 && all(u > 0.0) && all(u < 1.0)) {
            float3 room = sqrt(max(sq / 9.0 - mean * mean, 0.0)) * float(NXR_JF_ROOM) + 0.002, lo = max(least, mean - room), hi = min(most, mean + room), m = 0.5 * (lo + hi), half_ = 0.5 * (hi - lo) + 1e-5;
            float2 size = float2(was.get_width(), was.get_height()); float4 k4 = float4(was.sample(jf_lin, u, level(0))); bool rough = k4.a > 0.35; if (!rough) k4 = jf_past(was, u, size);      // where the game's own picture is shown, one sample does; 
            float3 k = jf_in(saturate(k4.rgb)); live = saturate(k4.a); float miss = jf_miss(k - m, half_);
            // The one you play stays where they are on the screen while the world goes by: where the way back through the world does not fit, the same place of the picture may
            if (miss > 0.01 && length(way * p.out_size.xy) > 0.5) { float4 s4 = float4(was.sample(jf_lin, uv, level(0))); float3 s = jf_in(saturate(s4.rgb)); float sm = jf_miss(s - m, half_); if (sm < 0.5 * miss) { k = s; miss = sm; live = saturate(s4.a); way = 0.0; } }
            float3 off = k - m; float over = max(abs(off.x) / half_.x, max(abs(off.y) / half_.y, abs(off.z) / half_.z)); if (over > 1.0) k = m + off / over;
            live = max(mix(live, smoothstep(0.01, 0.05, miss), 0.15), 0.35 * smoothstep(0.05, 0.15, miss));      // how often the kept colour did not fit here of late: now and then and by little at an edge that stands still, always in moving grass. Far off: at once
            float fast = saturate(length(way * p.out_size.xy) / 20.0); float alone = smoothstep(0.08, 0.35, live); r = mix(k, mix(x, crisp, alone), mix(mix(float(NXR_JF_NEW), float(NXR_JF_FAST), fast), float(NXR_JF_LIVE), alone));
        }
    }
    out.write(float4(saturate(jf_out(r)), live), q);
}
static inline float jf_y(float3 c) { return dot(c, float3(0.299, 0.587, 0.114)); }
// One picture's own smoothing and sharpness, as fn_make of finish.metal does it: along an edge to both of its ends, and by how near the closer end is toward the other side (FXAA 3.11's idea)
static inline float3 jf_edge(texture2d<half> pic, float2 uv, float2 px, float sharp)
{
#define JF_AT(x, y) float3(pic.sample(jf_lin, uv, level(0), int2(x, y)).rgb)
#define JF_Y(at) jf_y(float3(pic.sample(jf_lin, at, level(0)).rgb))
    float3 m = JF_AT(0, 0), n = JF_AT(0, -1), s = JF_AT(0, 1), w = JF_AT(-1, 0), e = JF_AT(1, 0), c = m; float moved = 0.0;
    float lm = jf_y(m), ln = jf_y(n), ls = jf_y(s), lw = jf_y(w), le = jf_y(e), hi = max(lm, max(max(ln, ls), max(lw, le))), lo = min(lm, min(min(ln, ls), min(lw, le))), range = hi - lo;
    if (range > max(float(NXR_JF_DARK), hi * float(NXR_JF_EDGE))) {
        float nw = jf_y(JF_AT(-1, -1)), ne = jf_y(JF_AT(1, -1)), sw = jf_y(JF_AT(-1, 1)), se = jf_y(JF_AT(1, 1));
        float across = abs(nw + sw - 2.0 * lw) + 2.0 * abs(ln + ls - 2.0 * lm) + abs(ne + se - 2.0 * le), down = abs(nw + ne - 2.0 * ln) + 2.0 * abs(lw + le - 2.0 * lm) + abs(sw + se - 2.0 * ls);
        bool flat = across >= down; float a = flat ? ln : lw, b = flat ? ls : le, ga = abs(a - lm), gb = abs(b - lm); bool up = ga >= gb;
        float2 to = (flat ? float2(0.0, px.y) : float2(px.x, 0.0)) * (up ? -1.0 : 1.0), along = flat ? float2(px.x, 0.0) : float2(0.0, px.y), at = uv + 0.5 * to;
        float mid = 0.5 * (lm + (up ? a : b)), stop = 0.25 * max(ga, gb), d0 = 0.0, d1 = 0.0, e0 = 0.0, e1 = 0.0; bool f0 = false, f1 = false;
        const int hops = 13; const float hop[13] = {1.0, 1.0, 1.0, 1.5, 2.0, 2.0, 2.0, 4.0, 4.0, 8.0, 8.0, 12.0, 14.0};
        for (int i = 0; i < hops && !(f0 && f1); i++) {
            if (!f0) { d0 += hop[i]; e0 = JF_Y(at - along * d0) - mid; f0 = abs(e0) >= stop; }
            if (!f1) { d1 += hop[i]; e1 = JF_Y(at + along * d1) - mid; f1 = abs(e1) >= stop; }
        }
        float end = d0 < d1 ? e0 : e1; moved = ((end < 0.0) != (lm < mid)) ? 0.5 - min(d0, d1) / (d0 + d1) : 0.0;
        float thin = saturate(abs((2.0 * (ln + ls + lw + le) + nw + ne + sw + se) / 12.0 - lm) / range); thin = thin * thin * (3.0 - 2.0 * thin);
        moved = max(moved, thin * thin * float(NXR_JF_THIN)); c = float3(pic.sample(jf_lin, uv + to * moved, level(0)).rgb);
    }
    return clamp(c + (m - 0.25 * (n + s + w + e)) * sharp * saturate(1.0 - 4.0 * moved), min(m, min(min(n, s), min(w, e))), max(m, max(max(n, s), max(w, e))));
}
// The joined picture where it stands; where things move by themselves the game's own smoothed picture stays: no worse than it was
fragment float4 jf_put(float4 pos [[position]], float4 own [[color(0)]], texture2d<half> done [[texture(0)]], constant nst_params& p [[buffer(0)]])
{
    float alone = smoothstep(0.08, 0.35, float(done.read(uint2(pos.xy)).a)); if (alone > 0.99) return float4(own.rgb, 0.0);
    return float4(mix(jf_edge(done, pos.xy * p.out_size.zw, p.out_size.zw, float(NXR_JF_SHARP)), own.rgb, alone), 0.0);
}
