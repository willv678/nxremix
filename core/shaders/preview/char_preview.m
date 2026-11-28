// Offline picture of core/shaders/char_nextgen.metal, with no game and no host: spheres of five synthetic materials (dark hair, fair hair, skin, wool, gold)
// under three lightings (sunlit, in shade, backlit), shaded the way a cel character shader does it and hooked the way the char_nextgen patcher hooks one:
//   ramp lookup at (lighting term, row) -> nxr_ng_ramp -> char_npr's warm ramp -> albedo * light -> char_npr's rim / key rim / bounce -> nxr_ng_finish.
// The material goes through nxr_ng_classify from the tag value a G-buffer shader would have written. The ramp is a two-tone step made here (a grey-violet
// shadow, a white lit end); nothing comes from a game. char_npr_upgrade.metal runs for real, on a depth target the harness draws first, with Phase 5's values.
//
//   clang -O1 -fobjc-arc -o <scratch>/char_preview core/shaders/preview/char_preview.m -framework Metal -framework Foundation -framework ImageIO -framework CoreGraphics
//   <scratch>/char_preview <char_nextgen.metal> <char_npr_upgrade.metal> <out.png> [key=value ...]
//     on=1|0       0: the same picture without the two nxr_ng hooks (what char_npr_p5 alone gives)
//     w, h         target size (1920 x 1080)      npr=1|0: char_npr's finish hook      exposure (1.0)      edge: ramp transition in texels of 256 (2)
//     fill=1       every pixel is a character surface (a flat patch behind each sphere), cols x rows cells (default 5 x 3; try 20 x 12)
//     mat=<0..4>   every cell takes one material (0 dark hair, 1 fair hair, 2 skin, 3 wool, 4 gold)      light=<0..2>: every cell one lighting
//     clip=<v>     pixels over v in any channel are painted magenta (0: off); the count is printed
//     bench=<n>    no picture: the shading pass n times with and n times without the hooks, median GPU time of each and the difference
//     D:<NAME>=<value>   a #define ahead of both modules (any NXR_NG_* / NXR_NPR_* tunable)
// Build and write outside the repository.
#import <Metal/Metal.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#import <CoreGraphics/CoreGraphics.h>

typedef struct { float w, h, cols, rows, fill, mat, light, exposure, tanfov, clip, pad0, pad1; } params;

static const char *k_head = "#include <metal_stdlib>\nusing namespace metal;\n";
static const char *k_npr =   // char_npr_p5's defines (recipes/fire-emblem-three-houses/shader_patches.json)
    "#ifndef NXR_NPR_RIM_STRENGTH\n#define NXR_NPR_RIM_STRENGTH 0.45\n#endif\n#ifndef NXR_NPR_KEY_STRENGTH\n#define NXR_NPR_KEY_STRENGTH 0.2\n#endif\n"
    "#ifndef NXR_NPR_BOUNCE_STRENGTH\n#define NXR_NPR_BOUNCE_STRENGTH 0.06\n#endif\n#ifndef NXR_NPR_KEY_POWER\n#define NXR_NPR_KEY_POWER 4.0\n#endif\n"
    // a long lens (not Phase 5's 0.36397), so that spheres off the axis stay round; the harness's camera uses the same value
    "#ifndef NXR_TAN_HALF_FOV_Y\n#define NXR_TAN_HALF_FOV_Y 0.12\n#endif\n";
static const char *k_scene =
    "struct U { float w, h, cols, rows, fill, mat, light, exposure, tanfov, clip, pad0, pad1; };\n"
    "struct V { float4 p [[position]]; };\n"
    "vertex V vs(uint id [[vertex_id]]) { V o; o.p = float4(float(id & 1u) * 4.0 - 1.0, float(id >> 1u) * 4.0 - 1.0, 0.0, 1.0); return o; }\n"
    "struct Hit { bool hit; bool sphere; float3 p; float3 n; int col; int row; };\n"
    // view space as char_npr has it: x right, y down, z away from the camera
    "static Hit scene(float2 pixel, constant U& u) {\n"
    "    float2 size = float2(u.w, u.h), g = float2(u.cols, u.rows); float aspect = size.x / size.y, Z0 = 4.0;\n"
    "    float2 ndc = pixel / size * 2.0 - 1.0; float3 rd = normalize(float3(ndc.x * u.tanfov * aspect, ndc.y * u.tanfov, 1.0));\n"
    "    float2 cell = clamp(floor(pixel / size * g), float2(0.0), g - 1.0); float2 cn = (cell + 0.5) / g * 2.0 - 1.0;\n"
    "    float3 c = float3(cn.x * u.tanfov * aspect * Z0, cn.y * u.tanfov * Z0, Z0);\n"
    "    float R = 0.42 * min(2.0 * u.tanfov * aspect * Z0 / g.x, 2.0 * u.tanfov * Z0 / g.y);\n"
    "    Hit h; h.col = int(cell.x); h.row = int(cell.y); h.hit = false; h.sphere = false; h.p = float3(0.0); h.n = float3(0.0, 0.0, -1.0);\n"
    "    float b = dot(rd, c), disc = b * b - dot(c, c) + R * R;\n"
    "    if (disc > 0.0) { h.p = rd * (b - sqrt(disc)); h.n = (h.p - c) / R; h.hit = true; h.sphere = true; }\n"
    "    else if (u.fill > 0.5) { h.p = rd * ((Z0 + R) / rd.z); h.hit = true; }\n"
    "    return h; }\n"
    "fragment float4 fs_depth(V in [[stage_in]], constant U& u [[buffer(0)]]) { Hit h = scene(in.p.xy, u); return float4(h.hit ? 1.0 / h.p.z : 0.0); }\n"
    "constexpr sampler ramp_smp(filter::linear, address::clamp_to_edge);\n"
    "fragment float4 fs(V in [[stage_in]], constant U& u [[buffer(0)]], texture2d<float> ramp [[texture(0)]], texture2d<float> depth [[texture(1)]]) {\n"
    "    Hit h = scene(in.p.xy, u);\n"
    "    if (!h.hit) { float t = in.p.y / u.h; return float4(mix(float3(0.30, 0.36, 0.46), float3(0.16, 0.17, 0.19), t), 1.0); }\n"
    "    int m = u.mat >= 0.0 ? int(u.mat) : h.col % 5, li = u.light >= 0.0 ? int(u.light) : h.row % 3;\n"
    "    const float3 albedo[5] = {float3(0.070, 0.115, 0.150), float3(0.78, 0.62, 0.36), float3(0.92, 0.70, 0.58), float3(0.14, 0.15, 0.22), float3(0.74, 0.55, 0.24)};\n"
    "    const float tag[5] = {2.0 / 8.0, 2.0 / 8.0, 1.0 / 8.0, 0.0, 3.0 / 8.0};\n"
    // world: x right, y up, z away from the camera. The key light: in front and above left; behind and above left when backlit.
    "    float3 n = float3(h.n.x, -h.n.y, h.n.z), eye = float3(-h.p.x, h.p.y, -h.p.z);\n"
    "    float3 l = normalize(li == 2 ? float3(-0.45, 0.60, 0.65) : float3(-0.50, 0.62, -0.60));\n"
    "    float term = saturate(dot(n, l) * 0.5 + 0.5) * (li == 1 ? 0.42 : 1.0);     // in shade: the game's shadow pulls the term to the dark end\n"
    "    float2 uv = float2(term, 0.5 / float(ramp.get_height()));\n"
    "    float3 r = ramp.sample(ramp_smp, uv).xyz; float gain = 0.0;\n"
    "#if PREVIEW_NG\n"
    "    r = nxr_ng_ramp(r, ramp, ramp_smp, uv, n, eye, l, nxr_ng_classify(tag[m]), gain);\n"
    "#endif\n"
    "    r = nxr_npr_warm_ramp(r);\n"
    "    float3 c = albedo[m] * float3(1.00, 0.96, 0.90) * r * u.exposure;\n"
    "#if PREVIEW_NPR\n"
    "    c = nxr_npr_finish(c, depth, in.p.xy, 0.0);\n"
    "#endif\n"
    "#if PREVIEW_NG\n"
    "    c = nxr_ng_finish(c, gain);\n"
    "#endif\n"
    "    return float4(c, 1.0); }\n"
    "fragment float4 fs_out(V in [[stage_in]], constant U& u [[buffer(0)]], texture2d<float> hdr [[texture(0)]]) {\n"
    "    float3 c = hdr.read(uint2(in.p.xy), 0).xyz;\n"
    "    if (u.clip > 0.0 && any(c > float3(u.clip))) return float4(1.0, 0.0, 1.0, 1.0);\n"
    "    return float4(saturate(c), 1.0); }\n";

static const char *arg(int argc, char **argv, const char *key) {
    size_t n = strlen(key); for (int i = 4; i < argc; i++) if (!strncmp(argv[i], key, n) && argv[i][n] == '=') return argv[i] + n + 1;
    return NULL;
}
static double opt(int argc, char **argv, const char *key, double dflt) { const char *v = arg(argc, argv, key); return v ? atof(v) : dflt; }
static int cmp(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return (x > y) - (x < y); }

int main(int argc, char **argv) { @autoreleasepool {
    if (argc < 4) { fprintf(stderr, "char_preview <char_nextgen.metal> <char_npr_upgrade.metal> <out.png> [key=value ...]\n"); return 2; }
    int W = (int)opt(argc, argv, "w", 1920), H = (int)opt(argc, argv, "h", 1080), on = (int)opt(argc, argv, "on", 1), npr = (int)opt(argc, argv, "npr", 1), bench = (int)opt(argc, argv, "bench", 0);
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice(); if (!dev) { fprintf(stderr, "no Metal device\n"); return 1; }
    id<MTLCommandQueue> q = [dev newCommandQueue]; NSError *e = nil;
    NSString *ng = [NSString stringWithContentsOfFile:@(argv[1]) encoding:NSUTF8StringEncoding error:&e], *np = [NSString stringWithContentsOfFile:@(argv[2]) encoding:NSUTF8StringEncoding error:&e];
    if (!ng || !np) { fprintf(stderr, "a module cannot be read\n"); return 1; }
    NSMutableString *defs = [NSMutableString string];
    for (int i = 4; i < argc; i++) if (!strncmp(argv[i], "D:", 2)) { char *eq = strchr(argv[i], '='); if (eq) [defs appendFormat:@"#define %.*s %s\n", (int)(eq - argv[i] - 2), argv[i] + 2, eq + 1]; }
    id<MTLRenderPipelineState> ps[2] = {nil, nil}, pdepth = nil, pout = nil;
    for (int k = 0; k < 2; k++) {   // k: with the nxr_ng hooks or without
        if (!bench && k != on) continue;
        NSString *src = [NSString stringWithFormat:@"%s#define PREVIEW_NG %d\n#define PREVIEW_NPR %d\n%@%s%@\n%@\n%s", k_head, k, npr, defs, k_npr, np, ng, k_scene];
        MTLCompileOptions *co = [MTLCompileOptions new];
        id<MTLLibrary> lib = [dev newLibraryWithSource:src options:co error:&e];
        if (!lib) { fprintf(stderr, "the modules do not compile: %s\n", e.localizedDescription.UTF8String); return 1; }
        if (e) { fprintf(stderr, "compiler diagnostics: %s\n", e.localizedDescription.UTF8String); return 1; }   // a warning is a failure here too
        MTLRenderPipelineDescriptor *pd = [MTLRenderPipelineDescriptor new]; pd.vertexFunction = [lib newFunctionWithName:@"vs"];
        pd.fragmentFunction = [lib newFunctionWithName:@"fs"]; pd.colorAttachments[0].pixelFormat = MTLPixelFormatRGBA16Float;
        ps[k] = [dev newRenderPipelineStateWithDescriptor:pd error:&e]; if (!ps[k]) { fprintf(stderr, "no pipeline: %s\n", e.localizedDescription.UTF8String); return 1; }
        if (!pdepth) {
            pd.fragmentFunction = [lib newFunctionWithName:@"fs_depth"]; pd.colorAttachments[0].pixelFormat = MTLPixelFormatR32Float; pdepth = [dev newRenderPipelineStateWithDescriptor:pd error:&e];
            pd.fragmentFunction = [lib newFunctionWithName:@"fs_out"]; pd.colorAttachments[0].pixelFormat = MTLPixelFormatRGBA8Unorm_sRGB; pout = [dev newRenderPipelineStateWithDescriptor:pd error:&e];
            if (!pdepth || !pout) { fprintf(stderr, "no pipeline: %s\n", e.localizedDescription.UTF8String); return 1; }
        }
    }
    // the ramp: 256 x 4, every row the same two-tone step
    enum { RW = 256, RH = 4 }; uint8_t ramp[RW * RH * 4]; float edge = (float)opt(argc, argv, "edge", 2);
    for (int y = 0; y < RH; y++) for (int x = 0; x < RW; x++) {
        float t = (x + 0.5f - RW * 0.5f) / (edge > 0.01f ? edge : 0.01f) + 0.5f; t = t < 0 ? 0 : t > 1 ? 1 : t; t = t * t * (3 - 2 * t);
        const float sh[3] = {0.50f, 0.48f, 0.56f}; uint8_t *p = ramp + (y * RW + x) * 4;
        for (int c = 0; c < 3; c++) p[c] = (uint8_t)lroundf((sh[c] + (1.0f - sh[c]) * t) * 255.0f);
        p[3] = 255;
    }
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm width:RW height:RH mipmapped:NO];
    id<MTLTexture> rt = [dev newTextureWithDescriptor:td]; [rt replaceRegion:MTLRegionMake2D(0, 0, RW, RH) mipmapLevel:0 withBytes:ramp bytesPerRow:RW * 4];
    td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatR32Float width:W height:H mipmapped:NO]; td.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead; td.storageMode = MTLStorageModePrivate;
    id<MTLTexture> dt = [dev newTextureWithDescriptor:td]; td.pixelFormat = MTLPixelFormatRGBA16Float; id<MTLTexture> ht = [dev newTextureWithDescriptor:td];
    td.pixelFormat = MTLPixelFormatRGBA8Unorm_sRGB; td.storageMode = MTLStorageModeShared; id<MTLTexture> ot = [dev newTextureWithDescriptor:td];
    params un = {(float)W, (float)H, (float)opt(argc, argv, "cols", 5), (float)opt(argc, argv, "rows", 3), (float)opt(argc, argv, "fill", 0), (float)opt(argc, argv, "mat", -1),
                 (float)opt(argc, argv, "light", -1), (float)opt(argc, argv, "exposure", 1), 0.12f, (float)opt(argc, argv, "clip", 0), 0, 0};
    id<MTLBuffer> ub = [dev newBufferWithBytes:&un length:sizeof un options:MTLResourceStorageModeShared];
    double (^pass)(id<MTLRenderPipelineState>, id<MTLTexture>, id<MTLTexture>, id<MTLTexture>) = ^double(id<MTLRenderPipelineState> p, id<MTLTexture> target, id<MTLTexture> t0, id<MTLTexture> t1) {
        MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
        rp.colorAttachments[0].texture = target; rp.colorAttachments[0].loadAction = MTLLoadActionDontCare; rp.colorAttachments[0].storeAction = MTLStoreActionStore;
        id<MTLCommandBuffer> cb = [q commandBuffer]; id<MTLRenderCommandEncoder> en = [cb renderCommandEncoderWithDescriptor:rp];
        [en setRenderPipelineState:p]; [en setFragmentBuffer:ub offset:0 atIndex:0]; if (t0) [en setFragmentTexture:t0 atIndex:0]; if (t1) [en setFragmentTexture:t1 atIndex:1];
        [en drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3]; [en endEncoding]; [cb commit]; [cb waitUntilCompleted];
        return (cb.GPUEndTime - cb.GPUStartTime) * 1000.0;
    };
    pass(pdepth, dt, nil, nil);
    if (bench) {
        double *t[2] = {calloc(bench, sizeof(double)), calloc(bench, sizeof(double))};
        for (int i = 0; i < 8; i++) { pass(ps[0], ht, rt, dt); pass(ps[1], ht, rt, dt); }   // warm up
        for (int i = 0; i < bench; i++) for (int k = 0; k < 2; k++) t[k][i] = pass(ps[k], ht, rt, dt);
        qsort(t[0], bench, sizeof(double), cmp); qsort(t[1], bench, sizeof(double), cmp);
        printf("%dx%d, %s, mat %g, light %g, %d frames: without %.3f ms, with %.3f ms, overhead %.3f ms (medians of GPU time)\n", W, H, un.fill > 0.5f ? "every pixel a character" : "spheres",
               un.mat, un.light, bench, t[0][bench / 2], t[1][bench / 2], t[1][bench / 2] - t[0][bench / 2]);
        return 0;
    }
    pass(ps[on], ht, rt, dt); pass(pout, ot, ht, nil);
    uint8_t *o = malloc((size_t)W * H * 4); [ot getBytes:o bytesPerRow:W * 4 fromRegion:MTLRegionMake2D(0, 0, W, H) mipmapLevel:0];
    CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB); CGDataProviderRef dp = CGDataProviderCreateWithData(NULL, o, (size_t)W * H * 4, NULL);
    CGImageRef out = CGImageCreate(W, H, 8, 32, W * 4, cs, (CGBitmapInfo)kCGImageAlphaNoneSkipLast, dp, NULL, false, kCGRenderingIntentDefault);
    CGImageDestinationRef d = CGImageDestinationCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:@(argv[3])], CFSTR("public.png"), 1, NULL);
    int ok = 0; if (d) { CGImageDestinationAddImage(d, out, NULL); ok = CGImageDestinationFinalize(d); CFRelease(d); }
    long over = 0; if (un.clip > 0) for (size_t i = 0; i < (size_t)W * H; i++) over += o[i * 4] == 255 && o[i * 4 + 1] == 0 && o[i * 4 + 2] == 255;
    printf("%s: %dx%d, hooks %s, char_npr finish %s", ok ? "saved" : "NOT saved", W, H, on ? "on" : "off", npr ? "on" : "off");
    if (un.clip > 0) printf(", %ld pixels over %g", over, un.clip);
    printf(" -> %s\n", argv[3]);
    CGImageRelease(out); CGDataProviderRelease(dp); CGColorSpaceRelease(cs); free(o);
    return !ok;
} }
