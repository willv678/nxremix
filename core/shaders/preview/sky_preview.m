// Offline picture and GPU timing of core/shaders/env_sky_clouds.metal, with no game and no host: a full-screen triangle whose fragment shader computes a stand-in
// scattering sky (Rayleigh + Mie of the same form a procedural sky pass uses, with constants made up here) and passes it through nxr_sky_clouds.
//
//   clang -O1 -fobjc-arc -o <scratch>/sky_preview core/shaders/preview/sky_preview.m -framework Metal -framework Foundation -framework ImageIO -framework CoreGraphics
//   <scratch>/sky_preview <env_sky_clouds.metal> <out.png | out.f32> [key=value ...] [D:NAME=VALUE ...]
//     w, h (1280 x 720)     yaw (0), pitch (12): camera, degrees     fov (40): vertical, degrees
//     sun_el (30), sun_az (25): the sun, degrees (azimuth from the camera's yaw 0, clockwise seen from above)
//     lit (1.8): the sun colour's level (KTGL litCol; 0 = unknown)     lit_r, lit_g, lit_b (1, 0.94, 0.92): its colour
//     sky (1): level of the stand-in sky (0.02 for a night)     grey (0): 1 = an overcast stand-in (no blue)
//     stock=1: the stand-in sky alone     map=1: no camera; x is the azimuth -180..180, y the elevation 90..-10 degrees
//     exposure (0.9): for the .png only     drift_x, drift_y (0): the module's drift argument
//     bench=<n>: draw n frames and print the median GPU time of one (ms)
//     D:NAME=VALUE: a #define ahead of the module (D:NXR_SKY_COVER=0.6; D:NXR_SKY_QUAD=1 for the quad-shared mode)
//   out.f32: the target as it is, float32 RGBA rows from the top, linear. out.png: 1 - exp(-c * exposure), sRGB.
// Build and write outside the repository.
#import <Metal/Metal.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#import <CoreGraphics/CoreGraphics.h>
#include <simd/simd.h>

typedef struct { simd_float4 right, up, fwd, sun, lit, par, par2; } U;   // par: tan half fov, aspect, sky level, grey; par2: stock, map, drift x, drift y
static const char *k_head = "#include <metal_stdlib>\nusing namespace metal;\n";
static const char *k_fs =
    "struct U { float4 right, up, fwd, sun, lit, par, par2; };\n"
    "struct V { float4 p [[position]]; float2 ndc; };\n"
    "vertex V vs(uint id [[vertex_id]]) { V o; float2 q = float2(float((id << 1) & 2), float(id & 2)) * 2.0 - 1.0; o.p = float4(q, 0.5, 1.0); o.ndc = q; return o; }\n"
    "static float3 standin(float3 v, float3 s, U u) {\n"
    "    float c = dot(v, s); float g = 0.76;\n"
    "    float mie = pow(max(1.0 + g * g - 2.0 * g * c, 1e-3), -1.5) * 0.012;\n"
    "    float3 br = mix(float3(0.18, 0.42, 1.0), float3(0.55), u.par.w), bm = float3(1.0, 0.93, 0.82);\n"
    "    float3 in_s = br * (1.0 + c * c) * 0.75 + bm * mie + float3(0.02, 0.03, 0.05);\n"
    "    float depth = 1.0 / (max(v.y, 0.0) + 0.12);\n"
    "    float3 ext = mix(float3(0.10, 0.20, 0.42), float3(0.25), u.par.w);\n"
    "    float3 sky = in_s * (1.0 - exp(-ext * depth)) * 3.2;\n"
    "    float hz = exp(-max(v.y, 0.0) * 9.0);\n"
    "    sky = mix(sky, float3(nxr_sky_luma(sky)) * float3(1.05, 1.0, 0.95), hz * 0.55);\n"
    "    return sky * u.par.z; }\n"
    "fragment float4 fs(V in [[stage_in]], constant U& u [[buffer(0)]]) {\n"
    "    float3 v;\n"
    "    if (u.par2.y > 0.5) { float az = in.ndc.x * 3.14159265, el = (in.ndc.y * 50.0 + 40.0) * 0.01745329; v = float3(sin(az) * cos(el), sin(el), cos(az) * cos(el)); }\n"
    "    else v = u.fwd.xyz + u.right.xyz * (in.ndc.x * u.par.x * u.par.y) + u.up.xyz * (in.ndc.y * u.par.x);\n"
    "    float3 sky = standin(normalize(v), u.sun.xyz, u);\n"
    "    if (u.par2.x > 0.5) return float4(sky, 1.0);\n"
    "    return float4(nxr_sky_clouds(sky, v * 31622.0, -u.sun.xyz, u.lit.xyz, u.par2.zw, in.p.xy), 1.0); }\n";

static double opt(int argc, char **argv, const char *key, double dflt) {
    size_t n = strlen(key); for (int i = 3; i < argc; i++) if (!strncmp(argv[i], key, n) && argv[i][n] == '=') return atof(argv[i] + n + 1);
    return dflt;
}
static int cmp(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return (x > y) - (x < y); }
int main(int argc, char **argv) { @autoreleasepool {
    if (argc < 3) { fprintf(stderr, "sky_preview <env_sky_clouds.metal> <out.png|out.f32> [key=value ...] [D:NAME=VALUE ...]\n"); return 2; }
    int W = (int)opt(argc, argv, "w", 1280), H = (int)opt(argc, argv, "h", 720), bench = (int)opt(argc, argv, "bench", 0);
    const double rad = M_PI / 180.0;
    double yaw = opt(argc, argv, "yaw", 0) * rad, pitch = opt(argc, argv, "pitch", 12) * rad, el = opt(argc, argv, "sun_el", 30) * rad, az = opt(argc, argv, "sun_az", 25) * rad;
    float lit = (float)opt(argc, argv, "lit", 1.8);
    U u;
    u.fwd = simd_make_float4((float)(sin(yaw) * cos(pitch)), (float)sin(pitch), (float)(cos(yaw) * cos(pitch)), 0);
    u.right = simd_make_float4((float)cos(yaw), 0, (float)-sin(yaw), 0);
    u.up = simd_make_float4(simd_cross(u.fwd.xyz, u.right.xyz), 0);
    u.sun = simd_make_float4((float)(sin(az) * cos(el)), (float)sin(el), (float)(cos(az) * cos(el)), 0);
    u.lit = simd_make_float4(lit * (float)opt(argc, argv, "lit_r", 1.0), lit * (float)opt(argc, argv, "lit_g", 0.94), lit * (float)opt(argc, argv, "lit_b", 0.92), 0);
    u.par = simd_make_float4((float)tan(opt(argc, argv, "fov", 40) * rad * 0.5), (float)W / (float)H, (float)opt(argc, argv, "sky", 1.0), (float)opt(argc, argv, "grey", 0));
    u.par2 = simd_make_float4((float)opt(argc, argv, "stock", 0), (float)opt(argc, argv, "map", 0), (float)opt(argc, argv, "drift_x", 0), (float)opt(argc, argv, "drift_y", 0));
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice(); if (!dev) { fprintf(stderr, "no Metal device\n"); return 1; }
    id<MTLCommandQueue> q = [dev newCommandQueue]; NSError *e = nil;
    NSString *mod = [NSString stringWithContentsOfFile:@(argv[1]) encoding:NSUTF8StringEncoding error:&e]; if (!mod) { fprintf(stderr, "%s cannot be read\n", argv[1]); return 1; }
    NSMutableString *defs = [NSMutableString string];
    for (int i = 3; i < argc; i++) if (!strncmp(argv[i], "D:", 2)) { char *eq = strchr(argv[i], '='); if (eq) [defs appendFormat:@"#define %.*s %s\n", (int)(eq - argv[i] - 2), argv[i] + 2, eq + 1]; }
    id<MTLLibrary> lib = [dev newLibraryWithSource:[NSString stringWithFormat:@"%s%@%@\n%s", k_head, defs, mod, k_fs] options:nil error:&e];
    if (!lib) { fprintf(stderr, "the module does not compile: %s\n", e.localizedDescription.UTF8String); return 1; }
    MTLRenderPipelineDescriptor *pd = [MTLRenderPipelineDescriptor new];
    pd.vertexFunction = [lib newFunctionWithName:@"vs"]; pd.fragmentFunction = [lib newFunctionWithName:@"fs"]; pd.colorAttachments[0].pixelFormat = MTLPixelFormatRGBA32Float;
    id<MTLRenderPipelineState> ps = [dev newRenderPipelineStateWithDescriptor:pd error:&e]; if (!ps) { fprintf(stderr, "pipeline: %s\n", e.localizedDescription.UTF8String); return 1; }
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA32Float width:W height:H mipmapped:NO];
    td.usage = MTLTextureUsageRenderTarget; td.storageMode = MTLStorageModeShared;
    id<MTLTexture> ct = [dev newTextureWithDescriptor:td];
    int frames = bench > 0 ? bench : 1; double *ms = calloc((size_t)frames, sizeof(double));
    for (int f = 0; f < frames; f++) {
        id<MTLCommandBuffer> cb = [q commandBuffer];
        MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor new];
        rp.colorAttachments[0].texture = ct; rp.colorAttachments[0].loadAction = MTLLoadActionDontCare; rp.colorAttachments[0].storeAction = MTLStoreActionStore;
        id<MTLRenderCommandEncoder> en = [cb renderCommandEncoderWithDescriptor:rp];
        [en setRenderPipelineState:ps]; [en setFragmentBytes:&u length:sizeof u atIndex:0]; [en drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3]; [en endEncoding];
        [cb commit]; [cb waitUntilCompleted];
        if (cb.status != MTLCommandBufferStatusCompleted) { fprintf(stderr, "the frame failed: %s\n", cb.error.localizedDescription.UTF8String); return 1; }
        ms[f] = (cb.GPUEndTime - cb.GPUStartTime) * 1000.0;
    }
    if (bench > 0) { qsort(ms, (size_t)frames, sizeof(double), cmp); printf("gpu_ms_median %.4f min %.4f frames %d size %dx%d\n", ms[frames / 2], ms[0], frames, W, H); }
    float *px = malloc((size_t)W * H * 16); [ct getBytes:px bytesPerRow:(NSUInteger)W * 16 fromRegion:MTLRegionMake2D(0, 0, W, H) mipmapLevel:0];
    size_t ln = strlen(argv[2]); int ok = 0;
    if (ln > 4 && !strcmp(argv[2] + ln - 4, ".f32")) { FILE *fo = fopen(argv[2], "wb"); if (fo) { ok = fwrite(px, 16, (size_t)W * H, fo) == (size_t)W * H; fclose(fo); } }
    else {
        float ex = (float)opt(argc, argv, "exposure", 0.9); uint8_t *o = malloc((size_t)W * H * 4);
        for (size_t i = 0; i < (size_t)W * H; i++) { for (int c = 0; c < 3; c++) { float x = 1.0f - expf(-fmaxf(px[i * 4 + c], 0.0f) * ex); x = x <= 0.0031308f ? x * 12.92f : 1.055f * powf(x, 1.0f / 2.4f) - 0.055f; o[i * 4 + c] = (uint8_t)lroundf(fminf(fmaxf(x, 0.0f), 1.0f) * 255.0f); } o[i * 4 + 3] = 255; }
        CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB); CGDataProviderRef dp = CGDataProviderCreateWithData(NULL, o, (size_t)W * H * 4, NULL);
        CGImageRef out = CGImageCreate((size_t)W, (size_t)H, 8, 32, (size_t)W * 4, cs, (CGBitmapInfo)kCGImageAlphaNoneSkipLast, dp, NULL, false, kCGRenderingIntentDefault);
        CGImageDestinationRef d = CGImageDestinationCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:@(argv[2])], CFSTR("public.png"), 1, NULL);
        if (d) { CGImageDestinationAddImage(d, out, NULL); ok = CGImageDestinationFinalize(d); CFRelease(d); }
        CGImageRelease(out); CGDataProviderRelease(dp); CGColorSpaceRelease(cs); free(o);
    }
    free(px); free(ms);
    if (!ok) { fprintf(stderr, "%s cannot be written\n", argv[2]); return 1; }
    return 0;
} }
