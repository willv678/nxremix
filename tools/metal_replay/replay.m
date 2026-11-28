// metal_replay: run an NXRemix MSL fragment shader offline on this Mac's GPU, with no game and no host.
//
// It draws one pass (a full-screen triangle, or a ground plane seen by a pinhole camera) into an offscreen target at
// each requested size, reports the GPU time of that pass (MTLCommandBuffer GPUEndTime - GPUStartTime, milliseconds) and
// writes the result as a PNG. Inputs are image files (PNG, EXR, anything ImageIO reads) or synthetic textures made
// here: a small ray-cast courtyard (HDR colour, reversed depth, G-buffer normal + gloss, bloom and shaft buffers) and a
// tiling cobble material (albedo, normal with height in alpha, roughness).
//
//   build:  tools/metal_replay/build.sh            (clang, about 2 s; the binary goes to tools/metal_replay/build/)
//
//   metal_replay run   --shader F.metal [--module M.metal]... [--entry replay_fs] [--define K=V]...
//                      [--variant 'name;K=V;K=V']... [--size 1440p|1800p|4k|WxH]... [--tex SLOT=SPEC[,opt]]...
//                      [--geometry fullscreen|ground] [--target rgba16f|rg11b10f|rgba8] [--encode srgb|linear]
//                      [--frames 8] [--warmup 2] [--draws 1] [--budget-ms 1500] [--exposure 1.0]
//                      [--sun x,y,gate,on] [--camera height_cm,pitch_deg,tan_half_fov] [--tile cm]
//                      [--out PREFIX] [--json]
//   metal_replay thumb IN.(ktx2|png|...) OUT.png [--max 256] [--channel rgb|r|g|b|a]
//   metal_replay sheet OUT.png [--cols N] [--cell W] LABEL=IMAGE...
//   metal_replay info
//
// run: the fragment source is  prelude (below: metal_stdlib, ReplayU, ReplayV)  +  #defines  +  the modules in order  +
// the shader. Its entry point takes `ReplayV in [[stage_in]]`, `constant ReplayU& u [[buffer(0)]]` and the textures it
// declares. A source that mentions REPLAY_W gets `#define REPLAY_W / REPLAY_H` for the size and is compiled per size.
// Each --variant is compiled on its own with its defines over the common ones; textures are shared.
//   --tex SLOT=path[,srgb][,depth][,mips][,agxinv=E/S/P]
//                           srgb: 8-bit data is decoded on sampling. depth: the red channel becomes a Depth32Float
//                           texture (declare it depth2d<float>). mips: a full mip chain. agxinv: an 8-bit finished frame
//                           (sRGB of AgX with exposure E, slope S, power P) is taken back to scene-linear HDR per channel
//                           (exact on greys, approximate in hue) and loaded as RGBA16Float: a capture as the composite's input.
//   --tex SLOT=synth:KIND   scene depth gbuf galbedo bloom shaft (made at the render size; bloom and shaft at a quarter)
//                           depth_plane (the ground plane and the sky alone: a rough depth for a captured frame)
//                           albedo normal rough (1024 x 1024 tiling material, with mips)
//                           white black grey flatnormal (1 x 1)      standin_depth (1 x 1 Depth32Float 1.0)
// GPU time is per draw: with --draws K the pass draws K times and the time is divided by K. Times are taken while
// whatever else runs on the GPU runs: read the minimum and the median, and repeat when another GPU job is active.
// thumb: a KTX2 (ASTC, BC7, BC4, RGBA8; the level nearest --max is decoded by the GPU) or an image, scaled, as a PNG.
// Outputs are game-derived when an input is: write them outside the repository.
#import <Metal/Metal.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#import <CoreGraphics/CoreGraphics.h>
#import <CoreText/CoreText.h>
#import <Accelerate/Accelerate.h>
#import <CommonCrypto/CommonDigest.h>
#include <simd/simd.h>

typedef struct {
    simd_float4 size, misc, sun, light;
    simd_float4x4 view, mvp;
    simd_float4 ground, cam;
} ReplayU;

static NSString *const kPrelude =
    @"#include <metal_stdlib>\nusing namespace metal;\n"
     "// size: w, h, 1/w, 1/h. misc: exposure, time (0), frame (0), draws. sun: ndc x, ndc y (y up), depth gate, on.\n"
     "// light: view-space (x right, y up, z towards the eye) unit direction towards the sun. view: world to that space.\n"
     "// ground: tile (cm per uv unit), camera height (cm), tan(fov_y / 2), 1 when the ground plane is drawn.\n"
     "// cam: pitch (radians, down), near, far, aspect.\n"
     "struct ReplayU { float4 size; float4 misc; float4 sun; float4 light; float4x4 view; float4x4 mvp; float4 ground; float4 cam; };\n"
     "struct ReplayV { float4 pos [[position]]; float2 uv; float3 world; };\n";

static NSString *const kVertex =
    @"vertex ReplayV replay_vs(uint id [[vertex_id]], constant ReplayU& u [[buffer(0)]]) {\n"
     "    ReplayV o;\n"
     "    if (u.ground.w < 0.5) { float2 p = float2((id << 1) & 2, id & 2); o.pos = float4(p * 2.0 - 1.0, 0.0, 1.0); o.uv = float2(p.x, 1.0 - p.y); o.world = float3(0.0); return o; }\n"
     "    const float2 c[6] = { float2(0, 0), float2(1, 0), float2(1, 1), float2(0, 0), float2(1, 1), float2(0, 1) };\n"
     "    float3 w = float3((c[id].x * 2.0 - 1.0) * 30000.0, 0.0, -c[id].y * 30000.0);\n"
     "    o.pos = u.mvp * float4(w, 1.0); o.uv = w.xz / u.ground.x; o.world = w; return o; }\n"
     "fragment float4 replay_copy(ReplayV in [[stage_in]], constant ReplayU& u [[buffer(0)]], texture2d<float> t [[texture(0)]]) {\n"
     "    constexpr sampler s(filter::linear, mip_filter::linear, address::clamp_to_edge);\n"
     "    float4 c = t.sample(s, in.uv); int ch = int(u.misc.x);\n"
     "    float3 o = ch == 1 ? float3(c.x) : ch == 2 ? float3(c.y) : ch == 3 ? float3(c.z) : ch == 4 ? float3(c.w) : c.xyz;\n"
     "    return float4(o, 1.0); }\n";

static void die(int code, NSString *fmt, ...) NS_FORMAT_FUNCTION(2, 3);
static void die(int code, NSString *fmt, ...) {
    va_list ap; va_start(ap, fmt);
    NSString *s = [[NSString alloc] initWithFormat:fmt arguments:ap]; va_end(ap);
    fprintf(stderr, "metal_replay: %s\n", s.UTF8String); exit(code);
}

// ---- images -------------------------------------------------------------------------------------------------------
typedef struct { int w, h; BOOL is8; NSMutableData *data; } Img;      // is8: RGBA8, else RGBA float32

static float half_to_float(uint16_t h) {
    uint32_t s = (h >> 15) & 1, e = (h >> 10) & 31, m = h & 1023, f;
    if (e == 0) { if (m == 0) f = s << 31; else { e = 1; while (!(m & 1024)) { m <<= 1; e--; } m &= 1023; f = (s << 31) | ((e + 112) << 23) | (m << 13); } }
    else if (e == 31) f = (s << 31) | 0x7f800000u | (m << 13);
    else f = (s << 31) | ((e + 112) << 23) | (m << 13);
    float o; memcpy(&o, &f, 4); return o;
}

static Img load_image(NSString *path) {
    Img im = {0};
    NSURL *url = [NSURL fileURLWithPath:path];
    CGImageSourceRef src = CGImageSourceCreateWithURL((__bridge CFURLRef)url, NULL);
    if (!src) die(4, @"cannot read image %@", path);
    CGImageRef cg = CGImageSourceCreateImageAtIndex(src, 0, (__bridge CFDictionaryRef)@{(id)kCGImageSourceShouldAllowFloat: @YES});
    CFRelease(src);
    if (!cg) die(4, @"cannot decode image %@", path);
    size_t w = CGImageGetWidth(cg), h = CGImageGetHeight(cg), bpc = CGImageGetBitsPerComponent(cg), bpp = CGImageGetBitsPerPixel(cg), bpr = CGImageGetBytesPerRow(cg);
    CGBitmapInfo info = CGImageGetBitmapInfo(cg);
    CGImageAlphaInfo alpha = (CGImageAlphaInfo)(info & kCGBitmapAlphaInfoMask);
    BOOL isfloat = (info & kCGBitmapFloatComponents) != 0;
    CGColorSpaceModel model = CGColorSpaceGetModel(CGImageGetColorSpace(cg));
    size_t nc = bpc ? bpp / bpc : 0;
    BOOL plain = (model == kCGColorSpaceModelRGB || model == kCGColorSpaceModelMonochrome) && nc >= 1 && nc <= 4 && (bpc == 8 || bpc == 16 || bpc == 32) && !(bpc == 32 && !isfloat);
    im.w = (int)w; im.h = (int)h;
    if (!plain) {                                                    // indexed, CMYK and the like: let CoreGraphics draw it (alpha premultiplied)
        im.is8 = YES; im.data = [NSMutableData dataWithLength:w * h * 4];
        CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
        CGContextRef ctx = CGBitmapContextCreate(im.data.mutableBytes, w, h, 8, w * 4, cs, kCGImageAlphaPremultipliedLast | kCGBitmapByteOrder32Big);
        CGContextDrawImage(ctx, CGRectMake(0, 0, w, h), cg);
        CGContextRelease(ctx); CGColorSpaceRelease(cs); CGImageRelease(cg); return im;
    }
    NSData *raw = CFBridgingRelease(CGDataProviderCopyData(CGImageGetDataProvider(cg)));
    const uint8_t *p = raw.bytes;
    BOOL afirst = alpha == kCGImageAlphaFirst || alpha == kCGImageAlphaPremultipliedFirst || alpha == kCGImageAlphaNoneSkipFirst;
    BOOL hasa = alpha == kCGImageAlphaFirst || alpha == kCGImageAlphaLast || alpha == kCGImageAlphaPremultipliedFirst || alpha == kCGImageAlphaPremultipliedLast;
    CGBitmapInfo order = info & kCGBitmapByteOrderMask;
    BOOL little16 = order == kCGBitmapByteOrder16Little, little32 = order == kCGBitmapByteOrder32Little;
    if (bpc == 8 && nc == 4 && little32) afirst = !afirst, little32 = YES;      // BGRA / ABGR words: handled below by index maps
    int ncolor = (int)nc - ((nc == 2 || nc == 4) ? 1 : 0);
    im.is8 = bpc == 8;
    im.data = [NSMutableData dataWithLength:w * h * (im.is8 ? 4 : 16)];
    uint8_t *o8 = im.data.mutableBytes; float *of = im.data.mutableBytes;
    for (size_t y = 0; y < h; y++) {
        const uint8_t *row = p + y * bpr;
        for (size_t x = 0; x < w; x++) {
            float v[4] = {0, 0, 0, 1}; uint8_t b[4] = {0, 0, 0, 255};
            for (size_t c = 0; c < nc; c++) {
                size_t dst;
                if (nc == 4 && bpc == 8 && order == kCGBitmapByteOrder32Little) {         // stored reversed: BGRA (alpha first) or ABGR (alpha last)
                    BOOL argb = alpha == kCGImageAlphaFirst || alpha == kCGImageAlphaPremultipliedFirst || alpha == kCGImageAlphaNoneSkipFirst;
                    static const size_t bgra[4] = {2, 1, 0, 3}, abgr[4] = {3, 2, 1, 0};
                    dst = argb ? bgra[c] : abgr[c];
                } else if (ncolor == 1) dst = (c == 0) ? 0 : 3;
                else if (afirst && nc == 4) dst = c == 0 ? 3 : c - 1;
                else dst = c;
                const uint8_t *q = row + (x * nc + c) * (bpc / 8);
                if (bpc == 8) b[dst] = *q;
                else if (bpc == 16 && isfloat) { uint16_t hv; memcpy(&hv, q, 2); v[dst] = half_to_float(hv); }
                else if (bpc == 16) v[dst] = (float)(little16 ? (q[0] | q[1] << 8) : (q[0] << 8 | q[1])) / 65535.0f;
                else { memcpy(&v[dst], q, 4); }
            }
            if (ncolor == 1) { b[1] = b[2] = b[0]; v[1] = v[2] = v[0]; }
            if (!hasa) { b[3] = 255; v[3] = 1.0f; }
            if (im.is8) memcpy(o8 + (y * w + x) * 4, b, 4); else memcpy(of + (y * w + x) * 4, v, 16);
        }
    }
    CGImageRelease(cg);
    return im;
}

static BOOL write_png(NSString *path, const uint8_t *rgba, int w, int h) {
    NSData *d = [NSData dataWithBytes:rgba length:(size_t)w * h * 4];
    CGDataProviderRef prov = CGDataProviderCreateWithCFData((__bridge CFDataRef)d);
    CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGImageRef img = CGImageCreate(w, h, 8, 32, (size_t)w * 4, cs, kCGImageAlphaNoneSkipLast | kCGBitmapByteOrder32Big, prov, NULL, false, kCGRenderingIntentDefault);
    CGImageDestinationRef dst = CGImageDestinationCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:path], CFSTR("public.png"), 1, NULL);
    BOOL ok = NO;
    if (dst && img) { CGImageDestinationAddImage(dst, img, NULL); ok = CGImageDestinationFinalize(dst); }
    if (dst) CFRelease(dst);
    CGImageRelease(img); CGColorSpaceRelease(cs); CGDataProviderRelease(prov);
    return ok;
}

static NSString *sha256_hex(const void *p, size_t n) {
    unsigned char d[CC_SHA256_DIGEST_LENGTH]; CC_SHA256(p, (CC_LONG)n, d);
    NSMutableString *s = [NSMutableString string];
    for (int i = 0; i < CC_SHA256_DIGEST_LENGTH; i++) [s appendFormat:@"%02x", d[i]];
    return s;
}

// ---- GPU helpers --------------------------------------------------------------------------------------------------
static id<MTLDevice> gDev; static id<MTLCommandQueue> gQueue;

static void gpu_init(void) {
    gDev = MTLCreateSystemDefaultDevice();
    if (!gDev) die(5, @"no Metal device");
    gQueue = [gDev newCommandQueue];
}

static MTLStorageMode cpu_mode(void) { return gDev.hasUnifiedMemory ? MTLStorageModeShared : MTLStorageModeManaged; }

static id<MTLTexture> new_tex(MTLPixelFormat f, int w, int h, BOOL mips, MTLTextureUsage usage) {
    MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:f width:w height:h mipmapped:mips];
    d.usage = usage; d.storageMode = cpu_mode();
    id<MTLTexture> t = [gDev newTextureWithDescriptor:d];
    if (!t) die(5, @"cannot make a %dx%d texture", w, h);
    return t;
}

static void gen_mips(id<MTLTexture> t) {
    if (t.mipmapLevelCount < 2) return;
    id<MTLCommandBuffer> cb = [gQueue commandBuffer]; id<MTLBlitCommandEncoder> b = [cb blitCommandEncoder];
    [b generateMipmapsForTexture:t]; [b endEncoding]; [cb commit]; [cb waitUntilCompleted];
}

static id<MTLTexture> tex_rgba8(const uint8_t *p, int w, int h, BOOL srgb, BOOL mips) {
    id<MTLTexture> t = new_tex(srgb ? MTLPixelFormatRGBA8Unorm_sRGB : MTLPixelFormatRGBA8Unorm, w, h, mips,
                               MTLTextureUsageShaderRead | (mips ? MTLTextureUsageRenderTarget : 0));
    [t replaceRegion:MTLRegionMake2D(0, 0, w, h) mipmapLevel:0 withBytes:p bytesPerRow:(NSUInteger)w * 4];
    if (mips) gen_mips(t);
    return t;
}

static id<MTLTexture> tex_rgba16f(const float *p, int w, int h, BOOL mips) {
    NSMutableData *hd = [NSMutableData dataWithLength:(size_t)w * h * 8];
    vImage_Buffer s = {(void *)p, (vImagePixelCount)h, (vImagePixelCount)w * 4, (size_t)w * 16};
    vImage_Buffer d = {hd.mutableBytes, (vImagePixelCount)h, (vImagePixelCount)w * 4, (size_t)w * 8};
    vImageConvert_PlanarFtoPlanar16F(&s, &d, 0);
    id<MTLTexture> t = new_tex(MTLPixelFormatRGBA16Float, w, h, mips, MTLTextureUsageShaderRead | (mips ? MTLTextureUsageRenderTarget : 0));
    [t replaceRegion:MTLRegionMake2D(0, 0, w, h) mipmapLevel:0 withBytes:hd.bytes bytesPerRow:(NSUInteger)w * 8];
    if (mips) gen_mips(t);
    return t;
}

static id<MTLTexture> tex_depth(const float *p, int w, int h) {
    MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatDepth32Float width:w height:h mipmapped:NO];
    d.usage = MTLTextureUsageShaderRead; d.storageMode = MTLStorageModePrivate;
    id<MTLTexture> t = [gDev newTextureWithDescriptor:d];
    id<MTLBuffer> buf = [gDev newBufferWithBytes:p length:(size_t)w * h * 4 options:MTLResourceStorageModeShared];
    id<MTLCommandBuffer> cb = [gQueue commandBuffer]; id<MTLBlitCommandEncoder> b = [cb blitCommandEncoder];
    [b copyFromBuffer:buf sourceOffset:0 sourceBytesPerRow:(NSUInteger)w * 4 sourceBytesPerImage:(NSUInteger)w * h * 4 sourceSize:MTLSizeMake(w, h, 1)
            toTexture:t destinationSlice:0 destinationLevel:0 destinationOrigin:MTLOriginMake(0, 0, 0)];
    [b endEncoding]; [cb commit]; [cb waitUntilCompleted];
    if (cb.error) die(5, @"depth upload failed: %@", cb.error.localizedDescription);
    return t;
}

static id<MTLLibrary> compile(NSString *src, NSString *what, double *ms) {
    NSError *err = nil; CFAbsoluteTime t0 = CFAbsoluteTimeGetCurrent();
    id<MTLLibrary> lib = [gDev newLibraryWithSource:src options:[MTLCompileOptions new] error:&err];
    if (ms) *ms = (CFAbsoluteTimeGetCurrent() - t0) * 1000.0;
    if (!lib) die(3, @"%@ did not compile:\n%@", what, err.localizedDescription);
    return lib;
}

static id<MTLRenderPipelineState> pipeline(id<MTLFunction> vs, id<MTLFunction> fs, MTLPixelFormat fmt) {
    MTLRenderPipelineDescriptor *d = [MTLRenderPipelineDescriptor new];
    d.vertexFunction = vs; d.fragmentFunction = fs; d.colorAttachments[0].pixelFormat = fmt;
    NSError *err = nil;
    id<MTLRenderPipelineState> p = [gDev newRenderPipelineStateWithDescriptor:d error:&err];
    if (!p) die(3, @"pipeline: %@", err.localizedDescription);
    return p;
}

static id<MTLFunction> gVS, gCopyFS;
static void base_functions(void) {
    id<MTLLibrary> lib = compile([kPrelude stringByAppendingString:kVertex], @"built-in vertex stage", NULL);
    gVS = [lib newFunctionWithName:@"replay_vs"]; gCopyFS = [lib newFunctionWithName:@"replay_copy"];
}

// Draws `src` into an RGBA8 target of w x h (channel: 0 rgb, 1..4 one of r g b a as grey) and returns its bytes.
static NSData *read_rgba8(id<MTLTexture> src, int w, int h, BOOL srgb_target, int channel) {
    MTLPixelFormat fmt = srgb_target ? MTLPixelFormatRGBA8Unorm_sRGB : MTLPixelFormatRGBA8Unorm;
    id<MTLTexture> dst = new_tex(fmt, w, h, NO, MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead);
    ReplayU u = {0}; u.size = simd_make_float4(w, h, 1.0f / w, 1.0f / h); u.misc.x = (float)channel;
    MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
    rp.colorAttachments[0].texture = dst; rp.colorAttachments[0].loadAction = MTLLoadActionDontCare; rp.colorAttachments[0].storeAction = MTLStoreActionStore;
    id<MTLCommandBuffer> cb = [gQueue commandBuffer];
    id<MTLRenderCommandEncoder> e = [cb renderCommandEncoderWithDescriptor:rp];
    [e setRenderPipelineState:pipeline(gVS, gCopyFS, fmt)];
    [e setVertexBytes:&u length:sizeof u atIndex:0]; [e setFragmentBytes:&u length:sizeof u atIndex:0];
    [e setFragmentTexture:src atIndex:0];
    [e drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [e endEncoding];
    if (dst.storageMode == MTLStorageModeManaged) { id<MTLBlitCommandEncoder> b = [cb blitCommandEncoder]; [b synchronizeResource:dst]; [b endEncoding]; }
    [cb commit]; [cb waitUntilCompleted];
    if (cb.error) die(5, @"readback failed: %@", cb.error.localizedDescription);
    NSMutableData *out = [NSMutableData dataWithLength:(size_t)w * h * 4];
    [dst getBytes:out.mutableBytes bytesPerRow:(NSUInteger)w * 4 fromRegion:MTLRegionMake2D(0, 0, w, h) mipmapLevel:0];
    return out;
}

// ---- synthetic inputs ---------------------------------------------------------------------------------------------
typedef struct { float height, pitch, tanh; } Cam;
typedef struct { float lo[3], hi[3], alb[3], gloss; } Box;
static const Box kBoxes[] = {
    {{-260, 0, -900}, {-180, 400, -820}, {0.55f, 0.52f, 0.47f}, 0.35f},       // pillar
    {{220, 0, -1500}, {300, 400, -1420}, {0.55f, 0.52f, 0.47f}, 0.35f},       // pillar
    {{40, 0, -650}, {160, 110, -530}, {0.46f, 0.31f, 0.17f}, 0.25f},          // crate
    {{-150, 0, -430}, {-30, 45, -385}, {0.40f, 0.27f, 0.15f}, 0.30f},         // bench
    {{-2600, 0, -4300}, {-700, 900, -4100}, {0.62f, 0.58f, 0.50f}, 0.20f},    // wall
    {{900, 0, -3200}, {1500, 520, -2700}, {0.50f, 0.36f, 0.30f}, 0.20f},      // building
};
enum { kNBoxes = sizeof kBoxes / sizeof kBoxes[0] };
static const float kNear = 25.004f, kDepthOffset = 0.0001667f, kFarGround = 20000.0f, kRelayMark = 1536.0f;

static float hash2(int x, int y) {
    uint32_t h = (uint32_t)x * 374761393u + (uint32_t)y * 668265263u;
    h = (h ^ (h >> 13)) * 1274126177u; h ^= h >> 16;
    return (float)(h & 0xffffffu) / 16777215.0f;
}
static float sstep(float a, float b, float x) { float t = fminf(fmaxf((x - a) / (b - a), 0), 1); return t * t * (3 - 2 * t); }

static BOOL ray_box(const float o[3], const float d[3], const Box *b, float tmax, float *tout, float n[3]) {
    float t0 = 1e-3f, t1 = tmax; int axis = -1; float sgn = 0;
    for (int a = 0; a < 3; a++) {
        if (fabsf(d[a]) < 1e-9f) { if (o[a] < b->lo[a] || o[a] > b->hi[a]) return NO; continue; }
        float inv = 1.0f / d[a], ta = (b->lo[a] - o[a]) * inv, tb = (b->hi[a] - o[a]) * inv, s = -1;
        if (ta > tb) { float x = ta; ta = tb; tb = x; s = 1; }
        if (ta > t0) { t0 = ta; axis = a; sgn = s; }
        if (tb < t1) t1 = tb;
        if (t0 > t1) return NO;
    }
    if (axis < 0) return NO;
    *tout = t0; if (n) { n[0] = n[1] = n[2] = 0; n[axis] = sgn; }
    return YES;
}

typedef struct { float t, n[3], alb[3], gloss, shadow; BOOL sky; float color[3]; } Hit;

static void sun_world(Cam c, simd_float4 sun, float aspect, float L[3]) {
    float cp = cosf(c.pitch), sp = sinf(c.pitch);
    float dx = sun.x * c.tanh * aspect, dy = sun.y * c.tanh;                    // right (1,0,0), up (0,cp,-sp), forward (0,-sp,-cp)
    float v[3] = {dx, dy * cp - sp, -dy * sp - cp};
    float l = sqrtf(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
    L[0] = v[0] / l; L[1] = v[1] / l; L[2] = v[2] / l;
}

static void trace(Cam c, float aspect, const float L[3], float footprint, float u, float v, int nboxes, Hit *h) {
    float cp = cosf(c.pitch), sp = sinf(c.pitch);
    float dx = (2 * u - 1) * c.tanh * aspect, dy = (1 - 2 * v) * c.tanh;
    float o[3] = {0, c.height, 0}, d[3] = {dx, dy * cp - sp, -dy * sp - cp};  // forward component 1: t is the view depth
    memset(h, 0, sizeof *h); h->sky = YES; h->t = 1e9f; h->shadow = 1;
    if (d[1] < 0) {
        float t = -o[1] / d[1];
        if (t < kFarGround) {
            h->sky = NO; h->t = t; h->n[1] = 1;
            float px = o[0] + t * d[0], pz = o[2] + t * d[2];
            if (fabsf(px - 100.0f) < 230.0f) {                                  // a polished aisle
                int ix = (int)floorf(px / 200.0f), iz = (int)floorf(pz / 200.0f);
                float a = ((ix + iz) & 1) ? 0.62f : 0.48f;
                h->alb[0] = a; h->alb[1] = a * 0.97f; h->alb[2] = a * 0.92f; h->gloss = 0.9f;
            } else {
                int iz = (int)floorf(pz / 60.0f); float sx = px / 60.0f + ((iz & 1) ? 0.5f : 0.0f);
                int ix = (int)floorf(sx); float fx = sx - ix, fz = pz / 60.0f - iz;
                BOOL grout = fx < 0.07f || fz < 0.07f;
                float a = grout ? 0.12f : 0.30f + 0.20f * hash2(ix, iz), g = grout ? 0.1f : 0.3f;
                float k = sstep(0.12f, 0.5f, t * footprint * t / c.height / 60.0f);          // cells smaller than a pixel: their average (no moire)
                a += (0.375f - a) * k; g += (0.27f - g) * k;
                h->alb[0] = a * 1.05f; h->alb[1] = a; h->alb[2] = a * 0.9f; h->gloss = g;
            }
        }
    }
    for (int i = 0; i < nboxes; i++) {
        float t, n[3];
        if (ray_box(o, d, &kBoxes[i], h->t, &t, n)) { h->sky = NO; h->t = t; memcpy(h->n, n, 12); memcpy(h->alb, kBoxes[i].alb, 12); h->gloss = kBoxes[i].gloss; }
    }
    float dl = sqrtf(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]), dn[3] = {d[0] / dl, d[1] / dl, d[2] / dl};
    if (h->sky) {
        float k = fminf(fmaxf(dn[1] * 2.5f, 0), 1), c0 = dn[0] * L[0] + dn[1] * L[1] + dn[2] * L[2];
        float glow = 2.5f * powf(fmaxf(c0, 0), 64.0f), disk = c0 > 0.99978f ? 14.0f : 0.0f;
        h->color[0] = 1.25f + (0.35f - 1.25f) * k + glow + disk; h->color[1] = 1.15f + (0.55f - 1.15f) * k + glow * 0.8f + disk * 0.95f;
        h->color[2] = 1.00f + (0.95f - 1.00f) * k + glow * 0.5f + disk * 0.8f;
        return;
    }
    float p[3] = {o[0] + h->t * d[0] + h->n[0] * 0.5f, o[1] + h->t * d[1] + h->n[1] * 0.5f, o[2] + h->t * d[2] + h->n[2] * 0.5f};
    for (int i = 0; i < nboxes && h->shadow > 0; i++) { float t; if (ray_box(p, L, &kBoxes[i], 1e6f, &t, NULL)) h->shadow = 0; }
    float ndl = fmaxf(h->n[0] * L[0] + h->n[1] * L[1] + h->n[2] * L[2], 0) * h->shadow, up = 0.6f + 0.4f * h->n[1];
    h->color[0] = h->alb[0] * (0.22f * up + 2.2f * ndl); h->color[1] = h->alb[1] * (0.26f * up + 2.0f * ndl); h->color[2] = h->alb[2] * (0.34f * up + 1.6f * ndl);
}

typedef struct { int w, h; NSMutableData *scene, *depth, *gbuf, *galb; } Frame;      // float rgba, float, rgba8, rgba8

static Frame synth_frame(int w, int h, Cam c, simd_float4 sun, BOOL scene, BOOL depth, BOOL gbuf, BOOL galb, int nboxes) {
    Frame f = {w, h, nil, nil, nil, nil};
    if (scene) f.scene = [NSMutableData dataWithLength:(size_t)w * h * 16];
    if (depth) f.depth = [NSMutableData dataWithLength:(size_t)w * h * 4];
    if (gbuf) f.gbuf = [NSMutableData dataWithLength:(size_t)w * h * 4];
    if (galb) f.galb = [NSMutableData dataWithLength:(size_t)w * h * 4];
    float *ps = f.scene.mutableBytes, *pd = f.depth.mutableBytes; uint8_t *pg = f.gbuf.mutableBytes, *pa = f.galb.mutableBytes;
    float aspect = (float)w / h, L[3]; sun_world(c, sun, aspect, L);
    const float *Lp = L;
    dispatch_apply((size_t)h, dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^(size_t y) {
        for (int x = 0; x < w; x++) {
            Hit hit; trace(c, aspect, Lp, 2.0f * c.tanh / h, (x + 0.5f) / w, (y + 0.5f) / h, nboxes, &hit);
            size_t i = y * (size_t)w + x;
            if (ps) { ps[i * 4] = hit.color[0]; ps[i * 4 + 1] = hit.color[1]; ps[i * 4 + 2] = hit.color[2]; ps[i * 4 + 3] = 1; }
            if (pd) pd[i] = hit.sky ? 0.0f : fmaxf(kNear / hit.t - kDepthOffset, 1e-6f);
            if (pg) {
                float n[3] = {hit.n[0], hit.n[1], hit.n[2]}; if (hit.sky) { n[0] = 0; n[1] = 0; n[2] = 1; }
                float s = fabsf(n[0]) + fabsf(n[1]) + fabsf(n[2]), ex = n[0] / s, ey = n[1] / s;
                if (n[2] < 0) { float tx = (1 - fabsf(ey)) * (ex >= 0 ? 1 : -1), ty = (1 - fabsf(ex)) * (ey >= 0 ? 1 : -1); ex = tx; ey = ty; }
                pg[i * 4] = (uint8_t)lrintf((ex * 0.5f + 0.5f) * 255); pg[i * 4 + 1] = (uint8_t)lrintf((ey * 0.5f + 0.5f) * 255);
                pg[i * 4 + 2] = (uint8_t)lrintf((hit.sky ? 0 : hit.gloss) * 255); pg[i * 4 + 3] = 255;
            }
            if (pa) for (int k = 0; k < 4; k++) pa[i * 4 + k] = (uint8_t)lrintf(fminf(k < 3 ? (hit.sky ? 0 : hit.alb[k]) : hit.shadow, 1) * 255);
        }
    });
    return f;
}

static void box_blur(float *p, int w, int h, int r) {
    float *tmp = malloc((size_t)w * h * 16);
    for (int pass = 0; pass < 2; pass++) {
        const float *s = pass ? tmp : p; float *d = pass ? p : tmp;
        int n = pass ? h : w, m = pass ? w : h, sn = pass ? w * 4 : 4, sm = pass ? 4 : w * 4;
        for (int j = 0; j < m; j++) for (int c = 0; c < 3; c++) {
            float acc = 0;
            for (int i = -r; i <= r; i++) acc += s[(size_t)j * sm + (size_t)(i < 0 ? 0 : i >= n ? n - 1 : i) * sn + c];
            for (int i = 0; i < n; i++) {
                d[(size_t)j * sm + (size_t)i * sn + c] = acc / (2 * r + 1);
                int a = i + r + 1, b = i - r;
                acc += s[(size_t)j * sm + (size_t)(a >= n ? n - 1 : a) * sn + c] - s[(size_t)j * sm + (size_t)(b < 0 ? 0 : b) * sn + c];
            }
        }
    }
    free(tmp);
}

static float cobble_height(float u, float v) {
    const int G = 6;
    float sv = v * G; int iz = (int)floorf(sv); float su = u * G + ((iz & 1) ? 0.5f : 0.0f); int ix = (int)floorf(su);
    float fx = su - ix - 0.5f, fz = sv - iz - 0.5f, d = fmaxf(fabsf(fx), fabsf(fz)) * 2;
    int cx = ((ix % G) + G) % G, cz = ((iz % G) + G) % G;
    return (1 - sstep(0.70f, 0.98f, d)) * (0.75f + 0.25f * hash2(cx, cz));
}

static id<MTLTexture> synth_material(NSString *kind) {
    const int N = 1024; NSMutableData *d = [NSMutableData dataWithLength:(size_t)N * N * 4]; uint8_t *p = d.mutableBytes;
    int mode = [kind isEqual:@"albedo"] ? 0 : [kind isEqual:@"normal"] ? 1 : 2;
    dispatch_apply(N, dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^(size_t y) {
        for (int x = 0; x < N; x++) {
            float u = (x + 0.5f) / N, v = (y + 0.5f) / N, e = 1.0f / N, hgt = cobble_height(u, v); uint8_t *q = p + (y * N + x) * 4;
            if (mode == 0) {
                const int G = 6; float sv = v * G; int iz = (int)floorf(sv); int ix = (int)floorf(u * G + ((iz & 1) ? 0.5f : 0.0f));
                float t = 0.8f + 0.4f * hash2(((ix % G) + G) % G + 7, iz + 3), g = sstep(0.0f, 0.35f, hgt);
                float a = 0.15f + (0.41f * t - 0.15f) * g;
                q[0] = (uint8_t)lrintf(fminf(a * 1.04f, 1) * 255); q[1] = (uint8_t)lrintf(a * 255); q[2] = (uint8_t)lrintf(a * 0.92f * 255); q[3] = 255;
            } else if (mode == 1) {
                float hx = cobble_height(u + e, v) - cobble_height(u - e, v), hy = cobble_height(u, v + e) - cobble_height(u, v - e);
                float k = 0.02f / (2 * e), nx = -hx * k, ny = hy * k, l = sqrtf(nx * nx + ny * ny + 1);     // y up: v grows downwards
                q[0] = (uint8_t)lrintf((nx / l * 0.5f + 0.5f) * 255); q[1] = (uint8_t)lrintf((ny / l * 0.5f + 0.5f) * 255);
                q[2] = (uint8_t)lrintf((1 / l * 0.5f + 0.5f) * 255); q[3] = (uint8_t)lrintf(hgt * 0.97f * 255);
            } else { uint8_t r = (uint8_t)lrintf((0.9f - 0.4f * sstep(0.0f, 0.5f, hgt)) * 255); q[0] = q[1] = q[2] = r; q[3] = 255; }
        }
    });
    return tex_rgba8(p, N, N, NO, YES);
}

static id<MTLTexture> synth_small(NSString *kind) {
    if ([kind isEqual:@"albedo"] || [kind isEqual:@"normal"] || [kind isEqual:@"rough"]) return synth_material(kind);
    NSDictionary *flat = @{@"white": @0xffffffffu, @"black": @0xff000000u, @"grey": @0xff808080u, @"flatnormal": @0x00ff8080u};
    if (flat[kind]) { uint32_t v = [flat[kind] unsignedIntValue]; return tex_rgba8((const uint8_t *)&v, 1, 1, NO, NO); }
    if ([kind isEqual:@"standin_depth"]) { float one = 1.0f; return tex_depth(&one, 1, 1); }
    return nil;
}

// The synthetic inputs of one size, by slot: one ray cast for the frame-sized kinds, one at a quarter size for bloom and shaft.
static void synth_textures(NSDictionary<NSNumber *, NSString *> *want, int w, int h, Cam cam, simd_float4 sun, NSMutableDictionary<NSNumber *, id> *tex) {
    NSSet *kinds = [NSSet setWithArray:want.allValues];
    for (NSString *k in kinds)
        if (![@[@"scene", @"depth", @"depth_plane", @"gbuf", @"galbedo", @"bloom", @"shaft"] containsObject:k])
            die(2, @"unknown synthetic texture `%@` (scene depth depth_plane gbuf galbedo bloom shaft albedo normal rough white black grey flatnormal standin_depth)", k);
    NSMutableDictionary<NSString *, id> *made = [NSMutableDictionary dictionary];
    BOOL sc = [kinds containsObject:@"scene"], de = [kinds containsObject:@"depth"], gb = [kinds containsObject:@"gbuf"], ga = [kinds containsObject:@"galbedo"];
    if (sc || de || gb || ga) {
        Frame f = synth_frame(w, h, cam, sun, sc, de, gb, ga, kNBoxes);
        if (sc) made[@"scene"] = tex_rgba16f(f.scene.bytes, w, h, NO);
        if (de) made[@"depth"] = tex_depth(f.depth.bytes, w, h);
        if (gb) made[@"gbuf"] = tex_rgba8(f.gbuf.bytes, w, h, NO, NO);
        if (ga) made[@"galbedo"] = tex_rgba8(f.galb.bytes, w, h, NO, NO);
    }
    if ([kinds containsObject:@"depth_plane"]) { Frame f = synth_frame(w, h, cam, sun, NO, YES, NO, NO, 0); made[@"depth_plane"] = tex_depth(f.depth.bytes, w, h); }
    BOOL bl = [kinds containsObject:@"bloom"], sh = [kinds containsObject:@"shaft"];
    if (bl || sh) {
        int qw = MAX(w / 4, 4), qh = MAX(h / 4, 1); size_t n = (size_t)qw * qh;
        Frame f = synth_frame(qw, qh, cam, sun, YES, YES, NO, NO, kNBoxes);
        const float *src = f.scene.bytes, *d = f.depth.bytes;
        for (int pass = 0; pass < 2; pass++) {
            BOOL bloom = pass == 0; if (bloom ? !bl : !sh) continue;
            NSMutableData *buf = [NSMutableData dataWithLength:n * 16]; float *p = buf.mutableBytes;
            for (size_t i = 0; i < n; i++) {
                float l = 0.2126f * src[i * 4] + 0.7152f * src[i * 4 + 1] + 0.0722f * src[i * 4 + 2], k;
                if (bloom) { float soft = fminf(fmaxf(l - 1.3f + 0.4f, 0), 0.8f); soft = soft * soft / 1.6f; float kept = fmaxf(soft, l - 1.3f); k = fminf(kept, 4.0f) / fmaxf(l, 1e-4f); }
                else k = d[i] <= 0.0f ? 1.0f : 0.0f;                           // the scene beyond the far-depth mask
                p[i * 4] = src[i * 4] * k; p[i * 4 + 1] = src[i * 4 + 1] * k; p[i * 4 + 2] = src[i * 4 + 2] * k; p[i * 4 + 3] = 0;
            }
            box_blur(p, qw, qh, bloom ? MAX(2, qh / 60) : MAX(1, qh / 180));
            if (bloom) box_blur(p, qw, qh, MAX(2, qh / 60));
            else { p[3] = sun.x; p[7] = sun.y; p[11] = sun.z; p[15] = sun.w > 0.5f ? kRelayMark : 0.0f; }     // sun_relay: alpha of texels 0..3
            made[bloom ? @"bloom" : @"shaft"] = tex_rgba16f(p, qw, qh, NO);
        }
    }
    for (NSNumber *slot in want) tex[slot] = made[want[slot]];
}

// AgX on the grey axis, as core/shaders/agx_hdr.metal computes it (its matrices keep greys): scene-linear -> linear display light.
static double agx_grey(double v, double exposure, double slope, double power) {
    const double min_ev = -12.47393, max_ev = 4.026069;
    double x = log2(fmax(v * exposure, 1e-10)); x = fmin(fmax(x, min_ev), max_ev);
    double t = (x - min_ev) / (max_ev - min_ev), t2 = t * t, t4 = t2 * t2;
    double s = 15.5 * t4 * t2 - 40.14 * t4 * t + 31.96 * t4 - 6.868 * t2 * t + 0.4298 * t2 + 0.1191 * t - 0.00232;
    s = pow(fmax(s * slope, 0.0), power);
    return pow(fmin(fmax(s, 0.0), 1.0), 2.2);
}

// 8-bit sRGB value -> the scene-linear value AgX maps to it (bisection on the curve, in log space).
static void agx_inverse_lut(float lut[256], double exposure, double slope, double power) {
    for (int b = 0; b < 256; b++) {
        double c = b / 255.0, lin = c <= 0.04045 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4);
        double lo = -24.0, hi = 8.0;                                          // log2 of the scene value
        for (int i = 0; i < 48; i++) { double mid = 0.5 * (lo + hi); if (agx_grey(exp2(mid), exposure, slope, power) < lin) lo = mid; else hi = mid; }
        lut[b] = b == 0 ? 0.0f : (float)exp2(0.5 * (lo + hi));
    }
}

static id<MTLTexture> file_texture(NSString *path, BOOL srgb, BOOL depth, BOOL mips, NSString *agxinv) {
    Img im = load_image(path);
    if (agxinv) {
        NSArray *f = [agxinv componentsSeparatedByString:@"/"];
        if (f.count != 3 || [f[0] doubleValue] <= 0 || [f[1] doubleValue] <= 0 || [f[2] doubleValue] <= 0) die(2, @"agxinv=EXPOSURE/SLOPE/POWER (positive numbers), got `%@`", agxinv);
        if (!im.is8) die(2, @"agxinv is for an 8-bit frame; %@ is not one", path);
        float lut[256]; agx_inverse_lut(lut, [f[0] doubleValue], [f[1] doubleValue], [f[2] doubleValue]);
        NSMutableData *d = [NSMutableData dataWithLength:(size_t)im.w * im.h * 16]; float *o = d.mutableBytes; const uint8_t *b = im.data.bytes;
        for (size_t i = 0; i < (size_t)im.w * im.h; i++) { o[i * 4] = lut[b[i * 4]]; o[i * 4 + 1] = lut[b[i * 4 + 1]]; o[i * 4 + 2] = lut[b[i * 4 + 2]]; o[i * 4 + 3] = 1.0f; }
        return tex_rgba16f(o, im.w, im.h, mips);
    }
    if (depth) {
        NSMutableData *d = [NSMutableData dataWithLength:(size_t)im.w * im.h * 4]; float *o = d.mutableBytes;
        for (size_t i = 0; i < (size_t)im.w * im.h; i++) o[i] = im.is8 ? ((const uint8_t *)im.data.bytes)[i * 4] / 255.0f : ((const float *)im.data.bytes)[i * 4];
        return tex_depth(o, im.w, im.h);
    }
    return im.is8 ? tex_rgba8(im.data.bytes, im.w, im.h, srgb, mips) : tex_rgba16f(im.data.bytes, im.w, im.h, mips);
}

// ---- KTX2 ---------------------------------------------------------------------------------------------------------
static MTLPixelFormat vk_to_mtl(uint32_t vk, int *bw, int *bh, int *bbytes, BOOL *srgb) {
    static const int astc[8][2] = {{4, 4}, {5, 4}, {5, 5}, {6, 5}, {6, 6}, {8, 5}, {8, 6}, {8, 8}};
    static const MTLPixelFormat ldr[8] = {MTLPixelFormatASTC_4x4_LDR, MTLPixelFormatASTC_5x4_LDR, MTLPixelFormatASTC_5x5_LDR, MTLPixelFormatASTC_6x5_LDR,
                                          MTLPixelFormatASTC_6x6_LDR, MTLPixelFormatASTC_8x5_LDR, MTLPixelFormatASTC_8x6_LDR, MTLPixelFormatASTC_8x8_LDR};
    static const MTLPixelFormat sr[8] = {MTLPixelFormatASTC_4x4_sRGB, MTLPixelFormatASTC_5x4_sRGB, MTLPixelFormatASTC_5x5_sRGB, MTLPixelFormatASTC_6x5_sRGB,
                                         MTLPixelFormatASTC_6x6_sRGB, MTLPixelFormatASTC_8x5_sRGB, MTLPixelFormatASTC_8x6_sRGB, MTLPixelFormatASTC_8x8_sRGB};
    *bw = *bh = 1; *bbytes = 4; *srgb = NO;
    if (vk == 37) return MTLPixelFormatRGBA8Unorm;
    if (vk == 43) { *srgb = YES; return MTLPixelFormatRGBA8Unorm_sRGB; }
    if (vk >= 157 && vk <= 172) { int i = (vk - 157) / 2; *bw = astc[i][0]; *bh = astc[i][1]; *bbytes = 16; *srgb = (vk - 157) & 1; return *srgb ? sr[i] : ldr[i]; }
    if (vk == 145 || vk == 146 || vk == 139) {
        if (!gDev.supportsBCTextureCompression) die(4, @"this GPU does not decode BC textures");
        *bw = *bh = 4; *bbytes = vk == 139 ? 8 : 16; *srgb = vk == 146;
        return vk == 139 ? MTLPixelFormatBC4_RUnorm : vk == 146 ? MTLPixelFormatBC7_RGBAUnorm_sRGB : MTLPixelFormatBC7_RGBAUnorm;
    }
    die(4, @"KTX2 vkFormat %u is not one this tool reads (37, 43, 139, 145, 146, 157-172)", vk);
    return MTLPixelFormatInvalid;
}

static id<MTLTexture> ktx2_level(NSString *path, int maxdim, NSMutableDictionary *meta, BOOL *srgb) {
    NSData *d = [NSData dataWithContentsOfFile:path options:NSDataReadingMappedIfSafe error:nil];
    static const uint8_t ident[12] = {0xAB, 0x4B, 0x54, 0x58, 0x20, 0x32, 0x30, 0xBB, 0x0D, 0x0A, 0x1A, 0x0A};
    if (d.length < 104 || memcmp(d.bytes, ident, 12)) die(4, @"%@ is not a KTX2 file", path);
    uint32_t hdr[9]; memcpy(hdr, (const uint8_t *)d.bytes + 12, 36);
    uint32_t vk = hdr[0], w = hdr[2], h = hdr[3], levels = MAX(hdr[7], 1u), scheme = hdr[8];
    if (scheme != 0 || hdr[4] > 1 || hdr[5] > 1 || hdr[6] != 1) die(4, @"%@: only plain 2D KTX2 without supercompression is read", path);
    if (d.length < 80 + 24 * (size_t)levels) die(4, @"%@: truncated level index", path);
    uint32_t L = 0;
    while (L + 1 < levels && MAX(w >> L, h >> L) > (uint32_t)maxdim) L++;
    uint64_t off, len; memcpy(&off, (const uint8_t *)d.bytes + 80 + 24 * L, 8); memcpy(&len, (const uint8_t *)d.bytes + 88 + 24 * L, 8);
    int bw, bh, bb; MTLPixelFormat fmt = vk_to_mtl(vk, &bw, &bh, &bb, srgb);
    uint32_t lw = MAX(w >> L, 1u), lh = MAX(h >> L, 1u), cols = (lw + bw - 1) / bw, rows = (lh + bh - 1) / bh;
    if (off + len > d.length || len < (uint64_t)cols * rows * bb) die(4, @"%@: level %u is truncated", path, L);
    id<MTLTexture> t = new_tex(fmt, lw, lh, NO, MTLTextureUsageShaderRead);
    [t replaceRegion:MTLRegionMake2D(0, 0, lw, lh) mipmapLevel:0 withBytes:(const uint8_t *)d.bytes + off bytesPerRow:(NSUInteger)cols * bb];
    meta[@"src_width"] = @(w); meta[@"src_height"] = @(h); meta[@"levels"] = @(levels); meta[@"vk_format"] = @(vk); meta[@"level"] = @(L);
    return t;
}

// ---- command line -------------------------------------------------------------------------------------------------
static BOOL parse_size(NSString *s, int *w, int *h) {
    NSDictionary *named = @{@"720p": @[@1280, @720], @"1080p": @[@1920, @1080], @"1440p": @[@2560, @1440], @"1800p": @[@3200, @1800], @"4k": @[@3840, @2160], @"2160p": @[@3840, @2160]};
    NSArray *v = named[s.lowercaseString];
    if (v) { *w = [v[0] intValue]; *h = [v[1] intValue]; return YES; }
    NSArray *p = [s.lowercaseString componentsSeparatedByString:@"x"];
    if (p.count != 2) return NO;
    *w = [p[0] intValue]; *h = [p[1] intValue];
    return *w > 0 && *h > 0 && *w <= 16384 && *h <= 16384;
}

static NSArray<NSNumber *> *floats(NSString *s) {
    NSMutableArray *o = [NSMutableArray array];
    for (NSString *p in [s componentsSeparatedByString:@","]) [o addObject:@(p.floatValue)];
    return o;
}

static void put_json(id obj) {
    NSData *d = [NSJSONSerialization dataWithJSONObject:obj options:NSJSONWritingPrettyPrinted | NSJSONWritingSortedKeys error:nil];
    fwrite(d.bytes, 1, d.length, stdout); fputc('\n', stdout);
}

static NSString *read_text(NSString *path) {
    NSError *e = nil; NSString *s = [NSString stringWithContentsOfFile:path encoding:NSUTF8StringEncoding error:&e];
    if (!s) die(4, @"cannot read %@: %@", path, e.localizedDescription);
    return s;
}

static int cmd_run(NSArray<NSString *> *a) {
    NSString *shader = nil, *entry = @"replay_fs", *out = nil, *geometry = @"fullscreen", *target = @"rgba16f", *encode = @"srgb";
    NSMutableArray *modules = [NSMutableArray array], *sizes = [NSMutableArray array], *texspecs = [NSMutableArray array], *variants = [NSMutableArray array];
    NSMutableDictionary *defines = [NSMutableDictionary dictionary];
    int frames = 8, warmup = 2, draws = 1; double budget = 1500; float exposure = 1.0f, tile = 300.0f; BOOL json = NO;
    simd_float4 sun = simd_make_float4(0.4f, 0.8f, 0.5f, 1.0f); Cam cam = {170.0f, 10.0f * (float)M_PI / 180.0f, 0.36397f};
    for (NSUInteger i = 0; i < a.count; i++) {
        NSString *k = a[i];
        if ([k isEqual:@"--json"]) { json = YES; continue; }
        if (i + 1 >= a.count) die(2, @"%@ needs a value", k);
        NSString *v = a[++i];
        if ([k isEqual:@"--shader"]) shader = v;
        else if ([k isEqual:@"--module"]) [modules addObject:v];
        else if ([k isEqual:@"--entry"]) entry = v;
        else if ([k isEqual:@"--define"]) { NSRange r = [v rangeOfString:@"="]; if (r.location == NSNotFound) die(2, @"--define %@: use NAME=VALUE", v); defines[[v substringToIndex:r.location]] = [v substringFromIndex:r.location + 1]; }
        else if ([k isEqual:@"--variant"]) [variants addObject:v];
        else if ([k isEqual:@"--size"]) [sizes addObject:v];
        else if ([k isEqual:@"--tex"]) [texspecs addObject:v];
        else if ([k isEqual:@"--geometry"]) geometry = v;
        else if ([k isEqual:@"--target"]) target = v;
        else if ([k isEqual:@"--encode"]) encode = v;
        else if ([k isEqual:@"--frames"]) frames = MAX(v.intValue, 1);
        else if ([k isEqual:@"--warmup"]) warmup = MAX(v.intValue, 0);
        else if ([k isEqual:@"--draws"]) draws = MAX(v.intValue, 1);
        else if ([k isEqual:@"--budget-ms"]) budget = v.doubleValue;
        else if ([k isEqual:@"--exposure"]) exposure = v.floatValue;
        else if ([k isEqual:@"--tile"]) tile = v.floatValue;
        else if ([k isEqual:@"--out"]) out = v;
        else if ([k isEqual:@"--sun"]) { NSArray *f = floats(v); if (f.count != 4) die(2, @"--sun x,y,gate,on"); sun = simd_make_float4([f[0] floatValue], [f[1] floatValue], [f[2] floatValue], [f[3] floatValue]); }
        else if ([k isEqual:@"--camera"]) { NSArray *f = floats(v); if (f.count != 3) die(2, @"--camera height_cm,pitch_deg,tan_half_fov"); cam = (Cam){[f[0] floatValue], [f[1] floatValue] * (float)M_PI / 180.0f, [f[2] floatValue]}; }
        else die(2, @"unknown option %@", k);
    }
    if (!shader) die(2, @"run needs --shader");
    if (!sizes.count) [sizes addObjectsFromArray:@[@"1440p", @"1800p", @"4k"]];
    BOOL ground = [geometry isEqual:@"ground"];
    if (!ground && ![geometry isEqual:@"fullscreen"]) die(2, @"--geometry fullscreen|ground");
    NSDictionary *fmts = @{@"rgba16f": @(MTLPixelFormatRGBA16Float), @"rg11b10f": @(MTLPixelFormatRG11B10Float), @"rgba8": @(MTLPixelFormatRGBA8Unorm)};
    if (!fmts[target]) die(2, @"--target rgba16f|rg11b10f|rgba8");
    MTLPixelFormat tfmt = (MTLPixelFormat)[fmts[target] unsignedIntegerValue];
    if (![encode isEqual:@"srgb"] && ![encode isEqual:@"linear"]) die(2, @"--encode srgb|linear");
    if (!variants.count) [variants addObject:@"base"];

    NSMutableString *body = [NSMutableString string];
    for (NSString *m in modules) [body appendFormat:@"%@\n", read_text(m)];
    [body appendString:read_text(shader)];
    BOOL per_size = [body containsString:@"REPLAY_W"];

    gpu_init(); base_functions();
    // textures from files are loaded once; synthetic ones are made per size
    NSMutableDictionary<NSNumber *, id> *fixed = [NSMutableDictionary dictionary]; NSMutableDictionary<NSNumber *, NSString *> *synth = [NSMutableDictionary dictionary];
    NSMutableDictionary<NSString *, id> *loaded = [NSMutableDictionary dictionary];
    for (NSString *spec in texspecs) {
        NSRange r = [spec rangeOfString:@"="]; if (r.location == NSNotFound) die(2, @"--tex %@: use SLOT=SPEC", spec);
        int slot = [spec substringToIndex:r.location].intValue; if (slot < 0 || slot > 15) die(2, @"--tex slot %d: 0..15", slot);
        NSString *rest = [spec substringFromIndex:r.location + 1];
        if ([rest hasPrefix:@"synth:"]) {
            NSString *kind = [rest substringFromIndex:6]; id small = synth_small(kind);          // size-independent ones are made once
            if (small) fixed[@(slot)] = small; else synth[@(slot)] = kind;
            continue;
        }
        NSMutableArray *parts = [[rest componentsSeparatedByString:@","] mutableCopy]; BOOL srgb = NO, depth = NO, mips = NO; NSString *agxinv = nil;
        while (parts.count > 1) {
            NSString *o = parts.lastObject;
            if ([o isEqual:@"srgb"]) srgb = YES; else if ([o isEqual:@"depth"]) depth = YES; else if ([o isEqual:@"mips"]) mips = YES;
            else if ([o hasPrefix:@"agxinv="]) agxinv = [o substringFromIndex:7]; else break;
            [parts removeLastObject];
        }
        NSString *file = [parts componentsJoinedByString:@","], *key = [NSString stringWithFormat:@"%@|%d%d%d|%@", file, srgb, depth, mips, agxinv ?: @""];
        if (!loaded[key]) loaded[key] = file_texture(file, srgb, depth, mips, agxinv);        // the same file in two slots is read once
        fixed[@(slot)] = loaded[key];
    }

    NSMutableArray *results = [NSMutableArray array];
    NSMutableDictionary *libs = [NSMutableDictionary dictionary], *compile_ms = [NSMutableDictionary dictionary];
    for (NSString *sz in sizes) {
        int w, h; if (!parse_size(sz, &w, &h)) die(2, @"--size %@: 1440p, 1800p, 4k or WxH", sz);
        NSMutableDictionary<NSNumber *, id> *tex = [fixed mutableCopy];
        if (synth.count) synth_textures(synth, w, h, cam, sun, tex);
        ReplayU u = {0}; float aspect = (float)w / h, cp = cosf(cam.pitch), sp = sinf(cam.pitch);
        u.size = simd_make_float4(w, h, 1.0f / w, 1.0f / h); u.misc = simd_make_float4(exposure, 0, 0, draws); u.sun = sun;
        u.light = simd_normalize(simd_make_float4(sun.x * cam.tanh * aspect, sun.y * cam.tanh, -1.0f, 0.0f));
        u.view = (simd_float4x4){{{1, 0, 0, 0}, {0, cp, sp, 0}, {0, -sp, cp, 0}, {0, -cam.height * cp, -cam.height * sp, 1}}};      // columns
        float n = 25.0f, f = 150000.0f;
        simd_float4x4 proj = {{{1 / (aspect * cam.tanh), 0, 0, 0}, {0, 1 / cam.tanh, 0, 0}, {0, 0, f / (n - f), -1}, {0, 0, n * f / (n - f), 0}}};
        u.mvp = simd_mul(proj, u.view);
        u.ground = simd_make_float4(tile, cam.height, cam.tanh, ground ? 1 : 0); u.cam = simd_make_float4(cam.pitch, n, f, aspect);
        id<MTLTexture> dst = new_tex(tfmt, w, h, NO, MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead);
        for (NSString *vspec in variants) {
            NSArray *vp = [vspec componentsSeparatedByString:@";"]; NSString *vname = vp[0];
            NSMutableDictionary *defs = [defines mutableCopy];
            for (NSUInteger i = 1; i < vp.count; i++) {
                NSRange r = [vp[i] rangeOfString:@"="]; if (r.location == NSNotFound) die(2, @"--variant %@: use name;NAME=VALUE;...", vspec);
                defs[[vp[i] substringToIndex:r.location]] = [vp[i] substringFromIndex:r.location + 1];
            }
            NSString *lkey = per_size ? [NSString stringWithFormat:@"%@@%dx%d", vname, w, h] : vname;
            if (!libs[lkey]) {
                NSMutableString *src = [kPrelude mutableCopy];
                if (per_size) [src appendFormat:@"#define REPLAY_W %d.0\n#define REPLAY_H %d.0\n", w, h];
                for (NSString *dk in [defs.allKeys sortedArrayUsingSelector:@selector(compare:)]) [src appendFormat:@"#define %@ %@\n", dk, defs[dk]];
                [src appendString:body];
                double ms; id<MTLLibrary> lib = compile(src, [NSString stringWithFormat:@"%@ (variant %@)", shader.lastPathComponent, vname], &ms);
                id<MTLFunction> fs = [lib newFunctionWithName:entry];
                if (!fs) die(3, @"%@ has no fragment function `%@`", shader.lastPathComponent, entry);
                libs[lkey] = pipeline(gVS, fs, tfmt); compile_ms[lkey] = @(ms);
            }
            id<MTLRenderPipelineState> pso = libs[lkey];
            NSMutableArray *samples = [NSMutableArray array]; CFAbsoluteTime t0 = CFAbsoluteTimeGetCurrent();
            for (int i = 0; i < warmup + frames; i++) {
                MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
                rp.colorAttachments[0].texture = dst; rp.colorAttachments[0].storeAction = MTLStoreActionStore;
                rp.colorAttachments[0].loadAction = ground ? MTLLoadActionClear : MTLLoadActionDontCare; rp.colorAttachments[0].clearColor = MTLClearColorMake(0.55, 0.70, 0.95, 1.0);
                id<MTLCommandBuffer> cb = [gQueue commandBuffer];
                id<MTLRenderCommandEncoder> e = [cb renderCommandEncoderWithDescriptor:rp];
                [e setRenderPipelineState:pso];
                [e setVertexBytes:&u length:sizeof u atIndex:0]; [e setFragmentBytes:&u length:sizeof u atIndex:0];
                for (NSNumber *slot in tex) [e setFragmentTexture:tex[slot] atIndex:slot.unsignedIntegerValue];
                for (int k = 0; k < draws; k++) [e drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:ground ? 6 : 3];
                [e endEncoding]; [cb commit]; [cb waitUntilCompleted];
                if (cb.status != MTLCommandBufferStatusCompleted) die(5, @"the pass failed on the GPU: %@", cb.error.localizedDescription ?: @"unknown error");
                if (i >= warmup) {
                    [samples addObject:@((cb.GPUEndTime - cb.GPUStartTime) * 1000.0 / draws)];
                    if ((CFAbsoluteTimeGetCurrent() - t0) * 1000.0 > budget) break;
                }
            }
            NSArray *sorted = [samples sortedArrayUsingSelector:@selector(compare:)];
            double sum = 0; for (NSNumber *s in samples) sum += s.doubleValue;
            double med = sorted.count & 1 ? [sorted[sorted.count / 2] doubleValue] : ([sorted[sorted.count / 2 - 1] doubleValue] + [sorted[sorted.count / 2] doubleValue]) / 2;
            NSMutableDictionary *r = [@{@"variant": vname, @"defines": defs, @"width": @(w), @"height": @(h), @"frames": @(samples.count), @"draws": @(draws),
                                        @"gpu_ms": @{@"min": sorted.firstObject, @"median": @(med), @"mean": @(sum / samples.count), @"max": sorted.lastObject},
                                        @"samples_ms": samples, @"compile_ms": compile_ms[lkey]} mutableCopy];
            if (out) {
                NSData *px = read_rgba8(dst, w, h, [encode isEqual:@"srgb"], 0);
                NSString *path = [NSString stringWithFormat:@"%@%@_%dx%d.png", out, variants.count > 1 || ![vname isEqual:@"base"] ? [@"_" stringByAppendingString:vname] : @"", w, h];
                if (!write_png(path, px.bytes, w, h)) die(4, @"cannot write %@", path);
                r[@"png"] = path; r[@"pixel_sha256"] = sha256_hex(px.bytes, px.length);
            }
            [results addObject:r];
        }
    }
    if (json) put_json(@{@"device": gDev.name, @"shader": shader, @"modules": modules, @"entry": entry, @"geometry": geometry, @"target": target, @"encode": encode, @"results": results});
    else {
        printf("%s on %s\n", shader.lastPathComponent.UTF8String, gDev.name.UTF8String);
        printf("%-22s %-11s %9s %9s %9s %7s\n", "variant", "size", "min ms", "median", "max", "frames");
        for (NSDictionary *r in results)
            printf("%-22s %-11s %9.3f %9.3f %9.3f %7d%s%s\n", [r[@"variant"] UTF8String], [[NSString stringWithFormat:@"%@x%@", r[@"width"], r[@"height"]] UTF8String],
                   [r[@"gpu_ms"][@"min"] doubleValue], [r[@"gpu_ms"][@"median"] doubleValue], [r[@"gpu_ms"][@"max"] doubleValue], [r[@"frames"] intValue], r[@"png"] ? "  " : "", r[@"png"] ? [r[@"png"] UTF8String] : "");
    }
    return 0;
}

static int cmd_thumb(NSArray<NSString *> *a) {
    NSString *inp = nil, *outp = nil, *channel = @"rgb"; int maxdim = 256;
    for (NSUInteger i = 0; i < a.count; i++) {
        if ([a[i] isEqual:@"--max"] && i + 1 < a.count) maxdim = MAX(a[++i].intValue, 1);
        else if ([a[i] isEqual:@"--channel"] && i + 1 < a.count) channel = a[++i];
        else if (!inp) inp = a[i]; else if (!outp) outp = a[i]; else die(2, @"thumb IN OUT.png [--max N] [--channel rgb|r|g|b|a]");
    }
    NSDictionary *chs = @{@"rgb": @0, @"r": @1, @"g": @2, @"b": @3, @"a": @4};
    if (!inp || !outp || !chs[channel]) die(2, @"thumb IN OUT.png [--max N] [--channel rgb|r|g|b|a]");
    gpu_init(); base_functions();
    NSMutableDictionary *meta = [NSMutableDictionary dictionary]; BOOL srgb = NO; id<MTLTexture> t;
    if ([inp.pathExtension.lowercaseString isEqual:@"ktx2"]) t = ktx2_level(inp, maxdim, meta, &srgb);
    else { Img im = load_image(inp); meta[@"src_width"] = @(im.w); meta[@"src_height"] = @(im.h); t = im.is8 ? tex_rgba8(im.data.bytes, im.w, im.h, NO, YES) : tex_rgba16f(im.data.bytes, im.w, im.h, YES); }
    int sw = (int)t.width, sh = (int)t.height; double k = MIN(1.0, (double)maxdim / MAX(sw, sh));
    int w = MAX((int)lround(sw * k), 1), h = MAX((int)lround(sh * k), 1);
    NSData *px = read_rgba8(t, w, h, srgb, [chs[channel] intValue]);
    if (!write_png(outp, px.bytes, w, h)) die(4, @"cannot write %@", outp);
    meta[@"width"] = @(w); meta[@"height"] = @(h); meta[@"png"] = outp; meta[@"pixel_sha256"] = sha256_hex(px.bytes, px.length);
    put_json(meta);
    return 0;
}

static int cmd_sheet(NSArray<NSString *> *a) {
    NSString *outp = nil; int cols = 0, cell = 640; NSMutableArray *items = [NSMutableArray array];
    for (NSUInteger i = 0; i < a.count; i++) {
        if ([a[i] isEqual:@"--cols"] && i + 1 < a.count) cols = a[++i].intValue;
        else if ([a[i] isEqual:@"--cell"] && i + 1 < a.count) cell = MAX(a[++i].intValue, 32);
        else if (!outp) outp = a[i]; else [items addObject:a[i]];
    }
    if (!outp || !items.count) die(2, @"sheet OUT.png [--cols N] [--cell W] LABEL=IMAGE...");
    if (cols <= 0) cols = (int)MIN(items.count, 4);
    NSMutableArray *images = [NSMutableArray array], *labels = [NSMutableArray array]; int ch = 0;
    for (NSString *it in items) {
        NSRange r = [it rangeOfString:@"="]; NSString *label = r.location == NSNotFound ? it.lastPathComponent : [it substringToIndex:r.location];
        NSString *path = r.location == NSNotFound ? it : [it substringFromIndex:r.location + 1];
        CGImageSourceRef src = CGImageSourceCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:path], NULL);
        CGImageRef img = src ? CGImageSourceCreateImageAtIndex(src, 0, NULL) : NULL; if (src) CFRelease(src);
        if (!img) die(4, @"cannot read image %@", path);
        ch = MAX(ch, (int)lround((double)cell * CGImageGetHeight(img) / CGImageGetWidth(img)));
        [images addObject:CFBridgingRelease(img)]; [labels addObject:label];
    }
    const int bar = 26, gap = 6; int rows = (int)((items.count + cols - 1) / cols);
    int W = cols * cell + (cols + 1) * gap, H = rows * (ch + bar) + (rows + 1) * gap;
    NSMutableData *buf = [NSMutableData dataWithLength:(size_t)W * H * 4];
    CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGContextRef ctx = CGBitmapContextCreate(buf.mutableBytes, W, H, 8, (size_t)W * 4, cs, kCGImageAlphaNoneSkipLast | kCGBitmapByteOrder32Big);
    CGContextSetRGBFillColor(ctx, 0.07, 0.075, 0.09, 1); CGContextFillRect(ctx, CGRectMake(0, 0, W, H));
    CGContextSetInterpolationQuality(ctx, kCGInterpolationHigh);
    CTFontRef font = CTFontCreateWithName(CFSTR("Menlo"), 13, NULL);
    CGColorRef white = CGColorCreateSRGB(0.9, 0.92, 0.95, 1);
    for (NSUInteger i = 0; i < images.count; i++) {
        int cx = (int)(i % cols), cy = (int)(i / cols); CGImageRef img = (__bridge CGImageRef)images[i];
        double x = gap + cx * (cell + gap), top = gap + cy * (ch + bar + gap), ih = (double)cell * CGImageGetHeight(img) / CGImageGetWidth(img);
        CGContextDrawImage(ctx, CGRectMake(x, H - top - bar - ih, cell, ih), img);
        NSAttributedString *s = [[NSAttributedString alloc] initWithString:labels[i] attributes:@{(id)kCTFontAttributeName: (__bridge id)font, (id)kCTForegroundColorAttributeName: (__bridge id)white}];
        CTLineRef line = CTLineCreateWithAttributedString((__bridge CFAttributedStringRef)s);
        CGContextSetTextPosition(ctx, x + 4, H - top - bar + 8); CTLineDraw(line, ctx); CFRelease(line);
    }
    CGColorRelease(white); CFRelease(font); CGContextRelease(ctx); CGColorSpaceRelease(cs);
    if (!write_png(outp, buf.bytes, W, H)) die(4, @"cannot write %@", outp);
    put_json(@{@"png": outp, @"width": @(W), @"height": @(H), @"cells": @(items.count)});
    return 0;
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        NSMutableArray<NSString *> *a = [NSMutableArray array];
        for (int i = 2; i < argc; i++) [a addObject:@(argv[i])];
        NSString *cmd = argc > 1 ? @(argv[1]) : @"";
        if ([cmd isEqual:@"run"]) return cmd_run(a);
        if ([cmd isEqual:@"thumb"]) return cmd_thumb(a);
        if ([cmd isEqual:@"sheet"]) return cmd_sheet(a);
        if ([cmd isEqual:@"info"]) { gpu_init(); put_json(@{@"device": gDev.name, @"unified_memory": @(gDev.hasUnifiedMemory), @"bc": @(gDev.supportsBCTextureCompression)}); return 0; }
        fprintf(stderr, "usage: metal_replay run|thumb|sheet|info ...   (see the header of tools/metal_replay/replay.m)\n");
        return 2;
    }
}
