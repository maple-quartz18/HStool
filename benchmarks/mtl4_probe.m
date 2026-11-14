// mtl4_probe.m — unified Metal 4 test tool
//
// Merges the two former programs:
//   * tools/mtl4_min_test.m — bare Metal 4 minimal test: MTL4 command queue +
//     allocator + timer-driven clear pass, no HUD and no env prerequisites.
//     Used to check that gpucapture/Xcode captures of the MTL4 API don't crash.
//   * tools/hud_power/hud_probe.m — MetalHUD Custom Metrics probe: drives the
//     same registration/update sequences as hud_power.m, then screenshots the
//     window so we can SEE whether the Custom Metrics panel renders.
//
// Three entry points:
//
// (1) Minimal test — EMU_PROBE_MIN=1 (HUD not required):
//       EMU_PROBE_MIN=1 ./mtl4_probe [frames]    # default 300 frames (~5 s)
//     Bare MTL4 clear pass in a 320x180 window; exits after N frames. Mirrors
//     the former mtl4_min_test CLI.
//
// (2) HUD probe — EMU_PROBE_MODE=N (requires MTL_HUD_ENABLED=1):
//
// (3) Allocator-size probe — EMU_PROBE_ALLOC=1 (headless, no HUD, no window):
//       EMU_PROBE_ALLOC=1 ./mtl4_probe
//     Measures MTL4CommandAllocator.allocatedSize across creation, encoding,
//     and reset. Metal has no API to preset command memory, so this is the
//     only way to see how big it actually gets.
//
// Modes (EMU_PROBE_MODE, default 0):
//   0 = exact current hud_power.m sequence (service addMetric + full update chain)
//   1 = skip service-level hud addMetric (collection path only)
//   2 = skip name/color/float updates (collection double/string + val set only)
//   3 = labels only (no metric registration)
//   4 = full chain + direct window-metric setStringValue/setFloatValue
//   5 = window addMetric:after: registration + direct value sets
//   6 = label recipe only (addLabel:after: + per-tick updateLabel:value:)
//   7 = label recipe anchored in stats panel (after hud-stat.fps) + setHUDElementEnabled
//   8 = label recipe after graph anchor + setHUDElementEnabled
//   9 = MTLHUDService registration: register on _hudService, not on the
//       FPMTL metrics service (deferred to the tick loop; _hudService is lazy)
//   10 = bridged registration: MTLHUDService addBridgedMetric:record: with a
//       HUDValueHistoryRecord (the path standard metrics like fps use; window
//       metric gets _bridged=1 and renders from the shared record)
//   11 = deferred mode0: wait until MTLHUDService exists (game-like timing),
//       then run the exact hud_power.m registration + update chain; dumps
//       _identifierToMetric before/after to prove the entry appears
//
// Other env:
//   EMU_PROBE_MIN=1   bare Metal 4 minimal test (no HUD); optional argv[1] = frames
//   EMU_PROBE_ALLOC=1 headless allocator-size probe; exits after printing the report
//   EMU_PROBE_ALLOC_STEPS=N    cap the top growth mark (default 20000 encoders)
//   EMU_PROBE_ALLOC_GRAIN=1    fine-grained ladder 1..64 with per-step deltas
//   EMU_PROBE_DUMP=1  dump method tables of HUD/metric classes to stdout
//   EMU_PROBE_IMPS=1  dump IMP addresses + in-memory __text/cstring layout
//   EMU_PROBE_DIAG=1  dump ivars / metric state at exit
//   EMU_PROBE_SECONDS=N run time in seconds (default 6)
//   EMU_PROBE_SHOT=/path  screenshot destination (default /tmp/mtl4_probe_modeN.png)
//   EMU_PROBE_MTL3=1  use a Metal 3 command queue instead of MTL4
//
// Build:
//   clang -arch arm64 -O2 -fno-objc-arc -framework Cocoa -framework Metal \
//         -framework QuartzCore -framework ImageIO -framework UniformTypeIdentifiers \
//         mtl4_probe.m -o mtl4_probe
//
// Run — minimal test (no HUD):
//   EMU_PROBE_MIN=1 ./mtl4_probe 300
//
// Run — allocator-size probe (headless, no HUD, no window):
//   EMU_PROBE_ALLOC=1 ./mtl4_probe
//   EMU_PROBE_ALLOC=1 EMU_PROBE_ALLOC_GRAIN=1 ./mtl4_probe   # per-encoder deltas
//
// Run — HUD probe (HUD must be enabled via env; MTL_HUD_ELEMENTS_OTHERS lists the
// custom metric identifiers — without it Custom Metrics renders empty even though
// registration succeeds, mirror launch_game_with_hud.command line 49):
//   MTL_HUD_ENABLED=1 MTL_HUD_ELEMENTS_OTHERS=com.emu.power-pdtr,com.emu.power-gpu \
//     EMU_PROBE_MODE=0 ./mtl4_probe 2>/tmp/mtl4_probe_mode0.log

#import <Cocoa/Cocoa.h>
#import <Metal/Metal.h>
#import <QuartzCore/CAMetalLayer.h>
#import <ImageIO/ImageIO.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import <objc/message.h>
#import <objc/runtime.h>
#import <mach-o/dyld.h>
#import <mach-o/loader.h>
#import <dlfcn.h>
#import <stdio.h>
#import <stdlib.h>
#import <string.h>
#import <unistd.h>

static void plog(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    printf("\n");
    fflush(stdout);
}

static id SafeMsg(id obj, const char *sel) {
    if (!obj) return nil;
    SEL s = sel_registerName(sel);
    if (![obj respondsToSelector:s]) return nil;
    return ((id (*)(id, SEL))objc_msgSend)(obj, s);
}

static id SafeMsgArg(id obj, const char *sel, id arg) {
    if (!obj) return nil;
    SEL s = sel_registerName(sel);
    if (![obj respondsToSelector:s]) return nil;
    return ((id (*)(id, SEL, id))objc_msgSend)(obj, s, arg);
}

static BOOL SafeBoolGet(id obj, const char *sel) {
    if (!obj) return NO;
    SEL s = sel_registerName(sel);
    if (![obj respondsToSelector:s]) return NO;
    return ((BOOL (*)(id, SEL))objc_msgSend)(obj, s);
}

static const char *SafeUTF8(id obj) {
    if (!obj) return "?";
    if (![obj isKindOfClass:[NSString class]]) return "<non-string>";
    return [obj UTF8String];
}

static id HUDInstance(void) {
    Class cls = objc_lookUpClass("_CADeveloperHUDProperties");
    if (!cls) return nil;
    return ((id (*)(id, SEL))objc_msgSend)((id)cls, sel_registerName("instance"));
}

static void DumpLibMTLHudText(void) {
    // libMTLHud.dylib __TEXT is encrypted on disk (arm64e); dump the decrypted
    // in-memory __text + __cstring to /tmp for offline disassembly. Only runs
    // with EMU_PROBE_DUMP_TEXT=1; the dumps are diagnostic scratch files.
    int nc = _dyld_image_count();
    for (int i = 0; i < nc; i++) {
        const char *name = _dyld_get_image_name(i);
        if (!name || !strstr(name, "libMTLHud")) continue;
        const struct mach_header_64 *mh =
            (const struct mach_header_64 *)_dyld_get_image_header(i);
        if (!mh || mh->magic != MH_MAGIC_64) continue;
        intptr_t slide = _dyld_get_image_vmaddr_slide(i);
        const struct load_command *lc = (const struct load_command *)((const char *)mh + sizeof(*mh));
        uint64_t text_vaddr = 0, text_size = 0;
        uint64_t cstr_vaddr = 0, cstr_size = 0;
        for (uint32_t j = 0; j < mh->ncmds; j++) {
            if (lc->cmd == LC_SEGMENT_64) {
                const struct segment_command_64 *seg = (const struct segment_command_64 *)lc;
                const struct section_64 *sect = (const struct section_64 *)((const char *)seg + sizeof(*seg));
                for (uint32_t k = 0; k < seg->nsects; k++) {
                    if (strcmp(sect->sectname, "__text") == 0) {
                        text_vaddr = (uint64_t)(uintptr_t)sect->addr + (uint64_t)(uintptr_t)slide;
                        text_size = sect->size;
                        plog("[dump] __text raw sect addr=%llx", (unsigned long long)sect->addr);
                    }
                    if (strcmp(sect->sectname, "__cstring") == 0) {
                        cstr_vaddr = (uint64_t)(uintptr_t)sect->addr + (uint64_t)(uintptr_t)slide;
                        cstr_size = sect->size;
                    }
                    sect++;
                }
            }
            lc = (const struct load_command *)((const char *)lc + lc->cmdsize);
        }
        plog("[dump] mh=%p slide=%ld text_vaddr=%llx sectsize=%llu",
             mh, slide,
             text_vaddr ? (unsigned long long)text_vaddr : 0ULL, (unsigned long long)text_size);
        if (!text_vaddr) { plog("[dump] no __text for %s", name); return; }
        FILE *ft = fopen("/tmp/libmtlhud_text.bin", "wb");
        FILE *fc = fopen("/tmp/libmtlhud_cstr.bin", "wb");
        fwrite((const void *)(uintptr_t)text_vaddr, 1, text_size, ft);
        fwrite((const void *)(uintptr_t)cstr_vaddr, 1, cstr_size, fc);
        fclose(ft); fclose(fc);
        plog("[dump] %s slide=%ld __text=%llx(%llu) __cstring=%llx(%llu)",
             name, slide, text_vaddr, text_size, cstr_vaddr, cstr_size);
        return;
    }
    plog("[dump] libMTLHud not loaded");
}

static id GetIvar(id obj, const char *name) {
    if (!obj || !name) return nil;
    Ivar iv = class_getInstanceVariable([obj class], name);
    if (!iv) return nil;
    return object_getIvar(obj, iv);
}

static void DumpMethods(Class cls, BOOL meta) {
    if (!cls) return;
    Class c = meta ? objc_getMetaClass(class_getName(cls)) : cls;
    printf("== %s%s (super %s) ==\n", meta ? "+" : "-", class_getName(cls),
           class_getName(class_getSuperclass(cls)));
    unsigned int n = 0;
    Method *ms = class_copyMethodList(c, &n);
    for (unsigned int i = 0; i < n; i++) {
        const char *t = method_getTypeEncoding(ms[i]);
        printf("   %s  %s\n", sel_getName(method_getName(ms[i])), t ? t : "?");
    }
    if (ms) free(ms);
}

static void DumpIMPs(Class cls, BOOL meta) {
    if (!cls) return;
    Class c = meta ? objc_getMetaClass(class_getName(cls)) : cls;
    printf("== IMPs %s%s ==\n", meta ? "+" : "-", class_getName(cls));
    unsigned int n = 0;
    Method *ms = class_copyMethodList(c, &n);
    for (unsigned int i = 0; i < n; i++)
        printf("   %p  %s\n", method_getImplementation(ms[i]),
               sel_getName(method_getName(ms[i])));
    if (ms) free(ms);
}

static void DumpIvars(id obj) {
    if (!obj) return;
    for (Class cls = [obj class]; cls; cls = class_getSuperclass(cls)) {
        unsigned int n = 0;
        Ivar *iv = class_copyIvarList(cls, &n);
        printf("[ivar] %s ivars=%u\n", class_getName(cls), n);
        for (unsigned int i = 0; i < n; i++) {
            const char *name = ivar_getName(iv[i]);
            const char *type = ivar_getTypeEncoding(iv[i]);
            if (!name || !type) continue;
            printf("[ivar]   %s : %s\n", name, type);
            if (type[0] != '@') {
                if (strstr(type, "I") || strstr(type, "i") || strstr(type, "B"))
                    printf("[ivar]     = %llu\n", (unsigned long long)object_getIvar(obj, iv[i]));
                else if (strstr(type, "d") || strstr(type, "f"))
                    printf("[ivar]     = %g\n", (double)(intptr_t)object_getIvar(obj, iv[i]));
                continue;
            }
            id val = nil;
            @try {
                val = object_getIvar(obj, iv[i]);
            } @catch (NSException *e) {
                printf("[ivar]     <exception>\n");
                continue;
            }
            if (!val) { printf("[ivar]     <nil>\n"); continue; }
            NSString *desc = nil;
            @try {
                desc = [val description];
            } @catch (NSException *e) { desc = nil; }
            printf("[ivar]     -> %s\n", class_getName([val class]));
            if (desc) {
                const char *d = [desc UTF8String];
                size_t dl = strlen(d);
                for (size_t off = 0; off < dl; off += 400) {
                    size_t len = dl - off > 400 ? 400 : dl - off;
                    printf("[ivar]     | %.*s\n", (int)len, d + off);
                }
            }
        }
        if (iv) free(iv);
    }
}

static unsigned int const kNameColor = 0xFF00CCFF;   // cyan
static unsigned int const kValueColor = 0xFFFFFFFF;  // white

static NSString *const L_ANCHOR = @"com.apple.hud-graph.default";
static NSString *const L_STAT_FPS = @"com.apple.hud-stat.fps";
static NSString *const L_PDTR = @"com.emu.power-pdtr";
static NSString *const L_GPU = @"com.emu.power-gpu";

static id g_pdtr_metric = nil;
static id g_gpu_metric = nil;
static id g_pdtr_desc = nil;
static id g_gpu_desc = nil;
static id g_gm = nil;

// HUDValueHistoryRecord layout from -[HUDUserClientMetric record] type encoding:
// values[120]d valueOffset I maxFrame I minFrame I valuesMin d valuesMax d
// valuesAverage d valuesTotal d valuesTotalAll d maxValueAllowed d minValueAllowed d
// lastValue d bucketSize d maxBucketIndex I bucketCounts[12]I resetFrequency I
// totalNumValues I averageSinceBeginning d valuesMinSinceBeginning d valuesMaxSinceBeginning d
struct HUDValueHistoryRecord {
    double values[120];
    unsigned int valueOffset, maxFrame, minFrame;
    double valuesMin, valuesMax, valuesAverage, valuesTotal, valuesTotalAll;
    double maxValueAllowed, minValueAllowed, lastValue, bucketSize;
    unsigned int maxBucketIndex;
    unsigned int bucketCounts[12];
    unsigned int resetFrequency, totalNumValues;
    double averageSinceBeginning, valuesMinSinceBeginning, valuesMaxSinceBeginning;
};

// HUDMetricDescriptor layout from HUDUserClientMetric type encodings:
// name @ identifier @ unit @ nameColor I valueColor I standardMetricType Q
// component I options Q visualType I unitType I graphHeight I
struct HUDMetricDescriptor {
    id name;
    id identifier;
    id unit;
    unsigned int nameColor, valueColor;
    unsigned long long standardMetricType;
    unsigned int component;
    unsigned long long options;
    unsigned int visualType, unitType, graphHeight;
};

static struct HUDValueHistoryRecord *g_pdtr_rec = NULL;
static struct HUDValueHistoryRecord *g_gpu_rec = NULL;

static void FillRecord(struct HUDValueHistoryRecord *r, double v, double max) {
    memset(r, 0, sizeof(*r));
    r->valueOffset = 0;
    r->maxFrame = 0;
    r->minFrame = 0;
    r->valuesMin = max;
    r->valuesMax = 0.0;
    r->maxValueAllowed = max;
    r->minValueAllowed = 0.0;
    r->lastValue = v;
    r->values[0] = v;
    r->totalNumValues = 1;
    r->bucketSize = max / 12.0;
}

static id RegisterBridgedMetric(id hs, struct HUDMetricDescriptor *d,
                                struct HUDValueHistoryRecord *r,
                                NSString *name, NSString *key, NSString *unit,
                                double v, double max) {
    d->name = name;
    d->identifier = key;
    d->unit = unit;
    d->nameColor = kNameColor;
    d->valueColor = kValueColor;
    d->standardMetricType = 0;
    d->component = 0;
    d->options = 0;
    d->visualType = 0;
    d->unitType = 0;
    d->graphHeight = 0;
    FillRecord(r, v, max);
    id m = ((id (*)(id, SEL, void *, void *))objc_msgSend)(
        hs, sel_registerName("addBridgedMetric:record:"), d, r);
    plog("[probe] mode10 addBridgedMetric %s -> %p bridged=%d",
         key.UTF8String, m, m ? SafeBoolGet(m, "bridged") : -1);
    return m;
}

static int g_mode = 0;
static int g_delay_reg = 0;
static int g_min_test = 0;       // EMU_PROBE_MIN=1: bare MTL4 test, no HUD
static int g_min_frames = 300;   // minimal-test frame budget (argv[1] overrides)
static int g_alloc_test = 0;     // EMU_PROBE_ALLOC=1: headless allocator-size probe
static int g_alloc_steps = 0;    // EMU_PROBE_ALLOC_STEPS=N: cap the top growth mark
static int g_alloc_grain = 0;    // EMU_PROBE_ALLOC_GRAIN=1: fine-grained delta ladder
static unsigned int g_visual_type = 0;

static id RegisterMetricFull(id hud, id gm, Class Desc,
                             NSString *name, NSString *key, NSString *unit,
                             id *outDesc) {
    BOOL okReg = ((BOOL (*)(id, SEL, id, id, id, unsigned int, unsigned int, unsigned int,
                            unsigned long long))objc_msgSend)(
        hud, sel_registerName("addMetric:name:unit:nameColor:valueColor:visualType:options:"),
        key, name, unit, kNameColor, kValueColor, g_visual_type, 0);
    plog("[probe] hud addMetric BOOL=%d vt=%u %s", okReg, g_visual_type, key.UTF8String);

    id desc = ((id (*)(id, SEL, id, id, id, unsigned int, unsigned int,
                       unsigned int, unsigned long long))objc_msgSend)(
        [Desc alloc],
        sel_registerName("initWithName:identifier:unit:nameColor:valueColor:visualType:options:"),
        name, key, unit, kNameColor, kValueColor, g_visual_type, 0);
    if (outDesc) *outDesc = desc;
    if (!desc) { plog("[probe] desc alloc failed %s", key.UTF8String); return nil; }
    id val = ((id (*)(id, SEL, id))objc_msgSend)(gm, sel_registerName("addMetric:"), desc);
    if (!val) { plog("[probe] collection addMetric failed %s", key.UTF8String); return nil; }
    ((void (*)(id, SEL, BOOL))objc_msgSend)(val, sel_registerName("setEnabled:"), YES);
    ((void (*)(id, SEL, id, BOOL))objc_msgSend)(hud, sel_registerName("setMetricEnabled:enabled:"),
                                                val, YES);
    ((void (*)(id, SEL, BOOL))objc_msgSend)(val, sel_registerName("setHidden:"), NO);
    plog("[probe] registered %s val=%p hidden=%d", key.UTF8String, val,
         SafeBoolGet(val, "hidden"));
    return val;
}

static id RegisterMetricCollectionOnly(id gm, Class Desc,
                                       NSString *name, NSString *key, NSString *unit,
                                       id *outDesc) {
    id desc = ((id (*)(id, SEL, id, id, id, unsigned int, unsigned int,
                       unsigned int, unsigned long long))objc_msgSend)(
        [Desc alloc],
        sel_registerName("initWithName:identifier:unit:nameColor:valueColor:visualType:options:"),
        name, key, unit, kNameColor, kValueColor, 0, 0);
    if (outDesc) *outDesc = desc;
    if (!desc) { plog("[probe] desc alloc failed %s", key.UTF8String); return nil; }
    id val = ((id (*)(id, SEL, id))objc_msgSend)(gm, sel_registerName("addMetric:"), desc);
    if (!val) { plog("[probe] collection addMetric failed %s", key.UTF8String); return nil; }
    ((void (*)(id, SEL, BOOL))objc_msgSend)(val, sel_registerName("setEnabled:"), YES);
    ((void (*)(id, SEL, BOOL))objc_msgSend)(val, sel_registerName("setHidden:"), NO);
    plog("[probe] collection-only registered %s val=%p", key.UTF8String, val);
    return val;
}

static void EnsureMetrics(id hud) {
    if (g_gm) return;
    id gm = SafeMsg(hud, "globalMetrics");
    g_gm = gm;
    Class Desc = objc_lookUpClass("FPMTLMetricsClientMetricDescriptor");
    plog("[probe] gm=%p class=%s Desc=%p", gm, gm ? class_getName([gm class]) : "?",
         Desc);
    if (!gm || !Desc) { plog("[probe] metric classes missing"); return; }
    if (g_mode == 5) {
        id hs = GetIvar(hud, "_hudService");
        id wins = GetIvar(hs, "_windows");
        id win = [wins objectForKey:@"com.apple.hud.overlay.main"];
        BOOL w1 = ((BOOL (*)(id, SEL, id, id))objc_msgSend)(win,
                    sel_registerName("addMetric:after:"), L_PDTR, L_ANCHOR);
        BOOL w2 = ((BOOL (*)(id, SEL, id, id))objc_msgSend)(win,
                    sel_registerName("addMetric:after:"), L_GPU, L_PDTR);
        plog("[probe] window addMetric:after: = %d/%d", w1, w2);
        id wm1 = SafeMsgArg(win, "getMetric:", L_PDTR);
        id wm2 = SafeMsgArg(win, "getMetric:", L_GPU);
        g_pdtr_metric = wm1;
        g_gpu_metric = wm2;
        plog("[probe] window metrics %p %p", wm1, wm2);
        return;
    }
    if (g_mode == 10) {
        // _hudService is lazy; registration happens in the tick loop (mode10 branch)
        g_pdtr_metric = nil;
        g_gpu_metric = nil;
        return;
    }
    if (g_mode == 11 || g_mode == 12 || g_mode == 13) {
        // deferred: only set g_gm here; real registration happens in the
        // tick loop (UpdateMetrics mode11/12/13) once MTLHUDService exists
        g_pdtr_metric = nil;
        g_gpu_metric = nil;
        return;
    }
    if (g_mode == 1) {
        g_pdtr_metric = RegisterMetricCollectionOnly(gm, Desc, @"PDTR", L_PDTR, @"W", &g_pdtr_desc);
        g_gpu_metric = RegisterMetricCollectionOnly(gm, Desc, @"GPU Power", L_GPU, @"W", &g_gpu_desc);
    } else if (g_mode == 6) {
        // label recipe: no metric registration at all
        g_pdtr_metric = nil;
        g_gpu_metric = nil;
    } else if (g_mode == 9) {
        // MTLHUDService registration, deferred to the tick loop
        g_pdtr_metric = nil;
        g_gpu_metric = nil;
    } else {
        g_pdtr_metric = RegisterMetricFull(hud, gm, Desc, @"PDTR", L_PDTR, @"W", &g_pdtr_desc);
        g_gpu_metric = RegisterMetricFull(hud, gm, Desc, @"GPU Power", L_GPU, @"W", &g_gpu_desc);
    }
}

static void DirectWindowUpdate(id hud, double pdtr, double gpu, double mhz) {
    id hs = GetIvar(hud, "_hudService");
    id wins = GetIvar(hs, "_windows");
    id win = [wins objectForKey:@"com.apple.hud.overlay.main"];
    for (NSString *k in @[L_PDTR, L_GPU]) {
        id wm = SafeMsgArg(win, "getMetric:", k);
        if (!wm) { plog("[probe] direct: no window metric for %s", [k UTF8String]); continue; }
        double v = ([k isEqualToString:L_PDTR]) ? pdtr : gpu;
        NSString *s = [NSString stringWithFormat:@"%.1f W @ %.0f MHz", v,
                       ([k isEqualToString:L_PDTR]) ? 0.0 : mhz];
        if ([k isEqualToString:L_PDTR]) s = [NSString stringWithFormat:@"%.1f W", v];
        ((void (*)(id, SEL, double))objc_msgSend)(wm, sel_registerName("setFloatValue:"), v);
        ((void (*)(id, SEL, id))objc_msgSend)(wm, sel_registerName("setStringValue:"), s);
        ((void (*)(id, SEL, BOOL))objc_msgSend)(wm, sel_registerName("setEnabled:"), YES);
        ((void (*)(id, SEL, BOOL))objc_msgSend)(wm, sel_registerName("setTimedOut:"), NO);
        plog("[probe] direct set %s = %.1f '%s' (class %s)", [k UTF8String], v, [s UTF8String],
             class_getName([wm class]));
    }
}

static void DiagnoseMetrics(id hud) {
    NSArray *arr = (NSArray *)SafeMsg(g_gm, "requestAllMetrics");
    plog("[diag] collection requestAllMetrics count=%lu", (unsigned long)[arr count]);
    for (id m in arr) {
        id mdesc = SafeMsg(m, "descriptor");
        id mid = SafeMsg(mdesc, "identifier");
        plog("[diag]   metric class=%s id=%s idx=%llu descIdx=%llu enabled=%d hidden=%d "
             "valueType=%u double=%g string=%s",
             class_getName([m class]), SafeUTF8(mid),
             [m respondsToSelector:@selector(valueIndex)] ? (unsigned long long)[m valueIndex] : 0ULL,
             [mdesc respondsToSelector:@selector(descriptorIndex)] ? (unsigned long long)[mdesc descriptorIndex] : 0ULL,
             SafeBoolGet(m, "enabled"), SafeBoolGet(m, "hidden"),
             [m respondsToSelector:@selector(valueType)] ? (unsigned int)[m valueType] : 0u,
             [m respondsToSelector:@selector(doublevalue)] ? (double)(intptr_t)[m doublevalue] : -1.0,
             SafeUTF8(SafeMsg(m, "stringValue")));
        if (mdesc) {
            plog("[diag]   desc name=%s unit=%s vt=%u unitType=%u",
                 SafeUTF8(SafeMsg(mdesc, "name")), SafeUTF8(SafeMsg(mdesc, "unit")),
                 [mdesc respondsToSelector:@selector(visualType)] ? (unsigned int)[mdesc visualType] : 0u,
                 [mdesc respondsToSelector:@selector(unitType)] ? (unsigned int)[mdesc unitType] : 0u);
        }
        id hval = SafeMsgArg(hud, "getMetric:", mid);
        plog("[diag]   service getMetric:%p -> %d", hval, hval != nil);
    }
    id grouped = SafeMsg(hud, "requestGroupedMetrics");
    plog("[diag] service requestGroupedMetrics class=%s", grouped ? class_getName([grouped class]) : "?");
    if ([grouped respondsToSelector:@selector(count)])
        plog("[diag]   grouped count=%lu", (unsigned long)[(NSArray *)grouped count]);
}

static void DumpIdMap(id hs, const char *tag) {
    id idmap = GetIvar(hs, "_identifierToMetric");
    if (![idmap isKindOfClass:[NSDictionary class]]) {
        plog("[mode11] %s _identifierToMetric not a dict (%p class=%s)", tag, idmap,
             idmap ? class_getName([idmap class]) : "?");
        return;
    }
    NSDictionary *d = (NSDictionary *)idmap;
    plog("[mode11] %s _identifierToMetric count=%lu", tag, (unsigned long)[d count]);
    for (id k in [d allKeys]) {
        id v = [d objectForKey:k];
        plog("[mode11] %s   key=%@(%s) val=%@(%s)", tag, k,
             k ? class_getName([k class]) : "?",
             v, v ? class_getName([v class]) : "?");
    }
}

static void UpdateMetrics(id hud, double pdtr, double gpu, double mhz) {
    if (g_mode == 3) return; // labels only
    if (g_mode == 12) {
        id hs = GetIvar(hud, "_hudService");
        if (!hs) return;
        if (!g_pdtr_metric) {
            DumpIdMap(hs, "m12-before");
            // A) service-level registration (mirror hud_power.m so _valueMap fills)
            Class Desc = objc_lookUpClass("FPMTLMetricsClientMetricDescriptor");
            id gm0 = SafeMsg(hud, "globalMetrics");
            if (!gm0) return;
            g_gm = gm0;
            g_pdtr_metric = RegisterMetricFull(hud, gm0, Desc, @"PDTR", L_PDTR, @"W", &g_pdtr_desc);
            g_gpu_metric = RegisterMetricFull(hud, gm0, Desc, @"GPU Power", L_GPU, @"W", &g_gpu_desc);
            DumpIdMap(hs, "m12-after-service");
            // B) MTLHUDService-level registration (should allocate element bit)
            BOOL r1 = ((BOOL (*)(id, SEL, id, id, id, unsigned int, unsigned int, unsigned int,
                                 unsigned long long))objc_msgSend)(
                hs, sel_registerName("addMetric:name:unit:nameColor:valueColor:visualType:options:"),
                L_PDTR, @"PDTR", @"W", kNameColor, kValueColor, 0, 0);
            BOOL r2 = ((BOOL (*)(id, SEL, id, id, id, unsigned int, unsigned int, unsigned int,
                                 unsigned long long))objc_msgSend)(
                hs, sel_registerName("addMetric:name:unit:nameColor:valueColor:visualType:options:"),
                L_GPU, @"GPU Power", @"W", kNameColor, kValueColor, 0, 0);
            plog("[m12] MTLHUDService addMetric=%d/%d", r1, r2);
            DumpIdMap(hs, "m12-after-hs-add");
            // C) element enable via bitmask API
            id layer = [(id)[[NSApplication sharedApplication] windows][0] contentView].layer;
            BOOL e1 = ((BOOL (*)(id, SEL, id, BOOL, id))objc_msgSend)(hs,
                        sel_registerName("setHUDElementEnabled:flag:mainLayer:"),
                        L_PDTR, YES, layer);
            BOOL e2 = ((BOOL (*)(id, SEL, id, BOOL, id))objc_msgSend)(hs,
                        sel_registerName("setHUDElementEnabled:flag:mainLayer:"),
                        L_GPU, YES, layer);
            plog("[m12] setHUDElementEnabled=%d/%d", e1, e2);
            DumpIdMap(hs, "m12-after-enable");
            // D) window-level insert (fallback anchor path)
            id wins = GetIvar(hs, "_windows");
            id win = [wins objectForKey:@"com.apple.hud.overlay.main"];
            if (win) {
                ((void (*)(id, SEL, id, id))objc_msgSend)(win,
                    sel_registerName("addMetric:after:"), L_PDTR, L_ANCHOR);
                ((void (*)(id, SEL, id, id))objc_msgSend)(win,
                    sel_registerName("addMetric:after:"), L_GPU, L_PDTR);
                plog("[m12] window addMetric:after done");
            }
        }
        if (!g_pdtr_metric && !g_gpu_metric) return;
        // full update chain on MTLHUDService (float + label)
        if (g_pdtr_metric)
            ((void (*)(id, SEL, id, float))objc_msgSend)(hs,
                sel_registerName("updateFloatMetric:value:"), L_PDTR, (float)pdtr);
        if (g_gpu_metric)
            ((void (*)(id, SEL, id, float))objc_msgSend)(hs,
                sel_registerName("updateFloatMetric:value:"), L_GPU, (float)gpu);
        if (g_pdtr_metric)
            ((void (*)(id, SEL, id, id))objc_msgSend)(hs,
                sel_registerName("updateLabelMetric:label:"), L_PDTR,
                [NSString stringWithFormat:@"%.1f W", pdtr]);
        if (g_gpu_metric)
            ((void (*)(id, SEL, id, id))objc_msgSend)(hs,
                sel_registerName("updateLabelMetric:label:"), L_GPU,
                [NSString stringWithFormat:@"%.1f W @ %.0f MHz", gpu, mhz]);
        return;
    }
    if (g_mode == 11 || g_delay_reg) {
        id hs = GetIvar(hud, "_hudService");
        if (!hs) return;
        if (!g_pdtr_metric) {
            DumpIdMap(hs, "before-reg");
            Class Desc = objc_lookUpClass("FPMTLMetricsClientMetricDescriptor");
            id gm0 = SafeMsg(hud, "globalMetrics");
            if (!gm0) return;
            g_gm = gm0;
            g_pdtr_metric = RegisterMetricFull(hud, gm0, Desc, @"PDTR", L_PDTR, @"W", &g_pdtr_desc);
            g_gpu_metric = RegisterMetricFull(hud, gm0, Desc, @"GPU Power", L_GPU, @"W", &g_gpu_desc);
            DumpIdMap(hs, "after-reg");
            // also flip collection values visible (mode0 already does via
            // RegisterMetricFull setEnabled/setHidden; re-run for safety)
            id gm = SafeMsg(hud, "globalMetrics");
            for (NSString *k in @[L_PDTR, L_GPU]) {
                id v = SafeMsgArg(gm, "getMetric:", k);
                if (v) {
                    ((void (*)(id, SEL, BOOL))objc_msgSend)(v, sel_registerName("setEnabled:"), YES);
                    ((void (*)(id, SEL, BOOL))objc_msgSend)(v, sel_registerName("setHidden:"), NO);
                }
            }
            plog("[mode11] registered (deferred) pdtr=%p gpu=%p", g_pdtr_metric, g_gpu_metric);
        }
        if (!g_pdtr_metric && !g_gpu_metric) return;
        // exact hud_power.m update chain
        if (g_pdtr_metric)
            ((void (*)(id, SEL, id, id))objc_msgSend)(hud,
                sel_registerName("updateMetricName:name:"), L_PDTR, @"PDTR");
        if (g_gpu_metric)
            ((void (*)(id, SEL, id, id))objc_msgSend)(hud,
                sel_registerName("updateMetricName:name:"), L_GPU, @"GPU Power");
        if (g_pdtr_metric)
            ((void (*)(id, SEL, id, unsigned int, unsigned int))objc_msgSend)(hud,
                sel_registerName("updateMetricColor:nameColor:valueColor:"),
                L_PDTR, kNameColor, kValueColor);
        if (g_gpu_metric)
            ((void (*)(id, SEL, id, unsigned int, unsigned int))objc_msgSend)(hud,
                sel_registerName("updateMetricColor:nameColor:valueColor:"),
                L_GPU, kNameColor, kValueColor);
        id gm = SafeMsg(hud, "globalMetrics");
        if (gm) {
            if (g_pdtr_metric)
                ((id (*)(id, SEL, id, double))objc_msgSend)(gm,
                    sel_registerName("updateMetric:value:"), L_PDTR, pdtr);
            if (g_gpu_metric)
                ((id (*)(id, SEL, id, double))objc_msgSend)(gm,
                    sel_registerName("updateMetric:value:"), L_GPU, gpu);
            if (g_pdtr_metric)
                ((id (*)(id, SEL, id, id))objc_msgSend)(gm,
                    sel_registerName("updateStringMetric:value:"), L_PDTR,
                    [NSString stringWithFormat:@"%.1f W", pdtr]);
            if (g_gpu_metric)
                ((id (*)(id, SEL, id, id))objc_msgSend)(gm,
                    sel_registerName("updateStringMetric:value:"), L_GPU,
                    [NSString stringWithFormat:@"%.1f W @ %.0f MHz", gpu, mhz]);
        }
        if (g_pdtr_metric)
            ((void (*)(id, SEL, id, float))objc_msgSend)(hud,
                sel_registerName("updateFloatMetric:value:"), L_PDTR, (float)pdtr);
        if (g_gpu_metric)
            ((void (*)(id, SEL, id, float))objc_msgSend)(hud,
                sel_registerName("updateFloatMetric:value:"), L_GPU, (float)gpu);
        if (g_pdtr_metric) {
            ((void (*)(id, SEL, double))objc_msgSend)(g_pdtr_metric,
                                                      sel_registerName("setDoublevalue:"), pdtr);
            ((void (*)(id, SEL, id))objc_msgSend)(g_pdtr_metric,
                                                  sel_registerName("setStringValue:"),
                                                  [NSString stringWithFormat:@"%.1f W", pdtr]);
        }
        if (g_gpu_metric) {
            ((void (*)(id, SEL, double))objc_msgSend)(g_gpu_metric,
                                                      sel_registerName("setDoublevalue:"), gpu);
            ((void (*)(id, SEL, id))objc_msgSend)(g_gpu_metric,
                                                  sel_registerName("setStringValue:"),
                                                  [NSString stringWithFormat:@"%.1f W @ %.0f MHz", gpu, mhz]);
        }
        return;
    }
    if (g_mode == 10) {
        id hs = GetIvar(hud, "_hudService");
        if (!hs) return;
        if (!g_pdtr_metric) {
            g_pdtr_rec = calloc(1, sizeof(*g_pdtr_rec));
            g_gpu_rec = calloc(1, sizeof(*g_gpu_rec));
            static struct HUDMetricDescriptor d1, d2;
            g_pdtr_metric = RegisterBridgedMetric(hs, &d1, g_pdtr_rec,
                @"PDTR", L_PDTR, @"W", 13.45, 250.0);
            g_gpu_metric = RegisterBridgedMetric(hs, &d2, g_gpu_rec,
                @"GPU Power", L_GPU, @"W", 0.28, 500.0);
            // addBridgedMetric also created collection values with enabled=0;
            // flip them on (mode0 showed the collection must be enabled)
            id gm = SafeMsg(hud, "globalMetrics");
            id v1 = SafeMsgArg(gm, "getMetric:", L_PDTR);
            id v2 = SafeMsgArg(gm, "getMetric:", L_GPU);
            for (id v in @[v1, v2]) {
                if (!v) continue;
                ((void (*)(id, SEL, BOOL))objc_msgSend)(v,
                    sel_registerName("setEnabled:"), YES);
                ((void (*)(id, SEL, BOOL))objc_msgSend)(v,
                    sel_registerName("setHidden:"), NO);
                plog("[probe] mode10 collection enable %s class=%s enabled=%d hidden=%d",
                     class_getName([v class]),
                     [[[v class] description] UTF8String],
                     SafeBoolGet(v, "enabled"), SafeBoolGet(v, "hidden"));
            }
        }
        if (!g_pdtr_metric && !g_gpu_metric) return;
        struct HUDValueHistoryRecord *recs[2] = { g_pdtr_rec, g_gpu_rec };
        double vals[2] = { pdtr, gpu };
        for (int i = 0; i < 2; i++) {
            if (!recs[i]) continue;
            recs[i]->lastValue = vals[i];
            recs[i]->valueOffset = (recs[i]->valueOffset + 1) % 120;
            recs[i]->values[recs[i]->valueOffset] = vals[i];
            if (vals[i] > recs[i]->valuesMax) recs[i]->valuesMax = vals[i];
            if (vals[i] < recs[i]->valuesMin) recs[i]->valuesMin = vals[i];
            recs[i]->valuesTotal += vals[i];
            recs[i]->totalNumValues++;
            recs[i]->valuesAverage = recs[i]->valuesTotal / recs[i]->totalNumValues;
        }
        ((void (*)(id, SEL, id, float))objc_msgSend)(hs,
            sel_registerName("updateFloatMetric:value:"), L_PDTR, (float)pdtr);
        ((void (*)(id, SEL, id, float))objc_msgSend)(hs,
            sel_registerName("updateFloatMetric:value:"), L_GPU, (float)gpu);
        ((void (*)(id, SEL, id, id))objc_msgSend)(hs,
            sel_registerName("updateLabelMetric:label:"), L_PDTR,
            [NSString stringWithFormat:@"%.1f W", pdtr]);
        ((void (*)(id, SEL, id, id))objc_msgSend)(hs,
            sel_registerName("updateLabelMetric:label:"), L_GPU,
            [NSString stringWithFormat:@"%.1f W @ %.0f MHz", gpu, mhz]);
        return;
    }
    if (g_mode == 9) {
        // MTLHUDService recipe: register + update on _hudService once it exists
        id hs = GetIvar(hud, "_hudService");
        if (!hs) return;
        if (!g_pdtr_metric) {
            BOOL r1 = ((BOOL (*)(id, SEL, id, id, id, unsigned int, unsigned int, unsigned int,
                                 unsigned long long))objc_msgSend)(
                hs, sel_registerName("addMetric:name:unit:nameColor:valueColor:visualType:options:"),
                L_PDTR, @"PDTR", @"W", kNameColor, kValueColor, 0, 0);
            BOOL r2 = ((BOOL (*)(id, SEL, id, id, id, unsigned int, unsigned int, unsigned int,
                                 unsigned long long))objc_msgSend)(
                hs, sel_registerName("addMetric:name:unit:nameColor:valueColor:visualType:options:"),
                L_GPU, @"GPU Power", @"W", kNameColor, kValueColor, 0, 0);
            g_pdtr_metric = (id)1; // non-nil sentinel: registered
            g_gpu_metric = (id)1;
            plog("[probe] mode9 MTLHUDService addMetric = %d/%d", r1, r2);
            id layer = [(id)[[NSApplication sharedApplication] windows][0] contentView].layer;
            BOOL e1 = ((BOOL (*)(id, SEL, id, BOOL, id))objc_msgSend)(hs,
                        sel_registerName("setHUDElementEnabled:flag:mainLayer:"),
                        L_PDTR, YES, layer);
            BOOL e2 = ((BOOL (*)(id, SEL, id, BOOL, id))objc_msgSend)(hs,
                        sel_registerName("setHUDElementEnabled:flag:mainLayer:"),
                        L_GPU, YES, layer);
            plog("[probe] mode9 setHUDElementEnabled: %d/%d", e1, e2);
        }
        if (g_pdtr_metric)
            ((void (*)(id, SEL, id, float))objc_msgSend)(hs,
                sel_registerName("updateFloatMetric:value:"), L_PDTR, (float)pdtr);
        if (g_gpu_metric)
            ((void (*)(id, SEL, id, float))objc_msgSend)(hs,
                sel_registerName("updateFloatMetric:value:"), L_GPU, (float)gpu);
        if (g_pdtr_metric)
            ((void (*)(id, SEL, id, id))objc_msgSend)(hs,
                sel_registerName("updateLabelMetric:label:"), L_PDTR,
                [NSString stringWithFormat:@"%.1f W", pdtr]);
        if (g_gpu_metric)
            ((void (*)(id, SEL, id, id))objc_msgSend)(hs,
                sel_registerName("updateLabelMetric:label:"), L_GPU,
                [NSString stringWithFormat:@"%.1f W @ %.0f MHz", gpu, mhz]);
        return;
    }
    if (g_mode != 2) {
        if (g_pdtr_metric)
            ((void (*)(id, SEL, id, id))objc_msgSend)(hud,
                sel_registerName("updateMetricName:name:"), L_PDTR, @"PDTR");
        if (g_gpu_metric)
            ((void (*)(id, SEL, id, id))objc_msgSend)(hud,
                sel_registerName("updateMetricName:name:"), L_GPU, @"GPU Power");
        if (g_pdtr_metric)
            ((void (*)(id, SEL, id, unsigned int, unsigned int))objc_msgSend)(hud,
                sel_registerName("updateMetricColor:nameColor:valueColor:"),
                L_PDTR, kNameColor, kValueColor);
        if (g_gpu_metric)
            ((void (*)(id, SEL, id, unsigned int, unsigned int))objc_msgSend)(hud,
                sel_registerName("updateMetricColor:nameColor:valueColor:"),
                L_GPU, kNameColor, kValueColor);
    }
    if (g_gm) {
        if (g_pdtr_metric)
            ((id (*)(id, SEL, id, double))objc_msgSend)(g_gm,
                sel_registerName("updateMetric:value:"), L_PDTR, pdtr);
        if (g_gpu_metric)
            ((id (*)(id, SEL, id, double))objc_msgSend)(g_gm,
                sel_registerName("updateMetric:value:"), L_GPU, gpu);
        if (g_pdtr_metric)
            ((id (*)(id, SEL, id, id))objc_msgSend)(g_gm,
                sel_registerName("updateStringMetric:value:"), L_PDTR,
                [NSString stringWithFormat:@"%.1f W", pdtr]);
        if (g_gpu_metric)
            ((id (*)(id, SEL, id, id))objc_msgSend)(g_gm,
                sel_registerName("updateStringMetric:value:"), L_GPU,
                [NSString stringWithFormat:@"%.1f W @ %.0f MHz", gpu, mhz]);
    }
    if (g_mode != 2) {
        if (g_pdtr_metric)
            ((void (*)(id, SEL, id, float))objc_msgSend)(hud,
                sel_registerName("updateFloatMetric:value:"), L_PDTR, (float)pdtr);
        if (g_gpu_metric)
            ((void (*)(id, SEL, id, float))objc_msgSend)(hud,
                sel_registerName("updateFloatMetric:value:"), L_GPU, (float)gpu);
    }
    if (g_pdtr_metric) {
        ((void (*)(id, SEL, double))objc_msgSend)(g_pdtr_metric,
                                                  sel_registerName("setDoublevalue:"), pdtr);
        ((void (*)(id, SEL, id))objc_msgSend)(g_pdtr_metric,
                                              sel_registerName("setStringValue:"),
                                              [NSString stringWithFormat:@"%.1f W", pdtr]);
    }
    if (g_gpu_metric) {
        ((void (*)(id, SEL, double))objc_msgSend)(g_gpu_metric,
                                                  sel_registerName("setDoublevalue:"), gpu);
        ((void (*)(id, SEL, id))objc_msgSend)(g_gpu_metric,
                                              sel_registerName("setStringValue:"),
                                              [NSString stringWithFormat:@"%.1f W @ %.0f MHz", gpu, mhz]);
    }
}

static void UpdateLabels(id hud, double pdtr, double gpu, double mhz) {
    NSString *anchor = (g_mode == 7) ? L_STAT_FPS : L_ANCHOR;
    BOOL ok1 = ((BOOL (*)(id, SEL, id, id))objc_msgSend)(hud,
                 sel_registerName("addLabel:after:"), L_PDTR, anchor);
    BOOL ok2 = ((BOOL (*)(id, SEL, id, id))objc_msgSend)(hud,
                 sel_registerName("addLabel:after:"), L_GPU, L_PDTR);
    plog("[probe] labels attached add=%d/%d anchor=%s", ok1, ok2,
         anchor.UTF8String);
    if (g_mode == 7 || g_mode == 8) {
        id hs = GetIvar(hud, "_hudService");
        id layer = [(id)[[NSApplication sharedApplication] windows][0] contentView].layer;
        BOOL e1 = ((BOOL (*)(id, SEL, id, BOOL, id))objc_msgSend)(hs,
                    sel_registerName("setHUDElementEnabled:flag:mainLayer:"),
                    L_PDTR, YES, layer);
        BOOL e2 = ((BOOL (*)(id, SEL, id, BOOL, id))objc_msgSend)(hs,
                    sel_registerName("setHUDElementEnabled:flag:mainLayer:"),
                    L_GPU, YES, layer);
        plog("[probe] setHUDElementEnabled: %d/%d hs=%p", e1, e2, hs);
        BOOL b1 = ((BOOL (*)(id, SEL, id, id))objc_msgSend)(hs,
                    sel_registerName("isHUDElementEnabled:mainLayer:"),
                    L_PDTR, layer);
        BOOL b2 = ((BOOL (*)(id, SEL, id, id))objc_msgSend)(hs,
                    sel_registerName("isHUDElementEnabled:mainLayer:"),
                    L_GPU, layer);
        plog("[probe] isHUDElementEnabled pdtr=%d gpu=%d", b1, b2);
    }
    ((void (*)(id, SEL, id, id))objc_msgSend)(hud, sel_registerName("updateLabel:value:"),
                                              L_PDTR,
                                              [NSString stringWithFormat:@"PDTR  %6.1f W", pdtr]);
    ((void (*)(id, SEL, id, id))objc_msgSend)(hud, sel_registerName("updateLabel:value:"),
                                              L_GPU,
                                              [NSString stringWithFormat:@"GPU   %6.1f W @ %4.0f MHz", gpu, mhz]);
}

static void SaveScreenshot(NSWindow *window, const char *path) {
    // CGWindowListCreateImage is gone on macOS 15+; capture the display
    // (WindowServer-composited, so the HUD overlay is included) and crop.
    CGRect wf = [window frame];
    CGFloat scale = [window backingScaleFactor];
    wf.origin.x *= scale;
    wf.origin.y *= scale;
    wf.size.width *= scale;
    wf.size.height *= scale;
    typedef CGImageRef (*Fn)(CGDirectDisplayID);
    static Fn fn = NULL;
    if (!fn) fn = (Fn)dlsym(RTLD_DEFAULT, "CGDisplayCreateImage");
    if (!fn) { plog("[probe] CGDisplayCreateImage not found"); return; }
    CGImageRef full = fn(CGMainDisplayID());
    if (!full) {
        plog("[probe] CGDisplayCreateImage failed (screen recording permission?)");
        return;
    }
    size_t W = CGImageGetWidth(full), H = CGImageGetHeight(full);
    CGRect crop = CGRectMake(wf.origin.x, H - (wf.origin.y + wf.size.height),
                             wf.size.width, wf.size.height);
    crop = CGRectIntersection(crop, CGRectMake(0, 0, W, H));
    CGImageRef img = CGImageCreateWithImageInRect(full, crop);
    CGImageRelease(full);
    if (!img) { plog("[probe] crop failed"); return; }
    NSURL *url = [NSURL fileURLWithPath:[NSString stringWithUTF8String:path]];
    CGImageDestinationRef dst = CGImageDestinationCreateWithURL(
        (CFURLRef)url, (CFStringRef)UTTypePNG.identifier, 1, NULL);
    if (!dst) { plog("[probe] destination failed"); CGImageRelease(img); return; }
    CGImageDestinationAddImage(dst, img, NULL);
    BOOL ok = CGImageDestinationFinalize(dst);
    plog("[probe] screenshot %s ok=%d size=%ldx%ld", path, ok,
         (long)CGImageGetWidth(img), (long)CGImageGetHeight(img));
    CFRelease(dst);
    CGImageRelease(img);
}

// ---- MTL4 minimal harness (former tools/mtl4_min_test.m, now merged here) ----

@interface TestView : NSView
@property (nonatomic, strong) id<MTLDevice> device;
@property (nonatomic, strong) id<MTL4CommandQueue> queue;
@property (nonatomic, strong) id<MTL4CommandAllocator> allocator;
@property (nonatomic, strong) id<MTLCommandQueue> queue3;
@end

@implementation TestView

- (CAMetalLayer *)metalLayer {
    return (CAMetalLayer *)self.layer;
}

- (instancetype)initWithFrame:(NSRect)frame {
    self = [super initWithFrame:frame];
    if (self) {
        // The minimal test keeps the former mtl4_min_test.m configuration
        // (1:1 scale, 320x180 drawable, "MTL4Test*" labels) so the MTL4 capture
        // scenario it was written to reproduce stays byte-for-byte the same.
        BOOL minTest = g_min_test ? YES : NO;
        self.wantsLayer = YES;
        self.device = MTLCreateSystemDefaultDevice();
        CAMetalLayer *l = [CAMetalLayer layer];
        l.device = self.device;
        l.pixelFormat = MTLPixelFormatBGRA8Unorm;
        l.drawableSize = minTest ? NSMakeSize(320, 180)
                                 : NSMakeSize(frame.size.width * 2, frame.size.height * 2);
        l.contentsScale = minTest ? 1.0 : 2.0;
        l.frame = self.bounds;
        l.autoresizingMask = kCALayerWidthSizable | kCALayerHeightSizable;
        l.name = minTest ? @"MTL4TestLayer" : @"HUDProbeLayer";
        self.layer = l;

        NSError *err = nil;
        if (getenv("EMU_PROBE_MTL3")) {
            self.queue3 = [self.device newCommandQueue];
            if (!self.queue3) { NSLog(@"FAIL: newCommandQueue"); exit(1); }
            NSLog(@"MTL3 queue ready: %@", self.device.name);
        } else {
            MTL4CommandQueueDescriptor *qd = [[MTL4CommandQueueDescriptor alloc] init];
            qd.label = minTest ? @"MTL4TestQueue" : @"HUDProbeQueue";
            self.queue = [self.device newMTL4CommandQueueWithDescriptor:qd error:&err];
            if (!self.queue) {
                NSLog(@"FAIL: newMTL4CommandQueueWithDescriptor error: %@", err);
                exit(1);
            }
            MTL4CommandAllocatorDescriptor *ad = [[MTL4CommandAllocatorDescriptor alloc] init];
            ad.label = minTest ? @"MTL4TestAllocator" : @"HUDProbeAllocator";
            self.allocator = [self.device newCommandAllocatorWithDescriptor:ad error:&err];
            if (!self.allocator) {
                NSLog(@"FAIL: newCommandAllocatorWithDescriptor error: %@", err);
                exit(1);
            }
            NSLog(@"MTL4 device ready: %@", self.device.name);
        }
    }
    return self;
}

- (void)renderFrame:(int)tick {
    id<CAMetalDrawable> drawable = [[self metalLayer] nextDrawable];
    if (!drawable) { NSLog(@"no drawable"); return; }

    if (self.queue3) {
        // Metal 3 classic path (matches how injected games render)
        MTLRenderPassDescriptor *rpd = [[MTLRenderPassDescriptor alloc] init];
        MTLRenderPassColorAttachmentDescriptor *ca = rpd.colorAttachments[0];
        ca.texture = drawable.texture;
        ca.loadAction = MTLLoadActionClear;
        ca.clearColor = MTLClearColorMake(0.08 + 0.02 * (tick % 5), 0.2, 0.35, 1.0);
        id<MTLCommandBuffer> cb = [self.queue3 commandBuffer];
        cb.label = @"HUDProbeCommandBuffer3";
        id<MTLRenderCommandEncoder> enc = [cb renderCommandEncoderWithDescriptor:rpd];
        enc.label = @"HUDProbeClearPass3";
        [enc endEncoding];
        [cb commit];
        [drawable present];
        return;
    }

    MTL4RenderPassDescriptor *rpd = [[MTL4RenderPassDescriptor alloc] init];
    MTLRenderPassColorAttachmentDescriptor *ca = rpd.colorAttachments[0];
    ca.texture = drawable.texture;
    ca.loadAction = MTLLoadActionClear;
    ca.clearColor = MTLClearColorMake(0.08 + 0.02 * (tick % 5), 0.2, 0.35, 1.0);

    id<MTL4CommandBuffer> cb = [self.device newCommandBuffer];
    cb.label = g_min_test ? @"MTL4TestCommandBuffer" : @"HUDProbeCommandBuffer";
    [cb beginCommandBufferWithAllocator:self.allocator];

    id<MTL4RenderCommandEncoder> enc = [cb renderCommandEncoderWithDescriptor:rpd];
    enc.label = g_min_test ? @"MTL4TestClearPass" : @"HUDProbeClearPass";
    [enc endEncoding];

    [cb endCommandBuffer];
    [self.queue commit:&cb count:1];
    [self.queue signalDrawable:drawable];
    [drawable present];
}

@end

// ---------------------------------------------------------------------------
// Allocator-size probe (EMU_PROBE_ALLOC=1) — headless: no window, no HUD.
//
// Answers "how big is Metal 4 command memory, and how does it grow?". Metal
// offers no way to preset that size (MTL4CommandAllocatorDescriptor carries
// only a label), so the sole observable is MTL4CommandAllocator.allocatedSize
// — the byte size of the allocator's internal encoding heaps. Reports fixed
// creation overhead, growth per encoder switch, and whether reset() returns
// memory.
// ---------------------------------------------------------------------------
static void AllocReport(const char *tag, id<MTL4CommandAllocator> a) {
    uint64_t n = [a allocatedSize];
    plog("[alloc]   %-36s %14llu B  (%9.1f KiB)", tag,
         (unsigned long long)n, (double)n / 1024.0);
}

static void RunAllocProbe(void) {
    @autoreleasepool {
        id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
        if (!dev) { plog("[alloc] FAIL: no Metal device"); return; }
        plog("[alloc] device: %s", dev.name.UTF8String);
        plog("[alloc] Metal 无预设命令内存大小的接口 — MTL4CommandAllocatorDescriptor 只有 label，");
        plog("[alloc] 尺寸由驱动按需增长，只能事后用 allocatedSize 查询。");

        plog("[alloc] === 1. 创建开销 ===");
        id<MTL4CommandAllocator> a = [dev newCommandAllocator];
        AllocReport("newCommandAllocator", a);
        MTL4CommandAllocatorDescriptor *ad = [[MTL4CommandAllocatorDescriptor alloc] init];
        ad.label = @"allocProbe";
        NSError *err = nil;
        id<MTL4CommandAllocator> a2 = [dev newCommandAllocatorWithDescriptor:ad error:&err];
        if (a2) AllocReport("newCommandAllocatorWithDescriptor", a2);
        else plog("[alloc]   withDescriptor 失败: %s", SafeUTF8(err.localizedDescription));

        plog("[alloc] === 2. 生命周期（空命令缓冲区，不编码命令）===");
        id<MTL4CommandAllocator> la = [dev newCommandAllocator];
        id<MTL4CommandBuffer> lcb = [dev newCommandBuffer];
        AllocReport("创建后", la);
        AllocReport("newCommandBuffer 后", la);
        [lcb beginCommandBufferWithAllocator:la];
        AllocReport("beginCommandBuffer 后", la);
        [lcb endCommandBuffer];
        AllocReport("endCommandBuffer 后", la);
        [la reset];
        AllocReport("reset 后", la);
        plog("[alloc]   ↑ reset 只标记堆可复用，allocatedSize 不回落");

        plog("[alloc] === 3. 增长曲线 A: compute encoder 切换 ===");
        id<MTL4CommandAllocator> ga = [dev newCommandAllocator];
        id<MTL4CommandBuffer> gcb = [dev newCommandBuffer];
        [gcb beginCommandBufferWithAllocator:ga];
        uint64_t base = [ga allocatedSize];
        plog("[alloc]   begin 基线: %llu B", (unsigned long long)base);

        int ladder[16], nl = 0;
        if (g_alloc_grain) {
            for (int v = 1; v <= 64 && nl < 16; v = (v < 8) ? v + 1 : v * 2)
                ladder[nl++] = v;
        } else {
            const int def[] = { 10, 100, 1000, 5000, 20000 };
            for (int i = 0; i < 5; i++) ladder[nl++] = def[i];
        }
        // Cap the top mark: keep only ascending marks below the cap, then the cap.
        if (g_alloc_steps > 0) {
            int n = 0;
            while (n < nl && ladder[n] < g_alloc_steps) n++;
            ladder[n] = g_alloc_steps;
            nl = n + 1;
        }

        plog("[alloc]   %8s %16s %16s %14s", "encoders", "allocatedSize", "本步增量", "每 encoder");
        int prev = 0;
        uint64_t prev_s = base;
        for (int i = 0; i < nl; i++) {
            for (int n = prev; n < ladder[i]; n++) {
                id<MTL4ComputeCommandEncoder> e = [gcb computeCommandEncoder];
                [e endEncoding];
            }
            uint64_t s = [ga allocatedSize];
            plog("[alloc]   %8d %16llu %+16lld %14.1f B",
                 ladder[i], (unsigned long long)s, (long long)(s - prev_s),
                 (double)(s - prev_s) / (double)(ladder[i] - prev));
            prev = ladder[i];
            prev_s = s;
        }
        [gcb endCommandBuffer];
        AllocReport("endCommandBuffer 后", ga);
        [ga reset];
        AllocReport("reset 后", ga);

        plog("[alloc] === 4. 增长曲线 B: render pass（1920x1080 color attachment）===");
        MTLTextureDescriptor *td =
            [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                               width:1920 height:1080 mipmapped:NO];
        td.usage = MTLTextureUsageRenderTarget;
        td.storageMode = MTLStorageModePrivate;
        id<MTLTexture> tex = [dev newTextureWithDescriptor:td];
        if (!tex) {
            plog("[alloc]   纹理创建失败，跳过");
        } else {
            MTL4RenderPassDescriptor *rpd = [[MTL4RenderPassDescriptor alloc] init];
            MTLRenderPassColorAttachmentDescriptor *ca = rpd.colorAttachments[0];
            ca.texture = tex;
            ca.loadAction = MTLLoadActionClear;
            ca.clearColor = MTLClearColorMake(0.1, 0.2, 0.3, 1.0);

            id<MTL4CommandAllocator> ra = [dev newCommandAllocator];
            id<MTL4CommandBuffer> rcb = [dev newCommandBuffer];
            [rcb beginCommandBufferWithAllocator:ra];
            uint64_t rbase = [ra allocatedSize];
            plog("[alloc]   begin 基线: %llu B", (unsigned long long)rbase);

            const int rmarks[] = { 1, 10, 100, 1000 };
            plog("[alloc]   %8s %16s %16s %14s", "passes", "allocatedSize", "本步增量", "每 pass");
            int rprev = 0;
            uint64_t rprev_s = rbase;
            for (int i = 0; i < 4; i++) {
                for (int n = rprev; n < rmarks[i]; n++) {
                    id<MTL4RenderCommandEncoder> e = [rcb renderCommandEncoderWithDescriptor:rpd];
                    [e endEncoding];
                }
                uint64_t s = [ra allocatedSize];
                plog("[alloc]   %8d %16llu %+16lld %14.1f B",
                     rmarks[i], (unsigned long long)s, (long long)(s - rprev_s),
                     (double)(s - rprev_s) / (double)(rmarks[i] - rprev));
                rprev = rmarks[i];
                rprev_s = s;
            }
            [rcb endCommandBuffer];
            AllocReport("endCommandBuffer 后", ra);
            [ra reset];
            AllocReport("reset 后", ra);
        }

        plog("[alloc] 结论: 无预设尺寸，完全由 Metal 按需增长；allocatedSize 只增不减，");
        plog("[alloc]       reset 仅让堆可复用、不归还内存 —— 复用 allocator 是唯一的控量手段。");
    }
}

@interface AppDelegate : NSObject <NSApplicationDelegate, NSToolbarDelegate>
@property (nonatomic, strong) NSWindow *window;
@property (nonatomic, strong) TestView *view;
@property (nonatomic, strong) NSTimer *timer;
@property (nonatomic, strong) NSButton *hudButton;
@property (nonatomic) BOOL hudSynced;
@property (nonatomic) BOOL regDone;
@property (nonatomic) int seconds;
@property (nonatomic) int tick;
@end

@implementation AppDelegate

- (void)applicationDidFinishLaunching:(NSNotification *)note {
    int seconds = 6;
    const char *s = getenv("EMU_PROBE_SECONDS");
    if (s && s[0]) seconds = atoi(s);
    self.seconds = seconds;

    // Minimal-test path (EMU_PROBE_MIN=1): bare Metal 4 clear pass, no HUD,
    // no metrics, no menu — the former mtl4_min_test.m behaviour.
    if (g_min_test) { [self startMinimalTest]; return; }

    // Standard main menu — must exist before the first CAMetalLayer is created:
    // libMTLHud attaches its "Metal HUD" menu to NSApp.mainMenu when the HUD
    // initializes, so without one the system menu bar shows no HUD entry.
    NSMenu *mainMenu = [[NSMenu alloc] init];
    NSMenuItem *appItem = [[NSMenuItem alloc] init];
    [mainMenu addItem:appItem];
    NSMenu *appMenu = [[NSMenu alloc] init];
    [appMenu addItemWithTitle:@"Quit mtl4_probe" action:@selector(terminate:) keyEquivalent:@"q"];
    appItem.submenu = appMenu;
    NSMenuItem *winItem = [[NSMenuItem alloc] init];
    [mainMenu addItem:winItem];
    NSMenu *winMenu = [[NSMenu alloc] initWithTitle:@"Window"];
    winItem.submenu = winMenu;
    NSApp.mainMenu = mainMenu;
    plog("[probe] mainMenu set (%lu top-level items)", (unsigned long)mainMenu.numberOfItems);

    NSRect rect = NSMakeRect(0, 0, 640, 512);
    self.window = [[NSWindow alloc] initWithContentRect:rect
                                              styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable
                                                backing:NSBackingStoreBuffered
                                                  defer:NO];
    [self.window setTitle:[NSString stringWithFormat:@"HUD probe mode %d", g_mode]];
    [self.window center];
    [self.window setLevel:NSFloatingWindowLevel];
    [self.window orderFrontRegardless];
    [self.window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
    plog("[probe] window frame=(%.0f,%.0f %.0fx%.0f) num=%ld",
         self.window.frame.origin.x, self.window.frame.origin.y,
         self.window.frame.size.width, self.window.frame.size.height,
         (long)[self.window windowNumber]);

    self.view = [[TestView alloc] initWithFrame:rect];
    self.window.contentView = self.view;

    // Titlebar Metal HUD toggle (NSToolbar button reflecting MTLHUDService.enabled)
    NSToolbar *tb = [[NSToolbar alloc] initWithIdentifier:@"HUDProbeToolbar"];
    tb.delegate = self;
    tb.displayMode = NSToolbarDisplayModeIconOnly;
    tb.allowsUserCustomization = NO;
    self.window.toolbar = tb;
    [self.window setToolbarStyle:NSWindowToolbarStyleUnified];

    usleep(300 * 1000); // let the layer appear

    id hud = HUDInstance();
    plog("[probe] HUD instance=%p", hud);
    if (!hud) { plog("[probe] no HUD — is MTL_HUD_ENABLED set?"); [NSApp terminate:nil]; return; }
    if (!getenv("MTL_HUD_ELEMENTS_OTHERS")) {
        plog("[probe] WARNING: MTL_HUD_ELEMENTS_OTHERS not set — Custom Metrics "
             "will render empty (set com.emu.power-pdtr,com.emu.power-gpu)");
    }

    if (getenv("EMU_PROBE_DUMP_TEXT")) DumpLibMTLHudText();

    if (getenv("EMU_PROBE_DUMP")) {
        DumpMethods(objc_lookUpClass("_CADeveloperHUDProperties"), NO);
        DumpMethods(objc_lookUpClass("_CADeveloperHUDProperties"), YES);
        DumpMethods(objc_lookUpClass("FPMTLMetricsClientMetricCollection"), NO);
        DumpMethods(objc_lookUpClass("FPMTLMetricsClientMetricCollection"), YES);
        DumpMethods(objc_lookUpClass("FPMTLMetricsClientMetricDescriptor"), NO);
        DumpMethods(objc_lookUpClass("FPMTLMetricsClientMetricDescriptor"), YES);
        DumpMethods(objc_lookUpClass("FPMTLMetricsClientMetricValue"), NO);
        DumpMethods(objc_lookUpClass("FPMTLMetricsClientMetricValue"), YES);
        DumpMethods(objc_lookUpClass("FPMTLMetricsServiceInternal"), NO);
        DumpMethods(objc_lookUpClass("FPMTLMetricsServiceInternalHUD"), NO);
        DumpMethods(objc_lookUpClass("MTLHUDService"), NO);
        DumpMethods(objc_lookUpClass("MTLHUDService"), YES);
        DumpMethods(objc_lookUpClass("HUDUserClientMainWindow"), NO);
        DumpMethods(objc_lookUpClass("HUDUserClientWindow"), NO);
        DumpMethods(objc_lookUpClass("HUDUserClientMetric"), NO);
        DumpMethods(objc_lookUpClass("HUDUserClientMetricGroup"), NO);
    }
    if (getenv("EMU_PROBE_IMPS")) {
        DumpIMPs(objc_lookUpClass("HUDUserClientMetric"), NO);
        DumpIMPs(objc_lookUpClass("HUDUserClientWindow"), NO);
        DumpIMPs(objc_lookUpClass("HUDUserClientMainWindow"), NO);
        DumpIMPs(objc_lookUpClass("MTLHUDService"), NO);
        DumpIMPs(objc_lookUpClass("MTLHUDService"), YES);
        DumpIMPs(objc_lookUpClass("HUDUserClientMetricGroup"), NO);
        DumpIMPs(objc_lookUpClass("FPMTLMetricsClientMetricCollection"), NO);
    }

    if (!g_delay_reg) {
        EnsureMetrics(hud);
        UpdateLabels(hud, 13.45, 0.28, 538.0);
    } else {
        // Metric registration is deferred to the first update tick (mode11
        // path, once MTLHUDService exists); labels can attach right away.
        UpdateLabels(hud, 13.45, 0.28, 538.0);
        plog("[probe] registration deferred until MTLHUDService exists");
    }

    self.timer = [NSTimer timerWithTimeInterval:1.0 / 120.0
                                         target:self
                                       selector:@selector(tick:)
                                       userInfo:nil
                                        repeats:YES];
    [[NSRunLoop mainRunLoop] addTimer:self.timer forMode:NSRunLoopCommonModes];
    plog("[probe] running %d s", seconds);
}

// Bare Metal 4 minimal test — the former mtl4_min_test.m path. No HUD, no
// menu, no metrics: a clear pass in a small window for g_min_frames frames,
// then exit. Reproduces the MTL4 capture scenario gpucapture/Xcode exercise.
- (void)startMinimalTest {
    NSRect rect = NSMakeRect(0, 0, 320, 180);
    self.window = [[NSWindow alloc] initWithContentRect:rect
                                              styleMask:NSWindowStyleMaskTitled
                                                backing:NSBackingStoreBuffered
                                                  defer:NO];
    [self.window setTitle:[NSString stringWithFormat:@"MTL4 min test (%d frames)", g_min_frames]];
    self.view = [[TestView alloc] initWithFrame:rect];
    self.window.contentView = self.view;
    [self.window makeKeyAndOrderFront:nil];

    self.timer = [NSTimer timerWithTimeInterval:1.0 / 120.0
                                         target:self
                                       selector:@selector(tick:)
                                       userInfo:nil
                                        repeats:YES];
    [[NSRunLoop mainRunLoop] addTimer:self.timer forMode:NSRunLoopCommonModes];
    plog("[min] started %d frames", g_min_frames);
}

- (NSArray<NSToolbarItemIdentifier> *)toolbarAllowedItemIdentifiers:(NSToolbar *)toolbar {
    return @[@"HUDToggle", NSToolbarFlexibleSpaceItemIdentifier];
}

- (NSArray<NSToolbarItemIdentifier> *)toolbarDefaultItemIdentifiers:(NSToolbar *)toolbar {
    return @[@"HUDToggle", NSToolbarFlexibleSpaceItemIdentifier];
}

- (NSToolbarItem *)toolbar:(NSToolbar *)toolbar
    itemForItemIdentifier:(NSToolbarItemIdentifier)itemIdentifier
willBeInsertedIntoToolbar:(BOOL)flag {
    if ([itemIdentifier isEqualToString:@"HUDToggle"]) {
        NSToolbarItem *item = [[NSToolbarItem alloc] initWithItemIdentifier:itemIdentifier];
        item.label = @"Metal HUD";
        item.paletteLabel = @"Metal HUD";
        item.toolTip = @"Toggle the Metal performance HUD overlay";
        NSButton *btn = [NSButton buttonWithTitle:@"Metal HUD: ON"
                                           target:self
                                           action:@selector(toggleHUD:)];
        btn.bezelStyle = NSBezelStyleTexturedRounded;
        [btn sizeToFit];
        self.hudButton = btn;
        item.view = btn;
        return item;
    }
    return nil;
}

- (void)toggleHUD:(NSButton *)sender {
    id hud = HUDInstance();
    id hs = GetIvar(hud, "_hudService");
    if (!hs) { plog("[probe] toggle: no hudService yet"); return; }
    BOOL cur = SafeBoolGet(hs, "enabled");
    BOOL next = !cur;
    ((void (*)(id, SEL, BOOL))objc_msgSend)(hs, sel_registerName("setEnabled:"), next);
    sender.title = next ? @"Metal HUD: ON" : @"Metal HUD: OFF";
    [sender sizeToFit];
    plog("[probe] HUD toggle %s -> %s (hs=%p enabled=%d)", cur ? "ON" : "OFF",
         next ? "ON" : "OFF", hs, SafeBoolGet(hs, "enabled"));
}

- (void)tick:(NSTimer *)timer {
    [self.view renderFrame:self.tick];
    self.tick++;

    // Minimal test: no HUD work at all, exit once the frame budget is spent.
    if (g_min_test) {
        if (self.tick >= g_min_frames) {
            [timer invalidate];
            plog("[min] done all frames");
            [NSApp terminate:nil];
        }
        return;
    }

    // Sync titlebar button once MTLHUDService exists (it is lazy-initialized)
    if (!self.hudSynced && self.hudButton) {
        id hud = HUDInstance();
        id hs = GetIvar(hud, "_hudService");
        if (hs) {
            BOOL en = SafeBoolGet(hs, "enabled");
            self.hudButton.title = en ? @"Metal HUD: ON" : @"Metal HUD: OFF";
            [self.hudButton sizeToFit];
            self.hudSynced = YES;
            plog("[probe] hudService ready, enabled=%d", en);
        }
    }

    // mode 14: auto-verify MTLHUDService.setEnabled: toggles the overlay
    if (g_mode == 14) {
        id hud = HUDInstance();
        id hs = GetIvar(hud, "_hudService");
        if (hs) {
            if (self.tick == 240) {
                SaveScreenshot(self.window, "/tmp/mtl4_probe_mode14_on.png");
                ((void (*)(id, SEL, BOOL))objc_msgSend)(hs,
                    sel_registerName("setEnabled:"), NO);
                plog("[probe] mode14 setEnabled:NO -> enabled=%d", SafeBoolGet(hs, "enabled"));
            } else if (self.tick == 420) {
                SaveScreenshot(self.window, "/tmp/mtl4_probe_mode14_off.png");
                ((void (*)(id, SEL, BOOL))objc_msgSend)(hs,
                    sel_registerName("setEnabled:"), YES);
                plog("[probe] mode14 setEnabled:YES -> enabled=%d", SafeBoolGet(hs, "enabled"));
            } else if (self.tick == 600) {
                SaveScreenshot(self.window, "/tmp/mtl4_probe_mode14_back.png");
            }
        }
    }

    // ~10 Hz HUD data refresh; values change halfway to test updates
    if (self.tick % 12 == 0) {
        double pdtr = self.tick < 24 ? 13.45 : 41.2;
        double gpu = self.tick < 24 ? 0.28 : 12.8;
        double mhz = self.tick < 24 ? 538.0 : 1890.0;
        id hud = HUDInstance();
        if (g_mode == 6)
            ((void (*)(id, SEL, id, id))objc_msgSend)(hud,
                sel_registerName("updateLabel:value:"), L_PDTR,
                [NSString stringWithFormat:@"PDTR  %6.1f W", pdtr]);
        else if (g_mode == 4)
            DirectWindowUpdate(hud, pdtr, gpu, mhz);
        else if (hud)
            UpdateMetrics(hud, pdtr, gpu, mhz);
    }

    if (self.tick >= self.seconds * 120) {
        [timer invalidate];
        id hud = HUDInstance();
        if (getenv("EMU_PROBE_DIAG")) {
            DiagnoseMetrics(hud);
            DumpIvars(hud);
            DumpIvars(g_gm);
            id hs = GetIvar(hud, "_hudService");
            plog("[diag] hudService=%p class=%s", hs, hs ? class_getName([hs class]) : "?");
            if (hs) {
                id elems = SafeMsg(hs, "elements");
                plog("[diag] hudService.elements class=%s count=%lu",
                     elems ? class_getName([elems class]) : "?",
                     elems && [elems respondsToSelector:@selector(count)] ?
                     (unsigned long)[(NSArray *)elems count] : 0UL);
                if ([elems isKindOfClass:[NSArray class]]) {
                    for (id e in (NSArray *)elems) {
                        plog("[diag]   element %s class=%s enabled=%d",
                             SafeUTF8(SafeMsg(e, "identifier")),
                             e ? class_getName([e class]) : "?",
                             SafeBoolGet(e, "enabled"));
                        id me = SafeMsgArg(e, "getMetric:", L_PDTR);
                        plog("[diag]     getMetric pdtr=%p gpu=%p",
                             me, SafeMsgArg(e, "getMetric:", L_GPU));
                    }
                }
                DumpIvars(hs);
            }
            id wins = GetIvar(hs, "_windows");
            id mainWin = [wins objectForKey:@"com.apple.hud.overlay.main"];
            plog("[diag] mainWindow=%p class=%s", mainWin, mainWin ? class_getName([mainWin class]) : "?");
            id idmap = GetIvar(hs, "_identifierToMetric");
            if ([idmap isKindOfClass:[NSDictionary class]]) {
                for (NSString *k in [(NSDictionary *)idmap allKeys])
                    if ([k hasPrefix:@"com.emu."] || [k hasPrefix:@"com.apple.hud-stat.fps"])
                        plog("[diag] _identifierToMetric %s = %llu", [k UTF8String],
                             (unsigned long long)[[idmap objectForKey:k] unsignedLongLongValue]);
                plog("[diag] _identifierToMetric count=%lu",
                     (unsigned long)[(NSDictionary *)idmap count]);
            }
            id wgroups = GetIvar(mainWin, "_metrics");
            if ([wgroups isKindOfClass:[NSDictionary class]]) {
                @try {
                    for (NSString *gk in [(NSDictionary *)wgroups allKeys]) {
                        id g = [wgroups objectForKey:gk];
                        plog("[diag] window group %@ class=%s cat=%u enabled=%d",
                             gk, g ? class_getName([g class]) : "?",
                             [g respondsToSelector:@selector(category)] ? (unsigned int)[g category] : 0u,
                             SafeBoolGet(g, "enabled"));
                        id gms = SafeMsg(g, "metrics");
                        if ([gms isKindOfClass:[NSArray class]]) {
                            for (id m in (NSArray *)gms)
                                plog("[diag]   group metric %s bridged=%d enabled=%d",
                                     SafeUTF8(SafeMsg(m, "displayName")),
                                     SafeBoolGet(m, "bridged"), SafeBoolGet(m, "enabled"));
                        }
                    }
                } @catch (NSException *e) {
                    plog("[diag] window group dump exception %s", SafeUTF8([e description]));
                }
            }
            id wmap = GetIvar(mainWin, "_map");
            for (NSString *k in @[L_PDTR, L_GPU]) {
                id m = [wmap objectForKey:k];
                plog("[diag] metric %s -> %p class=%s", [k UTF8String], m,
                     m ? class_getName([m class]) : "?");
                if (m) DumpIvars(m);
            }
            for (NSString *k in @[@"com.apple.hud-stat.fps"]) {
                id m = [wmap objectForKey:k];
                plog("[diag] REF metric %s -> %p class=%s", [k UTF8String], m,
                     m ? class_getName([m class]) : "?");
                if (m) DumpIvars(m);
            }
        }
        char shot[1024];
        const char *sp = getenv("EMU_PROBE_SHOT");
        if (sp && sp[0]) {
            snprintf(shot, sizeof(shot), "%s", sp);
        } else {
            snprintf(shot, sizeof(shot), "/tmp/mtl4_probe_mode%d.png", g_mode);
        }
        SaveScreenshot(self.window, shot);
        plog("[probe] done mode=%d", g_mode);
        [NSApp terminate:nil];
    }
}

@end

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        const char *mn = getenv("EMU_PROBE_MIN");
        g_min_test = (mn && mn[0] && atoi(mn) != 0) ? 1 : 0;
        if (g_min_test && argc > 1) {
            int f = atoi(argv[1]);
            if (f > 0) g_min_frames = f;
        }

        // Allocator-size probe: fully headless (no window, no HUD, no run loop),
        // so it dispatches before NSApplication is created.
        const char *at = getenv("EMU_PROBE_ALLOC");
        g_alloc_test = (at && at[0] && atoi(at) != 0) ? 1 : 0;
        const char *as = getenv("EMU_PROBE_ALLOC_STEPS");
        if (as && as[0]) g_alloc_steps = atoi(as);
        const char *ag = getenv("EMU_PROBE_ALLOC_GRAIN");
        g_alloc_grain = (ag && ag[0] && atoi(ag) != 0) ? 1 : 0;
        if (g_alloc_test) {
            plog("[alloc] pid=%d grain=%d steps=%d", getpid(), g_alloc_grain, g_alloc_steps);
            RunAllocProbe();
            return 0;
        }

        const char *m = getenv("EMU_PROBE_MODE");
        g_mode = m ? atoi(m) : 0;
        // mode 0 registers inside applicationDidFinishLaunching, before
        // MTLHUDService (lazy) exists: registration succeeds but Custom
        // Metrics never renders. Delay registration to the first tick after
        // the HUD service is ready — same timing mode 11 uses successfully.
        if (g_mode == 0) g_delay_reg = 1;
        const char *vt = getenv("EMU_PROBE_VISUAL_TYPE");
        g_visual_type = vt ? (unsigned int)atoi(vt) : 0;

        if (g_min_test)
            plog("[min] mode=min frames=%d pid=%d", g_min_frames, getpid());
        else
            plog("[probe] mode=%d pid=%d", g_mode, getpid());

        NSApplication *app = [NSApplication sharedApplication];
        AppDelegate *delegate = [[AppDelegate alloc] init];
        app.delegate = delegate;
        [app run];
    }
    return 0;
}
