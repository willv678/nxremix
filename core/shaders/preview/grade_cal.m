// Offline calibration of core/shaders/adaptive_grade.metal on finished frames, with no game and no host. The module's own text is compiled and run
// on the GPU, so what is judged here is the shader, not a copy of its math.
//
//   clang -O1 -fobjc-arc -o <scratch>/grade_cal core/shaders/preview/grade_cal.m -framework Metal -framework Foundation -framework ImageIO -framework CoreGraphics
//   <scratch>/grade_cal <adaptive_grade.metal> <agx_hdr.metal> <bloom_bright.metal> <frame.png> <out prefix> [key=value ...]
//   <scratch>/grade_cal <adaptive_grade.metal> <agx_hdr.metal> <bloom_bright.metal> - - probe=<rows.txt> [define=...]
//
// A frame is a final 8-bit capture (sRGB of AgX display light, HUD included). What the composite had is rebuilt from it:
//   HDR      the inverse of nxr_agx with the recipe's look (define=NXR_AGX_EXPOSURE=... as the capture was made): exact below the curve's clip, a floor above it
//   bloom    the game's chain as bloom_bright leaves it: a 4x4 downscale, nxr_bb_bright, two rounds of separable blur at a quarter size
//   key      the game's own measurement (FE3H passes 2e7a0d00b92877b6, f0f32908b7dfc45d and the averages after it): the quarter-size scene, a 64x64
//            target of log2(Rec.601 luminance + fLumDelta) from four taps, its mean, back to a luminance; packed into the adapted exposure with the
//            module's nxr_ag_relay_pack, as the grade_key patch does, so the composite side reads it through the relay
//   depth    there is no depth dump of these frames, so a stand-in: sky where the picture is blue and bright in the upper frame (raw 0), the rest a ground
//            plane seen by the exploration camera (pitch 12 degrees), capped at far= metres. Good for the sky share, not for judging the haze.
//   G-buffer none (a 1x1 stand-in): the reflection boost cannot be judged here.
// Then nxr_ag_env, nxr_ag_grade, nxr_agx and nxr_ag_guard run as the patched composite would run them, and the result is encoded to 8 bits.
// define=H_TAPS=1 runs nxr_ag_env_taps instead (the key measured in the composite), to see what that costs.
//
//     define=NAME=VALUE   a #define ahead of the modules (any NXR_AG_*, NXR_AGX_*, NXR_BB_*); repeat
//     base_bloom=0.5      the bloom weight the capture was made with (post_light's NXR_PL_BLOOM_STRENGTH): taken out before the module adds its own.
//                         bloom=0: the frame's bloom is left alone and the module adds none
//     force=e,i,s,d       w_exterior, w_interior, w_shaded, dark given instead of measured (to see one grade on any frame)
//     key=K  sky=S        the key (log2 mean scene luminance) or the sky share given instead of measured (to walk a frame through a doorway)
//     relay=0             nothing packed into the adapted exposure: the module falls back to NXR_AG_KEY_DEFAULT
//     lum_delta=1.0       the game's fLumDelta
//     mask=x,y,w,h        a HUD box in pixels (repeat): left as captured and kept out of the statistics
//     crop=cx,cy          centre of the 1:1 crop (fractions of the frame; 0.5,0.45)
//     far=30              the stand-in depth's cap, metres
//     time=N              GPU time of the pass at the frame's size into an 8-bit target, over N command buffers of four passes each, the variants taking
//                         turns: the tonemap alone, and what the module adds to it without and with its bloom taps (median, and the fastest run of each:
//                         on a GPU other work is using, the fastest is the better estimate)
// Writes <prefix>_strip.png (before | after, half size), <prefix>_crop.png (before | after, 1:1), <prefix>_after.png, and prints one JSON object: the
// key, sky share and weights, tone statistics before and after as core/critic/compare.py counts them (p01 p05 p50 p95 on Rec.709 luma codes; clip = every
// channel 255, crush = every channel 0), the round trip error of the rebuild, the timings.
// probe=<rows.txt>: no frame. Each row holds key sky exposure x r g b dr dg db 0 lum; prints per row w_ext w_int w_shd dark key curve(x) tone(rgb)
// guard(d) pack(exposure, lum) key(pack) and w_ext w_int through the relay: the module's functions on given numbers, for
// core/tests/test_adaptive_grade.py to hold against its Python reference.
// Frames are game-derived: pass their paths, write outside this repository.
#import <Metal/Metal.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#import <CoreGraphics/CoreGraphics.h>
#include <simd/simd.h>

typedef struct { simd_float4 force; float base_bloom, has_bloom, far_cm, forced, mode, dx, dy, adapted, sky, lum, pad[2]; } U;

static const char *k_head = "#include <metal_stdlib>\nusing namespace metal;\n";
static const char *k_sh =
    "struct U { float4 force; float base_bloom, has_bloom, far_cm, forced, mode, dx, dy, adapted, sky, lum; };\n"
    "struct V { float4 p [[position]]; float2 uv; };\n"
    "vertex V vs(uint id [[vertex_id]]) { float2 q = float2((id << 1) & 2, id & 2); V o; o.p = float4(q * 2.0 - 1.0, 0.0, 1.0); o.uv = float2(q.x, 1.0 - q.y); return o; }\n"
    "constexpr sampler h_lin(coord::normalized, address::clamp_to_edge, filter::linear, mip_filter::none);\n"
    "static float3 h_dec(float3 c) { return select(pow((c + 0.055) / 1.055, float3(2.4)), c / 12.92, c <= 0.04045); }\n"
    "static float3 h_enc(float3 c) { c = saturate(c); return select(1.055 * pow(c, float3(1.0 / 2.4)) - 0.055, c * 12.92, c <= 0.0031308); }\n"
    // the inverse of nxr_agx: display light -> scene-linear HDR
    "static float3 h_unagx(float3 d) {\n"
    "    const float3x3 to_agx = float3x3(float3(0.842479062253094, 0.0423282422610123, 0.0423756549057051), float3(0.0784335999999992, 0.878468636469772, 0.0784336), float3(0.0792237451477643, 0.0791661274605434, 0.879142973793104));\n"
    "    const float3x3 from_agx = float3x3(float3(1.19687900512017, -0.0528968517574562, -0.0529716355144438), float3(-0.0980208811401368, 1.15190312990417, -0.0980434501171241), float3(-0.0990297440797205, -0.0989611768448433, 1.15107367264116));\n"
    "    float3 v = to_agx * pow(saturate(d / NXR_AGX_PEAK), float3(1.0 / 2.2));\n"
    "    float l = dot(v, float3(0.2126, 0.7152, 0.0722)); v = l + (v - l) / NXR_AGX_SATURATION;\n"
    "    v = pow(max(v, float3(0.0)), float3(1.0 / NXR_AGX_POWER)) / NXR_AGX_SLOPE;\n"
    "    float3 lo = float3(0.0), hi = float3(1.0);\n"
    "    for (int i = 0; i < 26; i++) { float3 m = 0.5 * (lo + hi); bool3 up = nxr_agx_sigmoid(m) < v; lo = select(lo, m, up); hi = select(m, hi, up); }\n"
    "    v = exp2(0.5 * (lo + hi) * (4.026069 + 12.47393) - 12.47393);\n"
    "    return max(from_agx * v, float3(0.0)) / NXR_AGX_EXPOSURE; }\n"
    "fragment float4 fs_lift(V in [[stage_in]], texture2d<float> src [[texture(0)]]) { return float4(h_unagx(h_dec(src.read(uint2(in.p.xy)).xyz)), 1.0); }\n"
    "struct D { float d [[depth(any)]]; };\n"
    "fragment D fs_depth(V in [[stage_in]], constant U& u [[buffer(0)]], texture2d<float> src [[texture(0)]]) {\n"
    "    float3 c = h_dec(src.read(uint2(in.p.xy)).xyz); float l = dot(c, float3(0.2126, 0.7152, 0.0722)); D o;\n"
    "    if (c.z > c.x * 1.12 && c.z > c.y * 0.98 && l > 0.20 && in.uv.y < 0.62) { o.d = 0.0; return o; }\n"
    "    float down = 0.2079 - 0.9781 * (1.0 - 2.0 * in.uv.y) * 0.36397;\n"
    "    float z = down > 1e-4 ? min(220.0 / down, u.far_cm) : u.far_cm;\n"
    "    o.d = max(NXR_AG_DEPTH_NEAR / z - NXR_AG_DEPTH_OFFSET, 0.0005); return o; }\n"
    "fragment float4 fs_bright(V in [[stage_in]], texture2d<float> hdr [[texture(0)]]) {\n"
    "    float2 px = 1.0 / float2(hdr.get_width(), hdr.get_height()); float3 c = float3(0.0);\n"
    "    for (int i = 0; i < 4; i++) c += hdr.sample(h_lin, in.uv + float2(i & 1 ? 1.0 : -1.0, i & 2 ? 1.0 : -1.0) * px).xyz;\n"
    "    return float4(nxr_bb_bright(c * 0.25), 1.0); }\n"
    "fragment float4 fs_down(V in [[stage_in]], texture2d<float> hdr [[texture(0)]]) {\n"
    "    float2 px = 1.0 / float2(hdr.get_width(), hdr.get_height()); float3 c = float3(0.0);\n"
    "    for (int i = 0; i < 4; i++) c += hdr.sample(h_lin, in.uv + float2(i & 1 ? 1.0 : -1.0, i & 2 ? 1.0 : -1.0) * px).xyz;\n"
    "    return float4(c * 0.25, 1.0); }\n"
    // FE3H's luminance pass (f0f32908b7dfc45d): four taps of the quarter-size scene, log2(Rec.601 luminance + fLumDelta), averaged
    "fragment float4 fs_loglum(V in [[stage_in]], texture2d<float> q [[texture(0)]]) {\n"
    "    float s = 0.0;\n"
    "    for (int i = 0; i < 4; i++) s += log2(dot(q.sample(h_lin, in.uv + float2(i & 1 ? 1.0 : -1.0, i & 2 ? 1.0 : -1.0) / 256.0).xyz, float3(0.29891, 0.58661, 0.11448)) + NXR_AG_LUM_DELTA);\n"
    "    return float4(s * 0.25); }\n"
    // post_light's nxr_pl_sky_frac: 12 points over the upper frame
    "static float h_sky(depth2d<float> d) { float n = 0.0;\n"
    "    for (int t = 0; t < 12; t++) n += d.sample(h_lin, float2((float(t & 3) + 0.5) * 0.25, 0.08 + 0.2 * float(t >> 2)), level(0)) <= NXR_AG_SKY_DEPTH ? 1.0 : 0.0;\n"
    "    return n / 12.0; }\n"
    "fragment float4 fs_blur(V in [[stage_in]], constant U& u [[buffer(0)]], texture2d<float> t [[texture(0)]]) {\n"
    "    const float w[5] = {1.0, 0.8825, 0.6065, 0.3247, 0.1353}; float2 d = float2(u.dx, u.dy) / float2(t.get_width(), t.get_height());\n"
    "    float3 c = t.sample(h_lin, in.uv).xyz; float s = 1.0;\n"
    "    for (int i = 1; i < 5; i++) { c += (t.sample(h_lin, in.uv + d * float(i)).xyz + t.sample(h_lin, in.uv - d * float(i)).xyz) * w[i]; s += 2.0 * w[i]; }\n"
    "    return float4(c / s, 1.0); }\n"
    "static float3 h_ring(texture2d<float> b, float2 uv) {\n"                       // post_light's nxr_pl_bloom
    "    float2 px = 1.0 / float2(b.get_width(), b.get_height()); float3 c = b.sample(h_lin, uv, level(0)).xyz * 0.45, r1 = float3(0.0);\n"
    "    for (int i = 0; i < 6; i++) { float a = float(i) * 1.04719755 + 0.5; r1 += b.sample(h_lin, uv + float2(cos(a), sin(a)) * px * 8.0, level(0)).xyz; }\n"
    "    return max(c + r1 * (0.55 / 6.0), float3(0.0)); }\n"
    // mode 0: the grade. 1: the tonemap alone (the round trip). 2: the sky share and the packed exposure. 3: the weights and the key.
    "fragment float4 fs_grade(V in [[stage_in]], constant U& u [[buffer(0)]], texture2d<float> hdr [[texture(0)]], depth2d<float> depth [[texture(1)]],\n"
    "                         texture2d<float> bloom [[texture(2)]], texture2d<float> gbuf [[texture(4)]]) {\n"
    "    if (u.mode == 2.0) return float4(h_sky(depth), nxr_ag_relay_pack(1.0, u.lum), 0.0, 0.0);\n"
    "#ifdef H_TAPS\n"
    "    nxr_ag_env_t e = nxr_ag_env_taps(hdr, depth, in.uv, 1.0); float exposure = 1.0;\n"
    "#else\n"
    "    nxr_ag_env_t e = nxr_ag_env(u.adapted, u.sky); float exposure = nxr_ag_relay_exposure(u.adapted);\n"
    "#endif\n"
    "    if (u.mode == 3.0) return float4(e.w_ext, e.w_int, e.w_shd, e.key + log2(NXR_AG_PIVOT));\n"
    "    if (u.forced > 0.5) { e.w_ext = u.force.x; e.w_int = u.force.y; e.w_shd = u.force.z; e.dark = u.force.w; }\n"
    "    if (u.mode == 4.0) return float4(e.w_ext, e.w_int, e.w_shd, e.dark);\n"
    "    float3 c = hdr.read(uint2(in.p.xy)).xyz;\n"
    "    if (u.mode == 0.0) {\n"
    "        if (u.has_bloom > 0.5) c = max(c - h_ring(bloom, in.uv) * (u.base_bloom * nxr_ag_unit(NXR_AG_BLOOM_TINT)), float3(0.0));\n"
    "        c = nxr_ag_grade(c, c, in.uv, exposure, bloom, u.has_bloom, depth, gbuf, e);\n"
    "        return float4(h_enc(nxr_ag_guard(nxr_agx(c), 1.0)), 1.0); }\n"
    "    return float4(h_enc(nxr_agx(c)), 1.0); }\n"
    "fragment float4 fs_base(V in [[stage_in]], texture2d<float> hdr [[texture(0)]]) { return float4(h_enc(nxr_agx(hdr.read(uint2(in.p.xy)).xyz)), 1.0); }\n"
    "struct P { float4 a [[color(0)]]; float4 b [[color(1)]]; float4 c [[color(2)]]; float4 d [[color(3)]]; };\n"
    "fragment P fs_probe(V in [[stage_in]], texture2d<float> t [[texture(0)]]) {\n"
    "    uint i = uint(in.p.x); float4 a = t.read(uint2(i, 0)), b = t.read(uint2(i, 1)), c = t.read(uint2(i, 2)); P o;\n"
    "    float packed = nxr_ag_relay_pack(a.z, c.w);\n"
    "    nxr_ag_env_t e = nxr_ag_classify(a.x, a.y, a.z), r = nxr_ag_env(packed, a.y);\n"
    "    o.a = float4(e.w_ext, e.w_int, e.w_shd, e.dark); o.b = float4(e.key, nxr_ag_curve(a.w, e).x, packed, nxr_ag_relay_key(packed).x);\n"
    "    o.c = float4(nxr_ag_tone(b.xyz, e), r.w_ext); o.d = float4(nxr_ag_guard_display(float3(b.w, c.x, c.y)), r.w_int); return o; }\n";

static const char *sopt(int argc, char **argv, const char *key, const char *dflt) {
    size_t n = strlen(key); for (int i = 6; i < argc; i++) if (!strncmp(argv[i], key, n) && argv[i][n] == '=') return argv[i] + n + 1;
    return dflt;
}
static NSString *text(const char *path) {
    NSString *s = [NSString stringWithContentsOfFile:@(path) encoding:NSUTF8StringEncoding error:nil]; if (!s) { fprintf(stderr, "%s cannot be read\n", path); exit(1); }
    return s;
}
static id<MTLTexture> target(id<MTLDevice> dev, MTLPixelFormat f, int w, int h) {
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:f width:w height:h mipmapped:NO];
    td.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead; td.storageMode = MTLStorageModeShared; return [dev newTextureWithDescriptor:td];
}
static id<MTLRenderPipelineState> mkpipe(id<MTLDevice> dev, id<MTLLibrary> lib, NSString *fs, MTLPixelFormat f, int n, BOOL depth) {
    MTLRenderPipelineDescriptor *pd = [MTLRenderPipelineDescriptor new]; pd.vertexFunction = [lib newFunctionWithName:@"vs"]; pd.fragmentFunction = [lib newFunctionWithName:fs];
    for (int i = 0; i < n; i++) pd.colorAttachments[i].pixelFormat = f;
    if (depth) pd.depthAttachmentPixelFormat = MTLPixelFormatDepth32Float;
    NSError *e = nil; id<MTLRenderPipelineState> ps = [dev newRenderPipelineStateWithDescriptor:pd error:&e];
    if (!ps) { fprintf(stderr, "no pipeline %s: %s\n", fs.UTF8String, e.localizedDescription.UTF8String); exit(1); }
    return ps;
}
// One full-screen pass of `ps` into `out` (and `outs` for more colour targets, or a depth target), textures in slots 0, 1, 2, 4.
static id<MTLCommandBuffer> pass(id<MTLCommandQueue> q, id<MTLRenderPipelineState> ps, NSArray<id<MTLTexture>> *outs, id<MTLTexture> dout, id<MTLDepthStencilState> ds,
                                 const U *u, id<MTLTexture> t0, id<MTLTexture> t1, id<MTLTexture> t2, id<MTLTexture> t4, int times, BOOL wait) {
    id<MTLCommandBuffer> cb = [q commandBuffer];
    for (int k = 0; k < times; k++) {
        MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
        for (NSUInteger i = 0; i < outs.count; i++) { rp.colorAttachments[i].texture = outs[i]; rp.colorAttachments[i].loadAction = MTLLoadActionDontCare; rp.colorAttachments[i].storeAction = MTLStoreActionStore; }
        if (dout) { rp.depthAttachment.texture = dout; rp.depthAttachment.loadAction = MTLLoadActionClear; rp.depthAttachment.clearDepth = 1; rp.depthAttachment.storeAction = MTLStoreActionStore; }
        id<MTLRenderCommandEncoder> en = [cb renderCommandEncoderWithDescriptor:rp];
        [en setRenderPipelineState:ps]; if (ds) [en setDepthStencilState:ds];
        if (u) [en setFragmentBytes:u length:sizeof *u atIndex:0];
        if (t0) [en setFragmentTexture:t0 atIndex:0]; if (t1) [en setFragmentTexture:t1 atIndex:1]; if (t2) [en setFragmentTexture:t2 atIndex:2]; if (t4) [en setFragmentTexture:t4 atIndex:4];
        [en drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3]; [en endEncoding];
    }
    [cb commit]; if (wait) [cb waitUntilCompleted];
    return cb;
}
static int save_png(const char *path, uint8_t *px, int w, int h) {
    CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB); CGDataProviderRef dp = CGDataProviderCreateWithData(NULL, px, (size_t)w * h * 4, NULL);
    CGImageRef im = CGImageCreate(w, h, 8, 32, (size_t)w * 4, cs, (CGBitmapInfo)kCGImageAlphaNoneSkipLast, dp, NULL, false, kCGRenderingIntentDefault);
    CGImageDestinationRef d = CGImageDestinationCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:@(path)], CFSTR("public.png"), 1, NULL);
    int ok = 0; if (d) { CGImageDestinationAddImage(d, im, NULL); ok = CGImageDestinationFinalize(d); CFRelease(d); }
    CGImageRelease(im); CGDataProviderRelease(dp); CGColorSpaceRelease(cs); return ok;
}
typedef struct { double mean, clip, crush, chclip; int p01, p05, p50, p95; } Tone;
static Tone tone(const uint8_t *px, const uint8_t *skip, size_t n) {       // core/critic/compare.py tone_stats
    size_t hist[256] = {0}, cnt = 0, clip = 0, crush = 0, ch = 0; double sum = 0;
    for (size_t i = 0; i < n; i++) {
        if (skip[i]) continue;
        const uint8_t *p = px + i * 4; double y = 0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2];
        int b = (int)lrint(y); hist[b < 0 ? 0 : b > 255 ? 255 : b]++; sum += y; cnt++;
        int mx = p[0] > p[1] ? p[0] : p[1], mn = p[0] < p[1] ? p[0] : p[1]; if (p[2] > mx) mx = p[2]; if (p[2] < mn) mn = p[2];
        clip += mn == 255; crush += mx == 0; ch += mx == 255;
    }
    Tone t = {cnt ? sum / cnt : 0, cnt ? 100.0 * clip / cnt : 0, cnt ? 100.0 * crush / cnt : 0, cnt ? 100.0 * ch / cnt : 0, 0, 0, 0, 0};
    const double ps[4] = {0.01, 0.05, 0.50, 0.95}; int *out[4] = {&t.p01, &t.p05, &t.p50, &t.p95};
    for (int k = 0; k < 4; k++) { size_t c = 0; int b = 0; for (; b < 256; b++) { c += hist[b]; if ((double)c >= ps[k] * cnt) break; } *out[k] = b > 255 ? 255 : b; }
    return t;
}
static void tone_json(const char *name, Tone t) {
    printf("\"%s\": {\"p01\": %d, \"p05\": %d, \"p50\": %d, \"p95\": %d, \"mean_luma\": %.3f, \"clip_pct\": %.6f, \"crush_pct\": %.6f, \"channel_clip_pct\": %.6f}", name, t.p01, t.p05, t.p50, t.p95, t.mean, t.clip, t.crush, t.chclip);
}
static int cmp_d(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return x < y ? -1 : x > y; }

int main(int argc, char **argv) { @autoreleasepool {
    if (argc < 6) { fprintf(stderr, "grade_cal <adaptive_grade.metal> <agx_hdr.metal> <bloom_bright.metal> <frame.png | -> <out prefix | -> [key=value ...]\n"); return 2; }
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice(); if (!dev) { fprintf(stderr, "no Metal device\n"); return 1; }
    id<MTLCommandQueue> q = [dev newCommandQueue]; NSError *err = nil;
    NSMutableString *src = [NSMutableString stringWithUTF8String:k_head];
    for (int i = 6; i < argc; i++) if (!strncmp(argv[i], "define=", 7)) {
        NSString *d = @(argv[i] + 7); NSRange r = [d rangeOfString:@"="]; if (r.location == NSNotFound) { fprintf(stderr, "define=NAME=VALUE\n"); return 2; }
        [src appendFormat:@"#define %@ %@\n", [d substringToIndex:r.location], [d substringFromIndex:r.location + 1]];
    }
    [src appendFormat:@"%@\n%@\n%@\n%s", text(argv[2]), text(argv[3]), text(argv[1]), k_sh];
    id<MTLLibrary> lib = [dev newLibraryWithSource:src options:nil error:&err];
    if (!lib) { fprintf(stderr, "the modules do not compile: %s\n", err.localizedDescription.UTF8String); return 1; }

    const char *probe = sopt(argc, argv, "probe", NULL);
    if (probe) {
        NSArray<NSString *> *rows = [[text(probe) stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet] componentsSeparatedByString:@"\n"];
        int n = (int)rows.count; float *in = calloc((size_t)n * 12, sizeof(float));
        for (int i = 0; i < n; i++) {
            NSArray<NSString *> *f = [rows[i] componentsSeparatedByCharactersInSet:NSCharacterSet.whitespaceCharacterSet];
            if (f.count != 12) { fprintf(stderr, "probe row %d: 12 numbers\n", i + 1); return 2; }
            for (int k = 0; k < 12; k++) in[(size_t)(k / 4) * n * 4 + (size_t)i * 4 + k % 4] = f[k].floatValue;
        }
        MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA32Float width:n height:3 mipmapped:NO];
        id<MTLTexture> t = [dev newTextureWithDescriptor:td]; [t replaceRegion:MTLRegionMake2D(0, 0, n, 3) mipmapLevel:0 withBytes:in bytesPerRow:(NSUInteger)n * 16];
        NSMutableArray<id<MTLTexture>> *outs = [NSMutableArray array]; for (int k = 0; k < 4; k++) [outs addObject:target(dev, MTLPixelFormatRGBA32Float, n, 1)];
        pass(q, mkpipe(dev, lib, @"fs_probe", MTLPixelFormatRGBA32Float, 4, NO), outs, nil, nil, NULL, t, nil, nil, nil, 1, YES);
        float *o = malloc((size_t)n * 16 * 4);
        for (int k = 0; k < 4; k++) [outs[k] getBytes:o + (size_t)k * n * 4 bytesPerRow:(NSUInteger)n * 16 fromRegion:MTLRegionMake2D(0, 0, n, 1) mipmapLevel:0];
        for (int i = 0; i < n; i++) {
            const float *a = o + (size_t)i * 4, *b = o + (size_t)(n + i) * 4, *c = o + (size_t)(2 * n + i) * 4, *d = o + (size_t)(3 * n + i) * 4;
            printf("%.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g %.9g\n", a[0], a[1], a[2], a[3], b[0], b[1], c[0], c[1], c[2], d[0], d[1], d[2], b[2], b[3], c[3], d[3]);
        }
        return 0;
    }

    // the frame, as its bytes are
    CGImageSourceRef is = CGImageSourceCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:@(argv[4])], NULL); CGImageRef img = is ? CGImageSourceCreateImageAtIndex(is, 0, NULL) : NULL;
    if (!img) { fprintf(stderr, "%s is not an image\n", argv[4]); return 1; }
    int W = (int)CGImageGetWidth(img), H = (int)CGImageGetHeight(img); size_t N = (size_t)W * H; uint8_t *before = calloc(N, 4);
    CGColorSpaceRef cs = CGImageGetColorSpace(img); cs = cs && CGColorSpaceGetModel(cs) == kCGColorSpaceModelRGB ? CGColorSpaceRetain(cs) : CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGContextRef cg = CGBitmapContextCreate(before, W, H, 8, (size_t)W * 4, cs, (CGBitmapInfo)kCGImageAlphaNoneSkipLast);      // the image's own colour space: no conversion
    CGContextSetBlendMode(cg, kCGBlendModeCopy); CGContextDrawImage(cg, CGRectMake(0, 0, W, H), img); CGContextRelease(cg); CGImageRelease(img); CFRelease(is); CGColorSpaceRelease(cs);
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm width:W height:H mipmapped:NO];
    id<MTLTexture> tsrc = [dev newTextureWithDescriptor:td]; [tsrc replaceRegion:MTLRegionMake2D(0, 0, W, H) mipmapLevel:0 withBytes:before bytesPerRow:(NSUInteger)W * 4];

    U u = {0}; u.base_bloom = (float)atof(sopt(argc, argv, "base_bloom", "0.5")); u.has_bloom = atoi(sopt(argc, argv, "bloom", "1")) ? 1 : 0; u.far_cm = (float)atof(sopt(argc, argv, "far", "30")) * 100;
    const char *force = sopt(argc, argv, "force", NULL);
    if (force) { float f[4] = {0}; sscanf(force, "%f,%f,%f,%f", f, f + 1, f + 2, f + 3); u.force = simd_make_float4(f[0], f[1], f[2], f[3]); u.forced = 1; }

    // what the composite had
    id<MTLTexture> hdr = target(dev, MTLPixelFormatRGBA16Float, W, H), depth = target(dev, MTLPixelFormatDepth32Float, W, H);
    id<MTLTexture> ba = target(dev, MTLPixelFormatRGBA16Float, W / 4, H / 4), bb = target(dev, MTLPixelFormatRGBA16Float, W / 4, H / 4);
    td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm width:1 height:1 mipmapped:NO]; id<MTLTexture> gbuf = [dev newTextureWithDescriptor:td];
    { uint8_t z[4] = {0}; [gbuf replaceRegion:MTLRegionMake2D(0, 0, 1, 1) mipmapLevel:0 withBytes:z bytesPerRow:4]; }
    MTLDepthStencilDescriptor *dd = [MTLDepthStencilDescriptor new]; dd.depthCompareFunction = MTLCompareFunctionAlways; dd.depthWriteEnabled = YES; id<MTLDepthStencilState> ds = [dev newDepthStencilStateWithDescriptor:dd];
    pass(q, mkpipe(dev, lib, @"fs_lift", MTLPixelFormatRGBA16Float, 1, NO), @[hdr], nil, nil, NULL, tsrc, nil, nil, nil, 1, NO);
    pass(q, mkpipe(dev, lib, @"fs_depth", MTLPixelFormatInvalid, 0, YES), @[], depth, ds, &u, tsrc, nil, nil, nil, 1, NO);
    pass(q, mkpipe(dev, lib, @"fs_bright", MTLPixelFormatRGBA16Float, 1, NO), @[ba], nil, nil, NULL, hdr, nil, nil, nil, 1, NO);
    id<MTLRenderPipelineState> blur = mkpipe(dev, lib, @"fs_blur", MTLPixelFormatRGBA16Float, 1, NO);
    const float steps[4][2] = {{1, 0}, {0, 1}, {2.5f, 0}, {0, 2.5f}};
    for (int i = 0; i < 4; i++) { U b = u; b.dx = steps[i][0]; b.dy = steps[i][1]; pass(q, blur, @[i & 1 ? ba : bb], nil, nil, &b, i & 1 ? bb : ba, nil, nil, nil, 1, NO); }

    // the game's own measurement: quarter size, 64x64 of log2(lum + delta), the mean, back to a luminance
    id<MTLTexture> qd = target(dev, MTLPixelFormatRGBA16Float, W / 4, H / 4), ll = target(dev, MTLPixelFormatR32Float, 64, 64);
    pass(q, mkpipe(dev, lib, @"fs_down", MTLPixelFormatRGBA16Float, 1, NO), @[qd], nil, nil, NULL, hdr, nil, nil, nil, 1, NO);
    pass(q, mkpipe(dev, lib, @"fs_loglum", MTLPixelFormatR32Float, 1, NO), @[ll], nil, nil, NULL, qd, nil, nil, nil, 1, YES);
    { float v[64 * 64]; [ll getBytes:v bytesPerRow:64 * 4 fromRegion:MTLRegionMake2D(0, 0, 64, 64) mipmapLevel:0]; double m = 0; for (int i = 0; i < 64 * 64; i++) m += v[i];
      u.lum = (float)(exp2(m / 4096.0) - atof(sopt(argc, argv, "lum_delta", "1.0"))); }
    const char *key_opt = sopt(argc, argv, "key", NULL); if (key_opt) u.lum = exp2f((float)atof(key_opt));
    const char *sky_opt = sopt(argc, argv, "sky", NULL);

    // the sky share and the packed exposure, the weights, the round trip and the grade
    id<MTLRenderPipelineState> grade = mkpipe(dev, lib, @"fs_grade", MTLPixelFormatRGBA32Float, 1, NO);
    id<MTLTexture> out = target(dev, MTLPixelFormatRGBA32Float, W, H); float *f = malloc(N * 16); float sig[4], wts[4];
    uint8_t *after = malloc(N * 4), *trip = malloc(N * 4);
    for (int k = 0; k < 5; k++) {
        const int mode = (int[]){2, 4, 3, 1, 0}[k];
        U m = u; m.mode = (float)mode; pass(q, grade, @[out], nil, nil, &m, hdr, depth, ba, gbuf, 1, YES);
        [out getBytes:f bytesPerRow:(NSUInteger)W * 16 fromRegion:MTLRegionMake2D(0, 0, W, H) mipmapLevel:0];
        if (mode == 2) { u.sky = sky_opt ? (float)atof(sky_opt) : f[0]; u.adapted = atoi(sopt(argc, argv, "relay", "1")) ? f[1] : 1.0f; }
        else if (mode == 4) memcpy(wts, f, sizeof wts);
        else if (mode == 3) memcpy(sig, f, sizeof sig);
        else { uint8_t *o = mode ? trip : after; for (size_t i = 0; i < N * 4; i++) { float v = f[i]; o[i] = (i & 3) == 3 ? 255 : (uint8_t)(fminf(fmaxf(v, 0), 1) * 255.0f + 0.5f); } }
    }
    free(f);

    // HUD boxes: as captured, and out of the statistics
    uint8_t *skip = calloc(N, 1); int boxes = 0;
    for (int i = 6; i < argc; i++) if (!strncmp(argv[i], "mask=", 5)) {
        int x, y, w, h; if (sscanf(argv[i] + 5, "%d,%d,%d,%d", &x, &y, &w, &h) != 4) { fprintf(stderr, "mask=x,y,w,h\n"); return 2; }
        boxes++;
        for (int r = y < 0 ? 0 : y; r < y + h && r < H; r++) for (int c = x < 0 ? 0 : x; c < x + w && c < W; c++) { size_t k = (size_t)r * W + c; skip[k] = 1; memcpy(after + k * 4, before + k * 4, 4); }
    }
    Tone tb = tone(before, skip, N), ta = tone(after, skip, N);
    size_t hist[4] = {0}; int worst = 0; size_t seen = 0;                       // round trip: |rebuilt - captured| in codes, outside the HUD
    for (size_t i = 0; i < N; i++) { if (skip[i]) continue; int d = 0; for (int k = 0; k < 3; k++) { int e = abs((int)trip[i * 4 + k] - (int)before[i * 4 + k]); if (e > d) d = e; } hist[d > 3 ? 3 : d]++; if (d > worst) worst = d; seen++; }

    // pictures
    char path[4096]; const char *prefix = argv[5]; int sw = W / 2, sh = H / 2; uint8_t *strip = malloc((size_t)sw * 2 * sh * 4);
    for (int side = 0; side < 2; side++) { const uint8_t *s = side ? after : before;
        for (int y = 0; y < sh; y++) for (int x = 0; x < sw; x++) for (int k = 0; k < 4; k++) {
            const uint8_t *p = s + ((size_t)(y * 2) * W + x * 2) * 4 + k; strip[((size_t)y * sw * 2 + side * sw + x) * 4 + k] = (uint8_t)((p[0] + p[4] + p[(size_t)W * 4] + p[(size_t)W * 4 + 4] + 2) / 4); } }
    snprintf(path, sizeof path, "%s_strip.png", prefix); int ok = save_png(path, strip, sw * 2, sh);
    float cx = 0.5f, cy = 0.45f; sscanf(sopt(argc, argv, "crop", "0.5,0.45"), "%f,%f", &cx, &cy);
    int cw = W / 4 < 960 ? W / 4 : 960, ch = H / 2 < 1080 ? H / 2 : 1080, x0 = (int)(cx * W) - cw / 2, y0 = (int)(cy * H) - ch / 2;
    x0 = x0 < 0 ? 0 : x0 > W - cw ? W - cw : x0; y0 = y0 < 0 ? 0 : y0 > H - ch ? H - ch : y0;
    uint8_t *crop = malloc((size_t)cw * 2 * ch * 4);
    for (int side = 0; side < 2; side++) for (int y = 0; y < ch; y++) memcpy(crop + ((size_t)y * cw * 2 + side * cw) * 4, (side ? after : before) + ((size_t)(y0 + y) * W + x0) * 4, (size_t)cw * 4);
    snprintf(path, sizeof path, "%s_crop.png", prefix); ok &= save_png(path, crop, cw * 2, ch);
    snprintf(path, sizeof path, "%s_after.png", prefix); ok &= save_png(path, after, W, H);

    printf("{\"frame\": \"%s\", \"size\": [%d, %d], \"hud_boxes\": %d, \"measured\": {\"key\": %.4f, \"mean_lum\": %.5f, \"sky\": %.4f, \"adapted_packed\": %.9g},\n", argv[4], W, H, boxes, sig[3], u.lum, u.sky, u.adapted);
    printf(" \"weights\": {\"exterior\": %.4f, \"interior\": %.4f, \"shaded\": %.4f, \"dark\": %.4f, \"forced\": %s},\n ", wts[0], wts[1], wts[2], wts[3], u.forced > 0.5 ? "true" : "false");
    tone_json("before", tb); printf(",\n "); tone_json("after", ta);
    printf(",\n \"round_trip\": {\"exact_pct\": %.3f, \"within_1_pct\": %.3f, \"within_2_pct\": %.3f, \"worst\": %d}", 100.0 * hist[0] / seen, 100.0 * (hist[0] + hist[1]) / seen, 100.0 * (hist[0] + hist[1] + hist[2]) / seen, worst);

    int loops = atoi(sopt(argc, argv, "time", "0"));
    if (loops > 0) {
        id<MTLRenderPipelineState> g8 = mkpipe(dev, lib, @"fs_grade", MTLPixelFormatRGBA8Unorm, 1, NO), b8 = mkpipe(dev, lib, @"fs_base", MTLPixelFormatRGBA8Unorm, 1, NO); id<MTLTexture> o8 = target(dev, MTLPixelFormatRGBA8Unorm, W, H);
        double *t = malloc(sizeof(double) * (size_t)loops * 3), med[3], lo[3];     // the three variants take turns, so a busy GPU slows them alike
        for (int i = -6; i < loops; i++) for (int v = 0; v < 3; v++) {
            U m = u; m.mode = 0; m.has_bloom = v == 2 ? 1 : 0;
            id<MTLCommandBuffer> cb = pass(q, v ? g8 : b8, @[o8], nil, nil, &m, hdr, depth, ba, gbuf, 4, YES); if (i >= 0) t[v * loops + i] = (cb.GPUEndTime - cb.GPUStartTime) * 1000.0 / 4.0;
        }
        for (int v = 0; v < 3; v++) { qsort(t + v * loops, (size_t)loops, sizeof(double), cmp_d); med[v] = t[v * loops + loops / 2]; lo[v] = t[v * loops]; }
        printf(",\n \"gpu_ms\": {\"device\": \"%s\", \"loops\": %d, \"median\": {\"tonemap_alone\": %.3f, \"module\": %.3f, \"module_and_bloom\": %.3f}, \"fastest\": {\"tonemap_alone\": %.3f, \"module\": %.3f, \"module_and_bloom\": %.3f}}",
               dev.name.UTF8String, loops, med[0], med[1] - med[0], med[2] - med[0], lo[0], lo[1] - lo[0], lo[2] - lo[0]);
    }
    printf(",\n \"written\": %s}\n", ok ? "true" : "false");
    return !ok;
} }
