// xcrun.m: the few things a game's setup asks of Xcode, done by macOS itself, so that a player needs no Xcode.
//
// nxnative and the tools here call `xcrun -sdk macosx metal …` and `xcrun -sdk macosx metallib …`. macOS has the same Metal compiler inside (Metal.framework compiles source for any app), and a
// library it compiled can be written to a file. This program answers under the name `xcrun`, `metal` or `metallib`, in a folder that is put first in PATH when Xcode is not there (setup_mac.py).
//   metal [flags] file.metal -o out.air      compile. The .air is a whole library here, which `metallib` takes as it is
//   metallib a.air [b.air …] -o out          one: copied; several: put together into one library
//   xcrun -f <tool> | --show-sdk-path | --show-sdk-version | --show-sdk-build-version
// Checked against Xcode 27.2's compiler on 51 of Tears of the Kingdom's shaders: the same instructions in the same order in every one.
// The files have the layout Xcode's have: what macOS adds behind the code (reflection) is left out, because nxnative's dmsh_side.py cuts libraries and wants the code to be last.
#import <Metal/Metal.h>
#import <mach-o/dyld.h>
#import <sys/sysctl.h>

@interface MTLCompileOptions (Arguments)
@property(copy) NSString *additionalCompilerArguments;   // not in Apple's headers; asked for before it is used
@end

static int fail(NSString *s) { fprintf(stderr, "%s\n", s.UTF8String); return 1; }
static NSString *sys(const char *k) { char b[64] = ""; size_t n = sizeof b - 1; sysctlbyname(k, b, &n, NULL, 0); return @(b); }
static uint64_t u64(const uint8_t *p) { uint64_t v; memcpy(&v, p, 8); return v; }
static uint32_t u32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }
static uint16_t u16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }

// Metal libraries (MTLB) put together: the function lists one after another, each function's three offsets moved by what stands before its library's part. One library: only what stands behind its code goes
static NSData *join(NSArray<NSData *> *libs, NSString **why) {
    NSMutableData *list = [NSMutableData new], *part[3] = {[NSMutableData new], [NSMutableData new], [NSMutableData new]}; uint32_t count = 0;
    for (NSData *lib in libs) {
        const uint8_t *b = lib.bytes; size_t n = lib.length;
        if (n < 0x58 || memcmp(b, "MTLB", 4)) { *why = @"not a Metal library"; return nil; }
        uint64_t s[8]; for (int i = 0; i < 8; i++) s[i] = u64(b + 0x18 + 8 * i);
        for (int i = 2; i < 8; i += 2) if (s[i] > n || s[i + 1] > n - s[i]) { *why = @"a damaged Metal library"; return nil; }
        uint32_t fns = u32(b + s[0]); size_t p = s[0] + 4;
        for (uint32_t f = 0; f < fns; f++) {
            if (p + 4 > n || u32(b + p) < 4 || u32(b + p) > n - p) { *why = @"a damaged function list"; return nil; }
            size_t end = p + u32(b + p), q = p + 4; NSMutableData *e = [NSMutableData new];
            while (q + 6 <= end && memcmp(b + q, "ENDT", 4)) {
                uint16_t len = u16(b + q + 4); if (q + 6 + len > end) { *why = @"a damaged function"; return nil; }
                if (!memcmp(b + q, "OFFT", 4) && len == 24) {
                    [e appendBytes:b + q length:6];
                    for (int i = 0; i < 3; i++) { uint64_t v = u64(b + q + 6 + 8 * i) + part[i].length; [e appendBytes:&v length:8]; }
                } else if (memcmp(b + q, "RFLT", 4)) [e appendBytes:b + q length:6 + len];   // RFLT points into the reflection, which is left out
                q += 6 + len;
            }
            [e appendBytes:"ENDT" length:4]; uint32_t size = (uint32_t)e.length + 4; [list appendBytes:&size length:4]; [list appendData:e]; p = end;
        }
        count += fns; for (int i = 0; i < 3; i++) [part[i] appendBytes:b + s[2 + 2 * i] length:s[3 + 2 * i]];
    }
    const uint8_t *first = libs[0].bytes; NSMutableData *out = [NSMutableData dataWithBytes:first length:0x58];
    uint64_t h[8] = {0x58, list.length, 0x58 + 4 + list.length + 4}; h[3] = part[0].length; h[4] = h[2] + h[3]; h[5] = part[1].length; h[6] = h[4] + h[5]; h[7] = part[2].length;
    uint64_t whole = h[6] + h[7]; [out replaceBytesInRange:NSMakeRange(0x10, 8) withBytes:&whole]; [out replaceBytesInRange:NSMakeRange(0x18, 64) withBytes:h];
    [out appendBytes:&count length:4]; [out appendData:list]; [out appendBytes:"ENDT" length:4]; for (int i = 0; i < 3; i++) [out appendData:part[i]];
    return out;
}

static id<MTLDevice> device(void) { id<MTLDevice> d = MTLCreateSystemDefaultDevice(); return d ?: MTLCopyAllDevices().firstObject; }

static NSData *serialized(id<MTLLibrary> l, NSString *tmp, NSError **e) {
    if (![l respondsToSelector:@selector(serializeToURL:error:)]) return nil;
    BOOL wrote = [(id<MTLDynamicLibrary>)l serializeToURL:[NSURL fileURLWithPath:tmp] error:e]; NSData *d = wrote ? [NSData dataWithContentsOfFile:tmp] : nil; unlink(tmp.fileSystemRepresentation);
    return d;
}

static NSString *version(void) {   // the compiler writes its name into every library: "Apple metal version 32023.925 (metalfe-32023.925.8)"
    id<MTLLibrary> l = [device() newLibraryWithSource:@"vertex float4 v() { return 0; }" options:nil error:NULL];
    NSData *d = l ? serialized(l, [NSTemporaryDirectory() stringByAppendingFormat:@"nxr-metal.%d", getpid()], NULL) : nil; if (!d) return nil;
    NSRange a = [d rangeOfData:[@"Apple metal version " dataUsingEncoding:NSUTF8StringEncoding] options:0 range:NSMakeRange(0, d.length)]; if (!a.length) return nil;
    NSRange z = [d rangeOfData:[NSData dataWithBytes:")" length:1] options:0 range:NSMakeRange(a.location, MIN(d.length - a.location, 120u))]; if (!z.length) return nil;
    return [[NSString alloc] initWithData:[d subdataWithRange:NSMakeRange(a.location, NSMaxRange(z) - a.location)] encoding:NSASCIIStringEncoding];
}
static int say_version(void) { NSString *v = version(); if (!v) return fail(@"this macOS does not write compiled shaders to a file: update macOS, or install Xcode"); printf("%s\n", v.UTF8String); return 0; }

static int metal(NSArray<NSString *> *a) {
    NSString *src = nil, *out = nil; NSMutableArray *extra = [NSMutableArray new]; NSMutableDictionary *macros = [NSMutableDictionary new];
    MTLCompileOptions *o = [MTLCompileOptions new]; BOOL werror = NO;
    for (NSUInteger i = 0; i < a.count; i++) {
        NSString *x = a[i], *next = i + 1 < a.count ? a[i + 1] : nil;
        if ([x isEqual:@"--version"]) return say_version();
        else if ([x isEqual:@"-o"]) { out = next; i++; }
        else if ([x isEqual:@"-x"]) { if (![next isEqual:@"metal"]) return fail([NSString stringWithFormat:@"%@: not done here", next]); i++; }   // metal-header: nxnative then compiles without a precompiled header
        else if ([x isEqual:@"-isysroot"] || [x isEqual:@"-target"]) i++;
        else if ([x isEqual:@"-include-pch"]) return fail(@"no precompiled headers here");
        else if ([x isEqual:@"-c"] || [x hasPrefix:@"-mmacosx-version-min="] || [x hasPrefix:@"-fbracket-depth="] || [x hasPrefix:@"-W"] || [x isEqual:@"-w"]) werror |= [x hasPrefix:@"-Werror"];
        else if ([x isEqual:@"-fpreserve-invariance"]) o.preserveInvariance = YES;
        else if ([x hasPrefix:@"-fmetal-math-mode="]) { NSString *m = [x substringFromIndex:18]; o.mathMode = [m isEqual:@"safe"] ? MTLMathModeSafe : [m isEqual:@"relaxed"] ? MTLMathModeRelaxed : MTLMathModeFast; }
        else if ([x hasPrefix:@"-D"]) { NSString *d = x.length > 2 ? [x substringFromIndex:2] : next; if (x.length == 2) i++; NSRange e = [d rangeOfString:@"="];
            if (d) macros[e.length ? [d substringToIndex:e.location] : d] = e.length ? [d substringFromIndex:e.location + 1] : @"1"; }
        else if ([x isEqual:@"-"] || ![x hasPrefix:@"-"]) { if (src) return fail(@"one source at a time"); src = x; }
        else [extra addObject:x];   // -O1, -fwrapv, -std=…: macOS's compiler takes them
    }
    if (!src || !out) return fail(@"metal: a source and -o <file> are needed");
    NSData *d = [src isEqual:@"-"] ? [NSFileHandle.fileHandleWithStandardInput readDataToEndOfFile] : [NSData dataWithContentsOfFile:src];
    NSString *text = d ? [[NSString alloc] initWithData:d encoding:NSUTF8StringEncoding] : nil; if (!text) return fail([src stringByAppendingString:@": cannot be read"]);
    if (macros.count) o.preprocessorMacros = macros;
    if (extra.count) { if (![o respondsToSelector:@selector(setAdditionalCompilerArguments:)]) return fail([@"this macOS does not take " stringByAppendingString:[extra componentsJoinedByString:@" "]]);
        o.additionalCompilerArguments = [extra componentsJoinedByString:@" "]; }
    id<MTLDevice> dev = device(); if (!dev) return fail(@"no GPU");
    NSError *e = nil; id<MTLLibrary> l = [dev newLibraryWithSource:text options:o error:&e];
    if (e) fprintf(stderr, "%s\n", e.localizedDescription.UTF8String);   // warnings too
    if (!l || (werror && e)) return 1;
    e = nil; NSData *raw = serialized(l, [out stringByAppendingFormat:@".%d.part", getpid()], &e);
    if (!raw && !e) return fail(@"this macOS does not write compiled shaders to a file: update macOS, or install Xcode");
    NSString *why = e.localizedDescription; NSData *lib = raw ? join(@[raw], &why) : nil;
    if (!lib || ![lib writeToFile:out options:NSDataWritingAtomic error:&e]) return fail([NSString stringWithFormat:@"%@: %@", out, why ?: e.localizedDescription]);
    return 0;
}

static int metallib(NSArray<NSString *> *a) {
    NSString *out = nil; NSMutableArray<NSData *> *in = [NSMutableArray new];
    for (NSUInteger i = 0; i < a.count; i++) {
        if ([a[i] isEqual:@"--version"]) return say_version();
        if ([a[i] isEqual:@"-o"]) { out = ++i < a.count ? a[i] : nil; continue; }
        if ([a[i] hasPrefix:@"-"]) return fail([a[i] stringByAppendingString:@": not done here"]);
        NSData *d = [NSData dataWithContentsOfFile:a[i]]; if (!d) return fail([a[i] stringByAppendingString:@": cannot be read"]); [in addObject:d];
    }
    if (!out || !in.count) return fail(@"metallib: compiled files and -o <file> are needed");
    NSString *why = nil; NSError *e = nil; NSData *lib = in.count == 1 ? in[0] : join(in, &why);
    if (!lib || ![lib writeToFile:out options:NSDataWritingAtomic error:&e]) return fail([NSString stringWithFormat:@"%@: %@", out, why ?: e.localizedDescription]);
    return 0;
}

int main(int argc, char **argv) { @autoreleasepool {
    NSMutableArray<NSString *> *a = [NSMutableArray new]; for (int i = 1; i < argc; i++) [a addObject:@(argv[i])];
    NSString *me = @(argv[0]).lastPathComponent;
    if ([me isEqual:@"metal"]) return metal(a);
    if ([me isEqual:@"metallib"]) return metallib(a);
    char buf[4096]; uint32_t n = sizeof buf; _NSGetExecutablePath(buf, &n); NSString *here = @(buf).stringByStandardizingPath.stringByDeletingLastPathComponent;
    while (a.count) {
        NSString *x = a[0]; [a removeObjectAtIndex:0];
        if ([x isEqual:@"-sdk"] || [x isEqual:@"--sdk"]) { if (a.count) { if ([a[0] hasPrefix:@"iphone"]) return fail(@"building for iPhone needs Xcode"); [a removeObjectAtIndex:0]; } }
        else if ([x isEqual:@"--kill-cache"]) ;
        else if ([x isEqual:@"-f"] || [x isEqual:@"--find"]) { NSString *t = a.count ? [here stringByAppendingPathComponent:a[0]] : here;
            if (!a.count || ![NSFileManager.defaultManager isExecutableFileAtPath:t]) return fail([NSString stringWithFormat:@"xcrun: %@ needs Xcode", a.firstObject]); printf("%s\n", t.UTF8String); return 0; }
        else if ([x hasSuffix:@"show-sdk-path"]) { printf("%s\n", here.UTF8String); return 0; }
        else if ([x hasSuffix:@"show-sdk-version"]) { NSOperatingSystemVersion v = NSProcessInfo.processInfo.operatingSystemVersion; printf("%ld.%ld\n", v.majorVersion, v.minorVersion); return 0; }
        else if ([x hasSuffix:@"show-sdk-build-version"]) { printf("%s\n", sys("kern.osversion").UTF8String); return 0; }
        else if ([x isEqual:@"metal"]) return metal(a);
        else if ([x isEqual:@"metallib"]) return metallib(a);
        else return fail([NSString stringWithFormat:@"xcrun: %@ needs Xcode", x]);
    }
    return 0;
} }
