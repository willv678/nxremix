// Offline picture of shell grass, with no game and no host: a ground plane with a texture, drawn the way nxnative's host draws a grass draw (the surface with the
// constants of mode 1, then each shell with the viewport moved up by whole pixels, the slope-scaled depth bias of its move and the constants of mode 2), through
// core/shaders/shell_grass.metal. What it shows is the albedo the G-buffer would get, unlit.
//
//   clang -O1 -fobjc-arc -o <scratch>/grass_preview core/shaders/preview/grass_preview.m -framework Metal -framework Foundation -framework ImageIO -framework CoreGraphics
//   <scratch>/grass_preview <shell_grass.metal> <ground texture .png> <out.png> [key=value ...]
//     api=2|1      2: this repository's module (nxr_grass returns a hit, nxr_grass_albedo gives the colour). 1: the module as it was before (a factor for the albedo)
//     shells=1|0   0: the ground alone, as the game draws it
//     w, h         target size (3840 x 2160)        layers (10)     stand (0.02)    tile: metres one texture repeat covers (3)
//     height, density, reach, wind, ao: grass.tsv's values (0.03, 160, 0.03, 0.12, 0.45)     frame: the present counter (0)
//     eye (1.9): camera height in metres, pitch (-0.36): radians, fov (0.62): vertical, radians     less=1: a LESS depth compare (LEQUAL)
//     dark=<m>     api 2: the ground nearer than <m> metres has a baked light of 0 (drawn black, as the light pass would): no blade may grow from it and
//                  stand over the lit ground behind
// The texture is a game file's dump or anything else: pass its path, never copy it into this repository. Build and write outside the repository too.
#import <Metal/Metal.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#import <CoreGraphics/CoreGraphics.h>
#include <simd/simd.h>

typedef struct { uint32_t mode; float shift_hi, shift_lo, up_y, height, density, reach, frame, wind, ao, layer; uint32_t tex; } nxr_grass_params;   // nxnative nvn_remix_grass.h
static int shifts(int layers, float reach_px, int shift[33]) {   // nxnative nxr_grass_shifts
    int n = 0; shift[0] = 0; if (layers > 32) layers = 32;
    for (int j = 1; j <= layers; j++) { int s = (int)lroundf(reach_px * powf((float)j / (float)layers, 1.35f)); if (s <= shift[n]) s = shift[n] + 1; if ((float)s > reach_px + 0.5f) break; shift[++n] = s; }
    return n;
}
static const char *k_head = "#include <metal_stdlib>\nusing namespace metal;\n";
static const char *k_vs =
    "struct U { float4x4 mvp; float tile; float dark; };\n"
    "struct V { float4 p [[position]]; float2 uv; float baked; };\n"
    "vertex V vs(uint id [[vertex_id]], constant U& u [[buffer(0)]], const device float4 *verts [[buffer(1)]]) {\n"
    "    float4 a = verts[id]; V o; o.p = u.mvp * float4(a.xyz, 1.0); o.uv = a.xz / u.tile; o.baked = u.dark > 0.0 && a.z > -u.dark ? 0.0 : 1.0; return o; }\n"
    "constexpr sampler smp(filter::linear, mip_filter::linear, address::repeat, max_anisotropy(16));\n";
static const char *k_fs1 =
    "fragment float4 fs(V in [[stage_in]], constant nxr_grass_params& g [[buffer(27)]], texture2d<float> t [[texture(0)]]) {\n"
    "    bool kill; float k = nxr_grass(g, in.uv, float(t.get_width()) / float(t.get_height()), in.p, nxr_grass_weight(g, 0u), kill);\n"
    "    if (kill) discard_fragment();\n"
    "    return float4(t.sample(smp, in.uv).rgb * k, 1.0); }\n";
static const char *k_fs2 =
    "fragment float4 fs(V in [[stage_in]], constant nxr_grass_params& g [[buffer(27)]], texture2d<float> t [[texture(0)]]) {\n"
    "    nxr_grass_hit hit = nxr_grass(g, in.uv, float(t.get_width()) / float(t.get_height()), in.p, nxr_grass_weight(g, 0u), t);\n"
    "    if (hit.kill) discard_fragment();\n"
    "    if (nxr_grass_unlit(hit, in.baked)) discard_fragment();\n"
    "    return float4(nxr_grass_albedo(hit, t.sample(smp, in.uv).rgb) * in.baked, 1.0); }\n";

static double opt(int argc, char **argv, const char *key, double dflt) {
    size_t n = strlen(key); for (int i = 4; i < argc; i++) if (!strncmp(argv[i], key, n) && argv[i][n] == '=') return atof(argv[i] + n + 1);
    return dflt;
}
int main(int argc, char **argv) { @autoreleasepool {
    if (argc < 4) { fprintf(stderr, "grass_preview <shell_grass.metal> <ground.png> <out.png> [key=value ...]\n"); return 2; }
    int W = (int)opt(argc, argv, "w", 3840), H = (int)opt(argc, argv, "h", 2160), api = (int)opt(argc, argv, "api", 2), shells = (int)opt(argc, argv, "shells", 1), layers = (int)opt(argc, argv, "layers", 10);
    float stand = (float)opt(argc, argv, "stand", 0.02);
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice(); if (!dev) { fprintf(stderr, "no Metal device\n"); return 1; }
    id<MTLCommandQueue> q = [dev newCommandQueue]; NSError *e = nil;
    NSString *mod = [NSString stringWithContentsOfFile:@(argv[1]) encoding:NSUTF8StringEncoding error:&e]; if (!mod) { fprintf(stderr, "%s cannot be read\n", argv[1]); return 1; }
    id<MTLLibrary> lib = [dev newLibraryWithSource:[NSString stringWithFormat:@"%s%@\n%s%s", k_head, mod, k_vs, api == 1 ? k_fs1 : k_fs2] options:nil error:&e];
    if (!lib) { fprintf(stderr, "the module does not compile: %s\n", e.localizedDescription.UTF8String); return 1; }
    // the ground texture, as the game reads an albedo: sRGB bytes, a full mip chain
    CGImageSourceRef is = CGImageSourceCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:@(argv[2])], NULL); CGImageRef img = is ? CGImageSourceCreateImageAtIndex(is, 0, NULL) : NULL;
    if (!img) { fprintf(stderr, "%s is not an image\n", argv[2]); return 1; }
    size_t tw = CGImageGetWidth(img), th = CGImageGetHeight(img); uint8_t *px = calloc(tw * th, 4);
    CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB); CGContextRef cg = CGBitmapContextCreate(px, tw, th, 8, tw * 4, cs, (CGBitmapInfo)kCGImageAlphaNoneSkipLast);
    CGContextDrawImage(cg, CGRectMake(0, 0, tw, th), img); CGContextRelease(cg); CGImageRelease(img); CFRelease(is);
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm_sRGB width:tw height:th mipmapped:YES];
    id<MTLTexture> tex = [dev newTextureWithDescriptor:td]; [tex replaceRegion:MTLRegionMake2D(0, 0, tw, th) mipmapLevel:0 withBytes:px bytesPerRow:tw * 4]; free(px);
    { id<MTLCommandBuffer> cb = [q commandBuffer]; id<MTLBlitCommandEncoder> b = [cb blitCommandEncoder]; [b generateMipmapsForTexture:tex]; [b endEncoding]; [cb commit]; [cb waitUntilCompleted]; }
    MTLRenderPipelineDescriptor *pd = [MTLRenderPipelineDescriptor new]; pd.vertexFunction = [lib newFunctionWithName:@"vs"]; pd.fragmentFunction = [lib newFunctionWithName:@"fs"];
    pd.colorAttachments[0].pixelFormat = MTLPixelFormatRGBA8Unorm_sRGB; pd.depthAttachmentPixelFormat = MTLPixelFormatDepth32Float;
    id<MTLRenderPipelineState> ps = [dev newRenderPipelineStateWithDescriptor:pd error:&e]; if (!ps) { fprintf(stderr, "no pipeline: %s\n", e.localizedDescription.UTF8String); return 1; }
    MTLDepthStencilDescriptor *dd = [MTLDepthStencilDescriptor new]; dd.depthCompareFunction = opt(argc, argv, "less", 0) ? MTLCompareFunctionLess : MTLCompareFunctionLessEqual; dd.depthWriteEnabled = YES; id<MTLDepthStencilState> ds = [dev newDepthStencilStateWithDescriptor:dd];
    td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm_sRGB width:W height:H mipmapped:NO]; td.usage = MTLTextureUsageRenderTarget; td.storageMode = MTLStorageModeShared;
    id<MTLTexture> ct = [dev newTextureWithDescriptor:td]; td.pixelFormat = MTLPixelFormatDepth32Float; td.storageMode = MTLStorageModePrivate; id<MTLTexture> dt = [dev newTextureWithDescriptor:td];
    // the camera: behind and above a walker, looking down the lawn
    float fov = (float)opt(argc, argv, "fov", 0.62), pitch = (float)opt(argc, argv, "pitch", -0.36), eye = (float)opt(argc, argv, "eye", 1.9), t = 1.0f / tanf(fov * 0.5f), n = 0.1f, f = 300, c = cosf(pitch), s = sinf(pitch);
    simd_float4x4 proj = {{{t * H / W, 0, 0, 0}, {0, t, 0, 0}, {0, 0, f / (n - f), -1}, {0, 0, n * f / (n - f), 0}}}, rot = {{{1, 0, 0, 0}, {0, c, -s, 0}, {0, s, c, 0}, {0, 0, 0, 1}}}, tr = matrix_identity_float4x4;
    tr.columns[3] = simd_make_float4(0, -eye, 0, 1);
    struct { simd_float4x4 mvp; float tile, dark; float pad[2]; } un = {simd_mul(proj, simd_mul(rot, tr)), (float)opt(argc, argv, "tile", 3), (float)opt(argc, argv, "dark", 0), {0, 0}};
    float zs = -(float)opt(argc, argv, "dark", 30);   // two parts, so that the baked light is one value across each
    const float quad[12][4] = {{-40, 0, -0.3f, 0}, {40, 0, -0.3f, 0}, {40, 0, zs + 1e-4f, 0}, {-40, 0, -0.3f, 0}, {40, 0, zs + 1e-4f, 0}, {-40, 0, zs + 1e-4f, 0},
                               {-40, 0, zs, 0}, {40, 0, zs, 0}, {40, 0, -60, 0}, {-40, 0, zs, 0}, {40, 0, -60, 0}, {-40, 0, -60, 0}};
    id<MTLBuffer> vb = [dev newBufferWithBytes:quad length:sizeof quad options:MTLResourceStorageModeShared], ub = [dev newBufferWithBytes:&un length:sizeof un options:MTLResourceStorageModeShared];
    int shift[33]; float reach = (float)opt(argc, argv, "reach", 0.03) * H; if (reach < 1) reach = 1; int ns = shifts(layers, reach, shift);
    nxr_grass_params par[33];
    for (int j = 0; j <= ns; j++) par[j] = (nxr_grass_params){.mode = !shells ? 0 : j ? 2 : 1, .shift_hi = (float)shift[j], .shift_lo = j ? (float)shift[j - 1] : 0, .up_y = -1, .height = (float)opt(argc, argv, "height", 0.03),
        .density = (float)opt(argc, argv, "density", 160), .reach = reach, .frame = (float)opt(argc, argv, "frame", 0), .wind = (float)opt(argc, argv, "wind", 0.12), .ao = (float)opt(argc, argv, "ao", 0.45), .layer = (float)j / (float)ns, .tex = 1};
    id<MTLBuffer> pb = [dev newBufferWithBytes:par length:sizeof par options:MTLResourceStorageModeShared];
    MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
    rp.colorAttachments[0].texture = ct; rp.colorAttachments[0].loadAction = MTLLoadActionClear; rp.colorAttachments[0].clearColor = MTLClearColorMake(0.35, 0.5, 0.75, 1); rp.colorAttachments[0].storeAction = MTLStoreActionStore;
    rp.depthAttachment.texture = dt; rp.depthAttachment.loadAction = MTLLoadActionClear; rp.depthAttachment.clearDepth = 1;
    id<MTLCommandBuffer> cb = [q commandBuffer]; id<MTLRenderCommandEncoder> en = [cb renderCommandEncoderWithDescriptor:rp];
    [en setRenderPipelineState:ps]; [en setDepthStencilState:ds]; [en setCullMode:MTLCullModeNone]; [en setVertexBuffer:ub offset:0 atIndex:0]; [en setVertexBuffer:vb offset:0 atIndex:1]; [en setFragmentTexture:tex atIndex:0];
    for (int j = 0; j <= (shells ? ns : 0); j++) {
        [en setViewport:(MTLViewport){0, -shift[j], W, H, 0, 1}]; [en setFragmentBuffer:pb offset:(NSUInteger)j * sizeof(nxr_grass_params) atIndex:27];
        [en setDepthBias:0 slopeScale:(float)shift[j] * (1.0f - stand) clamp:0];   // nxnative nxr_grass_bias
        [en drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:12];
    }
    [en endEncoding]; [cb commit]; [cb waitUntilCompleted];
    uint8_t *o = malloc((size_t)W * H * 4); [ct getBytes:o bytesPerRow:W * 4 fromRegion:MTLRegionMake2D(0, 0, W, H) mipmapLevel:0];
    CGDataProviderRef dp = CGDataProviderCreateWithData(NULL, o, (size_t)W * H * 4, NULL);
    CGImageRef out = CGImageCreate(W, H, 8, 32, W * 4, cs, (CGBitmapInfo)kCGImageAlphaNoneSkipLast, dp, NULL, false, kCGRenderingIntentDefault);
    CGImageDestinationRef d = CGImageDestinationCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:@(argv[3])], CFSTR("public.png"), 1, NULL);
    int ok = 0; if (d) { CGImageDestinationAddImage(d, out, NULL); ok = CGImageDestinationFinalize(d); CFRelease(d); }
    printf("%s: %dx%d, %d shells up to %d pixels, stand %g -> %s\n", ok ? "saved" : "NOT saved", W, H, shells ? ns : 0, shift[shells ? ns : 0], stand, argv[3]);
    CGImageRelease(out); CGDataProviderRelease(dp); CGColorSpaceRelease(cs); free(o);
    return !ok;
} }
