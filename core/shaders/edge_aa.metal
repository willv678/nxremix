// NXRemaster universal module: HDR- & SDR-safe morphological edge anti-aliasing (FXAA 3.11-inspired).
//
// Engine-agnostic single-pass screen-space AA that eliminates stair-steps ("jaggies") on thin
// diagonal ropes, curved geometry silhouettes, and railings BEFORE any sharpening pass runs.
//   - Works on both linear HDR (e.g. alHdrCompose) and display sRGB via soft-compressed luma `l/(1+l)`.
//   - Guards against LUTs, ramps, bloom mips, and 1x1 stand-ins via `get_width() > NXR_AA_MIN_DIM`.
//   - Tangent edge walk (up to NXR_AA_SEARCH_STEPS) smoothly reconstructs long shallow diagonals.
//   - Local contrast clamp + isolated-point guard keep stars, rivets, and fine texture detail intact.
//   - Zero host extensions required; NaN/Inf-safe via select().
#ifndef NXR_AA_MIN_DIM
#define NXR_AA_MIN_DIM 256u
#endif
#ifndef NXR_AA_EDGE_THRESH
#define NXR_AA_EDGE_THRESH 0.055     // relative perceptual-luma contrast to trigger edge AA
#endif
#ifndef NXR_AA_EDGE_MIN
#define NXR_AA_EDGE_MIN 0.022        // absolute floor so flat dark skies don't blur
#endif
#ifndef NXR_AA_SUBPIX
#define NXR_AA_SUBPIX 0.45           // subtle subpixel blend (0 = edges only, 0.75 = stronger)
#endif
#ifndef NXR_AA_SEARCH_STEPS
#define NXR_AA_SEARCH_STEPS 6        // pixels searched each way along edge tangent
#endif
#ifndef NXR_AA_STRENGTH
#define NXR_AA_STRENGTH 1.0          // overall blend strength (0 = off, 1 = full)
#endif

static inline float nxr_aa_luma(float3 c)
{
    float l = dot(max(c, float3(0.0)), float3(0.2126, 0.7152, 0.0722));
    // Soft Reinhard-style compression so HDR highlights (stars, sky, sun) never dominate or clip.
    return l / (1.0 + l);
}

static inline float3 nxr_edge_aa(
    texture2d<float> tex,
    sampler smp,
    float2 uv,
    float3 center_rgb,
    float strength = NXR_AA_STRENGTH)
{
    uint w = tex.get_width();
    uint h = tex.get_height();
    if (strength <= 0.0 || w <= NXR_AA_MIN_DIM || h <= NXR_AA_MIN_DIM) {
        return center_rgb;
    }
    float2 px = float2(1.0 / float(w), 1.0 / float(h));
    float2 uvc = clamp(uv, px * 0.5, float2(1.0) - px * 0.5);

    float3 cM = max(center_rgb, float3(0.0));
    float3 cN = max(tex.sample(smp, uvc + float2(0.0, -px.y)).rgb, float3(0.0));
    float3 cS = max(tex.sample(smp, uvc + float2(0.0,  px.y)).rgb, float3(0.0));
    float3 cW = max(tex.sample(smp, uvc + float2(-px.x, 0.0)).rgb, float3(0.0));
    float3 cE = max(tex.sample(smp, uvc + float2( px.x, 0.0)).rgb, float3(0.0));

    float lM = nxr_aa_luma(cM);
    float lN = nxr_aa_luma(cN);
    float lS = nxr_aa_luma(cS);
    float lW = nxr_aa_luma(cW);
    float lE = nxr_aa_luma(cE);

    float lMin = min(lM, min(min(lN, lS), min(lW, lE)));
    float lMax = max(lM, max(max(lN, lS), max(lW, lE)));
    float lRange = lMax - lMin;
    if (lRange < max(NXR_AA_EDGE_MIN, lMax * NXR_AA_EDGE_THRESH)) {
        return center_rgb;
    }

    float3 cNW = max(tex.sample(smp, uvc + float2(-px.x, -px.y)).rgb, float3(0.0));
    float3 cNE = max(tex.sample(smp, uvc + float2( px.x, -px.y)).rgb, float3(0.0));
    float3 cSW = max(tex.sample(smp, uvc + float2(-px.x,  px.y)).rgb, float3(0.0));
    float3 cSE = max(tex.sample(smp, uvc + float2( px.x,  px.y)).rgb, float3(0.0));

    float lNW = nxr_aa_luma(cNW);
    float lNE = nxr_aa_luma(cNE);
    float lSW = nxr_aa_luma(cSW);
    float lSE = nxr_aa_luma(cSE);

    // Protect isolated 1-pixel stars/sparkles from being blurred into flat grey dots.
    float nbrAvg = (lN + lS + lW + lE + 0.5 * (lNW + lNE + lSW + lSE)) / 6.0;
    float nbrSpread = max(max(abs(lN - lS), abs(lW - lE)), max(abs(lNW - lSE), abs(lNE - lSW)));
    if (abs(lM - nbrAvg) > lRange * 0.72 && nbrSpread < lRange * 0.35) {
        return center_rgb;
    }

    // Edge orientation via Sobel-weighted second differences (FXAA 3.11 style).
    float edgeH = abs(lNW + lNE - 2.0 * lN) + 2.0 * abs(lW + lE - 2.0 * lM) + abs(lSW + lSE - 2.0 * lS);
    float edgeV = abs(lNW + lSW - 2.0 * lW) + 2.0 * abs(lN + lS - 2.0 * lM) + abs(lNE + lSE - 2.0 * lE);
    bool isHoriz = edgeH >= edgeV;

    float l1 = isHoriz ? lN : lW;
    float l2 = isHoriz ? lS : lE;
    float grad1 = abs(l1 - lM);
    float grad2 = abs(l2 - lM);
    bool is1Steep = grad1 >= grad2;
    float gradScaled = 0.25 * max(grad1, grad2);

    float stepLen = isHoriz ? px.y : px.x;
    if (is1Steep) {
        stepLen = -stepLen;
    }
    float lLocalAvg = 0.5 * ((is1Steep ? l1 : l2) + lM);

    // Shift half a pixel perpendicular onto the edge seam, then march both directions along tangent.
    float2 curUv = uvc;
    if (isHoriz) curUv.y += stepLen * 0.5;
    else curUv.x += stepLen * 0.5;
    float2 offset = isHoriz ? float2(px.x, 0.0) : float2(0.0, px.y);

    float2 uv1 = curUv - offset;
    float2 uv2 = curUv + offset;
    float lEnd1 = nxr_aa_luma(tex.sample(smp, clamp(uv1, px * 0.5, float2(1.0) - px * 0.5)).rgb) - lLocalAvg;
    float lEnd2 = nxr_aa_luma(tex.sample(smp, clamp(uv2, px * 0.5, float2(1.0) - px * 0.5)).rgb) - lLocalAvg;
    bool done1 = abs(lEnd1) >= gradScaled;
    bool done2 = abs(lEnd2) >= gradScaled;

    for (int i = 1; i < NXR_AA_SEARCH_STEPS; ++i) {
        float mul = (i >= 4) ? 2.0 : 1.0;
        if (!done1) {
            uv1 -= offset * mul;
            lEnd1 = nxr_aa_luma(tex.sample(smp, clamp(uv1, px * 0.5, float2(1.0) - px * 0.5)).rgb) - lLocalAvg;
            done1 = abs(lEnd1) >= gradScaled;
        }
        if (!done2) {
            uv2 += offset * mul;
            lEnd2 = nxr_aa_luma(tex.sample(smp, clamp(uv2, px * 0.5, float2(1.0) - px * 0.5)).rgb) - lLocalAvg;
            done2 = abs(lEnd2) >= gradScaled;
        }
        if (done1 && done2) break;
    }

    float dist1 = isHoriz ? (uvc.x - uv1.x) : (uvc.y - uv1.y);
    float dist2 = isHoriz ? (uv2.x - uvc.x) : (uv2.y - uvc.y);
    bool dir1 = dist1 < dist2;
    float distMin = min(dist1, dist2);
    float span = max(dist1 + dist2, 1e-5);
    float pixelOffset = -distMin / span + 0.5;

    bool isCenterSmaller = lM < lLocalAvg;
    bool correctVar = (((dir1 ? lEnd1 : lEnd2) < 0.0) != isCenterSmaller);
    float finalOffset = correctVar ? pixelOffset : 0.0;

    // Gentle subpixel antialiasing for thin ropes / subpixel highlights.
    float subpixA = abs(clamp(nbrAvg, 0.0, 1.0) - lM) / max(lRange, 1e-4);
    float subpixB = (-2.0 * subpixA + 3.0) * subpixA * subpixA;
    float subpixOff = subpixB * subpixB * NXR_AA_SUBPIX;
    finalOffset = max(finalOffset, subpixOff) * clamp(strength, 0.0, 1.0);

    float2 finalUv = uvc;
    if (isHoriz) finalUv.y += finalOffset * stepLen;
    else finalUv.x += finalOffset * stepLen;
    finalUv = clamp(finalUv, px * 0.5, float2(1.0) - px * 0.5);

    float3 out = max(tex.sample(smp, finalUv).rgb, float3(0.0));
    // Anti-ringing clamp to local cross neighborhood (never invent colors outside neighbors).
    float3 cMin = min(cM, min(min(cN, cS), min(cW, cE)));
    float3 cMax = max(cM, max(max(cN, cS), max(cW, cE)));
    out = clamp(out, cMin, cMax);
    return select(out, center_rgb, isnan(out) || isinf(out));
}
