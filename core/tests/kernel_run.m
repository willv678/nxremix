// kernel_run <file.metal> <kernel> <out.f32> <out w> <out h> <in w> <in h> [tex=<w>x<h>:<rgba32f file>] ... [buf=<file>] ...
// Runs one kernel of core/passes as nxnative's steps do: output in texture 0, inputs from texture 1, nst_params in buffer 0, number blocks from buffer 1. Intermediate pictures are rgba16f there, so they are here.
#import <Metal/Metal.h>
#import <Foundation/Foundation.h>
#include <string.h>
static id<MTLDevice> dev;
static id<MTLTexture> tex(MTLPixelFormat f, int w, int h) { MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:f width:w height:h mipmapped:NO]; d.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite; d.storageMode = MTLStorageModeShared; return [dev newTextureWithDescriptor:d]; }
int main(int c, char **v) { @autoreleasepool {
    if (c < 8 || !(dev = MTLCreateSystemDefaultDevice())) { fprintf(stderr, "no Metal device, or too few arguments\n"); return 2; }
    NSError *e = nil; NSString *src = [NSString stringWithContentsOfFile:@(v[1]) encoding:NSUTF8StringEncoding error:&e]; id<MTLLibrary> lib = src ? [dev newLibraryWithSource:src options:nil error:&e] : nil;
    id<MTLFunction> f = [lib newFunctionWithName:@(v[2])]; id<MTLComputePipelineState> ps = f ? [dev newComputePipelineStateWithFunction:f error:&e] : nil; if (!ps) { fprintf(stderr, "%s\n", e.description.UTF8String ?: "no such kernel"); return 1; }
    int W = atoi(v[4]), H = atoi(v[5]), iw = atoi(v[6]), ih = atoi(v[7]); id<MTLTexture> out = tex(MTLPixelFormatRGBA16Float, W, H); id<MTLCommandBuffer> cb = [[dev newCommandQueue] commandBuffer]; id<MTLComputeCommandEncoder> ce = [cb computeCommandEncoder];
    [ce setComputePipelineState:ps]; [ce setTexture:out atIndex:0]; float p[12] = {W, H, 1.0f / W, 1.0f / H, iw, ih, 1.0f / iw, 1.0f / ih}; [ce setBytes:p length:sizeof p atIndex:0];
    int t = 1, b = 1;
    for (int i = 8; i < c; i++) {
        int w, h, n = 0;
        if (sscanf(v[i], "tex=%dx%d:%n", &w, &h, &n) == 2 && n) { NSData *d = [NSData dataWithContentsOfFile:@(v[i] + n)]; if (d.length < (NSUInteger)w * h * 16) return 3; id<MTLTexture> x = tex(MTLPixelFormatRGBA32Float, w, h); [x replaceRegion:MTLRegionMake2D(0, 0, w, h) mipmapLevel:0 withBytes:d.bytes bytesPerRow:w * 16]; [ce setTexture:x atIndex:t++]; }
        else if (!strncmp(v[i], "buf=", 4)) { NSData *d = [NSData dataWithContentsOfFile:@(v[i] + 4)]; if (!d.length) return 3; [ce setBuffer:[dev newBufferWithBytes:d.bytes length:d.length options:0] offset:0 atIndex:b++]; }
    }
    [ce dispatchThreadgroups:MTLSizeMake((W + 7) / 8, (H + 7) / 8, 1) threadsPerThreadgroup:MTLSizeMake(8, 8, 1)]; [ce endEncoding]; [cb commit]; [cb waitUntilCompleted]; if (cb.error) { fprintf(stderr, "%s\n", cb.error.description.UTF8String); return 1; }
    NSMutableData *half = [NSMutableData dataWithLength:(NSUInteger)W * H * 8], *full = [NSMutableData dataWithLength:(NSUInteger)W * H * 16]; [out getBytes:half.mutableBytes bytesPerRow:W * 8 fromRegion:MTLRegionMake2D(0, 0, W, H) mipmapLevel:0];
    const __fp16 *s = half.bytes; float *o = full.mutableBytes; for (int i = 0; i < W * H * 4; i++) o[i] = s[i];
    return [full writeToFile:@(v[3]) atomically:NO] ? 0 : 4;
} }
