// Offline picture of the water module, with no game and no host: a sunlit pond with a pebble shore, ray-marched in one fragment shader. A water pixel goes through
// the two stages the game has, written out as the stock shaders compute them (the surface's G-buffer shader: one scrolling normal map on the vertex normal, gloss from
// a uniform; the lighting pass with refraction: lit albedo mixed to the refracted scene by exp2(-thickness / transparency), the probe weighted by gloss (1 - N.V)^5,
// a Blinn-Phong sun), and core/shaders/env_water_p6.metal is called at the same places and with the same arguments as core/shader_patcher/water.py's hook lines.
// Everything in the picture is procedural; the stock side is a stand-in for the game's look, not the game.
//
//   clang -O1 -fobjc-arc -o <scratch>/water_preview core/shaders/preview/water_preview.m -framework Metal -framework Foundation -framework ImageIO -framework CoreGraphics
//   <scratch>/water_preview <env_water_p6.metal> <out prefix> [key=value ...]
//     writes <prefix>_stock.png, <prefix>_p6.png and <prefix>_split.png (stock left of the line, P6 right), then times both at 4K.
//     The timing draws a full screen of water without the ray march (camera 3, a flat bed), so the two sides differ only by the module:
//     the pictures' own frames are mostly ray march, and its length changes with the refracted direction.
//     w, h (1920 x 1080)    t: seconds of scroll (3)    exposure (1)    split: where the line is (0.5)    gloss: the water's G-buffer gloss (0.85)
//     cam=0 from the shore, eye height    1 from above    2 low over the water, towards the sun    3 water only, looking down (for the cost of a full screen)
//     flat=1: the pictures too without the ray march (water to the horizon over a flat bed; what water_motion.py draws)
//     bench=0: no timing    bw, bh (3840 x 2160)    frames (60): frames timed per side, GPU time of each command buffer, median and least
//     NXR_...=value: a #define ahead of the module (NXR_WATER_SLOPE=0.12, NXR_WATER_SUN=0, ...)
// Build and write outside the repository.
#import <Metal/Metal.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#import <CoreGraphics/CoreGraphics.h>
#include <simd/simd.h>

typedef struct { simd_float4 eye, fwd, right, up, sun, p, q; } U;
static const char *k_head = "#include <metal_stdlib>\nusing namespace metal;\n";
static const char *k_fs =
    "struct U { float4 eye, fwd, right, up, sun, p, q; };   // p: time, mode (0 stock, 1 P6, 2 split), tan(fov / 2), aspect.  q: split x (0..1), exposure, 1: timing (no ray march: water to the horizon over a flat bed 1.5 m down), the water's gloss\n"
    "struct V { float4 pos [[position]]; float2 ndc; };\n"
    "vertex V vs(uint id [[vertex_id]]) { float2 p = float2(id == 1 ? 3.0 : -1.0, id == 2 ? 3.0 : -1.0); V o; o.pos = float4(p, 0.0, 1.0); o.ndc = p; return o; }\n"
    "\n"
    "static float hash(float2 p) { p = fract(p * float2(0.1031, 0.1030)); p += dot(p, p.yx + 33.33); return fract((p.x + p.y) * p.x); }\n"
    "static float vnoise(float2 p) { float2 i = floor(p), f = p - i; f = f * f * (3.0 - 2.0 * f);\n"
    "    return mix(mix(hash(i), hash(i + float2(1.0, 0.0)), f.x), mix(hash(i + float2(0.0, 1.0)), hash(i + float2(1.0, 1.0)), f.x), f.y); }\n"
    "static float fbm(float2 p) { return 0.5 * vnoise(p) + 0.25 * vnoise(p * 2.03 + 7.1) + 0.125 * vnoise(p * 4.01 + 3.3); }\n"
    "\n"
    "// The pond: > 0 inside, about the metres from the shore. The ground: a gentle beach into a 2 m basin, pebbles on top.\n"
    "static float pond(float2 xz) { float2 d = xz - float2(1.0, 17.0); float a = atan2(d.y, d.x); return 12.0 + 1.3 * sin(a * 3.0 + 0.6) + 0.6 * sin(a * 7.0) - length(d); }\n"
    "static float ground(float2 xz) { float s = pond(xz);\n"
    "    float h = s > 0.0 ? -3.2 * smoothstep(0.0, 8.0, s) - 0.045 * s : 0.11 * min(-s, 3.0);\n"
    "    return h + 0.035 * (fbm(xz * 2.5) - 0.44); }\n"
    "static float3 sky(float3 d, float3 sun, float blur, bool disc) {\n"
    "    float y = max(d.y, 0.0);\n"
    "    float3 c = mix(float3(0.62, 0.74, 0.90), float3(0.16, 0.36, 0.78), pow(y, 0.55)) * 1.25;\n"
    "    float2 cp = d.xz / (y + 0.12);\n"
    "    c = mix(c, float3(1.25, 1.2, 1.15), smoothstep(0.52, 0.78, fbm(cp * 0.9 + 3.0)) * (1.0 - saturate(blur * 4.0)) * smoothstep(0.02, 0.2, y));\n"
    "    float sd = max(dot(d, sun), 0.0);\n"
    "    c += float3(1.0, 0.85, 0.6) * (0.35 * pow(sd, 24.0) + (disc ? 40.0 * smoothstep(0.9994, 0.9998, sd) : 0.0));\n"
    "    float tree = 0.055 + 0.035 * vnoise(float2(atan2(d.z, d.x) * 40.0, 1.0)) + 0.02 * vnoise(float2(atan2(d.z, d.x) * 170.0, 5.0));\n"
    "    return mix(float3(0.035, 0.075, 0.03), c, smoothstep(tree - 0.004 - blur, tree + 0.004 + blur, d.y));\n"
    "}\n"
    "static float march(float3 ro, float3 rd, float t, int steps) {\n"
    "    for (int i = 0; i < steps; i++) { float3 p = ro + rd * t; float h = p.y - ground(p.xz); if (h < 0.0015 * t || t > 150.0) break; t += max(h * 0.55, 0.004 * t); }\n"
    "    return t;\n"
    "}\n"
    "static float3 terrain(float3 p, float3 sun, float3 suncol) {\n"
    "    float e = 0.02, h = ground(p.xz);\n"
    "    float3 n = normalize(float3(h - ground(p.xz + float2(e, 0.0)), e, h - ground(p.xz + float2(0.0, e))));\n"
    "    float s = pond(p.xz);\n"
    "    float3 a = float3(0.42, 0.36, 0.26) * (0.7 + 0.6 * fbm(p.xz * 6.0));\n"
    "    a = mix(a, float3(0.20, 0.19, 0.18), smoothstep(0.55, 0.62, vnoise(p.xz * 9.0)));\n"
    "    a = mix(a, float3(0.10, 0.20, 0.06) * (0.7 + 0.6 * vnoise(p.xz * 14.0)), smoothstep(-1.2, -2.2, s));\n"
    "    a = mix(a, float3(0.26, 0.30, 0.22), smoothstep(2.0, 6.0, s));\n"
    "    return a * (suncol * saturate(dot(n, sun)) + float3(0.22, 0.27, 0.36));\n"
    "}\n"
    "static float3 tonemap(float3 c) { c = (c * (2.51 * c + 0.03)) / (c * (2.43 * c + 0.59) + 0.14); return pow(saturate(c), float3(1.0 / 2.2)); }\n"
    "\n"
    "fragment float4 fs(V in [[stage_in]], constant U& u [[buffer(0)]])\n"
    "{\n"
    "    float3 rd = normalize(u.fwd.xyz + u.right.xyz * (in.ndc.x * u.p.z * u.p.w) + u.up.xyz * (in.ndc.y * u.p.z));\n"
    "    float3 ro = u.eye.xyz, sun = u.sun.xyz, suncol = float3(2.6, 2.35, 1.95);\n"
    "    bool p6 = u.p.y > 1.5 ? in.ndc.x * 0.5 + 0.5 > u.q.x : u.p.y > 0.5;\n"
    "    bool cost = u.q.z > 0.5;\n"
    "    float tg = cost ? 1e9 : march(ro, rd, 0.1, 96);\n"
    "    float tw = rd.y < -1e-4 ? -ro.y / rd.y : 1e9;\n"
    "    float3 col; float water = 0.0;\n"
    "    if (tw < tg && tw < 150.0)\n"
    "    {\n"
    "        water = 1.0;\n"
    "        float3 pw = ro + rd * tw, v = -rd;\n"
    "        // ---- the surface's G-buffer shader: one scrolling normal map on a flat vertex normal, gloss from a uniform\n"
    "        float2 uvn = pw.xz * 0.125 + u.p.x * float2(0.012, 0.007), uvs = pw.xz * 0.08 + u.p.x * float2(-0.007, 0.010);\n"
    "        float fw = max(length(dfdx(uvn)), length(dfdy(uvn)));\n"
    "        float2 q = uvn * 22.0; float h0 = fbm(q);\n"
    "        float2 tex = float2(fbm(q + float2(0.06, 0.0)) - h0, fbm(q + float2(0.0, 0.06)) - h0) * (5.0 * saturate(1.5 - 60.0 * fw));   // a stand-in for the game's map, faded as its mips would\n"
    "        float2 nxz = tex; float gloss = u.q.w;                             // from a uniform, as the game's comes from the G-buffer: not a constant the compiler can fold\n"
    "        if (p6) { nxr_water_rip r = nxr_water_ripple(uvn, uvs, nxz, tex); nxz = r.xz; gloss = nxr_water_gloss(gloss, r.lost); }\n"
    "        float3 n = normalize(float3(nxz.x, 1.0, nxz.y));\n"
    "        // ---- the lighting pass, as the stock shader computes it\n"
    "        float nv = saturate(dot(n, v)), transp = 0.7;\n"
    "        float3 lit = float3(0.030, 0.075, 0.105) * (suncol * saturate(dot(n, sun)) + float3(0.5, 0.62, 0.8));\n"
    "        float3 rr = refract(rd, n, 1.0 / 1.33);\n"
    "        float tr = cost ? 1.5 / max(-rr.y, 0.2) : march(pw, rr, 0.02, 40);\n"
    "        float3 pb = pw + rr * tr;\n"
    "        float3 refr = cost ? float3(0.40, 0.35, 0.26) * (0.8 + 0.4 * fract(pb.x + pb.z)) : terrain(pb, sun, suncol);\n"
    "        float od = max(dot(pb - pw, u.fwd.xyz), 0.0) / transp;                                // view depth behind the surface / transparency\n"
    "        float3 body = mix(lit, refr, min(exp2(-od), 1.0));\n"
    "        float m5 = pow(1.0 - nv, 5.0);\n"
    "        float f = m5 * gloss;                                                                 // stock weight: F0 0, times the gloss\n"
    "        float fnv = nxr_water_schlick(nv);\n"
    "        if (p6) f = nxr_water_fresnel(f, fnv);\n"
    "        float pw2 = exp2(fma(gloss, 10.0, 1.0));\n"
    "        float3 probe = sky(reflect(rd, n), sun, sqrt(2.0 / pw2), false);                      // the probe blurred over the lobe the gloss gives (about sqrt(2 / power) radians), as its mips do in the game\n"
    "        float3 hv = normalize(v + sun);\n"
    "        float3 spec = probe * f + suncol * (saturate(dot(n, sun)) * (pw2 * 0.125 + 0.25) * pow(1.0 - saturate(dot(v, hv)), 5.0) * pow(saturate(dot(n, hv)), pw2));\n"
    "        if (p6) body = nxr_water_body(body, lit, refr, od, transp, nv, fnv, dot(v, sun), saturate(dot(n, sun)), suncol, spec, pw2);\n"
    "        col = body + spec;\n"
    "    }\n"
    "    else if (tg < 150.0) col = terrain(ro + rd * tg, sun, suncol);\n"
    "    else col = sky(rd, sun, 0.0, true);\n"
    "    if (u.p.y > 1.5 && abs(in.ndc.x * 0.5 + 0.5 - u.q.x) < 0.0008) col = float3(0.0);\n"
    "    return float4(tonemap(col * u.q.y), water);\n"
    "}\n";

static double opt(int argc, char **argv, const char *key, double dflt) {
    size_t n = strlen(key); for (int i = 3; i < argc; i++) if (!strncmp(argv[i], key, n) && argv[i][n] == '=') return atof(argv[i] + n + 1);
    return dflt;
}
static int cmp(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return x < y ? -1 : x > y; }

// One frame of one mode into a target (a new w x h one when tex is nil). → GPU milliseconds; the texture in *out when asked.
static double draw(id<MTLDevice> dev, id<MTLCommandQueue> q, id<MTLRenderPipelineState> pso, MTLPixelFormat fmt, int w, int h, U u, float mode, id<MTLTexture> tex, id<MTLTexture> __strong *out) {
    if (!tex) {
        MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:fmt width:w height:h mipmapped:NO];
        td.usage = MTLTextureUsageRenderTarget; td.storageMode = MTLStorageModeShared; tex = [dev newTextureWithDescriptor:td];
    }
    u.p.y = mode;
    MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
    rp.colorAttachments[0].texture = tex; rp.colorAttachments[0].loadAction = MTLLoadActionDontCare; rp.colorAttachments[0].storeAction = MTLStoreActionStore;
    id<MTLCommandBuffer> cb = [q commandBuffer]; id<MTLRenderCommandEncoder> enc = [cb renderCommandEncoderWithDescriptor:rp];
    [enc setRenderPipelineState:pso]; [enc setFragmentBytes:&u length:sizeof u atIndex:0];
    [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3]; [enc endEncoding];
    [cb commit]; [cb waitUntilCompleted];
    if (out) *out = tex;
    return (cb.GPUEndTime - cb.GPUStartTime) * 1000.0;
}
static double png(id<MTLTexture> tex, NSString *path) {     // writes the picture → the fraction of it that is water (the shader leaves that in alpha)
    int w = (int)tex.width, h = (int)tex.height; uint8_t *px = malloc((size_t)w * h * 4); long water = 0;
    [tex getBytes:px bytesPerRow:w * 4 fromRegion:MTLRegionMake2D(0, 0, w, h) mipmapLevel:0];
    for (long i = 0; i < (long)w * h; i++) { water += px[i * 4 + 3] > 127; px[i * 4 + 3] = 255; }
    CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGContextRef ctx = CGBitmapContextCreate(px, w, h, 8, w * 4, cs, kCGImageAlphaNoneSkipLast | kCGBitmapByteOrder32Big); CGImageRef img = CGBitmapContextCreateImage(ctx);
    CGImageDestinationRef d = CGImageDestinationCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:path], CFSTR("public.png"), 1, NULL);
    if (d) { CGImageDestinationAddImage(d, img, NULL); if (!CGImageDestinationFinalize(d)) fprintf(stderr, "%s was not written\n", path.UTF8String); CFRelease(d); }
    CGImageRelease(img); CGContextRelease(ctx); CGColorSpaceRelease(cs); free(px);
    return (double)water / ((double)w * h);
}
int main(int argc, char **argv) { @autoreleasepool {
    if (argc < 3) { fprintf(stderr, "water_preview <env_water_p6.metal> <out prefix> [key=value ...]\n"); return 2; }
    int W = (int)opt(argc, argv, "w", 1920), H = (int)opt(argc, argv, "h", 1080), cam = (int)opt(argc, argv, "cam", 0), frames = (int)opt(argc, argv, "frames", 60);
    int BW = (int)opt(argc, argv, "bw", 3840), BH = (int)opt(argc, argv, "bh", 2160);
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice(); if (!dev) { fprintf(stderr, "no Metal device\n"); return 1; }
    id<MTLCommandQueue> q = [dev newCommandQueue]; NSError *e = nil;
    NSString *mod = [NSString stringWithContentsOfFile:@(argv[1]) encoding:NSUTF8StringEncoding error:&e]; if (!mod) { fprintf(stderr, "%s cannot be read\n", argv[1]); return 1; }
    NSMutableString *defs = [NSMutableString string];
    for (int i = 3; i < argc; i++) { char *eq = strchr(argv[i], '='); if (!strncmp(argv[i], "NXR_", 4) && eq) [defs appendFormat:@"#define %.*s %s\n", (int)(eq - argv[i]), argv[i], eq + 1]; }
    id<MTLLibrary> lib = [dev newLibraryWithSource:[NSString stringWithFormat:@"%s%@%@\n%s", k_head, defs, mod, k_fs] options:nil error:&e];
    if (!lib) { fprintf(stderr, "the module does not compile: %s\n", e.localizedDescription.UTF8String); return 1; }
    static const float cams[4][7] = {   // eye, target, vertical field of view (degrees)
        {0.0f, 1.7f, 0.5f,   0.8f, 0.0f, 14.0f, 55.0f},  {-7.0f, 8.5f, 4.0f,   1.0f, 0.0f, 13.5f, 50.0f},
        {0.5f, 0.55f, 5.5f,  1.5f, 0.2f, 30.0f, 45.0f},  {1.0f, 7.0f, 13.0f,   1.0f, 0.0f, 17.5f, 40.0f}};
    U u, ub;
    for (int pass = 0; pass < 2; pass++) {      // the timing's camera, then the pictures'
    const float *c = cams[pass == 0 ? 3 : cam < 0 || cam > 3 ? 0 : cam];
    simd_float3 eye = {c[0], c[1], c[2]}, f = simd_normalize((simd_float3){c[3], c[4], c[5]} - eye), r = simd_normalize(simd_cross((simd_float3){0, 1, 0}, f)), up = simd_cross(f, r);
    simd_float3 sun = simd_normalize((simd_float3){0.22f, 0.40f, 0.89f});
    u.eye = simd_make_float4(eye, 0); u.fwd = simd_make_float4(f, 0); u.right = simd_make_float4(r, 0); u.up = simd_make_float4(up, 0); u.sun = simd_make_float4(sun, 0);
    u.p = (simd_float4){(float)opt(argc, argv, "t", 3.0), 0, tanf(c[6] * 0.5f * (float)M_PI / 180.0f), (float)W / (float)H};
    u.q = (simd_float4){(float)opt(argc, argv, "split", 0.5), (float)opt(argc, argv, "exposure", 1.0), (float)opt(argc, argv, "flat", 0), (float)opt(argc, argv, "gloss", 0.85)};
    if (pass == 0) { ub = u; ub.p.w = (float)BW / (float)BH; ub.q.z = 1; }
    }
    id<MTLRenderPipelineState> pso[2];
    for (int i = 0; i < 2; i++) {
        MTLRenderPipelineDescriptor *pd = [MTLRenderPipelineDescriptor new];
        pd.vertexFunction = [lib newFunctionWithName:@"vs"]; pd.fragmentFunction = [lib newFunctionWithName:@"fs"];
        pd.colorAttachments[0].pixelFormat = i ? MTLPixelFormatRGBA16Float : MTLPixelFormatRGBA8Unorm;
        pso[i] = [dev newRenderPipelineStateWithDescriptor:pd error:&e]; if (!pso[i]) { fprintf(stderr, "pipeline: %s\n", e.localizedDescription.UTF8String); return 1; }
    }
    const char *names[3] = {"stock", "p6", "split"}; double cover = 0;
    for (int m = 0; m < 3; m++) {
        id<MTLTexture> t = nil; draw(dev, q, pso[0], MTLPixelFormatRGBA8Unorm, W, H, u, (float)m, nil, &t);
        NSString *path = [NSString stringWithFormat:@"%s_%s.png", argv[2], names[m]]; cover = png(t, path); printf("%s\n", path.UTF8String);
    }
    printf("camera %d, %d x %d, water covers %.1f%% of the picture\n", cam, W, H, cover * 100.0);
    if (opt(argc, argv, "bench", 1) != 0 && frames > 0) {
        double *ms[2] = {calloc(frames, sizeof(double)), calloc(frames, sizeof(double))}; id<MTLTexture> t = nil;
        for (int i = 0; i < 6; i++) draw(dev, q, pso[1], MTLPixelFormatRGBA16Float, BW, BH, ub, (float)(i & 1), t, &t);         // warm up
        for (int i = 0; i < frames; i++) for (int m = 0; m < 2; m++) ms[m][i] = draw(dev, q, pso[1], MTLPixelFormatRGBA16Float, BW, BH, ub, (float)m, t, &t);
        qsort(ms[0], frames, sizeof(double), cmp); qsort(ms[1], frames, sizeof(double), cmp);
        double a = ms[0][frames / 2], b = ms[1][frames / 2];
        printf("GPU ms for a full screen of water at %d x %d on %s, %d frames a side: stock %.3f, P6 %.3f, P6 adds %.3f (median); stock %.3f, P6 %.3f, P6 adds %.3f (least)\n",
               BW, BH, dev.name.UTF8String, frames, a, b, b - a, ms[0][0], ms[1][0], ms[1][0] - ms[0][0]);
    }
    return 0;
} }
