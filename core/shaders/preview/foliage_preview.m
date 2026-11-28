// Offline comparison of the ground as the game draws it, Phase 3 shell grass (core/shaders/shell_grass.metal) and Foliage V2 (core/shaders/foliage_v2.metal), with no
// game and no host: a sunlit, gently rolling terrain patch drawn the way nxnative's host draws a grass draw (the surface with the constants of mode 1, then each shell
// with the viewport moved up by whole pixels, the slope-scaled depth bias of its move and the constants of mode 2; grass_preview.m is the same for one module, unlit).
// The albedo each module returns is clamped as an 8-bit G-buffer target would and lit the way a deferred pass would light it (sun N.L + ambient, the ground's normal
// for a blade as for the ground), so what the backlight adds is seen as it would be after the game's light pass, under a sky with the sun in it.
//
//   clang -O1 -fobjc-arc -o <scratch>/foliage_preview core/shaders/preview/foliage_preview.m -framework Metal -framework Foundation -framework ImageIO \
//         -framework CoreGraphics -framework CoreText
//   <scratch>/foliage_preview <core/shaders folder> <out folder> [key=value ...]
// It writes into <out folder> (outside the repository):
//   foliage_close.png, foliage_mid.png   three panels: stock ground | Phase 3 shells | Foliage V2. close: a low camera looking towards the sun; mid: the game's
//                                        exploration camera (1.9 m up, 21 degrees down), towards the sun
//   foliage_away.png                     the mid camera turned round, the sun behind it: no backlight
//   foliage_gust.png                     Foliage V2 from the mid camera at three frames: the gust bands travel
//   foliage_v2_close.png, foliage_v2_mid.png   the Foliage V2 panels alone, for a look at full size
// Keys:
//   w, h (1920 x 1080): one panel     tex=<png>: a ground texture in place of the built-in painted lawn (a game file's dump stays outside the repository)
//   layers (10), reach (0.03): Foliage V2's shells and how far up the screen the last one is; layers3 (10), reach3 (0.03): Phase 3's as shipped     stand (0.08: see the handoff note on curved ground)     tile (3): metres one texture repeat covers
//   height, density, wind, ao: grass.tsv's values (0.03, 160, 0.12, 0.45)     frame (0): the present counter
//   sun (16): the sun's height in degrees     fov (0.6981): vertical, radians (the game's 40 degrees)
//   def=<text>: a line of #defines put before both modules (def='#define NXR_FOL_BALD 0.4'), to try values without editing a module
//   selftest=1: no pictures; checks that mode 0 is the game's picture bit for bit, that shells draw something and that nothing is drawn past the far
//                distance (core/tests/test_foliage_v2.py runs it)
//   bench=1: also draw each variant 25 times at 3840 x 2160, taking turns, from the close and mid cameras and print the GPU time of a frame: the fastest (what the shader costs when nothing else has the GPU) and the median
#import <Metal/Metal.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#import <CoreGraphics/CoreGraphics.h>
#import <CoreText/CoreText.h>
#include <simd/simd.h>

typedef struct { uint32_t mode; float shift_hi, shift_lo, up_y, height, density, reach, frame, wind, ao, layer; uint32_t tex; } nxr_grass_params;   // nxnative nvn_remix_grass.h
static int shifts(int layers, float reach_px, int shift[33]) {   // nxnative nxr_grass_shifts
    int n = 0; shift[0] = 0; if (layers > 32) layers = 32;
    for (int j = 1; j <= layers; j++) { int s = (int)lroundf(reach_px * powf((float)j / (float)layers, 1.35f)); if (s <= shift[n]) s = shift[n] + 1; if ((float)s > reach_px + 0.5f) break; shift[++n] = s; }
    return n;
}
typedef struct { simd_float4x4 mvp; float tile, pad[3]; } VsU;
typedef struct { simd_float4 light_world, light_view, up_view, sun, amb, cam; } FsU;   // cam: 2 tan(fov / 2) / h, w / 2, h / 2

static const char *k_head = "#include <metal_stdlib>\nusing namespace metal;\n";
static const char *k_common =
    "struct VsU { float4x4 mvp; float tile; };\n"
    "struct FsU { float4 light_world, light_view, up_view, sun, amb, cam; };\n"
    "struct VIn { packed_float3 p; float pad; packed_float3 n; float pad2; };\n"
    "struct V { float4 p [[position]]; float2 uv; float3 n; };\n"
    "vertex V vs(uint id [[vertex_id]], constant VsU& u [[buffer(0)]], const device VIn *verts [[buffer(1)]]) {\n"
    "    V o; float3 p = float3(verts[id].p); o.p = u.mvp * float4(p, 1.0); o.uv = p.xz / u.tile; o.n = float3(verts[id].n); return o; }\n"
    "constexpr sampler smp(filter::linear, mip_filter::linear, address::repeat, max_anisotropy(16));\n"
    "static float3 tone(float3 c) { return 1.0 - exp(-1.25 * c); }\n"
    "fragment float4 fs(V in [[stage_in]], constant nxr_grass_params& g [[buffer(27)]], constant FsU& l [[buffer(1)]], texture2d<float> t [[texture(0)]]) {\n"
    "    nxr_grass_hit hit = nxr_grass(g, in.uv, float(t.get_width()) / float(t.get_height()), in.p, nxr_grass_weight(g, 0u), t);\n"
    "    if (hit.kill) discard_fragment();\n"
    "    float3 alb = saturate(PREVIEW_ALBEDO(hit, t.sample(smp, in.uv).rgb, l.light_view.xyz));\n"                       // an albedo target holds 0..1
    "    float3 c = alb * (l.sun.rgb * saturate(dot(normalize(in.n), l.light_world.xyz)) + l.amb.rgb);\n"
    "    return float4(tone(c), 1.0); }\n"
    "struct S { float4 p [[position]]; };\n"
    "vertex S vs_sky(uint id [[vertex_id]]) { S o; o.p = float4(id == 1u ? 3.0 : -1.0, id == 2u ? 3.0 : -1.0, 1.0, 1.0); return o; }\n"
    "fragment float4 fs_sky(S in [[stage_in]], constant FsU& l [[buffer(1)]]) {\n"
    "    float3 r = normalize(float3(l.cam.x * (in.p.x - l.cam.y), -l.cam.x * (in.p.y - l.cam.z), -1.0));\n"
    "    float el = dot(r, l.up_view.xyz), s = saturate(dot(r, l.light_view.xyz));\n"
    "    float3 c = mix(float3(0.80, 0.66, 0.46), float3(0.10, 0.24, 0.62), saturate(pow(max(el, 0.0), 0.5) * 1.6));\n"
    "    c += float3(1.0, 0.82, 0.55) * (0.55 * pow(s, 12.0) + 6.0 * pow(s, 900.0));\n"
    "    return float4(tone(c), 1.0); }\n";

static const char *arg(int argc, char **argv, const char *key) {
    size_t n = strlen(key); for (int i = 3; i < argc; i++) if (!strncmp(argv[i], key, n) && argv[i][n] == '=') return argv[i] + n + 1;
    return NULL;
}
static double opt(int argc, char **argv, const char *key, double dflt) { const char *v = arg(argc, argv, key); return v ? atof(v) : dflt; }

// the terrain: gentle rolls on a slight slope
static float ground(float x, float z) { return 0.22f * sinf(x * 0.21f + 0.5f) * sinf(z * 0.17f) + 0.07f * sinf(x * 0.63f + z * 0.41f) - 0.012f * z; }

// The built-in ground texture: a painted lawn (nothing of any game's), tileable. Soft patches of lighter and darker green, a few pale grey-brown ones that are not grass
static uint32_t th(int x, int y, int per, uint32_t seed) { uint32_t h = (uint32_t)((x % per + per) % per) * 0x9E3779B1u ^ ((uint32_t)((y % per + per) % per) * 0x85EBCA77u + seed); h ^= h >> 15; h *= 0x2C1B3C6Du; h ^= h >> 12; h *= 0x297A2D39u; h ^= h >> 15; return h; }
static float tn(float x, float y, int per, uint32_t seed) {   // value noise with period `per`
    int ix = (int)floorf(x), iy = (int)floorf(y); float fx = x - ix, fy = y - iy; fx = fx * fx * (3 - 2 * fx); fy = fy * fy * (3 - 2 * fy);
    float a = th(ix, iy, per, seed) / 4294967295.f, b = th(ix + 1, iy, per, seed) / 4294967295.f, c = th(ix, iy + 1, per, seed) / 4294967295.f, d = th(ix + 1, iy + 1, per, seed) / 4294967295.f;
    return (a + (b - a) * fx) + ((c + (d - c) * fx) - (a + (b - a) * fx)) * fy;
}
static uint8_t *lawn(int n) {
    uint8_t *px = malloc((size_t)n * n * 4);
    for (int y = 0; y < n; y++) for (int x = 0; x < n; x++) {
        float u = (float)x / n, v = (float)y / n;
        float big = 0.6f * tn(u * 4, v * 4, 4, 1) + 0.4f * tn(u * 9, v * 9, 9, 2), mid = tn(u * 24, v * 24, 24, 3), fine = tn(u * 160, v * 90, 160, 4), stone = 0.7f * tn(u * 5, v * 5, 5, 7) + 0.3f * tn(u * 21, v * 21, 21, 8);
        float g[3] = {0.150f + 0.10f * big, 0.270f + 0.13f * big, 0.085f + 0.03f * big};                       // linear: darker to lighter green
        float k = 0.82f + 0.25f * mid + 0.14f * (fine - 0.5f);
        float s = fminf(fmaxf((stone - 0.70f) / 0.05f, 0), 1);
        float st[3] = {0.36f, 0.33f, 0.27f};
        for (int c = 0; c < 3; c++) { float l = (g[c] * (1 - s) + st[c] * s) * k; l = l <= 0.0031308f ? l * 12.92f : 1.055f * powf(l, 1 / 2.4f) - 0.055f; px[((size_t)y * n + x) * 4 + c] = (uint8_t)lroundf(fminf(fmaxf(l, 0), 1) * 255); }
        px[((size_t)y * n + x) * 4 + 3] = 255;
    }
    return px;
}

typedef struct { float eye, pitch, yaw; } Cam;
typedef struct { id<MTLDevice> dev; id<MTLCommandQueue> q; id<MTLTexture> tex; id<MTLBuffer> vb, ib; NSUInteger nidx; float fov, sun_el, tile, stand; nxr_grass_params base; } Scene;
typedef struct { id<MTLRenderPipelineState> ps, sky; } Variant;

static Variant build(Scene *sc, NSString *module, NSString *defs, const char *albedo) {
    NSError *e = nil; Variant v = {nil, nil};
    NSString *src = [NSString stringWithFormat:@"%s%@\n#define PREVIEW_ALBEDO(hit, a, l) %s\n%@\n%s", k_head, defs, albedo, module, k_common];
    id<MTLLibrary> lib = [sc->dev newLibraryWithSource:src options:nil error:&e];
    if (!lib) { fprintf(stderr, "a module does not compile: %s\n", e.localizedDescription.UTF8String); exit(1); }
    MTLRenderPipelineDescriptor *pd = [MTLRenderPipelineDescriptor new]; pd.vertexFunction = [lib newFunctionWithName:@"vs"]; pd.fragmentFunction = [lib newFunctionWithName:@"fs"];
    pd.colorAttachments[0].pixelFormat = MTLPixelFormatRGBA8Unorm_sRGB; pd.depthAttachmentPixelFormat = MTLPixelFormatDepth32Float;
    v.ps = [sc->dev newRenderPipelineStateWithDescriptor:pd error:&e]; if (!v.ps) { fprintf(stderr, "no pipeline: %s\n", e.localizedDescription.UTF8String); exit(1); }
    pd.vertexFunction = [lib newFunctionWithName:@"vs_sky"]; pd.fragmentFunction = [lib newFunctionWithName:@"fs_sky"];
    v.sky = [sc->dev newRenderPipelineStateWithDescriptor:pd error:&e]; if (!v.sky) { fprintf(stderr, "no sky pipeline: %s\n", e.localizedDescription.UTF8String); exit(1); }
    return v;
}

// One picture → RGBA bytes at out (W * H * 4), and the GPU's time for it in ms. layers 0: the ground alone, as the game draws it
static double draw(Scene *sc, Variant v, Cam cam, int W, int H, int layers, float reach_k, float frame, uint8_t *out) {
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm_sRGB width:W height:H mipmapped:NO]; td.usage = MTLTextureUsageRenderTarget; td.storageMode = MTLStorageModeShared;
    id<MTLTexture> ct = [sc->dev newTextureWithDescriptor:td]; td.pixelFormat = MTLPixelFormatDepth32Float; td.storageMode = MTLStorageModePrivate; id<MTLTexture> dt = [sc->dev newTextureWithDescriptor:td];
    MTLDepthStencilDescriptor *dd = [MTLDepthStencilDescriptor new]; dd.depthCompareFunction = MTLCompareFunctionLessEqual; dd.depthWriteEnabled = YES; id<MTLDepthStencilState> ds = [sc->dev newDepthStencilStateWithDescriptor:dd];
    dd.depthCompareFunction = MTLCompareFunctionAlways; dd.depthWriteEnabled = NO; id<MTLDepthStencilState> ds_sky = [sc->dev newDepthStencilStateWithDescriptor:dd];
    // the camera: a look-at frame from pitch and yaw (yaw 0 looks down -z, where the sun is)
    float t = 1.0f / tanf(sc->fov * 0.5f), n = 0.1f, f = 400, cp = cosf(cam.pitch), sp = sinf(cam.pitch);
    simd_float3 fw = {sinf(cam.yaw) * cp, sp, -cosf(cam.yaw) * cp}, rt = simd_normalize(simd_cross(fw, (simd_float3){0, 1, 0})), up = simd_cross(rt, fw), eye = {0, ground(0, 0) + cam.eye, 0};
    simd_float4x4 view = {{{rt.x, up.x, -fw.x, 0}, {rt.y, up.y, -fw.y, 0}, {rt.z, up.z, -fw.z, 0}, {-simd_dot(rt, eye), -simd_dot(up, eye), simd_dot(fw, eye), 1}}};
    simd_float4x4 proj = {{{t * H / W, 0, 0, 0}, {0, t, 0, 0}, {0, 0, f / (n - f), -1}, {0, 0, n * f / (n - f), 0}}};
    simd_float3 lw = {0, sinf(sc->sun_el), -cosf(sc->sun_el)};
    VsU vu = {simd_mul(proj, view), sc->tile, {0, 0, 0}};
    FsU fu = {{lw.x, lw.y, lw.z, 0}, {simd_dot(rt, lw), simd_dot(up, lw), -simd_dot(fw, lw), 0}, {rt.y, up.y, -fw.y, 0}, {2.6f, 2.25f, 1.75f, 0}, {0.30f, 0.38f, 0.52f, 0}, {2.0f * tanf(sc->fov * 0.5f) / H, W * 0.5f, H * 0.5f, 0}};
    id<MTLBuffer> vub = [sc->dev newBufferWithBytes:&vu length:sizeof vu options:MTLResourceStorageModeShared], fub = [sc->dev newBufferWithBytes:&fu length:sizeof fu options:MTLResourceStorageModeShared];
    int shift[33]; float reach = reach_k * H; if (reach < 1) reach = 1; int ns = layers > 0 ? shifts(layers, reach, shift) : 0; shift[0] = 0;
    nxr_grass_params par[33];
    for (int j = 0; j <= ns; j++) { par[j] = sc->base; par[j].mode = !layers ? 0 : j ? 2 : 1; par[j].shift_hi = (float)shift[j]; par[j].shift_lo = j ? (float)shift[j - 1] : 0; par[j].up_y = -1; par[j].reach = reach; par[j].frame = frame; par[j].layer = ns ? (float)j / (float)ns : 0; par[j].tex = 1; }
    id<MTLBuffer> pb = [sc->dev newBufferWithBytes:par length:sizeof par options:MTLResourceStorageModeShared];
    MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
    rp.colorAttachments[0].texture = ct; rp.colorAttachments[0].loadAction = MTLLoadActionClear; rp.colorAttachments[0].storeAction = MTLStoreActionStore;
    rp.depthAttachment.texture = dt; rp.depthAttachment.loadAction = MTLLoadActionClear; rp.depthAttachment.clearDepth = 1;
    id<MTLCommandBuffer> cb = [sc->q commandBuffer]; id<MTLRenderCommandEncoder> en = [cb renderCommandEncoderWithDescriptor:rp];
    [en setCullMode:MTLCullModeNone]; [en setFragmentBuffer:fub offset:0 atIndex:1];
    [en setRenderPipelineState:v.sky]; [en setDepthStencilState:ds_sky]; [en drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [en setRenderPipelineState:v.ps]; [en setDepthStencilState:ds]; [en setVertexBuffer:vub offset:0 atIndex:0]; [en setVertexBuffer:sc->vb offset:0 atIndex:1]; [en setFragmentTexture:sc->tex atIndex:0];
    for (int j = 0; j <= ns; j++) {
        [en setViewport:(MTLViewport){0, -shift[j], W, H, 0, 1}]; [en setFragmentBuffer:pb offset:(NSUInteger)j * sizeof(nxr_grass_params) atIndex:27];
        [en setDepthBias:0 slopeScale:(float)shift[j] * (1.0f - sc->stand) clamp:0];   // nxnative nxr_grass_bias
        [en drawIndexedPrimitives:MTLPrimitiveTypeTriangle indexCount:sc->nidx indexType:MTLIndexTypeUInt32 indexBuffer:sc->ib indexBufferOffset:0];
    }
    [en endEncoding]; [cb commit]; [cb waitUntilCompleted];
    if (out) [ct getBytes:out bytesPerRow:W * 4 fromRegion:MTLRegionMake2D(0, 0, W, H) mipmapLevel:0];
    return (cb.GPUEndTime - cb.GPUStartTime) * 1000.0;
}

static int save(const char *dir, const char *name, uint8_t *px, int W, int H, int panels, const char *labels[]) {
    CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGContextRef cg = CGBitmapContextCreate(px, W, H, 8, (size_t)W * 4, cs, (CGBitmapInfo)kCGImageAlphaNoneSkipLast);
    for (int i = 0; labels && i < panels; i++) {   // a label in each panel's top-left corner, on a dark plate
        CGFloat size = H / 34.0; CTFontRef font = CTFontCreateWithName(CFSTR("Helvetica-Bold"), size, NULL);
        CGColorRef white = CGColorCreateSRGB(1, 1, 1, 1);
        NSDictionary *at = @{(id)kCTFontAttributeName: (__bridge id)font, (id)kCTForegroundColorAttributeName: (__bridge id)white};
        CTLineRef line = CTLineCreateWithAttributedString((__bridge CFAttributedStringRef)[[NSAttributedString alloc] initWithString:@(labels[i]) attributes:at]);
        double tw = CTLineGetTypographicBounds(line, NULL, NULL, NULL), x = (double)i * W / panels + size * 0.6, y = H - size * 1.7;
        CGContextSetRGBFillColor(cg, 0, 0, 0, 0.55); CGContextFillRect(cg, CGRectMake(x - size * 0.3, y - size * 0.35, tw + size * 0.6, size * 1.4));
        CGContextSetTextPosition(cg, x, y); CTLineDraw(line, cg); CFRelease(line); CFRelease(font); CGColorRelease(white);
    }
    CGImageRef img = CGBitmapContextCreateImage(cg);
    NSString *path = [NSString stringWithFormat:@"%s/%s", dir, name];
    CGImageDestinationRef d = CGImageDestinationCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:path], CFSTR("public.png"), 1, NULL);
    int ok = 0; if (d) { CGImageDestinationAddImage(d, img, NULL); ok = CGImageDestinationFinalize(d); CFRelease(d); }
    printf("%s %s (%d x %d)\n", ok ? "saved" : "NOT saved", path.UTF8String, W, H);
    CGImageRelease(img); CGContextRelease(cg); CGColorSpaceRelease(cs);
    return ok;
}
static void put(uint8_t *sheet, int SW, const uint8_t *panel, int W, int H, int at) { for (int y = 0; y < H; y++) memcpy(sheet + ((size_t)y * SW + (size_t)at * W) * 4, panel + (size_t)y * W * 4, (size_t)W * 4); }
static int cmp(const void *a, const void *b) { double d = *(const double *)a - *(const double *)b; return d < 0 ? -1 : d > 0; }

int main(int argc, char **argv) { @autoreleasepool {
    if (argc < 3) { fprintf(stderr, "foliage_preview <core/shaders folder> <out folder> [key=value ...]\n"); return 2; }
    int W = (int)opt(argc, argv, "w", 1920), H = (int)opt(argc, argv, "h", 1080), layers = (int)opt(argc, argv, "layers", 10), layers3 = (int)opt(argc, argv, "layers3", 10);
    float frame = (float)opt(argc, argv, "frame", 0), reach = (float)opt(argc, argv, "reach", 0.03), reach3 = (float)opt(argc, argv, "reach3", 0.03);
    Scene sc = {0}; sc.dev = MTLCreateSystemDefaultDevice(); if (!sc.dev) { fprintf(stderr, "no Metal device\n"); return 1; }
    sc.q = [sc.dev newCommandQueue]; sc.fov = (float)opt(argc, argv, "fov", 0.6981); sc.sun_el = (float)(opt(argc, argv, "sun", 16) * M_PI / 180); sc.tile = (float)opt(argc, argv, "tile", 3); sc.stand = (float)opt(argc, argv, "stand", 0.08);
    sc.base = (nxr_grass_params){.height = (float)opt(argc, argv, "height", 0.03), .density = (float)opt(argc, argv, "density", 160), .wind = (float)opt(argc, argv, "wind", 0.12), .ao = (float)opt(argc, argv, "ao", 0.45)};
    NSError *e = nil;
    NSString *v1 = [NSString stringWithContentsOfFile:[NSString stringWithFormat:@"%s/shell_grass.metal", argv[1]] encoding:NSUTF8StringEncoding error:&e];
    NSString *v2 = [NSString stringWithContentsOfFile:[NSString stringWithFormat:@"%s/foliage_v2.metal", argv[1]] encoding:NSUTF8StringEncoding error:&e];
    if (!v1 || !v2) { fprintf(stderr, "%s has no shell_grass.metal / foliage_v2.metal\n", argv[1]); return 1; }
    [[NSFileManager defaultManager] createDirectoryAtPath:@(argv[2]) withIntermediateDirectories:YES attributes:nil error:nil];
    // the ground texture, as the game reads an albedo: sRGB bytes, a full mip chain
    size_t tw = 1024, tht = 1024; uint8_t *px = NULL; const char *tp = arg(argc, argv, "tex");
    if (tp) {
        CGImageSourceRef is = CGImageSourceCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:@(tp)], NULL); CGImageRef img = is ? CGImageSourceCreateImageAtIndex(is, 0, NULL) : NULL;
        if (!img) { fprintf(stderr, "%s is not an image\n", tp); return 1; }
        tw = CGImageGetWidth(img); tht = CGImageGetHeight(img); px = calloc(tw * tht, 4);
        CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB); CGContextRef cg = CGBitmapContextCreate(px, tw, tht, 8, tw * 4, cs, (CGBitmapInfo)kCGImageAlphaNoneSkipLast);
        CGContextDrawImage(cg, CGRectMake(0, 0, tw, tht), img); CGContextRelease(cg); CGImageRelease(img); CFRelease(is); CGColorSpaceRelease(cs);
    } else px = lawn((int)tw);
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm_sRGB width:tw height:tht mipmapped:YES];
    sc.tex = [sc.dev newTextureWithDescriptor:td]; [sc.tex replaceRegion:MTLRegionMake2D(0, 0, tw, tht) mipmapLevel:0 withBytes:px bytesPerRow:tw * 4]; free(px);
    { id<MTLCommandBuffer> cb = [sc.q commandBuffer]; id<MTLBlitCommandEncoder> b = [cb blitCommandEncoder]; [b generateMipmapsForTexture:sc.tex]; [b endEncoding]; [cb commit]; [cb waitUntilCompleted]; }
    // the terrain: a grid, 0.5 m a cell, 80 m wide and 120 m long, the camera over its middle
    enum { NX = 160, NZ = 240 }; float (*vt)[8] = malloc(sizeof(float[8]) * (NX + 1) * (NZ + 1)); uint32_t *ix = malloc(sizeof(uint32_t) * NX * NZ * 6);
    for (int j = 0; j <= NZ; j++) for (int i = 0; i <= NX; i++) {
        float x = -40 + 0.5f * i, z = -60 + 0.5f * j, y = ground(x, z), dx = (ground(x + 0.05f, z) - ground(x - 0.05f, z)) / 0.1f, dz = (ground(x, z + 0.05f) - ground(x, z - 0.05f)) / 0.1f, l = sqrtf(dx * dx + 1 + dz * dz);
        float *p = vt[j * (NX + 1) + i]; p[0] = x; p[1] = y; p[2] = z; p[3] = 0; p[4] = -dx / l; p[5] = 1 / l; p[6] = -dz / l; p[7] = 0;
    }
    for (int j = 0, k = 0; j < NZ; j++) for (int i = 0; i < NX; i++) { uint32_t a = (uint32_t)(j * (NX + 1) + i), b = a + 1, c = a + NX + 1, d = c + 1; ix[k++] = a; ix[k++] = b; ix[k++] = c; ix[k++] = b; ix[k++] = d; ix[k++] = c; }
    sc.vb = [sc.dev newBufferWithBytes:vt length:sizeof(float[8]) * (NX + 1) * (NZ + 1) options:MTLResourceStorageModeShared]; sc.nidx = NX * NZ * 6;
    sc.ib = [sc.dev newBufferWithBytes:ix length:sizeof(uint32_t) * sc.nidx options:MTLResourceStorageModeShared]; free(vt); free(ix);

    const char *extra = arg(argc, argv, "def");
    NSString *(^defs)(int, int) = ^(int w, int h) { return [NSString stringWithFormat:@"%s\n#define NXR_FOL_VIEWPORT float2(%d.0, %d.0)\n#define NXR_FOL_TAN_HALF_FOV_Y %f\n#define NXR_FOL_UNITS_PER_M 1.0\n", extra ? extra : "", w, h, tanf(sc.fov * 0.5f)]; };
    Variant p3 = build(&sc, v1, defs(W, H), "nxr_grass_albedo(hit, a)"), f2 = build(&sc, v2, defs(W, H), "nxr_foliage_albedo(hit, a, l)");
    const Cam close_ = {0.42f, 0.0f, 0}, mid = {1.9f, -0.36f, 0}, away = {1.9f, -0.36f, (float)M_PI};
    if (opt(argc, argv, "selftest", 0) != 0) {
        // What must hold whatever the tuning: with the constants of mode 0 Foliage V2 is the game's picture, bit for bit (as shell_grass is); with shells it
        // draws blades and soil; and past its far distance (here: everywhere) it is the game's picture again
        size_t nb = (size_t)W * H * 4, d1 = 0, d2 = 0; uint8_t *a = malloc(nb), *b = malloc(nb);
        Variant none = build(&sc, v2, [defs(W, H) stringByAppendingString:@"#define NXR_FOL_LOD_FAR 0.01\n"], "nxr_foliage_albedo(hit, a, l)");
        draw(&sc, p3, mid, W, H, 0, reach3, frame, a); draw(&sc, f2, mid, W, H, 0, reach, frame, b);
        int same0 = !memcmp(a, b, nb);
        draw(&sc, f2, mid, W, H, layers, reach, frame, b); for (size_t i = 0; i < nb; i += 4) d1 += memcmp(a + i, b + i, 3) != 0;
        draw(&sc, none, mid, W, H, layers, reach, frame, b); for (size_t i = 0; i < nb; i += 4) d2 += memcmp(a + i, b + i, 3) != 0;
        printf("selftest: mode 0 %s, shells change %.1f%% of the pixels, past the far distance %zu pixels\n", same0 ? "identical" : "DIFFERS", 400.0 * d1 / nb, d2);
        free(a); free(b);
        return !(same0 && d1 * 4 > nb / 10 && d2 == 0);
    }
    const char *lab[3] = {"Stock ground", "Phase 3 shells (shell_grass)", "Foliage V2"};
    uint8_t *panel = malloc((size_t)W * H * 4), *sheet = malloc((size_t)W * 3 * H * 4); int ok = 1;
    struct { const char *name, *solo; Cam cam; } views[3] = {{"foliage_close.png", "foliage_v2_close.png", close_}, {"foliage_mid.png", "foliage_v2_mid.png", mid}, {"foliage_away.png", NULL, away}};
    for (int i = 0; i < 3; i++) {
        draw(&sc, p3, views[i].cam, W, H, 0, reach3, frame, panel); put(sheet, W * 3, panel, W, H, 0);
        draw(&sc, p3, views[i].cam, W, H, layers3, reach3, frame, panel); put(sheet, W * 3, panel, W, H, 1);
        draw(&sc, f2, views[i].cam, W, H, layers, reach, frame, panel); put(sheet, W * 3, panel, W, H, 2);
        if (views[i].solo) ok &= save(argv[2], views[i].solo, panel, W, H, 1, NULL);
        ok &= save(argv[2], views[i].name, sheet, W * 3, H, 3, lab);
    }
    const char *glab[3] = {"Foliage V2, frame +0", "frame +25", "frame +50"};
    for (int i = 0; i < 3; i++) { draw(&sc, f2, mid, W, H, layers, reach, frame + 25.0f * i, panel); put(sheet, W * 3, panel, W, H, i); }
    ok &= save(argv[2], "foliage_gust.png", sheet, W * 3, H, 3, glab);
    if (opt(argc, argv, "bench", 0) != 0) {
        enum { BW = 3840, BH = 2160, N = 25 };
        Variant b3 = build(&sc, v1, defs(BW, BH), "nxr_grass_albedo(hit, a)"), b2 = build(&sc, v2, defs(BW, BH), "nxr_foliage_albedo(hit, a, l)");
        struct { const char *name; Variant v; int layers; float reach; } run[4] = {{"stock ground", b3, 0, reach3}, {"phase 3 shells", b3, layers3, reach3}, {"foliage v2", b2, layers, reach}, {"foliage v2, phase 3's shells", b2, layers3, reach3}};
        const Cam cams[2] = {close_, mid}; const char *cn[2] = {"close", "mid"};
        printf("GPU time of one %d x %d frame of this scene over %d rounds (ms): the fastest, the median, and the fastest as a multiple of Phase 3's\n", BW, BH, N);
        // the variants take turns, round after round, so that whatever else the GPU is doing falls on all of them alike
        static double ms[2][4][N];
        for (int k = -1; k < N; k++) for (int c = 0; c < 2; c++) for (int r = 0; r < 4; r++) { double t = draw(&sc, run[r].v, cams[c], BW, BH, run[r].layers, run[r].reach, frame, NULL); if (k >= 0) ms[c][r][k] = t; }
        for (int c = 0; c < 2; c++) {
            double med[4]; for (int r = 0; r < 4; r++) { qsort(ms[c][r], N, sizeof(double), cmp); med[r] = N % 2 ? ms[c][r][N / 2] : (ms[c][r][N / 2 - 1] + ms[c][r][N / 2]) * 0.5; }
            for (int r = 0; r < 4; r++) printf("  %-5s %-34s %2d shells  %7.2f  %7.2f   %.2fx phase 3\n", cn[c], run[r].name, run[r].layers, ms[c][r][0], med[r], ms[c][r][0] / ms[c][1][0]);
        }
    }
    free(panel); free(sheet);
    return !ok;
} }
