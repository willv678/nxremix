// nxr finish: the last touch on the finished picture, before the game draws its HUD on it: smooth edges, a little sharpness, richer colour, no bands. An added pass (docs/added_passes.md).
// It needs nothing but the picture, so it works for every tone map a game picks, where a patch of one shader covers one place. `fn_make` reads the game's target, `fn_put` puts the result back.
// The picture is taken to be tone-mapped and gamma-coded, 0 to 1.
#include <metal_stdlib>
using namespace metal;
#ifndef NXR_FN_EDGE
#define NXR_FN_EDGE 0.09       // how much of the brighter side two pixels must differ to be an edge
#endif
#ifndef NXR_FN_DARK
#define NXR_FN_DARK 0.03       // and by how much at least: lower finds the seams of dark boards
#endif
#ifndef NXR_FN_LONG
#define NXR_FN_LONG 0          // 1: follow an edge for 60 pixels instead of 20, for lines that are almost upright or level at 4K
#endif
#ifndef NXR_FN_THIN
#define NXR_FN_THIN 0.4        // smoothing of single pixels: ropes, far railings
#endif
#ifndef NXR_FN_SHARP
#define NXR_FN_SHARP 0.35      // sharpness away from edges
#endif
#ifndef NXR_FN_CONTRAST
#define NXR_FN_CONTRAST 0.45   // deeper darks and clearer lights; black and white stay where they are
#endif
#ifndef NXR_FN_PIVOT
#define NXR_FN_PIVOT 0.45      // the brightness that contrast leaves alone
#endif
#ifndef NXR_FN_COLOUR
#define NXR_FN_COLOUR 0.22     // richer colour, most where there is little: what is vivid already stays as it is
#endif
#ifndef NXR_FN_LEAF
#define NXR_FN_LEAF 0.0        // dull yellow-brown grass and moss turn this much toward green, 0 to 1: richer colour alone makes them orange. Wood, skin, stone and clear yellow stay
#endif
#ifndef NXR_FN_GRAIN
#define NXR_FN_GRAIN 0.0018    // noise against bands in skies
#endif
#ifndef NXR_FN_SPLIT
#define NXR_FN_SPLIT 0         // 1: the left half stays the game's own, to compare
#endif
struct nst_params { float4 out_size, in_size; uint frame, prev_ok, pad[2]; };
constexpr sampler fn_lin(coord::normalized, address::clamp_to_edge, filter::linear);
static inline float fn_y(float3 c) { return dot(c, float3(0.299, 0.587, 0.114)); }

kernel void fn_make(texture2d<float, access::write> out [[texture(0)]], texture2d<float> pic [[texture(1)]], constant nst_params& p [[buffer(0)]], uint2 q [[thread_position_in_grid]])
{
    if (any(q >= uint2(p.out_size.xy))) return;
    float2 px = p.out_size.zw, uv = (float2(q) + 0.5) * px;
    float3 m = pic.sample(fn_lin, uv, level(0)).rgb, n = pic.sample(fn_lin, uv, level(0), int2(0, -1)).rgb, s = pic.sample(fn_lin, uv, level(0), int2(0, 1)).rgb,
           w = pic.sample(fn_lin, uv, level(0), int2(-1, 0)).rgb, e = pic.sample(fn_lin, uv, level(0), int2(1, 0)).rgb;
    float lm = fn_y(m), ln = fn_y(n), ls = fn_y(s), lw = fn_y(w), le = fn_y(e), hi = max(lm, max(max(ln, ls), max(lw, le))), lo = min(lm, min(min(ln, ls), min(lw, le))), range = hi - lo;
    float3 c = m; float moved = 0.0;
    if (range > max(float(NXR_FN_DARK), hi * float(NXR_FN_EDGE))) {
        // Along the edge to both of its ends; how near the closer end is says how far this pixel leans to the other side (FXAA 3.11's idea)
        float nw = fn_y(pic.sample(fn_lin, uv, level(0), int2(-1, -1)).rgb), ne = fn_y(pic.sample(fn_lin, uv, level(0), int2(1, -1)).rgb), sw = fn_y(pic.sample(fn_lin, uv, level(0), int2(-1, 1)).rgb), se = fn_y(pic.sample(fn_lin, uv, level(0), int2(1, 1)).rgb);
        float across = abs(nw + sw - 2.0 * lw) + 2.0 * abs(ln + ls - 2.0 * lm) + abs(ne + se - 2.0 * le), down = abs(nw + ne - 2.0 * ln) + 2.0 * abs(lw + le - 2.0 * lm) + abs(sw + se - 2.0 * ls);
        bool flat = across >= down; float a = flat ? ln : lw, b = flat ? ls : le, ga = abs(a - lm), gb = abs(b - lm); bool up = ga >= gb;
        float2 to = (flat ? float2(0.0, px.y) : float2(px.x, 0.0)) * (up ? -1.0 : 1.0), along = flat ? float2(px.x, 0.0) : float2(0.0, px.y), at = uv + 0.5 * to;
        float mid = 0.5 * (lm + (up ? a : b)), stop = 0.25 * max(ga, gb), d0 = 0.0, d1 = 0.0, e0 = 0.0, e1 = 0.0; bool f0 = false, f1 = false;
#if NXR_FN_LONG
        const int hops = 13; const float hop[13] = {1.0, 1.0, 1.0, 1.5, 2.0, 2.0, 2.0, 4.0, 4.0, 8.0, 8.0, 12.0, 14.0};
#else
        const int hops = 8; const float hop[8] = {1.0, 1.0, 1.0, 1.5, 2.0, 2.0, 4.0, 8.0};
#endif
        for (int i = 0; i < hops && !(f0 && f1); i++) {
            if (!f0) { d0 += hop[i]; e0 = fn_y(pic.sample(fn_lin, at - along * d0, level(0)).rgb) - mid; f0 = abs(e0) >= stop; }
            if (!f1) { d1 += hop[i]; e1 = fn_y(pic.sample(fn_lin, at + along * d1, level(0)).rgb) - mid; f1 = abs(e1) >= stop; }
        }
        bool first = d0 < d1; float end = first ? e0 : e1; moved = ((end < 0.0) != (lm < mid)) ? 0.5 - min(d0, d1) / (d0 + d1) : 0.0;
        float thin = saturate(abs((2.0 * (ln + ls + lw + le) + nw + ne + sw + se) / 12.0 - lm) / range); thin = thin * thin * (3.0 - 2.0 * thin);
        moved = max(moved, thin * thin * float(NXR_FN_THIN)); c = pic.sample(fn_lin, uv + to * moved, level(0)).rgb;
    }
    // Sharper where nothing was smoothed, never past what its neighbours hold
    float3 most = max(m, max(max(n, s), max(w, e))), least = min(m, min(min(n, s), min(w, e)));
    c = clamp(c + (m - 0.25 * (n + s + w + e)) * float(NXR_FN_SHARP) * saturate(1.0 - 4.0 * moved) * (1.0 - smoothstep(0.15, 0.45, range)), least, most);
#if NXR_FN_SPLIT
    if (uv.x < 0.5) { out.write(float4(m, 1.0), q); return; }
#endif
    // Contrast on the brightness alone, so no hue shifts; then colour
    float y = saturate(fn_y(c)), to = y + float(NXR_FN_CONTRAST) * 4.0 * y * (1.0 - y) * (y - float(NXR_FN_PIVOT)) * 0.5; c *= to / max(y, 1e-4);
    if (float(NXR_FN_LEAF) > 0.0 && c.r > c.b && c.g > c.b) {     // by hue (0.5 wood, 0.8 dry grass, 1 yellow, more is green) and by how full the colour is
        float has = max(c.r, c.g), span = has - c.b, hue = (c.g - c.b) / max(c.r - c.b, 1e-4), sat = span / max(has, 1e-4);
        c.r -= float(NXR_FN_LEAF) * 0.4 * span * smoothstep(0.55, 0.8, hue) * (1.0 - smoothstep(1.1, 1.6, hue)) * smoothstep(0.2, 0.42, sat) * (1.0 - smoothstep(0.65, 0.88, sat)); c *= to / max(fn_y(c), 1e-4);
    }
    float top = max(c.r, max(c.g, c.b)), full = top > 1e-4 ? (top - min(c.r, min(c.g, c.b))) / top : 0.0; c = to + (c - to) * (1.0 + float(NXR_FN_COLOUR) * (1.0 - full) * smoothstep(0.02, 0.12, full));
    float grain = fract(52.9829189 * fract(dot(float2(q) + float(p.frame % 64u) * 5.588, float2(0.06711056, 0.00583715)))) - 0.5;
    out.write(float4(saturate(c + grain * float(NXR_FN_GRAIN)), 1.0), q);
}
fragment float4 fn_put(float4 pos [[position]], texture2d<float> done [[texture(0)]]) { return float4(done.read(uint2(pos.xy)).rgb, 0.0); }
