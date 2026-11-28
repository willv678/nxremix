// Offline picture and GPU time of stochastic hex-tiling, with no game and no host: a ground plane running to the horizon, drawn with the same calls the env_pbr_hex
// patcher writes into a G-buffer shader (core/shaders/env_pbr_sample.metal, then core/shaders/env_hextile.metal), and lit by one sun so the normals can be judged.
//
//   clang -O1 -fobjc-arc -o <scratch>/hextile_preview core/shaders/preview/hextile_preview.m -framework Metal -framework Foundation -framework ImageIO -framework CoreGraphics
//   <scratch>/hextile_preview <core/shaders> <pbr cache folder | synth> <albedo hash> <out.png> [key=value ...]
//     hex=1|0      1: env_pbr + hex-tiling. 0: env_pbr alone (the standard tiling); the hex module is then not compiled in at all
//     split=1      one picture, the left half standard and the right half hex-tiled
//     mode=2       NXR_HEX_FORCE_MODE: 0 offset only, 1 quarter turns, 2 free rotation, -1 the tag in the normal map decides
//     tag=<0..255> writes this into the blue of the normal map's 1x1 level, in memory (the file is never written): what the asset builder will do. Use with mode=-1
//     pom=1|0      parallax as the recipe has it (scale 0.015, LOD 2.5 / 6 / 10 m)       near, full: NXR_HEX_NEAR / NXR_HEX_FULL in metres (6, 10)
//     skip=1|0     1: where hex-tiling is fully on, env_pbr's own normal and roughness fetches are not taken (as the patcher writes it). 0: they always are
//     view=0..3    0 lit, 1 albedo alone, 2 the normal as a colour, 3 the hex weight (red) over the lit picture
//     w, h         target size (3840 x 2160)      tile: metres one texture repeat covers (3)
//     eye (2.2): camera height in metres, pitch (-0.24): radians, fov (0.698): vertical, radians (FE3H's exploration camera is 40 degrees)
//     sx, sy, sz   direction towards the sun (-0.55, 0.5, -0.67)
//     bench=<n>    draws n frames and prints the GPU time of one (median and least), from the command buffer's own GPU clock
//     NXR_...=v    any other key that starts with NXR_ becomes a #define ahead of both modules
//   "synth" in place of the cache folder: a made-up texture of round bumps with a notch on one side (no game data), to check that a turned hexagon's
//   normals still face the sun.
// The cache is game-derived: pass its path, never copy from it into this repository. Build and write outside the repository too.
#import <Metal/Metal.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#import <CoreGraphics/CoreGraphics.h>
#include <simd/simd.h>

static const char *k_head = "#include <metal_stdlib>\nusing namespace metal;\n";
static const char *k_fs =
    "struct U { float4x4 mvp; float4 eye; float4 sun; float4 light_view; float tile; float split; float pom; float view; };\n"
    "struct V { float4 p [[position]]; float2 uv; float3 wp; };\n"
    "vertex V vs(uint id [[vertex_id]], constant U& u [[buffer(0)]], const device float4 *verts [[buffer(1)]]) {\n"
    "    float4 a = verts[id]; V o; o.p = u.mvp * float4(a.xyz, 1.0); o.uv = a.xz / u.tile; o.wp = a.xyz; return o; }\n"
    "constexpr sampler gsmp(filter::linear, mip_filter::linear, address::repeat, max_anisotropy(16));\n"   // the game's own albedo sampler, with the host's 16x
    "fragment float4 fs(V in [[stage_in]], constant U& u [[buffer(0)]], texture2d<float> alb [[texture(0)]], texture2d<float> nxr_normal [[texture(2)]], texture2d<float> nxr_rough [[texture(3)]]) {\n"
    "    float4 gl_FragCoord = in.p;\n"
    "    float2 nxr_auv = in.uv;\n"
    "    float2 nxr_agx = dfdx(nxr_auv), nxr_agy = dfdy(nxr_auv);\n"
    "    float4 nxr_pom = float4(0.0, 0.0, 1.0, 0.0);\n"
    "    if (u.pom > 0.0) nxr_pom = nxr_env_pom(nxr_normal, nxr_auv, gl_FragCoord, u.light_view.xyz);\n"
    "    float2 nxr_auvp = nxr_pom_shift(nxr_auv, nxr_agx, nxr_agy, nxr_pom);\n"
    "#if PREVIEW_HEX\n"                                                                                   // the lines the env_pbr_hex patcher adds are the ones under PREVIEW_HEX
    "    nxr_hex_t nxr_hx = nxr_hex_setup(nxr_normal, nxr_auv, nxr_agx, nxr_agy, gl_FragCoord);\n"
    "    if (u.split > 0.0 && gl_FragCoord.x <= u.split) nxr_hx.w = 0.0;\n"
    "    float hw = nxr_hx.w;\n"
    "#else\n"
    "    float hw = 0.0;\n"
    "#endif\n"
    "    float4 a = alb.sample(gsmp, nxr_auv);\n"
    "    if (nxr_pom.w > 0.0) { a = alb.sample(gsmp, nxr_auvp, gradient2d(nxr_agx, nxr_agy)); a.xyz *= nxr_pom.z; }\n"
    "#if PREVIEW_HEX\n"
    "    if (nxr_hx.w > 0.0) a = mix(a, nxr_hex_albedo(alb, gsmp, nxr_hx), nxr_hx.w);\n"
    "#endif\n"
    "    float2 nxy = float2(0.5);\n"                                                                      // the game's own normal map: flat here
    "    if (hw < PREVIEW_SKIP) nxy = nxr_env_normal_at(nxy, nxr_normal, nxr_auvp, nxr_agx, nxr_agy, nxr_agx, nxr_agy);\n"
    "    float gloss = 0.3;\n"
    "    if (hw < PREVIEW_SKIP) gloss = nxr_env_gloss(gloss, nxr_rough, nxr_auvp, nxr_agx, nxr_agy);\n"
    "#if PREVIEW_HEX\n"
    "    if (nxr_hx.w > 0.0) nxy = nxr_hex_normal_at(nxy, nxr_hx, nxr_agx, nxr_agy, nxr_agx, nxr_agy);\n"
    "    if (nxr_hx.w > 0.0) gloss = nxr_hex_gloss(gloss, nxr_rough, nxr_hx);\n"
    "#endif\n"
    "    float2 t = nxy * 2.0 - 1.0;\n"
    "    float3 N = normalize(float3(t.x, sqrt(saturate(1.0 - dot(t, t))), -t.y));\n"                    // u runs along +x, v along +z (towards the camera): the map's y-up is -z
    "    float3 L = u.sun.xyz, Vv = normalize(u.eye.xyz - in.wp), H = normalize(L + Vv);\n"
    "    float ndl = saturate(dot(N, L)), ndh = saturate(dot(N, H)), r = 1.0 - gloss, a2 = r * r * r * r, d = ndh * ndh * (a2 - 1.0) + 1.0;\n"
    "    float spec = 0.04 * ndl * a2 / (3.14159 * d * d) * 0.25;\n"
    "    float3 c = a.xyz * (float3(0.26, 0.30, 0.36) + 1.5 * ndl * float3(1.0, 0.94, 0.84)) + spec * float3(1.0, 0.94, 0.84);\n"
    "    if (u.view == 1.0) c = a.xyz;\n"
    "    if (u.view == 2.0) c = N.xzy * 0.5 + 0.5;\n"
    "    if (u.view == 3.0) c = mix(c, float3(1.0, 0.0, 0.0), 0.5 * hw);\n"
    "    if (u.split > 0.0 && abs(gl_FragCoord.x - u.split) < 1.5) c = float3(1.0, 1.0, 0.0);\n"
    "    return float4(c, 1.0); }\n";

static const char *arg(int argc, char **argv, const char *key) {
    size_t n = strlen(key); for (int i = 5; i < argc; i++) if (!strncmp(argv[i], key, n) && argv[i][n] == '=') return argv[i] + n + 1;
    return NULL;
}
static double opt(int argc, char **argv, const char *key, double dflt) { const char *v = arg(argc, argv, key); return v ? atof(v) : dflt; }

// A KTX2 file as core/assets/ktx2.py writes it (2D, full chain, no supercompression) → a texture, the blocks handed to Metal as they are.
static id<MTLTexture> load_ktx2(id<MTLDevice> dev, NSString *path, BOOL srgb, int tag) {
    NSData *file = [NSData dataWithContentsOfFile:path]; const uint8_t *b = file.bytes;
    static const uint8_t ident[12] = {0xAB, 'K', 'T', 'X', ' ', '2', '0', 0xBB, '\r', '\n', 0x1A, '\n'};
    if (!file || file.length < 104 || memcmp(b, ident, 12)) { fprintf(stderr, "%s is not a KTX2 file\n", path.UTF8String); return nil; }
    uint32_t vk, w, h, levels, scheme; memcpy(&vk, b + 12, 4); memcpy(&w, b + 20, 4); memcpy(&h, b + 24, 4); memcpy(&levels, b + 40, 4); memcpy(&scheme, b + 44, 4);
    MTLPixelFormat pf; int bw = 1, bb = 4;
    switch (vk) {
        case 37: case 43: pf = srgb ? MTLPixelFormatRGBA8Unorm_sRGB : MTLPixelFormatRGBA8Unorm; break;
        case 145: case 146: pf = srgb ? MTLPixelFormatBC7_RGBAUnorm_sRGB : MTLPixelFormatBC7_RGBAUnorm; bw = 4; bb = 16; break;
        case 157: case 158: pf = srgb ? MTLPixelFormatASTC_4x4_sRGB : MTLPixelFormatASTC_4x4_LDR; bw = 4; bb = 16; break;
        default: fprintf(stderr, "%s: vkFormat %u is not one this preview reads (37, 43, 145, 146, 157, 158)\n", path.UTF8String, vk); return nil;
    }
    if (scheme || !levels || file.length < 80 + 24 * (size_t)levels) { fprintf(stderr, "%s: supercompressed or cut short\n", path.UTF8String); return nil; }
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:pf width:w height:h mipmapped:YES]; td.mipmapLevelCount = levels;
    id<MTLTexture> tex = [dev newTextureWithDescriptor:td];
    for (uint32_t i = 0; i < levels; i++) {
        uint64_t off, len; memcpy(&off, b + 80 + 24 * i, 8); memcpy(&len, b + 88 + 24 * i, 8);
        NSUInteger lw = MAX(w >> i, 1u), lh = MAX(h >> i, 1u), row = (lw + bw - 1) / bw * bb;
        if (off + len > file.length || len < row * ((lh + bw - 1) / bw)) { fprintf(stderr, "%s: level %u out of range\n", path.UTF8String, i); return nil; }
        uint8_t one[16]; const uint8_t *src = b + off;
        if (tag >= 0 && i == levels - 1) {                                    // the hex-tiling tag: blue of the 1x1 level
            static const uint8_t void_extent[8] = {0xFC, 0xFD, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF};   // an ASTC block of one colour: 16 bits a channel follow
            if (lw != 1 || lh != 1) { fprintf(stderr, "%s: the last level is not 1x1\n", path.UTF8String); return nil; }
            memcpy(one, src, bb); src = one;
            if (bw == 1) one[2] = (uint8_t)tag;
            else if (vk >= 157 && !memcmp(one, void_extent, 8)) { one[12] = one[13] = (uint8_t)tag; }
            else { fprintf(stderr, "%s: the 1x1 level is not a one-colour ASTC block or raw RGBA8; this preview cannot tag it\n", path.UTF8String); return nil; }
        }
        [tex replaceRegion:MTLRegionMake2D(0, 0, lw, lh) mipmapLevel:i slice:0 withBytes:src bytesPerRow:row bytesPerImage:0];
    }
    return tex;
}

static id<MTLTexture> raw_tex(id<MTLDevice> dev, id<MTLCommandQueue> q, const uint8_t *px, int n, BOOL srgb, int tag) {
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:srgb ? MTLPixelFormatRGBA8Unorm_sRGB : MTLPixelFormatRGBA8Unorm width:n height:n mipmapped:YES];
    id<MTLTexture> tex = [dev newTextureWithDescriptor:td]; [tex replaceRegion:MTLRegionMake2D(0, 0, n, n) mipmapLevel:0 withBytes:px bytesPerRow:n * 4];
    id<MTLCommandBuffer> cb = [q commandBuffer]; id<MTLBlitCommandEncoder> bl = [cb blitCommandEncoder]; [bl generateMipmapsForTexture:tex]; [bl endEncoding]; [cb commit]; [cb waitUntilCompleted];
    if (tag >= 0) { uint8_t one[4]; NSUInteger last = tex.mipmapLevelCount - 1; [tex getBytes:one bytesPerRow:4 fromRegion:MTLRegionMake2D(0, 0, 1, 1) mipmapLevel:last]; one[2] = (uint8_t)tag;
        [tex replaceRegion:MTLRegionMake2D(0, 0, 1, 1) mipmapLevel:last withBytes:one bytesPerRow:4]; }
    return tex;
}

// Made-up maps: a grid of round bumps, each with a dark notch on its +u side, on a tileable 512 square. The normal is the height's own slope (y up, v down).
static float bump_h(float u, float v) {
    float fu = u * 8 - floorf(u * 8) - 0.5f, fv = v * 8 - floorf(v * 8) - 0.5f, r2 = (fu * fu + fv * fv) / (0.38f * 0.38f);
    float hgt = r2 < 1 ? sqrtf(1 - r2) : 0;
    float nu = fu - 0.22f, n2 = (nu * nu + fv * fv) / (0.1f * 0.1f); if (n2 < 1) hgt *= 0.35f + 0.65f * n2;
    return hgt;
}
static void synth(id<MTLDevice> dev, id<MTLCommandQueue> q, int tag, id<MTLTexture> __strong *alb, id<MTLTexture> __strong *nrm, id<MTLTexture> __strong *rgh) {
    enum { N = 512 }; uint8_t *a = malloc(N * N * 4), *n = malloc(N * N * 4), *r = malloc(N * N * 4);
    for (int y = 0; y < N; y++) for (int x = 0; x < N; x++) {
        float u = (x + 0.5f) / N, v = (y + 0.5f) / N, e = 0.5f / N, hgt = bump_h(u, v);
        float du = (bump_h(u + e, v) - bump_h(u - e, v)) / (2 * e) * 0.04f, dv = (bump_h(u, v + e) - bump_h(u, v - e)) / (2 * e) * 0.04f;
        float nx = -du, ny = dv, l = sqrtf(nx * nx + ny * ny + 1); uint8_t *pa = a + (y * N + x) * 4, *pn = n + (y * N + x) * 4, *pr = r + (y * N + x) * 4;
        int cell = ((int)(u * 8) + (int)(v * 8) * 3) % 5; float tone = 0.45f + 0.08f * cell;
        pa[0] = (uint8_t)(255 * (hgt > 0 ? tone : 0.25f)); pa[1] = (uint8_t)(255 * (hgt > 0 ? tone * 0.95f : 0.22f)); pa[2] = (uint8_t)(255 * (hgt > 0 ? tone * 0.85f : 0.18f)); pa[3] = 255;
        pn[0] = (uint8_t)lroundf(255 * (nx / l * 0.5f + 0.5f)); pn[1] = (uint8_t)lroundf(255 * (ny / l * 0.5f + 0.5f)); pn[2] = (uint8_t)lroundf(255 * (1 / l * 0.5f + 0.5f)); pn[3] = (uint8_t)(255 * (0.3f + 0.7f * hgt));
        pr[0] = pr[1] = pr[2] = (uint8_t)(255 * (hgt > 0 ? 0.55f : 0.9f)); pr[3] = 255;
    }
    *alb = raw_tex(dev, q, a, N, YES, -1); *nrm = raw_tex(dev, q, n, N, NO, tag); *rgh = raw_tex(dev, q, r, N, NO, -1); free(a); free(n); free(r);
}

static int cmp_d(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return x < y ? -1 : x > y; }

int main(int argc, char **argv) { @autoreleasepool {
    if (argc < 5) { fprintf(stderr, "hextile_preview <core/shaders> <pbr cache folder | synth> <albedo hash> <out.png> [key=value ...]\n"); return 2; }
    int W = (int)opt(argc, argv, "w", 3840), H = (int)opt(argc, argv, "h", 2160), hex = (int)opt(argc, argv, "hex", 1), split = (int)opt(argc, argv, "split", 0), bench = (int)opt(argc, argv, "bench", 0);
    int tag = (int)opt(argc, argv, "tag", -1);
    float fov = (float)opt(argc, argv, "fov", 0.698), pitch = (float)opt(argc, argv, "pitch", -0.24), eye = (float)opt(argc, argv, "eye", 2.2);
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice(); if (!dev) { fprintf(stderr, "no Metal device\n"); return 1; }
    id<MTLCommandQueue> q = [dev newCommandQueue]; NSError *e = nil;
    // the source: this preview's defines, then anything NXR_ from the command line, then the two modules as they are in the repository
    NSMutableDictionary<NSString *, NSString *> *def = [@{
        @"NXR_POM_UNITS_PER_M": @"1.0", @"NXR_POM_TAN_HALF_FOV_Y": [NSString stringWithFormat:@"%.6f", tanf(fov * 0.5f)], @"NXR_POM_VIEWPORT": [NSString stringWithFormat:@"float2(%d.0, %d.0)", W, H],
        @"NXR_POM_SCALE": @"0.015", @"NXR_POM_STEPS": @"14", @"NXR_POM_LOD_NEAR": @"2.5", @"NXR_POM_LOD_MID": @"6.0", @"NXR_POM_LOD_FAR": @"10.0", @"NXR_POM_FADE_COS": @"float2(0.2, 0.45)",
        @"NXR_ENV_NORMAL_STRENGTH": @"0.7", @"NXR_ENV_NORMAL_DETAIL": @"1",
        @"NXR_HEX_NEAR": [NSString stringWithFormat:@"%.4f", opt(argc, argv, "near", 6)], @"NXR_HEX_FULL": [NSString stringWithFormat:@"%.4f", opt(argc, argv, "full", 10)],
        @"NXR_HEX_FORCE_MODE": [NSString stringWithFormat:@"%d", (int)opt(argc, argv, "mode", 2)], @"PREVIEW_HEX": hex ? @"1" : @"0", @"PREVIEW_SKIP": opt(argc, argv, "skip", 1) ? @"1.0" : @"2.0"} mutableCopy];
    for (int i = 5; i < argc; i++) if (!strncmp(argv[i], "NXR_", 4) && strchr(argv[i], '=')) { NSString *kv = @(argv[i]); NSRange r = [kv rangeOfString:@"="]; def[[kv substringToIndex:r.location]] = [kv substringFromIndex:r.location + 1]; }
    NSMutableString *src = [NSMutableString stringWithUTF8String:k_head];
    for (NSString *k in [def.allKeys sortedArrayUsingSelector:@selector(compare:)]) [src appendFormat:@"#define %@ %@\n", k, def[k]];
    for (NSString *name in hex ? @[@"env_pbr_sample.metal", @"env_hextile.metal"] : @[@"env_pbr_sample.metal"]) {
        NSString *m = [NSString stringWithContentsOfFile:[@(argv[1]) stringByAppendingPathComponent:name] encoding:NSUTF8StringEncoding error:&e];
        if (!m) { fprintf(stderr, "%s/%s cannot be read\n", argv[1], name.UTF8String); return 1; }
        [src appendString:m]; [src appendString:@"\n"];
    }
    [src appendString:@(k_fs)];
    id<MTLLibrary> lib = [dev newLibraryWithSource:src options:nil error:&e];
    if (!lib) { fprintf(stderr, "the modules do not compile: %s\n", e.localizedDescription.UTF8String); return 1; }
    // the three maps: the albedo as the game reads it (sRGB), the replacement normal + height and roughness (linear)
    id<MTLTexture> alb, nrm, rgh;
    if (!strcmp(argv[2], "synth")) synth(dev, q, tag, &alb, &nrm, &rgh);
    else {
        NSString *base = [@(argv[2]) stringByAppendingPathComponent:@(argv[3])];
        alb = load_ktx2(dev, [base stringByAppendingString:@"_albedo.ktx2"], YES, -1); nrm = load_ktx2(dev, [base stringByAppendingString:@"_normal.ktx2"], NO, tag);
        rgh = load_ktx2(dev, [base stringByAppendingString:@"_rough.ktx2"], NO, -1);
    }
    if (!alb || !nrm || !rgh) return 1;
    MTLRenderPipelineDescriptor *pd = [MTLRenderPipelineDescriptor new]; pd.vertexFunction = [lib newFunctionWithName:@"vs"]; pd.fragmentFunction = [lib newFunctionWithName:@"fs"];
    pd.colorAttachments[0].pixelFormat = MTLPixelFormatRGBA8Unorm_sRGB; pd.depthAttachmentPixelFormat = MTLPixelFormatDepth32Float;
    id<MTLRenderPipelineState> ps = [dev newRenderPipelineStateWithDescriptor:pd error:&e]; if (!ps) { fprintf(stderr, "no pipeline: %s\n", e.localizedDescription.UTF8String); return 1; }
    MTLDepthStencilDescriptor *dd = [MTLDepthStencilDescriptor new]; dd.depthCompareFunction = MTLCompareFunctionLessEqual; dd.depthWriteEnabled = YES; id<MTLDepthStencilState> ds = [dev newDepthStencilStateWithDescriptor:dd];
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm_sRGB width:W height:H mipmapped:NO]; td.usage = MTLTextureUsageRenderTarget; td.storageMode = MTLStorageModeShared;
    id<MTLTexture> ct = [dev newTextureWithDescriptor:td]; td.pixelFormat = MTLPixelFormatDepth32Float; td.storageMode = MTLStorageModePrivate; id<MTLTexture> dt = [dev newTextureWithDescriptor:td];
    // the camera: a walker's, looking down a floor that runs to the horizon
    float t = 1.0f / tanf(fov * 0.5f), n = 0.1f, f = 2000, c = cosf(pitch), s = sinf(pitch);
    simd_float4x4 proj = {{{t * H / W, 0, 0, 0}, {0, t, 0, 0}, {0, 0, f / (n - f), -1}, {0, 0, n * f / (n - f), 0}}}, rot = {{{1, 0, 0, 0}, {0, c, -s, 0}, {0, s, c, 0}, {0, 0, 0, 1}}}, tr = matrix_identity_float4x4;
    tr.columns[3] = simd_make_float4(0, -eye, 0, 1);
    simd_float3 sun = simd_normalize(simd_make_float3((float)opt(argc, argv, "sx", -0.55), (float)opt(argc, argv, "sy", 0.5), (float)opt(argc, argv, "sz", -0.67)));
    simd_float4 lv = simd_mul(rot, simd_make_float4(sun.x, sun.y, sun.z, 0));
    struct { simd_float4x4 mvp; simd_float4 eye, sun, light_view; float tile, split, pom, view; } un = {simd_mul(proj, simd_mul(rot, tr)), {0, eye, 0, 1}, {sun.x, sun.y, sun.z, 0}, lv,
        (float)opt(argc, argv, "tile", 3), split ? W * 0.5f : 0, (float)opt(argc, argv, "pom", 1), (float)opt(argc, argv, "view", 0)};
    const float quad[6][4] = {{-600, 0, -0.3f, 0}, {600, 0, -0.3f, 0}, {600, 0, -1500, 0}, {-600, 0, -0.3f, 0}, {600, 0, -1500, 0}, {-600, 0, -1500, 0}};
    id<MTLBuffer> vb = [dev newBufferWithBytes:quad length:sizeof quad options:MTLResourceStorageModeShared], ub = [dev newBufferWithBytes:&un length:sizeof un options:MTLResourceStorageModeShared];
    MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
    rp.colorAttachments[0].texture = ct; rp.colorAttachments[0].loadAction = MTLLoadActionClear; rp.colorAttachments[0].clearColor = MTLClearColorMake(0.35, 0.5, 0.75, 1); rp.colorAttachments[0].storeAction = MTLStoreActionStore;
    rp.depthAttachment.texture = dt; rp.depthAttachment.loadAction = MTLLoadActionClear; rp.depthAttachment.clearDepth = 1;
    int frames = bench > 0 ? bench + 3 : 1; double *ms = calloc(frames, sizeof(double));
    for (int i = 0; i < frames; i++) {
        id<MTLCommandBuffer> cb = [q commandBuffer]; id<MTLRenderCommandEncoder> en = [cb renderCommandEncoderWithDescriptor:rp];
        [en setRenderPipelineState:ps]; [en setDepthStencilState:ds]; [en setCullMode:MTLCullModeNone]; [en setVertexBuffer:ub offset:0 atIndex:0]; [en setVertexBuffer:vb offset:0 atIndex:1]; [en setFragmentBuffer:ub offset:0 atIndex:0];
        [en setFragmentTexture:alb atIndex:0]; [en setFragmentTexture:nrm atIndex:2]; [en setFragmentTexture:rgh atIndex:3];
        [en drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:6]; [en endEncoding]; [cb commit]; [cb waitUntilCompleted];
        ms[i] = (cb.GPUEndTime - cb.GPUStartTime) * 1000.0;
    }
    if (bench > 0) { qsort(ms + 3, bench, sizeof(double), cmp_d);   // the first three frames warm the pipeline and the textures up
        printf("gpu ms per frame at %dx%d, hex=%d pom=%g: median %.3f, least %.3f (%d frames)\n", W, H, hex, un.pom, ms[3 + bench / 2], ms[3], bench); }
    free(ms);
    uint8_t *o = malloc((size_t)W * H * 4); [ct getBytes:o bytesPerRow:W * 4 fromRegion:MTLRegionMake2D(0, 0, W, H) mipmapLevel:0];
    CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB); CGDataProviderRef dp = CGDataProviderCreateWithData(NULL, o, (size_t)W * H * 4, NULL);
    CGImageRef out = CGImageCreate(W, H, 8, 32, W * 4, cs, (CGBitmapInfo)kCGImageAlphaNoneSkipLast, dp, NULL, false, kCGRenderingIntentDefault);
    CGImageDestinationRef d = CGImageDestinationCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:@(argv[4])], CFSTR("public.png"), 1, NULL);
    int ok = 0; if (d) { CGImageDestinationAddImage(d, out, NULL); ok = CGImageDestinationFinalize(d); CFRelease(d); }
    printf("%s: %dx%d, hex=%d split=%d -> %s\n", ok ? "saved" : "NOT saved", W, H, hex, split, argv[4]);
    CGImageRelease(out); CGDataProviderRelease(dp); CGColorSpaceRelease(cs); free(o);
    return !ok;
} }
