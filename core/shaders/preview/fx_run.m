// Runs one fragment function over a small frame of made-up inputs and writes what it returned as raw floats, so a module of core/shaders can be tested as the
// GPU computes it (quad_shuffle, sampling, the compiler's own maths), with no game and no host. core/tests/test_ssgi_bounce.py and test_temporal_reproject.py build it
// into a temporary folder and compare its output with their Python references.
//
//   clang -O1 -fobjc-arc -o <scratch>/fx_run core/shaders/preview/fx_run.m -framework Metal -framework Foundation
//   <scratch>/fx_run <shader.metal> <w> <h> <out.f32> [tex<slot>=<format>:<w>x<h>:<file>]... [buf<slot>=<file>]...
//
// <shader.metal>: Metal source with `fragment float4 fx_main(fx_v in [[stage_in]], ...)`. This program puts the line `struct fx_v { float4 pos [[position]]; float2 uv; };`
//   and a full-screen vertex function around it; uv is 0..1 with its origin top-left, as the composite's scene coordinate. Texture and buffer arguments take the slots below.
// tex<slot>: a texture in fragment texture slot <slot>. <format> rgba32f (4 floats a texel) or depth32f (1 float a texel); <file> holds the texels row by row from the top.
// buf<slot>: a file's bytes in fragment buffer slot <slot>.
// <out.f32>: w * h * 4 floats, row by row from the top (the target is RGBA32Float, so nothing is rounded).
// Exit status: 0 done, 2 the source did not compile (the compiler's text on stderr), 3 no Metal device (a machine with no GPU: the tests skip), 1 anything else.
// The inputs are whatever the caller makes up. Nothing of a game is read here; if a caller passes a game's frame, its output belongs outside the repository.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>

static NSString *const HEAD = @"#include <metal_stdlib>\nusing namespace metal;\nstruct fx_v { float4 pos [[position]]; float2 uv; };\n"
    "vertex fx_v fx_vert(uint vid [[vertex_id]]) { fx_v o; float2 p = float2(vid == 1 ? 3.0 : -1.0, vid == 2 ? -3.0 : 1.0); o.pos = float4(p, 0.0, 1.0); o.uv = float2(0.5 + 0.5 * p.x, 0.5 - 0.5 * p.y); return o; }\n"
    "#line 1\n";

static int fail(NSString *s) { fprintf(stderr, "fx_run: %s\n", s.UTF8String); return 1; }

int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc < 5) return fail(@"usage: fx_run <shader.metal> <w> <h> <out.f32> [tex<slot>=<format>:<w>x<h>:<file>]... [buf<slot>=<file>]...");
        id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
        if (!dev) { fail(@"no Metal device"); return 3; }
        NSError *e = nil;
        NSString *src = [NSString stringWithContentsOfFile:@(argv[1]) encoding:NSUTF8StringEncoding error:&e];
        if (!src) return fail([NSString stringWithFormat:@"cannot read %s", argv[1]]);
        id<MTLLibrary> lib = [dev newLibraryWithSource:[HEAD stringByAppendingString:src] options:[MTLCompileOptions new] error:&e];
        if (!lib) { fail(e.localizedDescription ?: @"the source did not compile"); return 2; }
        NSUInteger w = (NSUInteger)atoi(argv[2]), h = (NSUInteger)atoi(argv[3]);
        if (!w || !h || w > 4096 || h > 4096) return fail(@"the frame is 1 to 4096 pixels a side");
        MTLRenderPipelineDescriptor *pd = [MTLRenderPipelineDescriptor new];
        pd.vertexFunction = [lib newFunctionWithName:@"fx_vert"]; pd.fragmentFunction = [lib newFunctionWithName:@"fx_main"];
        if (!pd.fragmentFunction) return fail(@"the source has no fragment function fx_main");
        pd.colorAttachments[0].pixelFormat = MTLPixelFormatRGBA32Float;
        id<MTLRenderPipelineState> ps = [dev newRenderPipelineStateWithDescriptor:pd error:&e];
        if (!ps) return fail(e.localizedDescription ?: @"no pipeline");
        MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA32Float width:w height:h mipmapped:NO];
        td.usage = MTLTextureUsageRenderTarget; td.storageMode = MTLStorageModeShared;
        id<MTLTexture> target = [dev newTextureWithDescriptor:td];
        NSMutableDictionary<NSNumber *, id<MTLTexture>> *tex = [NSMutableDictionary dictionary];
        NSMutableDictionary<NSNumber *, id<MTLBuffer>> *buf = [NSMutableDictionary dictionary];
        for (int i = 5; i < argc; i++) {
            NSString *a = @(argv[i]); NSRange eq = [a rangeOfString:@"="];
            if (eq.location == NSNotFound) return fail([NSString stringWithFormat:@"%@: not <name>=<value>", a]);
            NSString *name = [a substringToIndex:eq.location], *val = [a substringFromIndex:eq.location + 1];
            if ([name hasPrefix:@"buf"]) {
                NSData *d = [NSData dataWithContentsOfFile:val];
                if (!d.length) return fail([NSString stringWithFormat:@"cannot read %@", val]);
                buf[@([name substringFromIndex:3].intValue)] = [dev newBufferWithBytes:d.bytes length:d.length options:MTLResourceStorageModeShared];
            } else if ([name hasPrefix:@"tex"]) {
                NSArray<NSString *> *f = [val componentsSeparatedByString:@":"];
                if (f.count < 3) return fail([NSString stringWithFormat:@"%@: not <format>:<w>x<h>:<file>", a]);
                NSArray<NSString *> *sz = [f[1] componentsSeparatedByString:@"x"];
                NSUInteger tw = (NSUInteger)sz[0].intValue, th = sz.count > 1 ? (NSUInteger)sz[1].intValue : 0;
                int depth = [f[0] isEqualToString:@"depth32f"];
                if (!depth && ![f[0] isEqualToString:@"rgba32f"]) return fail([NSString stringWithFormat:@"%@: the format is rgba32f or depth32f", a]);
                NSString *path = [[f subarrayWithRange:NSMakeRange(2, f.count - 2)] componentsJoinedByString:@":"];
                NSData *d = [NSData dataWithContentsOfFile:path]; NSUInteger row = tw * (depth ? 4 : 16);
                if (!tw || !th || d.length != row * th) return fail([NSString stringWithFormat:@"%@: %lu bytes, %lux%lu needs %lu", path, (unsigned long)d.length, (unsigned long)tw, (unsigned long)th, (unsigned long)(row * th)]);
                MTLTextureDescriptor *xd = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:depth ? MTLPixelFormatDepth32Float : MTLPixelFormatRGBA32Float width:tw height:th mipmapped:NO];
                xd.usage = MTLTextureUsageShaderRead; xd.storageMode = MTLStorageModeShared;
                id<MTLTexture> t = [dev newTextureWithDescriptor:xd];
                if (!t) return fail([NSString stringWithFormat:@"%@: the texture cannot be made", a]);
                [t replaceRegion:MTLRegionMake2D(0, 0, tw, th) mipmapLevel:0 withBytes:d.bytes bytesPerRow:row];
                tex[@([name substringFromIndex:3].intValue)] = t;
            } else return fail([NSString stringWithFormat:@"%@: tex<slot>= or buf<slot>=", a]);
        }
        MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
        rp.colorAttachments[0].texture = target; rp.colorAttachments[0].loadAction = MTLLoadActionClear; rp.colorAttachments[0].storeAction = MTLStoreActionStore;
        id<MTLCommandBuffer> cb = [[dev newCommandQueue] commandBuffer];
        id<MTLRenderCommandEncoder> en = [cb renderCommandEncoderWithDescriptor:rp];
        [en setRenderPipelineState:ps];
        for (NSNumber *k in tex) [en setFragmentTexture:tex[k] atIndex:k.unsignedIntegerValue];
        for (NSNumber *k in buf) [en setFragmentBuffer:buf[k] offset:0 atIndex:k.unsignedIntegerValue];
        [en drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
        [en endEncoding]; [cb commit]; [cb waitUntilCompleted];
        if (cb.error) return fail(cb.error.localizedDescription);
        NSMutableData *out = [NSMutableData dataWithLength:w * h * 16];
        [target getBytes:out.mutableBytes bytesPerRow:w * 16 fromRegion:MTLRegionMake2D(0, 0, w, h) mipmapLevel:0];
        if (![out writeToFile:@(argv[4]) atomically:YES]) return fail([NSString stringWithFormat:@"cannot write %s", argv[4]]);
    }
    return 0;
}
