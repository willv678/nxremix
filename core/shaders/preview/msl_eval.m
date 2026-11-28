// Runs a function of a core/shaders module on the GPU for a list of inputs, with no game and no host, so a test can check what the MSL itself computes.
//
//   clang -O1 -fobjc-arc -o <scratch>/msl_eval core/shaders/preview/msl_eval.m -framework Metal -framework Foundation
//   <scratch>/msl_eval <source.metal> <in.f32> <out.f32> <floats per case>
//
// source.metal: the module(s) followed by
//     static float4 nxr_eval(const device float *v, texture2d<float> depth, depth2d<float> depth2, texture2d<float> color)
// (v: one case's floats). The tool puts metal_stdlib ahead of it.
// in.f32: little-endian float32, cases back to back. out.f32: four float32 a case. One pixel a case, drawn into a float32 target, at most 16384 cases a run.
// depth and depth2 are the same 16 x 16 reversed-Z picture (R32Float and Depth32Float): 0.5 on the left half (x < 8), 0.05 on rows 0..7 of the right half and
// 0 (sky) on rows 8..15. color is 16 x 16 RGBA32Float: 0.1 grey on the left half, 4.0 white on the right.
#import <Metal/Metal.h>
#import <Foundation/Foundation.h>

static const char *k_head = "#include <metal_stdlib>\nusing namespace metal;\n";
static const char *k_fs =
    "struct V { float4 p [[position]]; };\n"
    "vertex V vs(uint id [[vertex_id]]) { V o; o.p = float4(float((id << 1) & 2) * 2.0 - 1.0, float(id & 2) * 2.0 - 1.0, 0.5, 1.0); return o; }\n"
    "fragment float4 fs(V in [[stage_in]], const device float *rows [[buffer(0)]], constant uint& k [[buffer(1)]], texture2d<float> d [[texture(0)]], depth2d<float> d2 [[texture(1)]], texture2d<float> c [[texture(2)]]) {\n"
    "    return nxr_eval(rows + uint(in.p.x) * k, d, d2, c); }\n";

int main(int argc, char **argv) { @autoreleasepool {
    if (argc < 5) { fprintf(stderr, "msl_eval <source.metal> <in.f32> <out.f32> <floats per case>\n"); return 2; }
    int k = atoi(argv[4]); if (k < 1) { fprintf(stderr, "floats per case must be 1 or more\n"); return 2; }
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice(); if (!dev) { fprintf(stderr, "no Metal device\n"); return 3; }
    NSError *e = nil;
    NSString *src = [NSString stringWithContentsOfFile:@(argv[1]) encoding:NSUTF8StringEncoding error:&e]; if (!src) { fprintf(stderr, "%s cannot be read\n", argv[1]); return 1; }
    NSData *in = [NSData dataWithContentsOfFile:@(argv[2])]; if (!in || in.length % (4 * (size_t)k)) { fprintf(stderr, "%s: not a whole number of cases\n", argv[2]); return 1; }
    int n = (int)(in.length / (4 * (size_t)k)); if (n < 1 || n > 16384) { fprintf(stderr, "1 to 16384 cases a run\n"); return 1; }
    id<MTLLibrary> lib = [dev newLibraryWithSource:[NSString stringWithFormat:@"%s%@\n%s", k_head, src, k_fs] options:nil error:&e];
    if (!lib) { fprintf(stderr, "the source does not compile: %s\n", e.localizedDescription.UTF8String); return 1; }
    MTLRenderPipelineDescriptor *pd = [MTLRenderPipelineDescriptor new];
    pd.vertexFunction = [lib newFunctionWithName:@"vs"]; pd.fragmentFunction = [lib newFunctionWithName:@"fs"]; pd.colorAttachments[0].pixelFormat = MTLPixelFormatRGBA32Float;
    id<MTLRenderPipelineState> ps = [dev newRenderPipelineStateWithDescriptor:pd error:&e]; if (!ps) { fprintf(stderr, "pipeline: %s\n", e.localizedDescription.UTF8String); return 1; }
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA32Float width:(NSUInteger)n height:1 mipmapped:NO];
    td.usage = MTLTextureUsageRenderTarget; td.storageMode = MTLStorageModeShared;
    id<MTLTexture> ct = [dev newTextureWithDescriptor:td];
    float dz[256], col[1024];
    for (int y = 0; y < 16; y++) for (int x = 0; x < 16; x++) { dz[y * 16 + x] = x < 8 ? 0.5f : (y < 8 ? 0.05f : 0.0f); for (int c = 0; c < 4; c++) col[(y * 16 + x) * 4 + c] = c == 3 ? 1.0f : (x < 8 ? 0.1f : 4.0f); }
    MTLTextureDescriptor *dd = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatR32Float width:16 height:16 mipmapped:NO]; dd.storageMode = MTLStorageModeShared;
    id<MTLTexture> dt = [dev newTextureWithDescriptor:dd]; [dt replaceRegion:MTLRegionMake2D(0, 0, 16, 16) mipmapLevel:0 withBytes:dz bytesPerRow:64];
    MTLTextureDescriptor *d2 = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatDepth32Float width:16 height:16 mipmapped:NO]; d2.storageMode = MTLStorageModePrivate; d2.usage = MTLTextureUsageShaderRead;
    id<MTLTexture> dt2 = [dev newTextureWithDescriptor:d2];
    id<MTLBuffer> stage = [dev newBufferWithBytes:dz length:sizeof dz options:MTLResourceStorageModeShared];
    MTLTextureDescriptor *cd = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA32Float width:16 height:16 mipmapped:NO]; cd.storageMode = MTLStorageModeShared;
    id<MTLTexture> cx = [dev newTextureWithDescriptor:cd]; [cx replaceRegion:MTLRegionMake2D(0, 0, 16, 16) mipmapLevel:0 withBytes:col bytesPerRow:256];
    id<MTLBuffer> rows = [dev newBufferWithBytes:in.bytes length:in.length options:MTLResourceStorageModeShared];
    uint32_t ku = (uint32_t)k;
    id<MTLCommandBuffer> cb = [[dev newCommandQueue] commandBuffer];
    id<MTLBlitCommandEncoder> bl = [cb blitCommandEncoder];
    [bl copyFromBuffer:stage sourceOffset:0 sourceBytesPerRow:64 sourceBytesPerImage:1024 sourceSize:MTLSizeMake(16, 16, 1) toTexture:dt2 destinationSlice:0 destinationLevel:0 destinationOrigin:MTLOriginMake(0, 0, 0)];
    [bl endEncoding];
    MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor new];
    rp.colorAttachments[0].texture = ct; rp.colorAttachments[0].loadAction = MTLLoadActionDontCare; rp.colorAttachments[0].storeAction = MTLStoreActionStore;
    id<MTLRenderCommandEncoder> en = [cb renderCommandEncoderWithDescriptor:rp];
    [en setRenderPipelineState:ps]; [en setFragmentBuffer:rows offset:0 atIndex:0]; [en setFragmentBytes:&ku length:4 atIndex:1];
    [en setFragmentTexture:dt atIndex:0]; [en setFragmentTexture:dt2 atIndex:1]; [en setFragmentTexture:cx atIndex:2];
    [en drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3]; [en endEncoding];
    [cb commit]; [cb waitUntilCompleted];
    if (cb.status != MTLCommandBufferStatusCompleted) { fprintf(stderr, "the draw failed: %s\n", cb.error.localizedDescription.UTF8String); return 1; }
    float *px = malloc((size_t)n * 16); [ct getBytes:px bytesPerRow:(NSUInteger)n * 16 fromRegion:MTLRegionMake2D(0, 0, (NSUInteger)n, 1) mipmapLevel:0];
    FILE *fo = fopen(argv[3], "wb"); int ok = fo && fwrite(px, 16, (size_t)n, fo) == (size_t)n; if (fo) fclose(fo); free(px);
    if (!ok) { fprintf(stderr, "%s cannot be written\n", argv[3]); return 1; }
    return 0;
} }
