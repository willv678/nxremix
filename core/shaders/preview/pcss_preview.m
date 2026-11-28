// Offline picture and GPU timing of core/shaders/env_pcss.metal, with no game and no host: a sunlit courtyard (pillar, crates, a railing, a lamp
// post, a standing figure, a ramp the sun grazes) drawn the way FE3H draws its sun shadow (docs/pcss_handoff.md):
//   1. casters into a colour shadow map holding z + a constant bias (R32Float, cleared to 1, 1-texel scissor inset, point sampled);
//   2. the scene's albedo, normal and depth at the render size;
//   3. the shadow resolve at half the render size into an R8 buffer: world position from the depth, through the world-to-shadow matrix, then either
//      the game's filter (stock: four bilinear lookups two texels apart and a 2x2 screen dither, written out from the translated shader) or
//      nxr_pcss, called with the arguments the patcher gives it;
//   4. lighting at the render size: the buffer read bilinear (stock) or through nxr_pcss_filter.
// Nothing here comes from a game. Build and write outside the repository.
//
//   clang -O1 -fobjc-arc -o <scratch>/pcss_preview core/shaders/preview/pcss_preview.m -framework Metal -framework Foundation -framework ImageIO -framework CoreGraphics
//   <scratch>/pcss_preview <env_pcss.metal> <out prefix> [key=value ...]      writes <prefix>_stock.png and <prefix>_pcss.png
//     w, h (3840 x 2160)   map (4096): shadow map size   extent (1100): world units (cm) the map covers   half=1|0: resolve at half size (0: at full size,
//     as the lighting permutations that sample the map themselves)   view=lit|shadow|penumbra   sun_el (30), sun_az (215): degrees
//     caster_bias (2.8): the casters' constant depth bias in world units along the light (FE3H: 0.006 of a 468 cm range)   eye=x,y,z  at=x,y,z  fov (40)
//     bench=<n>: instead of pictures, the GPU time a pass over batches of n resolve passes and n lighting passes, stock and pcss, at 2560x1440, 3200x1800, 3840x2160
//     D:NAME=VALUE: a #define ahead of the module (NXR_PCSS_PCF_TAPS, ...), applied to the pcss side only
#import <Metal/Metal.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#import <CoreGraphics/CoreGraphics.h>
#include <simd/simd.h>

#define MSL(...) #__VA_ARGS__
static const char *k_head = "#include <metal_stdlib>\nusing namespace metal;\n";
static const char *k_common = MSL(
    struct U { float4x4 vp; float4x4 inv_vp; float4x4 w2s; float4 rect0; float4 rect1; float4 split; float4 fade; float4 sc; float4 sc2; float4 sun; float4 misc; float4 size; };
    struct V { float4 p [[position]]; float3 n; float3 c; float3 w; };
    struct F { float4 p [[position]]; float2 uv; };
    vertex V vs_scene(uint id [[vertex_id]], constant U& u [[buffer(0)]], const device packed_float3 *verts [[buffer(1)]]) {
        V o; float3 w = float3(verts[3 * id]); o.p = u.vp * float4(w, 1.0); o.n = float3(verts[3 * id + 1]); o.c = float3(verts[3 * id + 2]); o.w = w; return o; }
    struct SV { float4 p [[position]]; float z; };
    vertex SV vs_shadow(uint id [[vertex_id]], constant U& u [[buffer(0)]], const device packed_float3 *verts [[buffer(1)]]) {
        SV o; float4 s = u.w2s * float4(float3(verts[3 * id]), 1.0); o.p = float4(s.x * 2.0 - 1.0, 1.0 - s.y * 2.0, s.z, 1.0); o.z = s.z; return o; }
    fragment float4 fs_shadow(SV in [[stage_in]], constant U& u [[buffer(0)]]) { return float4(in.z + u.misc.x); }
    struct G { float4 albedo [[color(0)]]; float4 normal [[color(1)]]; };
    static float hash2(float2 p) { return fract(sin(dot(p, float2(127.1, 311.7))) * 43758.5453); }
    fragment G fs_scene(V in [[stage_in]]) {
        G o; float3 c = in.c; float3 n = normalize(in.n);
        if (n.y > 0.99 && in.w.y < 1.0) {
            float2 q = in.w.xz / 120.0; float2 cell = floor(q); float2 f = fract(q);
            float joint = smoothstep(0.0, 0.025, min(min(f.x, 1.0 - f.x), min(f.y, 1.0 - f.y)));
            c *= mix(0.72, 1.0, joint) * (0.9 + 0.2 * hash2(cell));
        }
        o.albedo = float4(c, 1.0); o.normal = float4(n, 1.0); return o; }
    vertex F vs_full(uint id [[vertex_id]]) { F o; float2 q = float2(float((id << 1) & 2), float(id & 2)); o.p = float4(q * 2.0 - 1.0, 0.0, 1.0); o.uv = float2(q.x, 1.0 - q.y); return o; }
    constexpr sampler smp_point(filter::nearest, address::clamp_to_edge);
    constexpr sampler smp_linear(filter::linear, address::clamp_to_edge);
    static float4 shadow_pos(F in, constant U& u, depth2d<float> depth, thread float& d) {
        uint2 at = uint2(floor(in.p.xy) * u.size.zw);
        d = depth.read(at, 0);
        float2 ndc = float2(in.p.x / u.size.x * 2.0 - 1.0, 1.0 - in.p.y / u.size.y * 2.0);
        float4 w = u.inv_vp * float4(ndc, d, 1.0);
        return u.w2s * float4(w.xyz / w.w, 1.0); }
);
// The game's filter, from the translated SDW shader: a 2x2 screen dither of one texel (scSM2.zw / 2) on top of four lookups scSM2.zw apart, each a
// bilinear mix of four point samples compared by hand, clamped to the cascade's rectangle.
static const char *k_stock = MSL(
    static float stock_pcf(texture2d<float> map, float2 uv, float ref, float4 sc, float4 rect) {
        float2 t = uv * sc.zw - 0.5; float2 f = fract(t);
        float2 a = uv - f * sc.xy; float2 b = a + sc.xy;
        float2 A = saturate(a) * rect.xy + rect.zw; float2 B = saturate(b) * rect.xy + rect.zw;
        float s00 = float(map.sample(smp_point, float2(A.x, A.y), level(0.0)).x < ref); float s10 = float(map.sample(smp_point, float2(B.x, A.y), level(0.0)).x < ref);
        float s01 = float(map.sample(smp_point, float2(A.x, B.y), level(0.0)).x < ref); float s11 = float(map.sample(smp_point, float2(B.x, B.y), level(0.0)).x < ref);
        return mix(mix(s00, s10, f.x), mix(s01, s11, f.x), f.y); }
    fragment float4 fs_resolve(F in [[stage_in]], constant U& u [[buffer(0)]], depth2d<float> depth [[texture(0)]], texture2d<float> map [[texture(1)]]) {
        float d; float4 s0 = shadow_pos(in, u, depth, d);
        if (d >= 1.0) return float4(1.0);
        float px = (in.p.x - 0.5) * 0.5; float2 j = float2(fract(px), fract((in.p.y - 0.5) * 0.5 + px));
        float2 uv = s0.xy / s0.w + j * u.sc2.zw + u.sc2.xy; float ref = min(s0.z / s0.w, 1.0);
        float sum = stock_pcf(map, uv, ref, u.sc, u.rect0) + stock_pcf(map, uv + float2(u.sc2.z, 0.0), ref, u.sc, u.rect0)
                  + stock_pcf(map, uv + float2(0.0, u.sc2.w), ref, u.sc, u.rect0) + stock_pcf(map, uv + u.sc2.zw, ref, u.sc, u.rect0);
        return float4(fma(sum * saturate(dot(s0, u.fade)), -0.25, 1.0)); }
    static float shadow_read(texture2d<float> buf, float2 uv) { return buf.sample(smp_linear, uv).x; }
);
static const char *k_pcss = MSL(
    fragment float4 fs_resolve(F in [[stage_in]], constant U& u [[buffer(0)]], depth2d<float> depth [[texture(0)]], texture2d<float> map [[texture(1)]]) {
        float d; float4 nxr_ps0 = shadow_pos(in, u, depth, d); float4 nxr_ps1 = nxr_ps0;
        float3 nxr_pp0 = nxr_ps0.xyz / nxr_ps0.w; float3 nxr_pp1 = nxr_ps1.xyz / nxr_ps1.w;
        float x = 1.0 - nxr_pcss(map, nxr_ps0, nxr_ps1, nxr_pp0, nxr_pp1, dfdx(nxr_pp0), dfdy(nxr_pp0), dfdx(nxr_pp1), dfdy(nxr_pp1),
                                 nxr_pcss_scale(u.w2s[0], u.w2s[1], u.w2s[2]), nxr_pcss_scale(u.w2s[0], u.w2s[1], u.w2s[2]),
                                 u.split, u.fade, u.rect0, u.rect1, in.p.xy, nxr_pcss_viewz(d, u.misc.y, u.misc.z));
        return float4(d >= 1.0 ? 1.0 : x); }
    static float shadow_read(texture2d<float> buf, float2 uv) { float s = buf.sample(smp_linear, uv).x; return nxr_pcss_filter(buf, uv, s); }
);
static const char *k_light = MSL(
    fragment float4 fs_light(F in [[stage_in]], constant U& u [[buffer(0)]], depth2d<float> depth [[texture(0)]], texture2d<float> albedo [[texture(1)]],
                             texture2d<float> normal [[texture(2)]], texture2d<float> sbuf [[texture(3)]]) {
        uint2 at = uint2(in.p.xy); float d = depth.read(at, 0);
        float s = shadow_read(sbuf, in.uv);
        if (u.misc.w > 0.5) return float4(float3(d >= 1.0 ? 1.0 : s), 1.0);
        if (d >= 1.0) return float4(pow(float3(0.45, 0.62, 0.86), float3(1.0 / 2.2)), 1.0);
        float3 n = normal.read(at, 0).xyz; float3 a = albedo.read(at, 0).xyz;
        float ndl = saturate(dot(n, u.sun.xyz));
        float3 amb = mix(float3(0.16, 0.15, 0.14), float3(0.30, 0.38, 0.52), n.y * 0.5 + 0.5) * 0.55;
        float3 c = a * (float3(1.9, 1.75, 1.45) * ndl * s + amb);
        c = c / (1.0 + c * 0.35);
        return float4(pow(saturate(c), float3(1.0 / 2.2)), 1.0); }
);

typedef struct { simd_float4x4 vp, inv_vp, w2s; simd_float4 rect0, rect1, split, fade, sc, sc2, sun, misc, size; } U;
typedef struct { float *v; size_t n, cap; } Mesh;
static void tri(Mesh *m, simd_float3 a, simd_float3 b, simd_float3 c, simd_float3 col) {
    simd_float3 n = simd_normalize(simd_cross(b - a, c - a)); simd_float3 p[3] = {a, b, c};
    if (m->n + 27 > m->cap) { m->cap = m->cap ? m->cap * 2 : 1 << 16; m->v = realloc(m->v, m->cap * sizeof(float)); }
    for (int i = 0; i < 3; i++) { float *o = m->v + m->n; o[0] = p[i].x; o[1] = p[i].y; o[2] = p[i].z; o[3] = n.x; o[4] = n.y; o[5] = n.z; o[6] = col.x; o[7] = col.y; o[8] = col.z; m->n += 9; }
}
static void quad(Mesh *m, simd_float3 a, simd_float3 b, simd_float3 c, simd_float3 d, simd_float3 col) { tri(m, a, b, c, col); tri(m, a, c, d, col); }
// A box: centre of its base, half sizes in x and z, height, yaw (radians).
static void box(Mesh *m, simd_float3 base, float hx, float hz, float height, float yaw, simd_float3 col) {
    float c = cosf(yaw), s = sinf(yaw); simd_float3 p[8];
    for (int i = 0; i < 8; i++) { float x = (i & 1 ? hx : -hx), z = (i & 2 ? hz : -hz), y = (i & 4 ? height : 0.0f); p[i] = base + simd_make_float3(x * c + z * s, y, -x * s + z * c); }
    quad(m, p[4], p[6], p[7], p[5], col); quad(m, p[0], p[1], p[3], p[2], col);
    quad(m, p[0], p[4], p[5], p[1], col); quad(m, p[2], p[3], p[7], p[6], col);
    quad(m, p[0], p[2], p[6], p[4], col); quad(m, p[1], p[5], p[7], p[3], col);
}
static void column(Mesh *m, simd_float3 base, float r, float height, int sides, simd_float3 col) {
    for (int i = 0; i < sides; i++) {
        float a0 = 2.0f * (float)M_PI * i / sides, a1 = 2.0f * (float)M_PI * (i + 1) / sides;
        simd_float3 b0 = base + simd_make_float3(r * cosf(a0), 0, r * sinf(a0)), b1 = base + simd_make_float3(r * cosf(a1), 0, r * sinf(a1)), up = simd_make_float3(0, height, 0);
        quad(m, b0, b0 + up, b1 + up, b1, col); tri(m, base + up, b1 + up, b0 + up, col);
    }
}
static Mesh scene(void) {
    Mesh m = {0}; simd_float3 stone = {0.62f, 0.58f, 0.52f}, wood = {0.50f, 0.34f, 0.20f}, iron = {0.20f, 0.20f, 0.22f}, cloth = {0.30f, 0.34f, 0.55f}, skin = {0.75f, 0.58f, 0.48f};
    quad(&m, simd_make_float3(-3000, 0, -3000), simd_make_float3(-3000, 0, 3000), simd_make_float3(3000, 0, 3000), simd_make_float3(3000, 0, -3000), stone);
    box(&m, simd_make_float3(0, 0, 0), 46, 46, 26, 0, stone); column(&m, simd_make_float3(0, 26, 0), 27, 380, 20, stone); box(&m, simd_make_float3(0, 406, 0), 44, 44, 30, 0, stone);   // pillar
    box(&m, simd_make_float3(190, 0, 70), 45, 45, 90, 0.35f, wood); box(&m, simd_make_float3(196, 90, 66), 26, 26, 52, -0.2f, wood); box(&m, simd_make_float3(292, 0, 10), 32, 32, 64, -0.25f, wood);   // crates
    for (int i = 0; i <= 4; i++) box(&m, simd_make_float3(-420 + 95.0f * i, 0, 190), 4, 4, 100, 0, iron);                                    // railing posts
    box(&m, simd_make_float3(-230, 96, 190), 194, 3.5f, 6, 0, iron); box(&m, simd_make_float3(-230, 50, 190), 194, 1.5f, 3, 0, iron);        // rails
    column(&m, simd_make_float3(-150, 0, -90), 4.5f, 520, 10, iron); box(&m, simd_make_float3(-150, 520, -90), 16, 16, 24, 0, iron);         // lamp post
    simd_float3 f = {70, 0, 250};                                                                                                             // a figure: boots, legs, coat, head
    box(&m, f + simd_make_float3(-9, 0, 2), 5.5f, 13, 9, 0.1f, iron); box(&m, f + simd_make_float3(9, 0, -2), 5.5f, 13, 9, -0.1f, iron);
    box(&m, f + simd_make_float3(-9, 9, -4), 5, 6, 76, 0, cloth); box(&m, f + simd_make_float3(9, 9, -8), 5, 6, 76, 0, cloth);
    box(&m, f + simd_make_float3(0, 85, -6), 19, 11, 62, 0, cloth); box(&m, f + simd_make_float3(0, 150, -6), 9, 10, 22, 0, skin);
    // a ramp the sun grazes: its top face leans away from the light
    simd_float3 r0 = {330, 0, -330}, r1 = {560, 0, -330}, r2 = {560, 0, -90}, r3 = {330, 0, -90}; simd_float3 lift = {0, 150, 0};
    quad(&m, r0, r3 + lift, r2 + lift, r1, stone); quad(&m, r3, r2, r2 + lift, r3 + lift, stone); tri(&m, r0, r3, r3 + lift, stone); tri(&m, r1, r2 + lift, r2, stone);
    return m;
}
static simd_float4x4 look_at(simd_float3 eye, simd_float3 at, simd_float3 up) {
    simd_float3 z = simd_normalize(eye - at), x = simd_normalize(simd_cross(up, z)), y = simd_cross(z, x);
    return (simd_float4x4){{ {x.x, y.x, z.x, 0}, {x.y, y.y, z.y, 0}, {x.z, y.z, z.z, 0}, {-simd_dot(x, eye), -simd_dot(y, eye), -simd_dot(z, eye), 1} }};
}
static simd_float4x4 persp(float fovy, float aspect, float n, float f) {
    float ys = 1.0f / tanf(fovy * 0.5f), xs = ys / aspect, zs = f / (n - f);
    return (simd_float4x4){{ {xs, 0, 0, 0}, {0, ys, 0, 0}, {0, 0, zs, -1}, {0, 0, zs * n, 0} }};
}
static int write_png(id<MTLTexture> t, NSString *path) {
    NSUInteger w = t.width, h = t.height; NSMutableData *d = [NSMutableData dataWithLength:w * h * 4];
    [t getBytes:d.mutableBytes bytesPerRow:w * 4 fromRegion:MTLRegionMake2D(0, 0, w, h) mipmapLevel:0];
    CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGDataProviderRef dp = CGDataProviderCreateWithCFData((__bridge CFDataRef)d);
    CGImageRef img = CGImageCreate(w, h, 8, 32, w * 4, cs, (CGBitmapInfo)kCGImageAlphaNoneSkipLast, dp, NULL, false, kCGRenderingIntentDefault);
    CGImageDestinationRef dst = CGImageDestinationCreateWithURL((__bridge CFURLRef)[NSURL fileURLWithPath:path], CFSTR("public.png"), 1, NULL);
    if (!dst) return 0;
    CGImageDestinationAddImage(dst, img, NULL); int ok = CGImageDestinationFinalize(dst);
    CFRelease(dst); CGImageRelease(img); CGDataProviderRelease(dp); CGColorSpaceRelease(cs); return ok;
}
static int cmp_d(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return x < y ? -1 : x > y; }
static double median(double *v, int n) { qsort(v, n, sizeof(double), cmp_d); return n ? v[n / 2] : 0.0; }
static simd_float3 vec3(NSString *s, simd_float3 dflt) { NSArray *p = [s componentsSeparatedByString:@","]; return p.count == 3 ? simd_make_float3([p[0] floatValue], [p[1] floatValue], [p[2] floatValue]) : dflt; }

int main(int argc, const char **argv) { @autoreleasepool {
    if (argc < 3) { fprintf(stderr, "usage: pcss_preview <env_pcss.metal> <out prefix> [key=value ...]\n"); return 2; }
    NSString *module = [NSString stringWithContentsOfFile:@(argv[1]) encoding:NSUTF8StringEncoding error:nil];
    if (!module) { fprintf(stderr, "cannot read %s\n", argv[1]); return 2; }
    NSMutableDictionary *a = [@{@"w": @"3840", @"h": @"2160", @"map": @"4096", @"extent": @"1100", @"half": @"1", @"view": @"lit", @"sun_el": @"30", @"sun_az": @"215",
                                @"caster_bias": @"2.8", @"eye": @"330,235,640", @"at": @"-10,70,60", @"fov": @"40", @"bench": @"0"} mutableCopy];
    NSMutableString *defs = [NSMutableString string];
    for (int i = 3; i < argc; i++) {
        NSString *s = @(argv[i]); NSRange e = [s rangeOfString:@"="]; if (e.location == NSNotFound) continue;
        NSString *k = [s substringToIndex:e.location], *v = [s substringFromIndex:e.location + 1];
        if ([k hasPrefix:@"D:"]) [defs appendFormat:@"#define %@ %@\n", [k substringFromIndex:2], v]; else a[k] = v;
    }
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice(); id<MTLCommandQueue> q = [dev newCommandQueue]; NSError *err = nil;
    NSString *src[2] = { [NSString stringWithFormat:@"%s%s%s%s", k_head, k_common, k_stock, k_light],
                         [NSString stringWithFormat:@"%s%@%@%s%s%s", k_head, defs, module, k_common, k_pcss, k_light] };
    id<MTLLibrary> lib[2];
    for (int i = 0; i < 2; i++) { lib[i] = [dev newLibraryWithSource:src[i] options:nil error:&err]; if (!lib[i]) { fprintf(stderr, "%s shaders: %s\n", i ? "pcss" : "stock", err.localizedDescription.UTF8String); return 1; } }
    Mesh mesh = scene(); NSUInteger nv = mesh.n / 9;
    id<MTLBuffer> vb = [dev newBufferWithBytes:mesh.v length:mesh.n * sizeof(float) options:MTLResourceStorageModeShared];
    int map = [a[@"map"] intValue], half = [a[@"half"] intValue], bench = [a[@"bench"] intValue]; float extent = [a[@"extent"] floatValue];
    float el = [a[@"sun_el"] floatValue] * (float)M_PI / 180.0f, az = [a[@"sun_az"] floatValue] * (float)M_PI / 180.0f;
    simd_float3 sun = simd_make_float3(cosf(el) * cosf(az), sinf(el), cosf(el) * sinf(az)), centre = simd_make_float3(20, 0, 60);
    float range = extent * 2.0f;
    simd_float4x4 lv = look_at(centre + sun * (range * 0.5f), centre, simd_make_float3(0, 1, 0));
    simd_float4x4 lb = (simd_float4x4){{ {1.0f / extent, 0, 0, 0}, {0, -1.0f / extent, 0, 0}, {0, 0, -1.0f / range, 0}, {0.5f, 0.5f, 0, 1} }};
    id<MTLDepthStencilState> ds_less, ds_off;
    { MTLDepthStencilDescriptor *d = [MTLDepthStencilDescriptor new]; d.depthCompareFunction = MTLCompareFunctionLess; d.depthWriteEnabled = YES; ds_less = [dev newDepthStencilStateWithDescriptor:d];
      d.depthCompareFunction = MTLCompareFunctionAlways; d.depthWriteEnabled = NO; ds_off = [dev newDepthStencilStateWithDescriptor:d]; }
    id<MTLTexture> (^tex)(MTLPixelFormat, int, int) = ^(MTLPixelFormat f, int w, int h) {
        MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:f width:w height:h mipmapped:NO];
        d.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead; d.storageMode = MTLStorageModeShared; return [dev newTextureWithDescriptor:d]; };
    id<MTLRenderPipelineState> (^pipe)(id<MTLLibrary>, NSString *, NSString *, MTLPixelFormat, MTLPixelFormat, MTLPixelFormat) =
        ^(id<MTLLibrary> l, NSString *vs, NSString *fs, MTLPixelFormat c0, MTLPixelFormat c1, MTLPixelFormat dz) {
        MTLRenderPipelineDescriptor *d = [MTLRenderPipelineDescriptor new]; d.vertexFunction = [l newFunctionWithName:vs]; d.fragmentFunction = [l newFunctionWithName:fs];
        d.colorAttachments[0].pixelFormat = c0; if (c1 != MTLPixelFormatInvalid) d.colorAttachments[1].pixelFormat = c1; d.depthAttachmentPixelFormat = dz;
        NSError *e = nil; id<MTLRenderPipelineState> p = [dev newRenderPipelineStateWithDescriptor:d error:&e];
        if (!p) { fprintf(stderr, "pipeline %s: %s\n", fs.UTF8String, e.localizedDescription.UTF8String); exit(1); } return p; };
    id<MTLRenderPipelineState> p_shadow = pipe(lib[0], @"vs_shadow", @"fs_shadow", MTLPixelFormatR32Float, MTLPixelFormatInvalid, MTLPixelFormatDepth32Float);
    id<MTLRenderPipelineState> p_scene = pipe(lib[0], @"vs_scene", @"fs_scene", MTLPixelFormatRGBA8Unorm, MTLPixelFormatRGBA16Float, MTLPixelFormatDepth32Float);
    NSMutableArray<id<MTLRenderPipelineState>> *p_resolve = [NSMutableArray array], *p_light = [NSMutableArray array];
    for (int i = 0; i < 2; i++) { p_resolve[i] = pipe(lib[i], @"vs_full", @"fs_resolve", MTLPixelFormatR8Unorm, MTLPixelFormatInvalid, MTLPixelFormatInvalid);
                                  p_light[i] = pipe(lib[i], @"vs_full", @"fs_light", MTLPixelFormatRGBA8Unorm, MTLPixelFormatInvalid, MTLPixelFormatInvalid); }
    id<MTLTexture> t_map = tex(MTLPixelFormatR32Float, map, map), t_mapz = tex(MTLPixelFormatDepth32Float, map, map);
    const char *names[2] = {"stock", "pcss"};
    int sizes[3][2] = {{2560, 1440}, {3200, 1800}, {3840, 2160}}; int nsize = bench ? 3 : 1;
    if (!bench) { sizes[0][0] = [a[@"w"] intValue]; sizes[0][1] = [a[@"h"] intValue]; }
    if (bench) printf("GPU ms a pass (batches of %d), shadow map %d, resolve at %s size\n%-10s %-6s %9s %9s %9s\n", bench, map, half ? "half" : "full", "size", "side", "resolve", "light", "sum");
    for (int si = 0; si < nsize; si++) {
        int w = sizes[si][0], h = sizes[si][1], rw = half ? w / 2 : w, rh = half ? h / 2 : h;
        id<MTLTexture> t_alb = tex(MTLPixelFormatRGBA8Unorm, w, h), t_nrm = tex(MTLPixelFormatRGBA16Float, w, h), t_z = tex(MTLPixelFormatDepth32Float, w, h);
        id<MTLTexture> t_buf = tex(MTLPixelFormatR8Unorm, rw, rh), t_out = tex(MTLPixelFormatRGBA8Unorm, w, h);
        U u; simd_float4x4 proj = persp([a[@"fov"] floatValue] * (float)M_PI / 180.0f, (float)w / h, 25.0f, 150000.0f);
        u.vp = simd_mul(proj, look_at(vec3(a[@"eye"], simd_make_float3(330, 235, 640)), vec3(a[@"at"], simd_make_float3(-10, 70, 60)), simd_make_float3(0, 1, 0)));
        u.inv_vp = simd_inverse(u.vp); u.w2s = simd_mul(lb, lv);
        u.rect0 = u.rect1 = simd_make_float4(1, 1, 0, 0); u.split = simd_make_float4(0, 0, 0, -1); u.fade = simd_make_float4(0, 0, 0, 1);
        u.sc = simd_make_float4(1.0f / map, 1.0f / map, map, map); u.sc2 = simd_make_float4(-1.5f / map, -1.5f / map, 2.0f / map, 2.0f / map);   // the game's scSM / scSM2
        u.sun = simd_make_float4(sun.x, sun.y, sun.z, 0);
        u.misc = simd_make_float4([a[@"caster_bias"] floatValue] / range, 0.5f * u.inv_vp.columns[2].w, 0.5f * u.inv_vp.columns[2].w + u.inv_vp.columns[3].w, [a[@"view"] isEqualToString:@"lit"] ? 0.0f : 1.0f);
        u.size = simd_make_float4(rw, rh, half ? 2.0f : 1.0f, half ? 2.0f : 1.0f);
        id<MTLBuffer> ub = [dev newBufferWithBytes:&u length:sizeof(u) options:MTLResourceStorageModeShared];
        id<MTLCommandBuffer> cb = [q commandBuffer];
        { MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor new];                                                                                 // 1. casters
          rp.colorAttachments[0].texture = t_map; rp.colorAttachments[0].loadAction = MTLLoadActionClear; rp.colorAttachments[0].clearColor = MTLClearColorMake(1, 1, 1, 1); rp.colorAttachments[0].storeAction = MTLStoreActionStore;
          rp.depthAttachment.texture = t_mapz; rp.depthAttachment.loadAction = MTLLoadActionClear; rp.depthAttachment.clearDepth = 1.0; rp.depthAttachment.storeAction = MTLStoreActionDontCare;
          id<MTLRenderCommandEncoder> e = [cb renderCommandEncoderWithDescriptor:rp]; [e setRenderPipelineState:p_shadow]; [e setDepthStencilState:ds_less]; [e setCullMode:MTLCullModeNone];
          [e setScissorRect:(MTLScissorRect){1, 1, map - 2, map - 2}]; [e setVertexBuffer:ub offset:0 atIndex:0]; [e setVertexBuffer:vb offset:0 atIndex:1]; [e setFragmentBuffer:ub offset:0 atIndex:0];
          [e drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:6 vertexCount:nv - 6]; [e endEncoding]; }                                              // the ground casts nothing
        { MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor new];                                                                                 // 2. scene
          rp.colorAttachments[0].texture = t_alb; rp.colorAttachments[1].texture = t_nrm; rp.depthAttachment.texture = t_z;
          rp.colorAttachments[0].loadAction = rp.colorAttachments[1].loadAction = rp.depthAttachment.loadAction = MTLLoadActionClear; rp.depthAttachment.clearDepth = 1.0;
          rp.colorAttachments[0].storeAction = rp.colorAttachments[1].storeAction = rp.depthAttachment.storeAction = MTLStoreActionStore;
          id<MTLRenderCommandEncoder> e = [cb renderCommandEncoderWithDescriptor:rp]; [e setRenderPipelineState:p_scene]; [e setDepthStencilState:ds_less]; [e setCullMode:MTLCullModeNone];
          [e setVertexBuffer:ub offset:0 atIndex:0]; [e setVertexBuffer:vb offset:0 atIndex:1]; [e drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:nv]; [e endEncoding]; }
        [cb commit]; [cb waitUntilCompleted];
        void (^resolve)(id<MTLCommandBuffer>, int) = ^(id<MTLCommandBuffer> c, int side) {                                                            // 3. resolve
            MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor new]; rp.colorAttachments[0].texture = t_buf; rp.colorAttachments[0].loadAction = MTLLoadActionDontCare; rp.colorAttachments[0].storeAction = MTLStoreActionStore;
            id<MTLRenderCommandEncoder> e = [c renderCommandEncoderWithDescriptor:rp]; [e setRenderPipelineState:p_resolve[side]]; [e setFragmentBuffer:ub offset:0 atIndex:0];
            [e setFragmentTexture:t_z atIndex:0]; [e setFragmentTexture:t_map atIndex:1]; [e drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3]; [e endEncoding]; };
        void (^light)(id<MTLCommandBuffer>, int) = ^(id<MTLCommandBuffer> c, int side) {                                                              // 4. lighting
            MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor new]; rp.colorAttachments[0].texture = t_out; rp.colorAttachments[0].loadAction = MTLLoadActionDontCare; rp.colorAttachments[0].storeAction = MTLStoreActionStore;
            id<MTLRenderCommandEncoder> e = [c renderCommandEncoderWithDescriptor:rp]; [e setRenderPipelineState:p_light[side]]; [e setFragmentBuffer:ub offset:0 atIndex:0];
            [e setFragmentTexture:t_z atIndex:0]; [e setFragmentTexture:t_alb atIndex:1]; [e setFragmentTexture:t_nrm atIndex:2]; [e setFragmentTexture:t_buf atIndex:3];
            [e drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3]; [e endEncoding]; };
        for (int side = 0; side < 2; side++) {
            if (!bench) {
                id<MTLCommandBuffer> c = [q commandBuffer]; resolve(c, side); light(c, side); [c commit]; [c waitUntilCompleted];
                NSString *path = [NSString stringWithFormat:@"%s_%s.png", argv[2], names[side]];
                if (!write_png(t_out, path)) { fprintf(stderr, "cannot write %s\n", path.UTF8String); return 1; }
                printf("%s\n", path.UTF8String); continue;
            }
            // One pass a command buffer, queued back to back: the GPU runs them in order with no gap, so the time from the first one's start to the last
            // one's end over the count is one pass (a single buffer's own start-to-end overlaps its neighbours'). Five batches, the median batch.
            double tr[5], tl[5];
            for (int pass = 0; pass < 2; pass++) for (int rep = 0; rep < 5; rep++) {
                NSMutableArray *cbs = [NSMutableArray array];
                for (int i = 0; i < bench + 8; i++) { id<MTLCommandBuffer> c = [q commandBuffer]; if (pass == 0) resolve(c, side); else light(c, side); [c commit]; [cbs addObject:c]; }
                [cbs.lastObject waitUntilCompleted];
                id<MTLCommandBuffer> first = cbs[8], last = cbs.lastObject;
                (pass == 0 ? tr : tl)[rep] = (last.GPUEndTime - first.GPUStartTime) * 1000.0 / bench;
            }
            double mr = median(tr, 5), ml = median(tl, 5); char sz[32]; snprintf(sz, sizeof sz, "%dx%d", w, h);
            printf("%-10s %-6s %9.3f %9.3f %9.3f\n", sz, names[side], mr, ml, mr + ml);
        }
    }
    return 0;
} }
