// cd_plugin.m — Crimson Desert 运行时插件（S1：只读纹理探针）
//
// 工作线：AGENTS.md §9.6「运行时注入路线，第一步：先量」
// 完整取证仅 CD_TEXPROBE=1；曝光覆盖/fast-math/HUD修复等功能独立开启。
// 构建：./build.sh            运行：CD_TEXPROBE=1 ./run.sh
// 日志：~/Library/Logs/cd-plugin/texprobe-<pid>.log
//
// 只做采集，不做任何纹理修改/降采样（那是 S3）。bypass 段留空位。
//
// 实现要点：
//   - 不硬编码类名：objc_getClassList 枚举所有类，按「是否实现目标 selector」+「是否
//     conform MTLDevice / MTLHeap」判定入口，再 imp_implementationWithBlock 逐类替换。
//   - 四个（实为六个，含缓冲区/堆 offset 变体）创建入口全覆盖；同一 selector 在不同类上
//     有不同实现时分别挂，靠线程内重入计数避免 super 转发造成的重复计数。
//   - 聚合键 = (入口, pixelFormat, w, h, mips, samples, type, usage, storageMode)，
//     只输出聚合表（Top 30），不逐条打日志。

// 只依赖 libobjc + libSystem：不链 Foundation/Metal，避免插入库改变游戏的加载顺序。
#import <objc/runtime.h>
#include <execinfo.h>
#include <dlfcn.h>

// 不链 CoreGraphics，但需要按 ABI 传 CGRect/CGSize：布局与系统一致即可。
typedef struct { double x, y; } cd_point;
typedef struct { double width, height; } cd_size;
typedef struct { cd_point origin; cd_size size; } cd_rect;
#import <objc/message.h>

#include <errno.h>
#include <CommonCrypto/CommonDigest.h>
#include <Block.h>
#include <CoreFoundation/CoreFoundation.h>
#include <CoreGraphics/CoreGraphics.h>
#include <dispatch/dispatch.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <mach-o/nlist.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

// 只链 libobjc + libSystem（不链 Foundation），NSUInteger 按 ABI 等价本地定义
typedef unsigned long cd_uword;

// ---------------------------------------------------------------------------
// 0. 开关（E2：显式 opt-in，缺失即全关）
// ---------------------------------------------------------------------------

static int env_on(const char *name) {
    const char *v = getenv(name);
    if (!v || v[0] == '\0') return 0;
    return strcmp(v, "0") != 0;
}

// ---------------------------------------------------------------------------
// 1. 日志
// ---------------------------------------------------------------------------

#define LOG_SUBDIR "Library/Logs/cd-plugin"

static FILE *g_log = NULL;
static pthread_mutex_t g_log_mu = PTHREAD_MUTEX_INITIALIZER;
static char g_log_path[1024];

static void tlog(const char *fmt, ...) {
    if (!g_log) return;
    pthread_mutex_lock(&g_log_mu);
    va_list ap;
    va_start(ap, fmt);
    vfprintf(g_log, fmt, ap);
    va_end(ap);
    fputc('\n', g_log);
    fflush(g_log);
    pthread_mutex_unlock(&g_log_mu);
}

static void open_log(void) {
    const char *home = getenv("HOME");
    char dir[1024];
    if (!home) home = "/tmp";
    snprintf(dir, sizeof(dir), "%s/" LOG_SUBDIR, home);
    // 逐级建目录（Library 一定存在，cd-plugin 可能不存在）
    mkdir(dir, 0755);
    snprintf(g_log_path, sizeof(g_log_path), "%s/texprobe-%d.log", dir, (int)getpid());
    g_log = fopen(g_log_path, "a");
}

// ---------------------------------------------------------------------------
// 2. pixelFormat → (块宽, 块高, 字节/块)
// ---------------------------------------------------------------------------

typedef struct {
    uint32_t fmt;
    const char *name;
    uint32_t bw, bh, bytes;
} fmt_desc;

// 只列 macOS 上实际可能出现的格式；未命中的落 unknown(N)，按 4B/px 保守估算并单独告警。
static const fmt_desc kFmts[] = {
    {0, "Invalid", 1, 1, 0},
    {1, "A8Unorm", 1, 1, 1},
    {10, "R8Unorm", 1, 1, 1},
    {11, "R8Unorm_sRGB", 1, 1, 1},
    {12, "R8Snorm", 1, 1, 1},
    {13, "R8Uint", 1, 1, 1},
    {14, "R8Sint", 1, 1, 1},
    {20, "R16Unorm", 1, 1, 2},
    {22, "R16Snorm", 1, 1, 2},
    {23, "R16Uint", 1, 1, 2},
    {24, "R16Sint", 1, 1, 2},
    {25, "R16Float", 1, 1, 2},
    {30, "RG8Unorm", 1, 1, 2},
    {31, "RG8Unorm_sRGB", 1, 1, 2},
    {32, "RG8Snorm", 1, 1, 2},
    {33, "RG8Uint", 1, 1, 2},
    {34, "RG8Sint", 1, 1, 2},
    {40, "B5G6R5Unorm", 1, 1, 2},
    {41, "A1BGR5Unorm", 1, 1, 2},
    {42, "ABGR4Unorm", 1, 1, 2},
    {43, "BGR5A1Unorm", 1, 1, 2},
    {53, "R32Uint", 1, 1, 4},
    {54, "R32Sint", 1, 1, 4},
    {55, "R32Float", 1, 1, 4},
    {60, "RG16Unorm", 1, 1, 4},
    {62, "RG16Snorm", 1, 1, 4},
    {63, "RG16Uint", 1, 1, 4},
    {64, "RG16Sint", 1, 1, 4},
    {65, "RG16Float", 1, 1, 4},
    {70, "RGBA8Unorm", 1, 1, 4},
    {71, "RGBA8Unorm_sRGB", 1, 1, 4},
    {72, "RGBA8Snorm", 1, 1, 4},
    {73, "RGBA8Uint", 1, 1, 4},
    {74, "RGBA8Sint", 1, 1, 4},
    {80, "BGRA8Unorm", 1, 1, 4},
    {81, "BGRA8Unorm_sRGB", 1, 1, 4},
    {90, "RGB10A2Unorm", 1, 1, 4},
    {91, "RGB10A2Uint", 1, 1, 4},
    {92, "RG11B10Float", 1, 1, 4},
    {93, "RGB9E5Float", 1, 1, 4},
    {94, "BGR10A2Unorm", 1, 1, 4},
    {103, "RG32Uint", 1, 1, 8},
    {104, "RG32Sint", 1, 1, 8},
    {105, "RG32Float", 1, 1, 8},
    {110, "RGBA16Unorm", 1, 1, 8},
    {112, "RGBA16Snorm", 1, 1, 8},
    {113, "RGBA16Uint", 1, 1, 8},
    {114, "RGBA16Sint", 1, 1, 8},
    {115, "RGBA16Float", 1, 1, 8},
    {123, "RGBA32Uint", 1, 1, 16},
    {124, "RGBA32Sint", 1, 1, 16},
    {125, "RGBA32Float", 1, 1, 16},
    {130, "BC1_RGBA", 4, 4, 8},
    {131, "BC1_RGBA_sRGB", 4, 4, 8},
    {132, "BC2_RGBA", 4, 4, 16},
    {133, "BC2_RGBA_sRGB", 4, 4, 16},
    {134, "BC3_RGBA", 4, 4, 16},
    {135, "BC3_RGBA_sRGB", 4, 4, 16},
    {140, "BC4_RUnorm", 4, 4, 8},
    {141, "BC4_RSnorm", 4, 4, 8},
    {142, "BC5_RGUnorm", 4, 4, 16},
    {143, "BC5_RGSnorm", 4, 4, 16},
    {150, "BC6H_RGBFloat", 4, 4, 16},
    {151, "BC6H_RGBUfloat", 4, 4, 16},
    {152, "BC7_RGBAUnorm", 4, 4, 16},
    {153, "BC7_RGBAUnorm_sRGB", 4, 4, 16},
    {170, "EAC_R11Unorm", 4, 4, 8},
    {172, "EAC_RG11Unorm", 4, 4, 16},
    {174, "EAC_RGBA8", 4, 4, 16},
    {178, "ETC2_RGB", 4, 4, 8},
    {180, "ETC2_RGBA", 4, 4, 16},
    {182, "ETC2_RGB_A1", 4, 4, 8},
    {240, "GBGR422", 1, 1, 2},
    {241, "BGRG422", 1, 1, 2},
    {250, "Depth16Unorm", 1, 1, 2},
    {252, "Depth32Float", 1, 1, 4},
    {253, "Stencil8", 1, 1, 1},
    {255, "Depth24Unorm_Stencil8", 1, 1, 4},
    {260, "Depth32Float_Stencil8", 1, 1, 8},
    {261, "X32_Stencil8", 1, 1, 4},
    {262, "X24_Stencil8", 1, 1, 4},
    {552, "BGRA10_XR", 1, 1, 4},
    {553, "BGRA10_XR_sRGB", 1, 1, 4},
    {554, "BGR10_XR", 1, 1, 4},
    {555, "BGR10_XR_sRGB", 1, 1, 4},
};

#define NFMT (sizeof(kFmts) / sizeof(kFmts[0]))

static const fmt_desc *lookup_fmt(uint32_t fmt) {
    // kFmts 按 fmt 升序，二分
    uint32_t lo = 0, hi = (uint32_t)NFMT;
    while (lo < hi) {
        uint32_t mid = (lo + hi) / 2;
        if (kFmts[mid].fmt == fmt) return &kFmts[mid];
        if (kFmts[mid].fmt < fmt) lo = mid + 1; else hi = mid;
    }
    return NULL;
}

static const char *fmt_name(uint32_t fmt, char *buf, size_t n) {
    const fmt_desc *d = lookup_fmt(fmt);
    if (d) return d->name;
    snprintf(buf, n, "unknown(%u)", fmt);
    return buf;
}

// ---------------------------------------------------------------------------
// 3. 聚合
// ---------------------------------------------------------------------------

enum {
    SRC_DEV_DESC = 0,
    SRC_DEV_IOSURF,
    SRC_DEV_OFFSET,      // newTextureWithDescriptor:offset:bytesPerRow:
    SRC_DEV_OFFSET_IMG,  // newTextureWithDescriptor:offset:bytesPerRow:bytesPerImage:
    SRC_HEAP_DESC,       // -[MTLHeap newTextureWithDescriptor:]
    SRC_HEAP_OFFSET,     // -[MTLHeap newTextureWithDescriptor:offset:]
    SRC_BUFFER_OFFSET,   // -[MTLBuffer newTextureWithDescriptor:offset:bytesPerRow:]
    SRC_DEV_TENSOR,      // Metal 4: -[MTLDevice newTensorWithDescriptor:error:]
    SRC_RESIDENCY,       // Metal 4: MTLResidencySet 的创建/添加（只做 hook 记账，不参与纹理计数）
    SRC_LIB_DATA,        // newLibraryWithData:error:（预编译 metallib）
    SRC_LIB_SOURCE,      // newLibraryWithSource:options:error:（运行时 MSL 编译）
    SRC_LIB_FILE,        // newLibraryWithFile:error:
    SRC_ARCHIVE,         // newBinaryArchiveWithDescriptor:error:
    SRC_PL_RENDER_ERR,   // newRenderPipelineStateWithDescriptor:error:
    SRC_PL_RENDER_REFL,  // …options:reflection:error:
    SRC_PL_COMPUTE_REFL, // newComputePipelineStateWithDescriptor:options:reflection:error:
    SRC_PL4_ASYNC,       // MTL4Compiler …completionHandler:（异步）
    SRC_PL_M4_SYNC,      // MTL4Compiler …:error:（同步）
    SRC_COUNT
};

static const char *const kSrcName[SRC_COUNT] = {
    "device-desc", "device-iosurface", "device-offset", "device-offset-img",
    "heap-desc", "heap-offset", "buffer-offset", "device-tensor", "residency-set",
    "lib-data", "lib-source", "lib-file", "binary-archive",
    "pl-render", "pl-render-refl", "pl-compute-refl", "pl4-async", "pl-m4-sync",
};

typedef struct {
    uint8_t used;
    uint8_t src;
    uint32_t fmt, w, h, depth, mips, samples, layers, ttype, usage, storage;
    uint64_t bytes;
    uint64_t count;
    uint64_t first_ms;   // 首次出现（相对启动，毫秒）—— 区分启动加载 / 流式加载
} agg_t;

#define AGG_CAP 8192
static agg_t g_agg[AGG_CAP];
static int g_agg_used = 0;
static uint64_t g_agg_dropped = 0;
static pthread_mutex_t g_agg_mu = PTHREAD_MUTEX_INITIALIZER;

static uint64_t g_total = 0;
static uint64_t g_src_count[SRC_COUNT];
static uint64_t g_src_bytes[SRC_COUNT];
static uint64_t g_heap_used_sum = 0;
static uint64_t g_memless_n = 0;
// ---- 视图探针：视图共享父分配，若父分配来自别的机制，靠这里暴露 ----
static uint64_t g_view_calls = 0, g_view_leaves = 0;
static char g_view_sizes[6][48];
static int g_view_sizes_n = 0;
// MTLTextureViewPool（bindless / buffer-backed 纹理）
static uint64_t g_tvp_buf = 0, g_tvp_tex = 0;
static char g_tvp_shapes[8][56];
static int g_tvp_shapes_n = 0;
   // Memoryless 纹理条数（只存在 tile memory，字节按 0 计）
static int g_fi_mode = 0;
static uint64_t g_fi_tw = 0, g_fi_th = 0;         // 目标尺寸
static uint64_t g_fi_orig[4][2];
static int g_fi_orig_n = 0; // 引擎原始输出尺寸（用于匹配它自建的输出纹理）
static uint64_t g_last_dw_w = 0, g_last_dw_h = 0; // 最近一次 drawable 尺寸                       // 引擎原本要的 contentsScale（max）
static struct { void *layer; double w, h; } g_layer_fix[8];
static uint64_t g_unknown_fmt[8];  // 出现过的未知格式值（最多记 8 个）
static int g_unknown_fmt_n = 0;

// 定义在第 6 节，报告里要读
static int g_hook_classes[SRC_COUNT];

// ---- 失焦鼠标保护（第 8 节实现，报告里要读）----
static int g_mg_on = 0;
static int g_probe_on = 0;          // CD_TEXPROBE 是否开启（决定是否写完整报告）
static int g_shader_trace = 0;      // 只读源码/文件来源取证，独立于完整探针
static __thread uint64_t st_parent;
static int g_mg_front = 1;
static uint64_t g_mg_warps, g_mg_blocked, g_mg_assoc_fix, g_mg_hides, g_mg_restores;
static int g_kb_on = 0;
static uint64_t g_kb_stripped = 0;

// ---- 缓冲区 / 堆创建探针 ----
// 进图后纹理创建数几乎不涨，但 Metal 占用涨了 1.7GB。若这部分来自 MTLBuffer
// （流式世界数据）或 MTLHeap，纹理 hook 完全看不到，必须单独记账。
enum {
    BUFK_DEV = 0,      // -[MTLDevice newBufferWithLength:options:]
    BUFK_HEAP,         // -[MTLHeap newBufferWithLength:options:offset:]（placement heap 子分配）
    BUFK_NOCOPY,       // -[MTLDevice newBufferWithBytesNoCopy:length:options:deallocator:]
    BUFK_BYTES,        // -[MTLDevice newBufferWithBytes:length:options:]（一次性上传）
    BUFK_SCRATCH,      // -[MTLDevice newScratchBufferWithMinimumSize:]（私有 API，运行时探测）
    BUFK_COUNT
};
static const char *const kBufKindName[BUFK_COUNT] = {
    "device-length", "heap-placement", "device-nocopy", "device-bytes", "device-scratch",
};
static uint64_t g_buf_kind_calls[BUFK_COUNT];
static uint64_t g_buf_kind_bytes[BUFK_COUNT];

typedef struct {
    uint8_t kind;
    uint8_t used;
    uint64_t len;      // 精确长度
    uint64_t count;
    uint64_t bytes;
    uint64_t first_ms; // 首次出现（相对启动）
} bufbin_t;
#define BUFBIN_CAP 48
static bufbin_t g_buf_bin[BUFBIN_CAP];
static int g_buf_bin_n = 0;
static uint64_t g_buf_calls = 0, g_buf_bytes = 0, g_buf_dropped = 0;
static uint64_t g_heap_new_calls = 0, g_heap_new_bytes = 0;
static pthread_mutex_t g_buf_mu = PTHREAD_MUTEX_INITIALIZER;

static struct timespec g_start;   // 进程启动基准（ctor 里赋值）

static int chain_responds(Class cls, SEL sel);          // 定义在第 6 节
static cd_uword msg_u(id o, SEL s);                     // 定义在第 4 节
static void copy_str_prop(id obj, SEL sel, char *buf, size_t n);   // 定义在第 4 节

static uint64_t now_ms(void) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    int64_t ms = ((int64_t)now.tv_sec - (int64_t)g_start.tv_sec) * 1000 +
                 ((int64_t)now.tv_nsec - (int64_t)g_start.tv_nsec) / 1000000;
    return ms > 0 ? (uint64_t)ms : 0;
}

// 大 buffer 头部快照：判断世界数据是不是 BC 压缩块 / 带 DDS 头。
// Private 存储的 buffer 读不到 contents（返回 NULL），只能记 storageMode + label。
typedef struct {
    int used;
    int kind;
    uint8_t era;       // 0=启动期(<60s) 1=进图后
    uint64_t len;
    uint64_t first_ms;
    int storage;
    int readable;
    int dump_len;
    char label[48];
    uint8_t dump[96];
    id obj;            // retain 住，报告期再读（创建瞬间内容通常全 0）
} bigbuf_t;
#define BIGBUF_CAP 24   // 启动期会先用满 8 个槽，必须留出进图后的位置
static bigbuf_t g_bigbuf[BIGBUF_CAP];
static int g_bigbuf_n = 0;
#define BIGBUF_MIN (8u * 1024u * 1024u)
// 分段：启动期（<60s）与进图后（>=60s）分别留样本。
// 只按 (kind,len) 去重会让第一份样本永远是启动时那块空的池子，看不到流式加载。
#define BIGBUF_ERA_MS 60000u

static void bigbuf_capture(int kind, id buf, uint64_t len) {
    if (!buf || len < BIGBUF_MIN) return;
    uint64_t t = now_ms();
    int era = t >= BIGBUF_ERA_MS ? 1 : 0;
    int slot = -1;
    pthread_mutex_lock(&g_buf_mu);
    for (int i = 0; i < g_bigbuf_n; i++)
        if (g_bigbuf[i].kind == kind && g_bigbuf[i].len == len &&
            g_bigbuf[i].era == era) { slot = i; break; }
    if (slot < 0) {
        if (g_bigbuf_n >= BIGBUF_CAP) { pthread_mutex_unlock(&g_buf_mu); return; }
        slot = g_bigbuf_n++;
        memset(&g_bigbuf[slot], 0, sizeof(g_bigbuf[slot]));
        g_bigbuf[slot].used = 1;
        g_bigbuf[slot].kind = kind;
        g_bigbuf[slot].len = len;
        g_bigbuf[slot].era = (uint8_t)era;
        g_bigbuf[slot].first_ms = t;
        g_bigbuf[slot].storage = -1;
        g_bigbuf[slot].obj = buf;
        // 只记对象、不在这里读内容：创建瞬间 shared buffer 也还是全 0，
        // 真正数据在随后几帧由 CPU/GPU 写入。报告期再读。
        ((id (*)(id, SEL))objc_msgSend)(buf, @selector(retain));
    }
    pthread_mutex_unlock(&g_buf_mu);
    if (g_bigbuf[slot].storage >= 0) return;   // 已有 storage 记录
    int storage = -1;
    if (chain_responds(object_getClass(buf), @selector(storageMode)))
        storage = (int)msg_u(buf, @selector(storageMode));
    char label[48] = "-";
    copy_str_prop(buf, @selector(label), label, sizeof(label));

    pthread_mutex_lock(&g_buf_mu);
    g_bigbuf[slot].storage = storage;
    snprintf(g_bigbuf[slot].label, sizeof(g_bigbuf[slot].label), "%s", label);
    pthread_mutex_unlock(&g_buf_mu);
}

static void buf_record_kind(int kind, uint64_t len) {
    pthread_mutex_lock(&g_buf_mu);
    g_buf_calls++;
    g_buf_bytes += len;
    g_buf_kind_calls[kind]++;
    g_buf_kind_bytes[kind] += len;
    int slot = -1;
    for (int i = 0; i < g_buf_bin_n; i++)
        if (g_buf_bin[i].used && g_buf_bin[i].kind == kind && g_buf_bin[i].len == len) { slot = i; break; }
    if (slot < 0 && g_buf_bin_n < BUFBIN_CAP) {
        slot = g_buf_bin_n++;
        memset(&g_buf_bin[slot], 0, sizeof(g_buf_bin[slot]));
        g_buf_bin[slot].used = 1;
        g_buf_bin[slot].kind = (uint8_t)kind;
        g_buf_bin[slot].len = len;
        g_buf_bin[slot].first_ms = now_ms();
    }
    if (slot < 0) { g_buf_dropped++; pthread_mutex_unlock(&g_buf_mu); return; }
    g_buf_bin[slot].count++;
    g_buf_bin[slot].bytes += len;
    pthread_mutex_unlock(&g_buf_mu);
}

static void buf_record(id buf, uint64_t len) {
    buf_record_kind(BUFK_DEV, len);
    bigbuf_capture(BUFK_DEV, buf, len);
}

// ---- Metal 4 MTLTensor 与 MTLResidencySet（游戏实机在用的两条路径）----
// MTLTensor 自己 conform MTLAllocation，可直接读 allocatedSize，不必按 descriptor 估算。
typedef struct {
    int used;
    uint64_t dtype;
    int rank;
    uint64_t e[4];
    uint64_t count;
    uint64_t bytes;
} tensor_t;
#define TENSOR_CAP 64
static tensor_t g_tensor[TENSOR_CAP];
static uint64_t g_tensor_total = 0;
static uint64_t g_tensor_calls = 0;

typedef struct {
    void *set;          // MTLResidencySet 指针（只做键，不持有）
    char label[64];
    uint64_t allocs;
    uint64_t live;      // 当前存活（add +count / remove -count），用于 peak 高水位
    uint64_t bytes;     // 各 allocation 的 allocatedSize 累加
    uint64_t label_reads;
    uint8_t retained;   // 读过 retain，保证报告期还能读 allocatedSize
} resset_t;
// 真机 RT 会话实测有 10k+ 个 set，256 严重不够。改成 16384 + 指针哈希去重：
// 空集不建条目（每帧新建又丢弃的临时 set 不占槽），有名字的集合在创建时就建，
// 无名字的集合在第一次 addAllocation 时才建。16384 × ~112B ≈ 1.8MB 静态内存。
#define RSS_CAP 16384
static resset_t g_rss[RSS_CAP];
static int32_t g_rss_idx[RSS_CAP];   // 开放寻址：-1 空，否则 g_rss 下标
static int g_rss_idx_init = 0;
static int g_rss_n = 0;
static uint64_t g_rss_overflow = 0;
static uint64_t g_rss_live = 0;      // 全局当前存活分配数
static uint64_t g_rss_live_peak = 0;
static pthread_mutex_t g_rss_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t g_tensor_mu = PTHREAD_MUTEX_INITIALIZER;

// 驻留集里装的到底是什么对象？按类名记账（答案决定世界数据是纹理还是 buffer）。
typedef struct {
    char name[40];
    uint64_t n;
    uint64_t bytes;
} rsscls_t;
#define RSSCLS_CAP 10
static rsscls_t g_rss_cls[RSSCLS_CAP];
static int g_rss_cls_n = 0;

// 驻留集里纹理的尺寸分布（不依赖创建路径）
typedef struct {
    uint32_t w, h, fmt;
    uint64_t n;
    uint64_t bytes;
} rsstex_t;
#define RSSTEX_CAP 128
static rsstex_t g_rss_tex[RSSTEX_CAP];
static int g_rss_tex_n = 0;

static void rss_tex_note(uint32_t w, uint32_t h, uint32_t fmt, uint64_t bytes) {
    for (int i = 0; i < g_rss_tex_n; i++) {
        if (g_rss_tex[i].w == w && g_rss_tex[i].h == h && g_rss_tex[i].fmt == fmt) {
            g_rss_tex[i].n++; g_rss_tex[i].bytes += bytes; return;
        }
    }
    if (g_rss_tex_n >= RSSTEX_CAP) return;
    rsstex_t *t = &g_rss_tex[g_rss_tex_n++];
    t->w = w; t->h = h; t->fmt = fmt; t->n = 1; t->bytes = bytes;
}

static int chain_responds(Class cls, SEL sel);   // 定义在第 6 节
static cd_uword msg_u(id o, SEL s);              // 定义在第 4 节

static void rss_class_note(id a) {
    const char *cn = object_getClassName(a);
    if (!cn) return;
    uint64_t bytes = 0;
    if (chain_responds(object_getClass(a), @selector(allocatedSize)))
        bytes = msg_u(a, @selector(allocatedSize));
    // 纹理对象：直接读它的尺寸/格式。这条统计不依赖创建路径，
    // 即使纹理不是经 MTLDevice hook 建出来的，也能在驻留集里被看见。
    int is_tex = (strstr(cn, "Texture") != NULL);
    uint32_t tw = 0, th = 0, tf = 0;
    if (is_tex) {
        if (chain_responds(object_getClass(a), @selector(width)))
            tw = (uint32_t)msg_u(a, @selector(width));
        if (chain_responds(object_getClass(a), @selector(height)))
            th = (uint32_t)msg_u(a, @selector(height));
        if (chain_responds(object_getClass(a), @selector(pixelFormat)))
            tf = (uint32_t)msg_u(a, @selector(pixelFormat));
    }
    pthread_mutex_lock(&g_rss_mu);
    int slot = -1;
    for (int i = 0; i < g_rss_cls_n; i++)
        if (strcmp(g_rss_cls[i].name, cn) == 0) { slot = i; break; }
    if (slot < 0 && g_rss_cls_n < RSSCLS_CAP) {
        slot = g_rss_cls_n++;
        snprintf(g_rss_cls[slot].name, sizeof(g_rss_cls[slot].name), "%s", cn);
    }
    if (slot >= 0) { g_rss_cls[slot].n++; g_rss_cls[slot].bytes += bytes; }
    if (is_tex && tw) rss_tex_note(tw, th, tf, bytes);
    pthread_mutex_unlock(&g_rss_mu);
}

// ---- pipeline 创建计时（真编译发生在这一步，不是 MTLLibrary）----
static uint64_t g_pl_calls, g_pl_us_total, g_pl_us_max, g_pl_slow;
static uint64_t g_pl4_calls, g_pl4_us_total, g_pl4_us_max, g_pl4_slow;
typedef struct { char label[48]; uint64_t us; } slowpl_t;
static slowpl_t g_pl_worst[3];
static pthread_mutex_t g_pl_mu = PTHREAD_MUTEX_INITIALIZER;

static void copy_str_prop(id obj, SEL sel, char *buf, size_t n);   // 定义在第 4 节

// 记录一次管线创建：us=本次耗时，label=descriptor.label，async=是否 MTL4 异步
static void note_pipeline(id desc, int64_t us, int is_async) {
    char lbl[48] = {0};
    if (desc) copy_str_prop(desc, @selector(label), lbl, sizeof(lbl));
    pthread_mutex_lock(&g_pl_mu);
    if (is_async) {
        g_pl4_calls++;
        g_pl4_us_total += (uint64_t)us;
        if ((uint64_t)us > g_pl4_us_max) g_pl4_us_max = (uint64_t)us;
        if (us > 10000) g_pl4_slow++;
    } else {
        g_pl_calls++;
        g_pl_us_total += (uint64_t)us;
        if ((uint64_t)us > g_pl_us_max) g_pl_us_max = (uint64_t)us;
        if (us > 10000) g_pl_slow++;
    }
    // 维护 top3 最慢（只看同步路径，异步的完成顺序不好归因）
    if (!is_async && (uint64_t)us > g_pl_worst[2].us) {
        g_pl_worst[2].us = (uint64_t)us;
        snprintf(g_pl_worst[2].label, sizeof(g_pl_worst[2].label), "%s", lbl[0] ? lbl : "<no label>");
        for (int i = 2; i > 0 && g_pl_worst[i].us > g_pl_worst[i - 1].us; i--) {
            slowpl_t t = g_pl_worst[i];
            g_pl_worst[i] = g_pl_worst[i - 1];
            g_pl_worst[i - 1] = t;
        }
    }
    pthread_mutex_unlock(&g_pl_mu);
}
static uint64_t g_lib_data_calls, g_lib_data_bytes;
static uint64_t g_lib_src_calls, g_lib_src_chars;
static uint64_t g_lib_file_calls;
static uint64_t g_archive_calls;
static uint64_t g_lib_us_total, g_lib_us_max, g_lib_slow;   // newLibraryWithData 耗时分布
static uint64_t g_fm_hits, g_fm_misses, g_fm_fallbacks;
static pthread_mutex_t g_lib_mu = PTHREAD_MUTEX_INITIALIZER;

// ---- MetalFX 曝光路径（引擎自己算曝光，还是让 MetalFX 自动曝光）----
static uint64_t g_fx_auto_off, g_fx_auto_on;
static uint64_t g_fx_tex_set, g_fx_tex_nil, g_fx_expo_calls;
static float g_fx_expo_last;
static pthread_mutex_t g_fx_mu = PTHREAD_MUTEX_INITIALIZER;

static uint32_t mix32(uint32_t h, uint32_t v) {
    h ^= v;
    h *= 16777619u;
    return h;
}

static uint64_t tex_bytes(const fmt_desc *fd, uint32_t w, uint32_t h, uint32_t depth,
                          uint32_t mips, uint32_t samples, uint32_t layers, uint32_t ttype) {
    if (!fd || fd->bytes == 0 || w == 0 || h == 0) return 0;
    uint64_t sum = 0;
    for (uint32_t i = 0; i < (mips ? mips : 1); i++) {
        uint32_t mw = w >> i, mh = h >> i;
        if (!mw) mw = 1;
        if (!mh) mh = 1;
        uint64_t bx = (mw + fd->bw - 1) / fd->bw;
        uint64_t by = (mh + fd->bh - 1) / fd->bh;
        sum += bx * by * (uint64_t)fd->bytes;
    }
    if (ttype == 7 /*3D*/ && depth > 1) sum *= depth;       // 体积纹理
    if (layers > 1) sum *= layers;                          // 2DArray
    if (ttype == 5 || ttype == 6) sum *= 6;                 // Cube / CubeArray：每 cube 6 面
    if (samples > 1) sum *= samples;                        // MSAA
    return sum;
}

static cd_uword msg_u(id o, SEL s) {
    return ((cd_uword (*)(id, SEL))objc_msgSend)(o, s);
}

static id msg_id(id o, SEL s) {
    return ((id (*)(id, SEL))objc_msgSend)(o, s);
}

static cd_uword msg_u_at(id o, SEL s, cd_uword idx) {
    return ((cd_uword (*)(id, SEL, cd_uword))objc_msgSend)(o, s, idx);
}

// ---------------------------------------------------------------------------
// 4. 采样入口
// ---------------------------------------------------------------------------

static int chain_responds(Class cls, SEL sel);   // 定义在第 6 节

static __thread int t_depth;   // 线程内重入深度：>0 表示已被外层入口记录过（super 转发去重）

// MTLHeap.usedSize 探测（只探一次）
static int g_usedSize_state = 0;  // 0=未知 1=有 -1=无
static cd_uword (*g_usedSize_imp)(id, SEL);

static cd_uword heap_used(id heap) {
    if (g_usedSize_state == 0) {
        Method m = class_getInstanceMethod(object_getClass(heap), @selector(usedSize));
        g_usedSize_imp = m ? (cd_uword (*)(id, SEL))method_getImplementation(m) : NULL;
        g_usedSize_state = g_usedSize_imp ? 1 : -1;
        tlog("[probe] heap usedSize supported=%s", g_usedSize_state == 1 ? "yes" : "no");
    }
    if (g_usedSize_state != 1) return 0;
    return g_usedSize_imp(heap, @selector(usedSize));
}

static void probe_record(id desc, int src) {
    if (!desc) return;

    uint32_t fmt = (uint32_t)msg_u(desc, @selector(pixelFormat));
    uint32_t w = (uint32_t)msg_u(desc, @selector(width));
    uint32_t h = (uint32_t)msg_u(desc, @selector(height));
    uint32_t depth = (uint32_t)msg_u(desc, @selector(depth));
    uint32_t mips = (uint32_t)msg_u(desc, @selector(mipmapLevelCount));
    uint32_t samples = (uint32_t)msg_u(desc, @selector(sampleCount));
    uint32_t layers = (uint32_t)msg_u(desc, @selector(arrayLength));
    uint32_t ttype = (uint32_t)msg_u(desc, @selector(textureType));
    uint32_t usage = (uint32_t)msg_u(desc, @selector(usage));
    uint32_t storage = (uint32_t)msg_u(desc, @selector(storageMode));

    if (!mips) mips = 1;
    if (!layers) layers = 1;
    if (!depth) depth = 1;

    const fmt_desc *fd = lookup_fmt(fmt);
    uint64_t bytes = tex_bytes(fd, w, h, depth, mips, samples, layers, ttype);

    // MTLStorageModeMemoryless(=3)：只存在于 tile memory，不占系统内存。
    // 4K depth 按满尺寸算是 32MB 虚高，这里字节记 0，只计数（见 AGENTS §9.9）。
    int memless = (storage == 3);
    if (memless) bytes = 0;

    uint32_t hk = 2166136261u;
    hk = mix32(hk, (uint32_t)src);
    hk = mix32(hk, fmt);
    hk = mix32(hk, w);
    hk = mix32(hk, h);
    hk = mix32(hk, depth);
    hk = mix32(hk, mips);
    hk = mix32(hk, samples);
    hk = mix32(hk, layers);
    hk = mix32(hk, ttype);
    hk = mix32(hk, usage);
    hk = mix32(hk, storage);

    pthread_mutex_lock(&g_agg_mu);
    g_total++;
    if (memless) g_memless_n++;
    g_src_count[src]++;
    g_src_bytes[src] += bytes;

    if (!fd) {
        for (int i = 0; i < g_unknown_fmt_n; i++)
            if (g_unknown_fmt[i] == fmt) goto have_unknown;
        if (g_unknown_fmt_n < 8) g_unknown_fmt[g_unknown_fmt_n++] = fmt;
    have_unknown:;
    }

    uint32_t slot = hk % AGG_CAP;
    for (int probe = 0; probe < 64; probe++) {
        agg_t *e = &g_agg[(slot + probe) % AGG_CAP];
        if (!e->used) {
            if (g_agg_used >= AGG_CAP - 1) { g_agg_dropped++; pthread_mutex_unlock(&g_agg_mu); return; }
            memset(e, 0, sizeof(*e));
            e->used = 1;
            e->src = (uint8_t)src;
            e->fmt = fmt; e->w = w; e->h = h; e->depth = depth;
            e->mips = mips; e->samples = samples; e->layers = layers;
            e->ttype = ttype; e->usage = usage; e->storage = storage;
            e->bytes = bytes; e->count = 1;
            { struct timespec now; clock_gettime(CLOCK_MONOTONIC, &now);
              e->first_ms = (uint64_t)((now.tv_sec - g_start.tv_sec) * 1000 +
                                       (now.tv_nsec - g_start.tv_nsec) / 1000000); }
            g_agg_used++;
            pthread_mutex_unlock(&g_agg_mu);
            return;
        }
        if (e->src == src && e->fmt == fmt && e->w == w && e->h == h && e->depth == depth &&
            e->mips == mips && e->samples == samples && e->layers == layers &&
            e->ttype == ttype && e->usage == usage && e->storage == storage) {
            e->bytes += bytes;
            e->count++;
            pthread_mutex_unlock(&g_agg_mu);
            return;
        }
    }
    g_agg_dropped++;
    pthread_mutex_unlock(&g_agg_mu);
}

// ---- Metal 4：MTLTensor（显存分配的一种，纹理 hook 覆盖不到）----
static void probe_record_tensor(id desc, id tensor) {
    if (!desc || !tensor) return;

    uint64_t dtype = msg_u(desc, @selector(dataType));
    id dims = msg_id(desc, @selector(dimensions));
    int rank = dims ? (int)msg_u(dims, @selector(rank)) : 0;
    if (rank > 4) rank = 4;
    uint64_t e[4] = {1, 1, 1, 1};
    for (int i = 0; i < rank; i++) {
        uint64_t v = msg_u_at(dims, @selector(extentAtDimensionIndex:), (cd_uword)i);
        e[i] = v ? v : 1;
    }

    // tensor 自己 conform MTLAllocation，allocatedSize 是驱动给的精确值
    uint64_t bytes = 0;
    if (chain_responds(object_getClass(tensor), @selector(allocatedSize)))
        bytes = msg_u(tensor, @selector(allocatedSize));

    pthread_mutex_lock(&g_tensor_mu);
    g_tensor_calls++;
    g_tensor_total += bytes;
    for (int i = 0; i < TENSOR_CAP; i++) {
        tensor_t *t = &g_tensor[i];
        if (!t->used) {
            t->used = 1;
            t->dtype = dtype;
            t->rank = rank;
            memcpy(t->e, e, sizeof(e));
            t->count = 1;
            t->bytes = bytes;
            pthread_mutex_unlock(&g_tensor_mu);
            return;
        }
        if (t->dtype == dtype && t->rank == rank && !memcmp(t->e, e, sizeof(e))) {
            t->count++;
            t->bytes += bytes;
            pthread_mutex_unlock(&g_tensor_mu);
            return;
        }
    }
    pthread_mutex_unlock(&g_tensor_mu);
}

// ---- Metal 4：MTLResidencySet（游戏用它声明"哪些资源必须常驻"）----
static uint32_t rss_hash(void *p) {
    uint64_t x = (uint64_t)p;
    x ^= x >> 33; x *= 0xff51afd7ed558ccdULL; x ^= x >> 33;
    return (uint32_t)x & (RSS_CAP - 1);
}

// 只查不建：remove / 已有条目的后续更新走这里，避免给空集凭空造条目
static resset_t *rss_find(void *set) {
    if (!g_rss_idx_init || !set) return NULL;
    uint32_t mask = RSS_CAP - 1;
    uint32_t h = rss_hash(set);
    for (uint32_t probe = 0; probe < RSS_CAP; probe++) {
        int32_t v = g_rss_idx[h];
        if (v < 0) return NULL;
        if (g_rss[v].set == set) return &g_rss[v];
        h = (h + 1) & mask;
    }
    return NULL;
}

static resset_t *rss_find_or_add(void *set) {
    if (!g_rss_idx_init) {
        for (int i = 0; i < RSS_CAP; i++) g_rss_idx[i] = -1;
        g_rss_idx_init = 1;
    }
    uint32_t mask = RSS_CAP - 1;
    uint32_t h = rss_hash(set);
    for (uint32_t probe = 0; probe < RSS_CAP; probe++) {
        int32_t v = g_rss_idx[h];
        if (v < 0) {
            if (g_rss_n >= RSS_CAP) { g_rss_overflow++; return NULL; }
            int ni = g_rss_n++;
            resset_t *r = &g_rss[ni];
            memset(r, 0, sizeof(*r));
            r->set = set;
            // 探针不还这个引用：只为报告期能安全读 allocatedSize
            ((id (*)(id, SEL))objc_msgSend)((id)set, @selector(retain));
            r->retained = 1;
            g_rss_idx[h] = ni;
            return r;
        }
        if (g_rss[v].set == set) return &g_rss[v];
        h = (h + 1) & mask;
    }
    g_rss_overflow++;
    return NULL;
}

// 从对象上读 NSString 属性并拷进 buf
static void copy_str_prop(id obj, SEL sel, char *buf, size_t n) {
    if (!obj || !buf || !n) return;
    if (!chain_responds(object_getClass(obj), sel)) return;
    id s = msg_id(obj, sel);
    if (!s) return;
    const char *u = (const char *)((void *(*)(id, SEL))objc_msgSend)(s, @selector(UTF8String));
    if (u) snprintf(buf, n, "%s", u);
}

// set 自己的 label 常常是 nil（AGX 真机类实测），真正的名字在 descriptor 上，所以优先从 desc 取。
// 只有取到非空名字才建条目：无名空集（每帧新建又丢的临时 set）不占槽。
static void rss_note_create(id set, id desc) {
    if (!set) return;
    char lab[64] = {0};
    copy_str_prop(desc, @selector(label), lab, sizeof(lab));
    if (!lab[0]) copy_str_prop(set, @selector(label), lab, sizeof(lab));
    if (!lab[0]) return;
    pthread_mutex_lock(&g_rss_mu);
    resset_t *r = rss_find_or_add((void *)set);
    if (r && !r->label[0]) snprintf(r->label, sizeof(r->label), "%s", lab);
    pthread_mutex_unlock(&g_rss_mu);
}

// Tensor 的创建路径始终没抓到（两个 device 入口 calls=0，但驻留集里有 4 个）。
// 这里改从"驻留集合"这一侧反查：只要有对象类名含 Tensor，就打一次调用栈。
static int g_tensor_bt_done = 0;

static void rss_note_tensor(id a) {
    if (g_tensor_bt_done >= 4) return;
    const char *cn = class_getName(object_getClass(a));
    if (!cn || !strstr(cn, "Tensor")) return;
    g_tensor_bt_done++;
    uint64_t sz = chain_responds(object_getClass(a), @selector(allocatedSize))
                      ? msg_u(a, @selector(allocatedSize)) : 0;
    tlog("[tensor] residency hit #%d class=%s size=%.2fMB", g_tensor_bt_done, cn,
         (double)sz / (1024.0 * 1024.0));
    void *bt[24];
    int n = backtrace(bt, 24);
    for (int k = 0; k < n; k++) {
        Dl_info di;
        if (dladdr(bt[k], &di) && di.dli_sname)
            tlog("   #%-2d %s  (%s)", k, di.dli_sname, di.dli_fname ? di.dli_fname : "?");
        else
            tlog("   #%-2d %p", k, bt[k]);
    }
}

static void rss_add_allocations(id set, const id *allocs, cd_uword count) {
    if (!set || !allocs || !count) return;
    uint64_t bytes = 0;
    for (cd_uword i = 0; i < count; i++) {
        id a = allocs[i];
        if (a && chain_responds(object_getClass(a), @selector(allocatedSize)))
            bytes += msg_u(a, @selector(allocatedSize));
        if (a && g_rss_cls_n >= 0) rss_class_note(a);
        if (a) rss_note_tensor(a);
    }
    pthread_mutex_lock(&g_rss_mu);
    resset_t *r = rss_find_or_add((void *)set);
    if (r) {
        r->allocs += count;
        r->live += count;
        r->bytes += bytes;
        if (!r->label[0]) {
            copy_str_prop(set, @selector(label), r->label, sizeof(r->label));
            if (!r->label[0]) snprintf(r->label, sizeof(r->label), "<unnamed>");
        }
    }
    g_rss_live += count;
    if (g_rss_live > g_rss_live_peak) g_rss_live_peak = g_rss_live;
    pthread_mutex_unlock(&g_rss_mu);
}

// 只维护"当前存活"与峰值；不改变 added 累计口径
static void rss_remove_allocations(id set, cd_uword count) {
    if (!set || !count) return;
    pthread_mutex_lock(&g_rss_mu);
    resset_t *r = rss_find((void *)set);   // 只查不建：没记过的空集不占槽
    if (r) r->live = (r->live > count) ? (r->live - count) : 0;
    g_rss_live = (g_rss_live > count) ? (g_rss_live - count) : 0;
    pthread_mutex_unlock(&g_rss_mu);
}

// ---------------------------------------------------------------------------
// 5. 报告
// ---------------------------------------------------------------------------

// 定义在 MetalFX 段（第 6 节之后）；1Hz 采样线程每秒调一次做曝光回读
static void fx_readback_exposure(void);

static const char *type_name(uint32_t t) {
    switch (t) {
        case 0: return "1D";       case 1: return "1DArray";
        case 2: return "2D";       case 3: return "2DArray";
        case 4: return "2DMS";     case 5: return "Cube";
        case 6: return "CubeArray"; case 7: return "3D";
        case 8: return "2DMSArray"; case 9: return "Buffer";
        default: return "?";
    }
}

static const char *storage_name(uint32_t s) {
    switch (s) {
        case 0: return "shared"; case 1: return "managed";
        case 2: return "private"; case 3: return "memoryless";
        default: return "?";
    }
}

static const char *usage_name(uint32_t u, char *buf, size_t n) {
    switch (u & 0x17) {
        case 0x01: return "read";
        case 0x02: return "write";
        case 0x03: return "readwrite";
        case 0x04: return "rt";
        case 0x05: return "rt+read";
        case 0x07: return "rt+rw";
        default: break;
    }
    snprintf(buf, n, "0x%x", u);
    return buf;
}

typedef struct {
    agg_t items[AGG_CAP];
    int n;
    uint64_t total, dropped, heap_used;
    uint64_t src_count[SRC_COUNT];
    uint64_t src_bytes[SRC_COUNT];
    int hook_classes[SRC_COUNT];
    uint64_t unknown[8];
    int unknown_n;
    double uptime;
} snap_t;

static int cmp_bytes_desc(const void *a, const void *b) {
    const agg_t *x = (const agg_t *)a, *y = (const agg_t *)b;
    if (x->bytes == y->bytes) return x->count < y->count ? 1 : -1;
    return x->bytes < y->bytes ? 1 : -1;
}

static void write_report(const char *reason) {
    if (!g_log) return;

    snap_t *s = malloc(sizeof(snap_t));
    if (!s) return;

    pthread_mutex_lock(&g_agg_mu);
    s->n = 0;
    for (int i = 0; i < AGG_CAP; i++)
        if (g_agg[i].used) s->items[s->n++] = g_agg[i];
    s->total = g_total;
    s->dropped = g_agg_dropped;
    s->heap_used = g_heap_used_sum;
    memcpy(s->src_count, g_src_count, sizeof(g_src_count));
    memcpy(s->src_bytes, g_src_bytes, sizeof(g_src_bytes));
    memcpy(s->hook_classes, g_hook_classes, sizeof(g_hook_classes));
    memcpy(s->unknown, g_unknown_fmt, sizeof(g_unknown_fmt));
    s->unknown_n = g_unknown_fmt_n;
    pthread_mutex_unlock(&g_agg_mu);

    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    s->uptime = (double)(now.tv_sec - g_start.tv_sec) + (now.tv_nsec - g_start.tv_nsec) / 1e9;

    double total_mb = 0;
    for (int i = 0; i < s->n; i++) total_mb += (double)s->items[i].bytes;

    int hit_entries = 0, hooked_entries = 0;
    for (int i = 0; i < SRC_COUNT; i++) {
        if (s->src_count[i]) hit_entries++;
        if (s->hook_classes[i]) hooked_entries++;
    }
    tlog("=== cd_texprobe report (%s) === total=%llu distinct=%d bytes_est=%.1fMB heap_used=%.1fMB "
         "memless=%llu dropped=%llu uptime=%.1fs hit=%d/%d hooked=%d/%d",
         reason, (unsigned long long)s->total, s->n, total_mb / (1024.0 * 1024.0),
         (double)s->heap_used / (1024.0 * 1024.0), (unsigned long long)g_memless_n,
         (unsigned long long)s->dropped, s->uptime,
         hit_entries, SRC_COUNT, hooked_entries, SRC_COUNT);

    for (int i = 0; i < SRC_COUNT; i++) {
        tlog("  src %-18s count=%-8llu bytes=%9.1fMB classes_hooked=%d",
             kSrcName[i], (unsigned long long)s->src_count[i],
             (double)s->src_bytes[i] / (1024.0 * 1024.0), s->hook_classes[i]);
    }
    if (s->unknown_n) {
        char buf[128] = {0};
        for (int i = 0; i < s->unknown_n; i++)
            snprintf(buf + strlen(buf), sizeof(buf) - strlen(buf), "%llu ",
                     (unsigned long long)s->unknown[i]);
        tlog("  [warn] unknown pixelFormat: %s(按 4B/px 估算)", buf);
    }

    // E4 非空自检。判据从「total 绝对值」改成「hook 覆盖」：
    // 真机主菜单实测只有 ~5 条/秒（120s 才 600 条），10k 阈值会把完全有效的采样判死，
    // 而覆盖度（命中入口数 / 已挂类数）才是"只挂到一个类"的直接证据。
    // 失败只跳过纹理排行；tensor / residency / 着色器库三段与纹理计数无关，照常输出。
    // 本作进图后总共只有 ~400 次纹理创建（引擎一次性建少量大纹理），
    // 所以门槛按 100 条判，避免把有效采样判死
    int covered = !(hit_entries < 2 || s->total < 100);
    if (!covered) {
        tlog("SELFCHECK FAIL: 覆盖不足 (hit=%d/%d hooked=%d/%d total=%llu)",
             hit_entries, SRC_COUNT, hooked_entries, SRC_COUNT, (unsigned long long)s->total);
        tlog("  各入口命中数如上；请检查 hook 覆盖与运行时长，纹理排行已拒绝输出");
    } else if (s->total < 100) {
        tlog("  [warn] total=%llu < 10000（样本偏少，排行仅供参考；阈值判据已改为覆盖率）",
             (unsigned long long)s->total);
    }

    if (covered) {
        tlog("-- all entries by estimated bytes (max 80) --");
        qsort(s->items, (size_t)s->n, sizeof(agg_t), cmp_bytes_desc);
    int top = s->n < 80 ? s->n : 80;
    for (int i = 0; i < top; i++) {
        const agg_t *e = &s->items[i];
        char nb[32], ub[32];
        tlog("  %2d. %9.2f MB  %-22s %5ux%-5u mips=%-2u msaa=%-2u layers=%-3u "
             "type=%-9s src=%-16s use=%-9s st=%-10s n=%llu t=%llus",
             i + 1, (double)e->bytes / (1024.0 * 1024.0),
             fmt_name(e->fmt, nb, sizeof(nb)), e->w, e->h, e->mips, e->samples, e->layers,
             type_name(e->ttype), kSrcName[e->src],
             usage_name(e->usage, ub, sizeof(ub)), storage_name(e->storage),
             (unsigned long long)e->count, (unsigned long long)(e->first_ms / 1000));
    }
    }

    // ---- 纹理视图（共享父分配）----
    {
        uint64_t vc, vn; char vs[6][48]; int vkn;
        pthread_mutex_lock(&g_agg_mu);
        vc = g_view_calls; vn = g_view_leaves; vkn = g_view_sizes_n;
        memcpy(vs, g_view_sizes, sizeof(vs));
        pthread_mutex_unlock(&g_agg_mu);
        tlog("-- texture views -- calls=%llu distinct_parents=%d", (unsigned long long)vc, vkn);
        for (int i = 0; i < vkn; i++) tlog("   parent %s", vs[i]);
    }
    {
        pthread_mutex_lock(&g_agg_mu);
        uint64_t fb = g_tvp_buf, ft = g_tvp_tex;
        int fsn = g_tvp_shapes_n;
        char fsh[8][56];
        memcpy(fsh, g_tvp_shapes, sizeof(fsh));
        pthread_mutex_unlock(&g_agg_mu);
        tlog("-- texture view pool -- from_buffer=%llu from_texture=%llu",
             (unsigned long long)fb, (unsigned long long)ft);
        for (int i = 0; i < fsn; i++) tlog("   %s", fsh[i]);
    }

    // ---- Metal 4：tensor 分配 ----
    pthread_mutex_lock(&g_tensor_mu);
    uint64_t tcalls = g_tensor_calls, ttotal = g_tensor_total;
    tensor_t tsnap[TENSOR_CAP];
    memcpy(tsnap, g_tensor, sizeof(tsnap));
    pthread_mutex_unlock(&g_tensor_mu);
    tlog("-- tensors (MTLTensor, allocatedSize 实测) -- calls=%llu bytes=%.1fMB",
         (unsigned long long)tcalls, (double)ttotal / (1024.0 * 1024.0));
    for (int i = 0; i < TENSOR_CAP; i++) {
        const tensor_t *t = &tsnap[i];
        if (!t->used) continue;
        char dims[96] = {0};
        for (int k = 0; k < t->rank; k++)
            snprintf(dims + strlen(dims), sizeof(dims) - strlen(dims), "%s%llu",
                     k ? "x" : "", (unsigned long long)t->e[k]);
        tlog("   dtype=%-3llu rank=%d [%s] n=%llu bytes=%.2fMB",
             (unsigned long long)t->dtype, t->rank, t->rank ? dims : "scalar",
             (unsigned long long)t->count, (double)t->bytes / (1024.0 * 1024.0));
    }

    // ---- 缓冲区 / 堆（纹理创建为 0 时，世界数据可能全在这里）----
    {
        pthread_mutex_lock(&g_buf_mu);
        uint64_t bc = g_buf_calls, bb = g_buf_bytes;
        uint64_t hc = g_heap_new_calls, hb = g_heap_new_bytes;
        int bn = g_buf_bin_n;
        bufbin_t bins[BUFBIN_CAP];
        memcpy(bins, g_buf_bin, sizeof(bins));
        pthread_mutex_unlock(&g_buf_mu);
        tlog("-- buffers -- new=%llu bytes=%.1fMB | heaps=%llu bytes=%.1fMB",
             (unsigned long long)bc, (double)bb / (1024.0 * 1024.0),
             (unsigned long long)hc, (double)hb / (1024.0 * 1024.0));
        uint64_t kc[BUFK_COUNT], kb[BUFK_COUNT];
        memcpy(kc, g_buf_kind_calls, sizeof(kc));
        memcpy(kb, g_buf_kind_bytes, sizeof(kb));
        for (int k = 0; k < BUFK_COUNT; k++)
            tlog("   %-16s n=%-7llu bytes=%9.1fMB", kBufKindName[k],
                 (unsigned long long)kc[k], (double)kb[k] / (1024.0 * 1024.0));
        // 按字节数取前 10 档，带 kind 与首次出现时间
        for (int rank = 0; rank < 10; rank++) {
            int best = -1;
            for (int i = 0; i < bn; i++) {
                if (!bins[i].used) continue;
                if (best < 0 || bins[i].bytes > bins[best].bytes) best = i;
            }
            if (best < 0) break;
            tlog("   %-16s len=%-10llu n=%-6llu bytes=%9.1fMB t=%llus",
                 kBufKindName[bins[best].kind], (unsigned long long)bins[best].len,
                 (unsigned long long)bins[best].count,
                 (double)bins[best].bytes / (1024.0 * 1024.0),
                 (unsigned long long)(bins[best].first_ms / 1000));
            bins[best].used = 0;
        }
    }

    // ---- 大 buffer 头部（≥8MB）：判断是不是 BC 块 / 带 DDS 头 ----
    {
        pthread_mutex_lock(&g_buf_mu);
        int bn = g_bigbuf_n;
        bigbuf_t bs[BIGBUF_CAP];
        memcpy(bs, g_bigbuf, sizeof(bs));
        pthread_mutex_unlock(&g_buf_mu);
        tlog("-- big buffers (>=8MB) -- n=%d", bn);
        for (int i = 0; i < bn; i++) {
            const bigbuf_t *b = &bs[i];
            const char *stn = b->storage == 0 ? "shared" : b->storage == 1 ? "managed"
                            : b->storage == 2 ? "private" : b->storage == 3 ? "memless" : "?";
            // 报告期才读内容：创建瞬间是空的，数据在随后几帧写入
            uint8_t raw[96];
            int got = 0;
            id obj = b->obj;
            if (obj && b->storage != 2 &&
                chain_responds(object_getClass(obj), @selector(contents))) {
                void *p = ((void *(*)(id, SEL))objc_msgSend)(obj, @selector(contents));
                if (p) { memcpy(raw, p, sizeof(raw)); got = (int)sizeof(raw); }
            }
            // 顺手统计前 4KB 的非零比例，判断这份 buffer 到底有没有被写过
            int nz = -1, nzn = 0;
            if (obj && b->storage != 2 &&
                chain_responds(object_getClass(obj), @selector(contents))) {
                void *p = ((void *(*)(id, SEL))objc_msgSend)(obj, @selector(contents));
                if (p) {
                    const uint8_t *q = (const uint8_t *)p;
                    uint64_t lim = b->len < 4096 ? b->len : 4096;
                    nzn = (int)lim;
                    nz = 0;
                    for (uint64_t k = 0; k < lim; k++) if (q[k]) nz++;
                }
            }
            tlog("   [%d] era=%d %-16s len=%llu (%.1fMB) storage=%s label=%s t=%llus nonzero=%d/%d",
                 i, b->era, kBufKindName[b->kind], (unsigned long long)b->len,
                 (double)b->len / (1024.0 * 1024.0), stn, b->label,
                 (unsigned long long)(b->first_ms / 1000), nz, nzn);
            if (!got) continue;
            for (int off = 0; off + 16 <= got && off < 96; off += 16) {
                char hex[3 * 16 + 1] = {0};
                char asc[17] = {0};
                for (int k = 0; k < 16; k++) {
                    uint8_t c = raw[off + k];
                    snprintf(hex + k * 3, 4, "%02x ", c);
                    asc[k] = (c >= 32 && c < 127) ? (char)c : '.';
                }
                tlog("      +%03d  %s |%s|", off, hex, asc);
            }
            uint32_t magic = (uint32_t)raw[0] | ((uint32_t)raw[1] << 8) |
                             ((uint32_t)raw[2] << 16) | ((uint32_t)raw[3] << 24);
            tlog("      magic=0x%08x (DDS=%s)", magic, magic == 0x20534444u ? "yes" : "no");
        }
    }

    // ---- Metal 4：residency set（游戏声明的常驻集合）----
    pthread_mutex_lock(&g_rss_mu);
    int nrss = g_rss_n;
    // 16384 条约 1.8MB：放静态区，别放报告线程栈（默认 512KB，会踩线）
    static resset_t rsnap[RSS_CAP];
    memcpy(rsnap, g_rss, sizeof(rsnap));
    int rcn = g_rss_cls_n;
    rsscls_t rcsnap[RSSCLS_CAP];
    memcpy(rcsnap, g_rss_cls, sizeof(rcsnap));
    int rtn = g_rss_tex_n;
    rsstex_t rtsnap[RSSTEX_CAP];
    memcpy(rtsnap, g_rss_tex, sizeof(rtsnap));
    uint64_t rov = g_rss_overflow;
    uint64_t rliv = g_rss_live;
    uint64_t rpeak = g_rss_live_peak;
    pthread_mutex_unlock(&g_rss_mu);
    tlog("-- residency allocation classes --");
    for (int i = 0; i < rcn; i++)
        tlog("   %-40s n=%-8llu added=%9.1fMB", rcsnap[i].name,
             (unsigned long long)rcsnap[i].n, (double)rcsnap[i].bytes / (1024.0 * 1024.0));
    // 驻留纹理的形状分布：这一节与创建路径无关，世界贴图若不在排行里，应在这里现形
    tlog("-- residency textures (by shape, added=cumulative) -- shapes=%d", rtn);
    for (int rank = 0; rank < 15; rank++) {
        int best = -1;
        for (int i = 0; i < rtn; i++) {
            if (rtsnap[i].n == 0) continue;
            if (best < 0 || rtsnap[i].bytes > rtsnap[best].bytes) best = i;
        }
        if (best < 0) break;
        char fn[24];
        tlog("   %-22s %5ux%-5u n=%-7llu added=%9.1fMB",
             fmt_name(rtsnap[best].fmt, fn, sizeof(fn)), rtsnap[best].w, rtsnap[best].h,
             (unsigned long long)rtsnap[best].n,
             (double)rtsnap[best].bytes / (1024.0 * 1024.0));
        rtsnap[best].n = 0;
    }
    tlog("-- residency sets -- sets=%d overflow=%llu live=%llu peak=%llu",
         nrss, (unsigned long long)rov, (unsigned long long)rliv,
         (unsigned long long)rpeak);
    for (int i = 0; i < nrss; i++) {
        // 只看净驻留：now = 快照时 set 自己报的 allocatedSize；空集不打印。
        // 累计 added 会因重复 addAllocation 膨胀几十上百 GB，已从报告里去掉。
        if (rsnap[i].live == 0 && rsnap[i].allocs == 0) continue;
        char nowbuf[32] = "n/a";
        id st = (id)rsnap[i].set;
        if (st && chain_responds(object_getClass(st), @selector(allocatedSize)))
            snprintf(nowbuf, sizeof(nowbuf), "%.1fMB",
                     (double)msg_u(st, @selector(allocatedSize)) / (1024.0 * 1024.0));
        tlog("   %-28s adds=%-7llu live=%-7llu now=%s",
             rsnap[i].label, (unsigned long long)rsnap[i].allocs,
             (unsigned long long)rsnap[i].live, nowbuf);
    }

    // ---- 着色器库来源 ----
    pthread_mutex_lock(&g_lib_mu);
    uint64_t ld = g_lib_data_calls, ldb = g_lib_data_bytes;
    uint64_t ls = g_lib_src_calls, lsc = g_lib_src_chars;
    uint64_t lf = g_lib_file_calls, ar = g_archive_calls;
    uint64_t lus = g_lib_us_total, lum = g_lib_us_max, lslow = g_lib_slow;
    pthread_mutex_unlock(&g_lib_mu);
    tlog("-- shader libraries -- data=%llu(%.1fMB) source=%llu(%.0fK chars) file=%llu archive=%llu",
         (unsigned long long)ld, (double)ldb / (1024.0 * 1024.0), (unsigned long long)ls,
         (double)lsc / 1024.0, (unsigned long long)lf, (unsigned long long)ar);
    tlog("-- library timing -- sum=%.1fs max=%.0fms slow(>5ms)=%llu/%llu",
         (double)lus / 1e6, (double)lum / 1000.0,
         (unsigned long long)lslow, (unsigned long long)ld);

    // ---- pipeline 创建（真编译发生在这里）----
    if(getenv("CD_FORCE_FAST_MATH") && !strcmp(getenv("CD_FORCE_FAST_MATH"),"1"))
        tlog("-- fastmath -- substituted=%llu original_misses=%llu fallbacks=%llu",
             (unsigned long long)__atomic_load_n(&g_fm_hits,__ATOMIC_RELAXED),
             (unsigned long long)__atomic_load_n(&g_fm_misses,__ATOMIC_RELAXED),
             (unsigned long long)__atomic_load_n(&g_fm_fallbacks,__ATOMIC_RELAXED));
    pthread_mutex_lock(&g_pl_mu);
    uint64_t pc = g_pl_calls, pus = g_pl_us_total, pmax = g_pl_us_max, pslow = g_pl_slow;
    uint64_t p4c = g_pl4_calls, p4us = g_pl4_us_total, p4max = g_pl4_us_max, p4slow = g_pl4_slow;
    slowpl_t worst[3];
    memcpy(worst, g_pl_worst, sizeof(worst));
    pthread_mutex_unlock(&g_pl_mu);
    tlog("-- pipelines -- sync=%llu sum=%.2fs max=%.0fms slow(>10ms)=%llu | "
         "mtl4-async=%llu sum=%.2fs max=%.0fms slow(>10ms)=%llu",
         (unsigned long long)pc, (double)pus / 1e6, (double)pmax / 1000.0,
         (unsigned long long)pslow, (unsigned long long)p4c, (double)p4us / 1e6,
         (double)p4max / 1000.0, (unsigned long long)p4slow);
    for (int i = 0; i < 3; i++)
        if (worst[i].us)
            tlog("   slowest sync #%d: %7.0fms  %s", i + 1, (double)worst[i].us / 1000.0, worst[i].label);

    // ---- MetalFX 曝光路径 ----
    pthread_mutex_lock(&g_fx_mu);
    uint64_t foff = g_fx_auto_off, fon = g_fx_auto_on, ftx = g_fx_tex_set, fnil = g_fx_tex_nil;
    uint64_t fexo = g_fx_expo_calls;
    float flast = g_fx_expo_last;
    pthread_mutex_unlock(&g_fx_mu);
    if (foff + fon + ftx + fnil + fexo)
        tlog("-- metalfx -- autoExposure off=%llu on=%llu | exposureTexture set=%llu nil=%llu | setExposure=%llu (last=%.3f)",
             (unsigned long long)foff, (unsigned long long)fon, (unsigned long long)ftx,
             (unsigned long long)fnil, (unsigned long long)fexo, flast);

    if (g_mg_on || g_kb_on)
        tlog("-- input guard -- mouse=%d front=%d warps_blocked=%llu assoc_fixed=%llu "
             "hides_blocked=%llu restores=%llu | kbd=%d pres_bit_stripped=%llu",
             g_mg_on, g_mg_front, (unsigned long long)g_mg_blocked,
             (unsigned long long)g_mg_assoc_fix, (unsigned long long)g_mg_hides,
             (unsigned long long)g_mg_restores, g_kb_on,
             (unsigned long long)g_kb_stripped);

    free(s);
}

// ---------------------------------------------------------------------------
// 6. ObjC swizzle：枚举类 → 按 selector 挂 hook
// ---------------------------------------------------------------------------

static IMP g_installed[SRC_COUNT][8];
static int g_installed_n[SRC_COUNT];
static int g_conflicts = 0;

static int already_hooked(int src, IMP imp) {
    for (int i = 0; i < g_installed_n[src]; i++)
        if (g_installed[src][i] == imp) return 1;
    return 0;
}

static void mark_hooked(int src, IMP imp, Class cls) {
    if (g_installed_n[src] < 8) g_installed[src][g_installed_n[src]++] = imp;
    g_hook_classes[src]++;
    tlog("[hook] %-18s cls=%s", kSrcName[src], class_getName(cls));
}

typedef id (*imp_d1)(id, SEL, id);
typedef id (*imp_out_err)(id, SEL, id, void **);
typedef id (*imp_src_err)(id, SEL, id, id, void **);
typedef void (*imp_add1)(id, SEL, id);
typedef void (*imp_addn)(id, SEL, const id *, cd_uword);
typedef id (*imp_d_iosurf)(id, SEL, id, void *, cd_uword);
typedef id (*imp_d_off2)(id, SEL, id, cd_uword, cd_uword);
typedef id (*imp_d_off3)(id, SEL, id, cd_uword, cd_uword, cd_uword);
typedef id (*imp_h_off1)(id, SEL, id, cd_uword);
typedef id (*imp_uword2)(id, SEL, cd_uword, cd_uword);   // newBufferWithLength:options:

// 设备侧：newTextureWithDescriptor:
// 帧生成输出纹理改写：引擎自建的两张 4K 私有 RT（usage=0x7）缩到目标尺寸。
// 必须和描述符的 outputWidth/Height 同步改，否则 MetalFX 会因尺寸不匹配拒绝。
static void fi_rewrite_tex(id desc) {
    if (g_fi_mode == 0 || g_fi_tw == 0) return;
    uint32_t w = (uint32_t)msg_u(desc, @selector(width));
    uint32_t h = (uint32_t)msg_u(desc, @selector(height));
    uint32_t storage = (uint32_t)msg_u(desc, @selector(storageMode));
    uint32_t usage = (uint32_t)msg_u(desc, @selector(usage));
    // 可能同时存在多个插值器（菜单 4K / 游戏 1080p），所以匹配任一记录过的原始尺寸
    int match = 0;
    for (int i = 0; i < g_fi_orig_n; i++)
        if (g_fi_orig[i][0] == w && g_fi_orig[i][1] == h) { match = 1; break; }
    if (!match) return;
    if (storage != 2 || usage != 7) return;               // 只认 FI 输出那两张的签名
    ((void (*)(id, SEL, unsigned long))((IMP)objc_msgSend))(desc, @selector(setWidth:), g_fi_tw);
    ((void (*)(id, SEL, unsigned long))((IMP)objc_msgSend))(desc, @selector(setHeight:), g_fi_th);
    static int seen = 0;
    if (seen++ < 4)
        tlog("[fi] 输出纹理 %ux%u -> %llux%llu", w, h,
             (unsigned long long)g_fi_tw, (unsigned long long)g_fi_th);
}

// 取证：哪段代码创建了大尺寸的私有渲染目标？打 label + 调用栈（最多 4 次）
static void dump_big_rt_ex(id desc, const char *tag);
static void dump_big_rt(id desc) { dump_big_rt_ex(desc, "desc"); }

static void dump_big_rt_ex(id desc, const char *tag) {
    static int seen = 0;
    if (seen >= 6) return;
    uint32_t w = (uint32_t)msg_u(desc, @selector(width));
    uint32_t h = (uint32_t)msg_u(desc, @selector(height));
    uint32_t storage = (uint32_t)msg_u(desc, @selector(storageMode));
    uint32_t usage = (uint32_t)msg_u(desc, @selector(usage));
    if (w < 2560 || h < 1440) return;
    // iosurface 路径多为 Managed(=1)，Private(=2) 也要看；两者都收
    if (storage != 1 && storage != 2) return;
    if (tag) { /* 仅用于日志标签 */ }
    seen++;
    char label[64] = "-";
    copy_str_prop(desc, @selector(label), label, sizeof(label));
    if (!label[0]) snprintf(label, sizeof(label), "-");
    void *bt[14];
    int cnt = backtrace(bt, 14);
    tlog("[4krt] #%d [%s] %ux%u usage=0x%x storage=%u label=%s frames=%d", seen, tag ? tag : "?",
         w, h, usage, storage, label, cnt);
    for (int i = 1; i < cnt && i < 10; i++) {
        Dl_info di;
        if (dladdr(bt[i], &di) && di.dli_fname) {
            const char *base = strrchr(di.dli_fname, '/');
            tlog("[4krt]    #%d %s + 0x%llx %s", i, base ? base + 1 : di.dli_fname,
                 (unsigned long long)((uintptr_t)bt[i] - (uintptr_t)di.dli_fbase),
                 di.dli_sname ? di.dli_sname : "");
        } else {
            tlog("[4krt]    #%d %p (no image)", i, bt[i]);
        }
    }
}


static void view_record(id parent) {
    pthread_mutex_lock(&g_agg_mu); g_view_calls++; pthread_mutex_unlock(&g_agg_mu);
    if (!parent) return;
    if (!chain_responds(object_getClass(parent), @selector(width))) return;
    uint64_t w = msg_u(parent, @selector(width));
    uint64_t h = msg_u(parent, @selector(height));
    uint64_t fmt = msg_u(parent, @selector(pixelFormat));
    pthread_mutex_lock(&g_agg_mu);
    char buf[48];
    snprintf(buf, sizeof(buf), "%llux%llu fmt=%llu", (unsigned long long)w,
             (unsigned long long)h, (unsigned long long)fmt);
    int dup = 0;
    for (int i = 0; i < g_view_sizes_n; i++) if (!strcmp(g_view_sizes[i], buf)) dup = 1;
    if (!dup && g_view_sizes_n < 6) snprintf(g_view_sizes[g_view_sizes_n++], 48, "%s", buf);
    pthread_mutex_unlock(&g_agg_mu);
}

static void hook_texture_views(Class cls) {
    static Class done[8]; static int dn = 0;
    for (int i = 0; i < dn; i++) if (done[i] == cls) return;
    if (dn >= 8) return;
    done[dn++] = cls;

    SEL sel = @selector(newTextureViewWithPixelFormat:textureType:levels:slices:);
    Method m = class_getInstanceMethod(cls, sel);
    if (m && !already_hooked(SRC_DEV_DESC, method_getImplementation(m))) {
        id (*orig)(id, SEL, unsigned long, unsigned long, void *, void *) =
            (id (*)(id, SEL, unsigned long, unsigned long, void *, void *))method_getImplementation(m);
        IMP imp = imp_implementationWithBlock(^id(id me, unsigned long fmt, unsigned long tt,
                                                 void *lv, void *sl) {
            view_record(me);
            return orig(me, sel, fmt, tt, lv, sl);
        });
        method_setImplementation(m, imp);
        tlog("[hook] texture-view       cls=%s", class_getName(cls));
    }
}

// ---- Metal 4 MTLTextureViewPool：bindless / buffer-backed 纹理的唯一入口 ----
// 真机类名 _MTLTextureViewPool。若世界贴图全部以 buffer 承载，创建路径完全绕过
// MTLDevice，只能在这三个 setter 上看到。
static void tvp_note(id desc, int from_buf) {
    if (!desc) return;
    pthread_mutex_lock(&g_agg_mu);
    if (from_buf) g_tvp_buf++; else g_tvp_tex++;
    if (chain_responds(object_getClass(desc), @selector(width)) &&
        g_tvp_shapes_n < 8) {
        uint64_t w = msg_u(desc, @selector(width));
        uint64_t h = chain_responds(object_getClass(desc), @selector(height))
                         ? msg_u(desc, @selector(height)) : 0;
        uint64_t f = chain_responds(object_getClass(desc), @selector(pixelFormat))
                         ? msg_u(desc, @selector(pixelFormat)) : 0;
        char buf[56];
        snprintf(buf, sizeof(buf), "%s %llux%llu fmt=%llu", from_buf ? "buf" : "tex",
                 (unsigned long long)w, (unsigned long long)h, (unsigned long long)f);
        int dup = 0;
        for (int i = 0; i < g_tvp_shapes_n; i++) if (!strcmp(g_tvp_shapes[i], buf)) dup = 1;
        if (!dup) snprintf(g_tvp_shapes[g_tvp_shapes_n++], 56, "%s", buf);
    }
    pthread_mutex_unlock(&g_agg_mu);
}

static void hook_texture_view_pool(Class cls) {
    static Class done[4]; static int dn = 0;
    for (int i = 0; i < dn; i++) if (done[i] == cls) return;
    if (dn >= 4) return;
    done[dn++] = cls;
    int any = 0;

    SEL s1 = @selector(setTextureViewFromBuffer:descriptor:offset:bytesPerRow:atIndex:);
    Method m1 = class_getInstanceMethod(cls, s1);
    if (m1) {
        void (*o)(id, SEL, id, id, cd_uword, cd_uword, cd_uword) =
            (void (*)(id, SEL, id, id, cd_uword, cd_uword, cd_uword))method_getImplementation(m1);
        IMP imp = imp_implementationWithBlock(^void(id me, id buf, id d, cd_uword off,
                                                    cd_uword bpr, cd_uword idx) {
            tvp_note(d, 1);
            o(me, s1, buf, d, off, bpr, idx);
        });
        method_setImplementation(m1, imp);
        any = 1;
        tlog("[hook] tvp-from-buffer    cls=%s", class_getName(cls));
    }
    SEL s2 = @selector(setTextureView:descriptor:atIndex:);
    Method m2 = class_getInstanceMethod(cls, s2);
    if (m2) {
        void (*o)(id, SEL, id, id, cd_uword) =
            (void (*)(id, SEL, id, id, cd_uword))method_getImplementation(m2);
        IMP imp = imp_implementationWithBlock(^void(id me, id t, id d, cd_uword idx) {
            tvp_note(d, 0);
            o(me, s2, t, d, idx);
        });
        method_setImplementation(m2, imp);
        any = 1;
        tlog("[hook] tvp-from-texture   cls=%s", class_getName(cls));
    }
    if (!any && chain_responds(cls, @selector(setTextureView:atIndex:)))
        tlog("[hook] tvp-other          cls=%s（只有 setTextureView:atIndex:）", class_getName(cls));
}

static void hook_device_desc(Class cls) {
    SEL sel = @selector(newTextureWithDescriptor:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(SRC_DEV_DESC, cur)) return;
    imp_d1 orig = (imp_d1)cur;
    SEL s = sel;
    id (^blk)(id, id) = ^id(id me, id desc) {
        int d = t_depth++;
        if (d == 0) {
            fi_rewrite_tex(desc);
            if(g_probe_on){probe_record(desc, SRC_DEV_DESC); dump_big_rt(desc);}
        }
        id r = orig(me, s, desc);
        t_depth = d;
        return r;
    };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    mark_hooked(SRC_DEV_DESC, imp, cls);
}

// 设备侧：newTextureWithDescriptor:iosurface:plane:
static void hook_device_iosurface(Class cls) {
    SEL sel = @selector(newTextureWithDescriptor:iosurface:plane:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(SRC_DEV_IOSURF, cur)) return;
    imp_d_iosurf orig = (imp_d_iosurf)cur;
    SEL s = sel;
    id (^blk)(id, id, void *, cd_uword) = ^id(id me, id desc, void *surf, cd_uword plane) {
        int d = t_depth++;
        if (d == 0) { probe_record(desc, SRC_DEV_IOSURF); dump_big_rt_ex(desc, "iosurface"); }
        id r = orig(me, s, desc, surf, plane);
        t_depth = d;
        return r;
    };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    mark_hooked(SRC_DEV_IOSURF, imp, cls);
}

// 设备侧：newTextureWithDescriptor:offset:bytesPerRow:
static void hook_device_offset(Class cls) {
    SEL sel = @selector(newTextureWithDescriptor:offset:bytesPerRow:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(SRC_DEV_OFFSET, cur)) return;
    imp_d_off2 orig = (imp_d_off2)cur;
    SEL s = sel;
    id (^blk)(id, id, cd_uword, cd_uword) =
        ^id(id me, id desc, cd_uword off, cd_uword bpr) {
            int d = t_depth++;
            if (d == 0) probe_record(desc, SRC_DEV_OFFSET);
            id r = orig(me, s, desc, off, bpr);
            t_depth = d;
            return r;
        };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    mark_hooked(SRC_DEV_OFFSET, imp, cls);
}

// 设备侧：newTextureWithDescriptor:offset:bytesPerRow:bytesPerImage:
static void hook_device_offset_img(Class cls) {
    SEL sel = @selector(newTextureWithDescriptor:offset:bytesPerRow:bytesPerImage:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(SRC_DEV_OFFSET_IMG, cur)) return;
    imp_d_off3 orig = (imp_d_off3)cur;
    SEL s = sel;
    id (^blk)(id, id, cd_uword, cd_uword, cd_uword) =
        ^id(id me, id desc, cd_uword off, cd_uword bpr, cd_uword bpi) {
            int d = t_depth++;
            if (d == 0) probe_record(desc, SRC_DEV_OFFSET_IMG);
            id r = orig(me, s, desc, off, bpr, bpi);
            t_depth = d;
            return r;
        };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    mark_hooked(SRC_DEV_OFFSET_IMG, imp, cls);
}

static IMP g_bufhook[8];
static int g_bufhook_n = 0;
static int buf_hooked(IMP imp) {
    for (int i = 0; i < g_bufhook_n; i++) if (g_bufhook[i] == imp) return 1;
    return 0;
}
static void buf_mark(IMP imp) { if (g_bufhook_n < 8) g_bufhook[g_bufhook_n++] = imp; }

// 设备侧：newBufferWithLength:options: —— 流式世界数据可能全走 buffer，纹理 hook 看不到
static void hook_device_buffer(Class cls) {
    SEL sel = @selector(newBufferWithLength:options:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (buf_hooked(cur)) return;
    imp_uword2 orig = (imp_uword2)cur;
    SEL s = sel;
    id (^blk)(id, cd_uword, cd_uword) = ^id(id me, cd_uword len, cd_uword opts) {
        int d = t_depth++;
        id r = orig(me, s, len, opts);
        if (d == 0) {
            uint64_t n = (r && chain_responds(object_getClass(r), @selector(length)))
                             ? msg_u(r, @selector(length)) : (uint64_t)len;
            buf_record(r, n);
        }
        t_depth = d;
        return r;
    };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    buf_mark(imp);
    tlog("[hook] buffer-new         cls=%s", class_getName(cls));
}

// 设备侧：newBufferWithBytesNoCopy:length:options:deallocator:（包裹已有地址空间）
static void hook_device_buffer_nocopy(Class cls) {
    SEL sel = @selector(newBufferWithBytesNoCopy:length:options:deallocator:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (buf_hooked(cur)) return;
    typedef id (*imp_nocopy)(id, SEL, void *, cd_uword, cd_uword, id);
    imp_nocopy orig = (imp_nocopy)cur;
    SEL s = sel;
    id (^blk)(id, void *, cd_uword, cd_uword, id) =
        ^id(id me, void *ptr, cd_uword len, cd_uword opts, id dealloc) {
            int d = t_depth++;
            id r = orig(me, s, ptr, len, opts, dealloc);
            if (d == 0) {
                uint64_t n = (r && chain_responds(object_getClass(r), @selector(length)))
                                 ? msg_u(r, @selector(length)) : (uint64_t)len;
                buf_record_kind(BUFK_NOCOPY, n);
                bigbuf_capture(BUFK_NOCOPY, r, n);
            }
            t_depth = d;
            return r;
        };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    buf_mark(imp);
    tlog("[hook] buffer-nocopy      cls=%s", class_getName(cls));
}

// 设备侧：newBufferWithBytes:length:options:（一次性上传）
static void hook_device_buffer_bytes(Class cls) {
    SEL sel = @selector(newBufferWithBytes:length:options:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (buf_hooked(cur)) return;
    typedef id (*imp_bytes)(id, SEL, const void *, cd_uword, cd_uword);
    imp_bytes orig = (imp_bytes)cur;
    SEL s = sel;
    id (^blk)(id, const void *, cd_uword, cd_uword) =
        ^id(id me, const void *ptr, cd_uword len, cd_uword opts) {
            int d = t_depth++;
            id r = orig(me, s, ptr, len, opts);
            if (d == 0) {
                uint64_t n = (r && chain_responds(object_getClass(r), @selector(length)))
                                 ? msg_u(r, @selector(length)) : (uint64_t)len;
                buf_record_kind(BUFK_BYTES, n);
                bigbuf_capture(BUFK_BYTES, r, n);
            }
            t_depth = d;
            return r;
        };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    buf_mark(imp);
    tlog("[hook] buffer-bytes       cls=%s", class_getName(cls));
}

// 设备侧：newScratchBufferWithMinimumSize:（私有 API，SDK 头文件里没有；
// 仅按「一个 NSUInteger 入参」的命名约定探测，未实现则自动跳过）
static void hook_device_scratch(Class cls) {
    SEL sel = @selector(newScratchBufferWithMinimumSize:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (buf_hooked(cur)) return;
    typedef id (*imp_u1)(id, SEL, cd_uword);
    imp_u1 orig = (imp_u1)cur;
    SEL s = sel;
    id (^blk)(id, cd_uword) = ^id(id me, cd_uword len) {
        int d = t_depth++;
        id r = orig(me, s, len);
        if (d == 0) {
            uint64_t n = (r && chain_responds(object_getClass(r), @selector(length)))
                             ? msg_u(r, @selector(length)) : (uint64_t)len;
            buf_record_kind(BUFK_SCRATCH, n);
            bigbuf_capture(BUFK_SCRATCH, r, n);
        }
        t_depth = d;
        return r;
    };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    buf_mark(imp);
    tlog("[hook] buffer-scratch     cls=%s", class_getName(cls));
}

// 堆侧：newBufferWithLength:options:offset:（placement heap 的子分配，
// 大量世界数据实际是堆内 buffer，这一条以前完全没记账）
static void hook_heap_buffer(Class cls) {
    SEL sel = @selector(newBufferWithLength:options:offset:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (buf_hooked(cur)) return;
    typedef id (*imp_u3)(id, SEL, cd_uword, cd_uword, cd_uword);
    imp_u3 orig = (imp_u3)cur;
    SEL s = sel;
    id (^blk)(id, cd_uword, cd_uword, cd_uword) =
        ^id(id me, cd_uword len, cd_uword opts, cd_uword off) {
            int d = t_depth++;
            id r = orig(me, s, len, opts, off);
            if (d == 0) {
                uint64_t n = (r && chain_responds(object_getClass(r), @selector(length)))
                                 ? msg_u(r, @selector(length)) : (uint64_t)len;
                buf_record_kind(BUFK_HEAP, n);
                bigbuf_capture(BUFK_HEAP, r, n);
            }
            t_depth = d;
            return r;
        };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    buf_mark(imp);
    tlog("[hook] buffer-heap        cls=%s", class_getName(cls));
}

// 设备侧：newHeapWithDescriptor: —— 堆本身也是一次大额分配
static void hook_device_heap_new(Class cls) {
    SEL sel = @selector(newHeapWithDescriptor:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (buf_hooked(cur)) return;
    imp_d1 orig = (imp_d1)cur;
    SEL s = sel;
    id (^blk)(id, id) = ^id(id me, id desc) {
        int d = t_depth++;
        id r = orig(me, s, desc);
        if (d == 0) {
            uint64_t n = (r && chain_responds(object_getClass(r), @selector(size)))
                             ? msg_u(r, @selector(size)) : 0;
            pthread_mutex_lock(&g_buf_mu);
            g_heap_new_calls++;
            g_heap_new_bytes += n;
            pthread_mutex_unlock(&g_buf_mu);
        }
        t_depth = d;
        return r;
    };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    buf_mark(imp);
    tlog("[hook] heap-new           cls=%s", class_getName(cls));
}

// 堆侧：newTextureWithDescriptor:
static void hook_heap_desc(Class cls) {
    SEL sel = @selector(newTextureWithDescriptor:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(SRC_HEAP_DESC, cur)) return;
    imp_d1 orig = (imp_d1)cur;
    SEL s = sel;
    id (^blk)(id, id) = ^id(id me, id desc) {
        int d = t_depth++;
        cd_uword before = d == 0 ? heap_used(me) : 0;
        if (d == 0) probe_record(desc, SRC_HEAP_DESC);
        id r = orig(me, s, desc);
        if (d == 0) {
            cd_uword after = heap_used(me);
            if (after > before) __atomic_fetch_add(&g_heap_used_sum, (uint64_t)(after - before), __ATOMIC_RELAXED);
        }
        t_depth = d;
        return r;
    };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    mark_hooked(SRC_HEAP_DESC, imp, cls);
}

// 堆侧：newTextureWithDescriptor:offset:
static void hook_heap_offset(Class cls) {
    SEL sel = @selector(newTextureWithDescriptor:offset:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(SRC_HEAP_OFFSET, cur)) return;
    imp_h_off1 orig = (imp_h_off1)cur;
    SEL s = sel;
    id (^blk)(id, id, cd_uword) = ^id(id me, id desc, cd_uword off) {
        int d = t_depth++;
        cd_uword before = d == 0 ? heap_used(me) : 0;
        if (d == 0) probe_record(desc, SRC_HEAP_OFFSET);
        id r = orig(me, s, desc, off);
        if (d == 0) {
            cd_uword after = heap_used(me);
            if (after > before) __atomic_fetch_add(&g_heap_used_sum, (uint64_t)(after - before), __ATOMIC_RELAXED);
        }
        t_depth = d;
        return r;
    };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    mark_hooked(SRC_HEAP_OFFSET, imp, cls);
}

// 缓冲区侧：-[MTLBuffer newTextureWithDescriptor:offset:bytesPerRow:]（缓冲区视图纹理）
static void hook_buffer_offset(Class cls) {
    SEL sel = @selector(newTextureWithDescriptor:offset:bytesPerRow:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(SRC_BUFFER_OFFSET, cur)) return;
    imp_d_off2 orig = (imp_d_off2)cur;
    SEL s = sel;
    id (^blk)(id, id, cd_uword, cd_uword) =
        ^id(id me, id desc, cd_uword off, cd_uword bpr) {
            int d = t_depth++;
            if (d == 0) probe_record(desc, SRC_BUFFER_OFFSET);
            id r = orig(me, s, desc, off, bpr);
            t_depth = d;
            return r;
        };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    mark_hooked(SRC_BUFFER_OFFSET, imp, cls);
}

// Metal 4：-[MTLDevice newTensorWithDescriptor:error:]（tensor 也是显存分配）
static void hook_device_tensor(Class cls) {
    SEL sel = @selector(newTensorWithDescriptor:error:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(SRC_DEV_TENSOR, cur)) return;
    imp_out_err orig = (imp_out_err)cur;
    SEL s = sel;
    id (^blk)(id, id, void **) = ^id(id me, id desc, void **err) {
        int d = t_depth++;
        id r = orig(me, s, desc, err);
        if (d == 0 && r) probe_record_tensor(desc, r);
        t_depth = d;
        return r;
    };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    mark_hooked(SRC_DEV_TENSOR, imp, cls);
}

// Metal 4：-[MTLDevice newTensorWithDescriptor:offset:error:]
// 真机实测有 4 个 tensor（驻留集 7.9MB），但上面那个入口 calls=0 —— 说明走的是这个
// heap placement 变体。不补这一条，tensor 创建永远是「看见了对象、看不见创建」。
static void hook_device_tensor_offset(Class cls) {
    SEL sel = @selector(newTensorWithDescriptor:offset:error:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(SRC_DEV_TENSOR, cur)) return;
    typedef id (*imp_tensor_off)(id, SEL, id, cd_uword, void **);
    imp_tensor_off orig = (imp_tensor_off)cur;
    SEL s = sel;
    id (^blk)(id, id, cd_uword, void **) = ^id(id me, id desc, cd_uword off, void **err) {
        int d = t_depth++;
        if (d == 0 && desc) {
            // 这里顺便把「谁在调用」打出来（最多 3 次），确认是 ML 后处理还是渲染路径
            static int seen = 0;
            if (seen < 3) {
                seen++;
                void *bt[12];
                int cnt = backtrace(bt, 12);
                char label[48] = "-";
                copy_str_prop(desc, @selector(label), label, sizeof(label));
                tlog("[tensor] offset=%llu label=%s", (unsigned long long)off, label);
                for (int i = 1; i < cnt && i < 9; i++) {
                    Dl_info di;
                    if (dladdr(bt[i], &di) && di.dli_fname) {
                        const char *base = strrchr(di.dli_fname, '/');
                        tlog("[tensor]   #%d %s + 0x%llx %s", i, base ? base + 1 : di.dli_fname,
                             (unsigned long long)((uintptr_t)bt[i] - (uintptr_t)di.dli_fbase),
                             di.dli_sname ? di.dli_sname : "");
                    }
                }
            }
        }
        id r = orig(me, s, desc, off, err);
        if (d == 0 && r) probe_record_tensor(desc, r);
        t_depth = d;
        return r;
    };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    mark_hooked(SRC_DEV_TENSOR, imp, cls);
}

// Metal 4：-[MTLDevice newResidencySetWithDescriptor:error:] → 记下 set 与它的 label
static void hook_residency_create(Class cls) {
    SEL sel = @selector(newResidencySetWithDescriptor:error:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(SRC_RESIDENCY, cur)) return;
    imp_out_err orig = (imp_out_err)cur;
    SEL s = sel;
    id (^blk)(id, id, void **) = ^id(id me, id desc, void **err) {
        int d = t_depth++;
        id r = orig(me, s, desc, err);
        if (d == 0 && r) rss_note_create(r, desc);
        t_depth = d;
        return r;
    };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    mark_hooked(SRC_RESIDENCY, imp, cls);
}

// Metal 4：-[MTLResidencySet addAllocation:] / addAllocations:count:
static void hook_residency_add(Class cls) {
    SEL s1 = @selector(addAllocation:);
    Method m1 = class_getInstanceMethod(cls, s1);
    if (m1) {
        IMP cur = method_getImplementation(m1);
        if (!already_hooked(SRC_RESIDENCY, cur)) {
            imp_add1 orig = (imp_add1)cur;
            SEL sel = s1;
            void (^blk)(id, id) = ^void(id me, id a) {
                int d = t_depth++;
                orig(me, sel, a);
                if (d == 0) rss_add_allocations(me, &a, 1);
                t_depth = d;
            };
            IMP imp = imp_implementationWithBlock(blk);
            method_setImplementation(m1, imp);
            mark_hooked(SRC_RESIDENCY, imp, cls);
        }
    }
    SEL s2 = @selector(addAllocations:count:);
    Method m2 = class_getInstanceMethod(cls, s2);
    if (m2) {
        IMP cur = method_getImplementation(m2);
        if (!already_hooked(SRC_RESIDENCY, cur)) {
            imp_addn orig = (imp_addn)cur;
            SEL sel = s2;
            void (^blk)(id, const id *, cd_uword) = ^void(id me, const id *a, cd_uword n) {
                int d = t_depth++;
                orig(me, sel, a, n);
                if (d == 0) rss_add_allocations(me, a, n);
                t_depth = d;
            };
            IMP imp = imp_implementationWithBlock(blk);
            method_setImplementation(m2, imp);
            mark_hooked(SRC_RESIDENCY, imp, cls);
        }
    }
    // remove 侧只用于维护"当前存活 / 峰值"，不改累计口径
    SEL s3 = @selector(removeAllocation:);
    Method m3 = class_getInstanceMethod(cls, s3);
    if (m3) {
        IMP cur = method_getImplementation(m3);
        if (!already_hooked(SRC_RESIDENCY, cur)) {
            imp_add1 orig = (imp_add1)cur;
            SEL sel = s3;
            void (^blk)(id, id) = ^void(id me, id a) {
                int d = t_depth++;
                orig(me, sel, a);
                if (d == 0) rss_remove_allocations(me, 1);
                t_depth = d;
            };
            IMP imp = imp_implementationWithBlock(blk);
            method_setImplementation(m3, imp);
            mark_hooked(SRC_RESIDENCY, imp, cls);
        }
    }
    SEL s4 = @selector(removeAllocations:count:);
    Method m4 = class_getInstanceMethod(cls, s4);
    if (m4) {
        IMP cur = method_getImplementation(m4);
        if (!already_hooked(SRC_RESIDENCY, cur)) {
            imp_addn orig = (imp_addn)cur;
            SEL sel = s4;
            void (^blk)(id, const id *, cd_uword) = ^void(id me, const id *a, cd_uword n) {
                int d = t_depth++;
                orig(me, sel, a, n);
                if (d == 0) rss_remove_allocations(me, n);
                t_depth = d;
            };
            IMP imp = imp_implementationWithBlock(blk);
            method_setImplementation(m4, imp);
            mark_hooked(SRC_RESIDENCY, imp, cls);
        }
    }
}

// ---- 着色器库来源：data=预编译 metallib / source=运行时 MSL 编译（MSC 路径的特征）----
// Experimental offline substitutions only. No compilation or asset writes here.
enum { FM_CAP = 65536 };
static struct { char original[65], replacement[65]; size_t size; dispatch_data_t data; int disabled; } g_fm[FM_CAP];
static unsigned g_fm_count;
static char g_fm_dir[1200];
static pthread_once_t g_fm_once = PTHREAD_ONCE_INIT;
static pthread_mutex_t g_fm_mu = PTHREAD_MUTEX_INITIALIZER;
static int fm_compare(const void *a, const void *b) {
    return strcmp((const char *)a, (const char *)b); // original SHA is first member
}
static void fm_hex(const void *bytes, size_t size, char hex[65]) {
    unsigned char hash[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(bytes, (CC_LONG)size, hash);
    for (unsigned i=0;i<sizeof(hash);i++) snprintf(hex+i*2,3,"%02x",hash[i]);
}
#include "hud_jitter_fix.h"
static void fm_init(void) {
    const char *dir = getenv("CD_FAST_MATH_DIR");
    if (!dir || dir[0]!='/' || strlen(dir)>=sizeof(g_fm_dir)) {
        tlog("[fastmath] disabled: CD_FAST_MATH_DIR must be an absolute pack directory"); return;
    }
    snprintf(g_fm_dir,sizeof(g_fm_dir),"%s",dir);
    char path[1400]; snprintf(path,sizeof(path),"%s/manifest.txt",dir);
    FILE *f=fopen(path,"r");
    if (!f) {tlog("[fastmath] disabled: manifest open failed errno=%d path=%s",errno,path);return;}
    char line[256]; int invalid=0;
    while (fgets(line,sizeof(line),f)) {
        char old[65], replacement[65], extra; size_t size=0;
        if (g_fm_count==FM_CAP || sscanf(line,"%64[0-9a-f] %64[0-9a-f] %zu %c",old,replacement,&size,&extra)!=3 ||
            strlen(old)!=64 || strlen(replacement)!=64 || size<4 || size>16*1024*1024) {invalid=1;break;}
        snprintf(g_fm[g_fm_count].original,65,"%s",old);
        snprintf(g_fm[g_fm_count].replacement,65,"%s",replacement);
        g_fm[g_fm_count++].size=size;
    }
    if(ferror(f))invalid=1;
    fclose(f);
    qsort(g_fm,g_fm_count,sizeof(g_fm[0]),fm_compare);
    for(unsigned i=1;i<g_fm_count;i++) if(!strcmp(g_fm[i-1].original,g_fm[i].original))invalid=1;
    if(invalid){g_fm_count=0;tlog("[fastmath] disabled: invalid/oversized manifest");return;}
    tlog("[fastmath] enabled pack=%s entries=%u; experimental, no PSO/output guarantee",dir,g_fm_count);
}
static dispatch_data_t fm_lookup(dispatch_data_t input, int *slot) {
    *slot=-1;
    const char *flag=getenv("CD_FORCE_FAST_MATH");
    if(!flag || strcmp(flag,"1"))return NULL;
    pthread_once(&g_fm_once,fm_init);
    if(!g_fm_count)return NULL;
    size_t size=dispatch_data_get_size(input);
    if(size>16*1024*1024){
        uint64_t n=__atomic_add_fetch(&g_fm_misses,1,__ATOMIC_RELAXED);
        if(n<=4)tlog("[fastmath] original path: oversized input bytes=%zu",size);
        return NULL;
    }
    const void *bytes=NULL;
    dispatch_data_t map=dispatch_data_create_map(input,&bytes,&size);
    if(!map || !bytes){
        tlog("[fastmath] original path: input mapping failed");
        if(map)dispatch_release(map);return NULL;
    }
    char hash[65]; fm_hex(bytes,size,hash); dispatch_release(map);
    int found=-1;
    unsigned lo=0,hi=g_fm_count;
    while(lo<hi){unsigned mid=lo+(hi-lo)/2;int cmp=strcmp(hash,g_fm[mid].original);
        if(!cmp){found=(int)mid;break;}if(cmp<0)hi=mid;else lo=mid+1;}
    if(found<0){
        uint64_t n=__atomic_add_fetch(&g_fm_misses,1,__ATOMIC_RELAXED);
        if(n<=4 || n%10000==0)tlog("[fastmath] original path: no replacement sha256=%s misses=%llu",hash,(unsigned long long)n);
        return NULL;
    }
    pthread_mutex_lock(&g_fm_mu);
    if(!g_fm[found].disabled && !g_fm[found].data){
        char path[1400];snprintf(path,sizeof(path),"%s/%s.metallib",g_fm_dir,hash);
        int fd=open(path,O_RDONLY);struct stat st;void *buffer=NULL;size_t done=0;
        if(fd>=0 && !fstat(fd,&st) && S_ISREG(st.st_mode) && st.st_size==(off_t)g_fm[found].size){
            buffer=malloc(g_fm[found].size);
            while(buffer && done<g_fm[found].size){
                ssize_t n=read(fd,(char *)buffer+done,g_fm[found].size-done);
                if(n<0 && errno==EINTR)continue;
                if(n<=0)break;
                done+=(size_t)n;
            }
        }
        if(fd>=0)close(fd);
        char actual[65]={0};if(buffer && done==g_fm[found].size)fm_hex(buffer,done,actual);
        if(!buffer || done!=g_fm[found].size || memcmp(buffer,"MTLB",4) || strcmp(actual,g_fm[found].replacement)){
            free(buffer);g_fm[found].disabled=1;
            __atomic_add_fetch(&g_fm_fallbacks,1,__ATOMIC_RELAXED);
            tlog("[fastmath] fallback: missing/corrupt replacement sha256=%s path=%s",hash,path);
        }else{
            g_fm[found].data=dispatch_data_create(buffer,done,NULL,DISPATCH_DATA_DESTRUCTOR_FREE);
            if(!g_fm[found].data){free(buffer);g_fm[found].disabled=1;tlog("[fastmath] fallback: dispatch data creation failed sha256=%s",hash);}
        }
    }
    dispatch_data_t data=g_fm[found].disabled?NULL:g_fm[found].data;
    if(data){dispatch_retain(data);*slot=found;}
    pthread_mutex_unlock(&g_fm_mu);
    return data;
}

// Bounded opt-in sampling, not a complete inventory. Synchronous disk I/O affects timing.
static void capture_metallib(dispatch_data_t data, id library) {
    if (!getenv("CD_CAPTURE_METALLIB") || strcmp(getenv("CD_CAPTURE_METALLIB"), "1")) return;
    static pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;
    static unsigned count, attempts;
    static size_t total;
    static unsigned char seen[1024][CC_SHA256_DIGEST_LENGTH];
    static unsigned limit, attempt_limit;
    static char dir[1200];
    pthread_mutex_lock(&mu);
    if (!limit) {
        limit=64;
        const char *value=getenv("CD_CAPTURE_METALLIB_LIMIT");
        if(value){
            char *end=NULL;errno=0;unsigned long n=strtoul(value,&end,10);
            if(!errno && end!=value && !*end && n>=1 && n<=1024)limit=(unsigned)n;
            else tlog("[metallib-capture] invalid CD_CAPTURE_METALLIB_LIMIT; using 64");
        }
        attempt_limit=limit>64?65536:4096;
        tlog("[metallib-capture] sampling limits unique=%u attempts=%u bytes=67108864",limit,attempt_limit);
    }
    if (count >= limit || attempts >= attempt_limit || total >= 64 * 1024 * 1024) {
        pthread_mutex_unlock(&mu);
        return;
    }
    attempts++;
    size_t size = dispatch_data_get_size(data);
    if (size > 16 * 1024 * 1024 || size > 64 * 1024 * 1024 - total) {
        tlog("[metallib-capture] skip size=%zu (budget)", size);
        pthread_mutex_unlock(&mu);
        return;
    }
    const void *bytes = NULL;
    dispatch_data_t map = dispatch_data_create_map(data, &bytes, &size);
    if (!map || !bytes || size < 4 || memcmp(bytes, "MTLB", 4)) {
        tlog("[metallib-capture] map/MTLB validation failed size=%zu", size);
        if (map) dispatch_release(map);
        pthread_mutex_unlock(&mu);
        return;
    }
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(bytes, (CC_LONG)size, digest);
    for (unsigned i = 0; i < count; i++) {
        if (!memcmp(seen[i], digest, sizeof(digest))) {
            dispatch_release(map);
            pthread_mutex_unlock(&mu);
            return;
        }
    }
    if (!dir[0]) {
        const char *home = getenv("HOME");
        int n = snprintf(dir, sizeof(dir), "%s/" LOG_SUBDIR "/metallib-%d", home ? home : "/tmp", getpid());
        if (n < 0 || n >= (int)sizeof(dir) || (mkdir(dir, 0700) && errno != EEXIST)) {
            tlog("[metallib-capture] mkdir failed errno=%d", errno);
            dir[0] = 0;
            dispatch_release(map);
            pthread_mutex_unlock(&mu);
            return;
        }
    }
    char hex[65], path[1400];
    for (unsigned i = 0; i < sizeof(digest); i++) snprintf(hex + i * 2, 3, "%02x", digest[i]);
    snprintf(path, sizeof(path), "%s/%s.metallib", dir, hex);
    int fd = open(path, O_WRONLY | O_CREAT | O_EXCL, 0600);
    size_t done = 0;
    if (fd >= 0) {
        while (done < size) {
            ssize_t n = write(fd, (const char *)bytes + done, size - done);
            if (n < 0 && errno == EINTR) continue;
            if (n <= 0) break;
            done += (size_t)n;
        }
        if (close(fd)) done = 0;
    }
    if (done == size) {
        memcpy(seen[count++], digest, sizeof(digest));
        total += size;
        tlog("[metallib-capture] loaded library=%p sha256=%s bytes=%zu path=%s", library, hex, size, path);
    } else {
        tlog("[metallib-capture] write failed path=%s bytes=%zu/%zu errno=%d", path, done, size, errno);
        if (fd >= 0) unlink(path);
    }
    if (count == limit || attempts == attempt_limit || total >= 64 * 1024 * 1024)
        tlog("[metallib-capture] sampling limit reached unique=%u attempts=%u bytes=%zu", count, attempts, total);
    dispatch_release(map);
    pthread_mutex_unlock(&mu);
}

static void st_data_begin(void);
static void hook_library_data(Class cls) {
    SEL sel = @selector(newLibraryWithData:error:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(SRC_LIB_DATA, cur)) return;
    imp_out_err orig = (imp_out_err)cur;
    SEL s = sel;
    id (^blk)(id, id, void **) = ^id(id me, id data, void **err) {
        int d = t_depth++;
        if(g_shader_trace && st_parent)st_data_begin();
        size_t n = data ? dispatch_data_get_size((dispatch_data_t)data) : 0;
        struct timespec t0, t1;
        if(g_probe_on)clock_gettime(CLOCK_MONOTONIC, &t0);
        int fm_slot=-1;
        dispatch_data_t replacement=(d==0 && data)?fm_lookup((dispatch_data_t)data,&fm_slot):NULL;
        id r;
        if(replacement){
            void *replacement_error=NULL;
            r=orig(me,s,(id)replacement,&replacement_error);
            if(r){
                uint64_t hits=__atomic_add_fetch(&g_fm_hits,1,__ATOMIC_RELAXED);
                if(hits<=64 || hits%1000==0)tlog("[fastmath] substituted original=%s replacement=%s library=%p hits=%llu",g_fm[fm_slot].original,g_fm[fm_slot].replacement,r,(unsigned long long)hits);
            }else{
                pthread_mutex_lock(&g_fm_mu);g_fm[fm_slot].disabled=1;pthread_mutex_unlock(&g_fm_mu);
                __atomic_add_fetch(&g_fm_fallbacks,1,__ATOMIC_RELAXED);
                tlog("[fastmath] fallback: Metal rejected replacement original=%s error=%p",g_fm[fm_slot].original,replacement_error);
                r=orig(me,s,data,err);
                dispatch_release(replacement);replacement=NULL;
            }
        }else r=orig(me, s, data, err);
        if(g_probe_on)clock_gettime(CLOCK_MONOTONIC, &t1);
        if (d == 0 && g_probe_on) {
            int64_t us = ((int64_t)t1.tv_sec - (int64_t)t0.tv_sec) * 1000000 +
                         ((int64_t)t1.tv_nsec - (int64_t)t0.tv_nsec) / 1000;
            if (us < 0) us = 0;                      // 跨秒时 nsec 为负，必须先按有符号算
            pthread_mutex_lock(&g_lib_mu);
            g_lib_data_calls++;
            g_lib_data_bytes += n;
            g_lib_us_total += (uint64_t)us;
            if ((uint64_t)us > g_lib_us_max) g_lib_us_max = (uint64_t)us;
            if (us > 5000) g_lib_slow++;             // >5ms 视为真编译（缓存命中通常 <1ms）
            pthread_mutex_unlock(&g_lib_mu);
            if (r && data) capture_metallib(replacement?replacement:(dispatch_data_t)data, r);
        }
        if(replacement)dispatch_release(replacement);
        t_depth = d;
        return r;
    };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    mark_hooked(SRC_LIB_DATA, imp, cls);
}

static void hook_library_source(Class cls) {
    SEL sel = @selector(newLibraryWithSource:options:error:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(SRC_LIB_SOURCE, cur)) return;
    imp_src_err orig = (imp_src_err)cur;
    SEL s = sel;
    id (^blk)(id, id, id, void **) = ^id(id me, id src, id opts, void **err) {
        int d = t_depth++;
        cd_uword len = (g_probe_on && src) ? msg_u(src, @selector(length)) : 0;
        id r = orig(me, s, src, opts, err);
        if (d == 0 && g_probe_on) {
            pthread_mutex_lock(&g_lib_mu);
            g_lib_src_calls++;
            g_lib_src_chars += len;
            pthread_mutex_unlock(&g_lib_mu);
        }
        t_depth = d;
        return r;
    };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    mark_hooked(SRC_LIB_SOURCE, imp, cls);
}

static void hook_library_file(Class cls) {
    SEL sel = @selector(newLibraryWithFile:error:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(SRC_LIB_FILE, cur)) return;
    imp_out_err orig = (imp_out_err)cur;
    SEL s = sel;
    id (^blk)(id, id, void **) = ^id(id me, id path, void **err) {
        int d = t_depth++;
        id r = orig(me, s, path, err);
        if (d == 0 && g_probe_on) { pthread_mutex_lock(&g_lib_mu); g_lib_file_calls++; pthread_mutex_unlock(&g_lib_mu); }
        t_depth = d;
        return r;
    };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    mark_hooked(SRC_LIB_FILE, imp, cls);
}

// Independent, read-only attribution. Keep it separate from t_depth so nested
// file -> URL -> data calls are visible without affecting existing fast-math.
enum { ST_SOURCE, ST_SOURCE_ASYNC, ST_FILE, ST_URL, ST_M4, ST_M4_ASYNC, ST_KIND_COUNT };
static const char *const st_names[] = {"source", "source_async", "file", "url", "m4_source", "m4_source_async"};
static IMP st_hooks[ST_KIND_COUNT][32];
static unsigned st_hooks_n[ST_KIND_COUNT];
static uint64_t st_sequence, st_dropped;
static int st_has_imp(int kind, IMP imp) {
    for (unsigned i=0;i<st_hooks_n[kind];i++) if(st_hooks[kind][i]==imp)return 1;
    return 0;
}
static int st_install(Class cls, SEL sel, int kind, IMP imp) {
    Method m=class_getInstanceMethod(cls,sel);
    if(!m || !imp || st_hooks_n[kind]>=32){
        tlog("[shader-trace] hook_failed selector=%s class=%s reason=capacity-or-method",sel_getName(sel),class_getName(cls));
        if(imp)imp_removeBlock(imp);
        return 0;
    }
    st_hooks[kind][st_hooks_n[kind]++]=imp;
    method_setImplementation(m,imp);
    tlog("[shader-trace] hook selector=%s class=%s",sel_getName(sel),class_getName(cls));
    return 1;
}
static id st_obj(id obj, const char *selector) {
    if(!obj)return nil; SEL s=sel_registerName(selector);
    return class_respondsToSelector(object_getClass(obj),s)?((id(*)(id,SEL))objc_msgSend)(obj,s):nil;
}
static long st_int(id obj, const char *selector) {
    if(!obj)return -1; SEL s=sel_registerName(selector);
    return class_respondsToSelector(object_getClass(obj),s)?((long(*)(id,SEL))objc_msgSend)(obj,s):-1;
}
static void st_string(id str, char *out, size_t cap) {
    if(!cap)return;out[0]=0;
    if(!str){snprintf(out,cap,"<nil>");return;}
    SEL s=sel_registerName("UTF8String");
    if(!class_respondsToSelector(object_getClass(str),s)){snprintf(out,cap,"<unsupported>");return;}
    const char *p=((const char *(*)(id,SEL))objc_msgSend)(str,s);
    if(!p){snprintf(out,cap,"<invalid-utf8>");return;}
    size_t i=0;for(;i+1<cap && p[i];i++){unsigned char c=(unsigned char)p[i];out[i]=(c<32 || c==127)?' ':c;}out[i]=0;
    if(p[i] && cap>4){out[cap-4]='.';out[cap-3]='.';out[cap-2]='.';out[cap-1]=0;}
}
static void st_source(id source, char out[65], unsigned long *chars, unsigned long *bytes) {
    strcpy(out,"unavailable");*chars=0;*bytes=0;if(!source)return;
    SEL length=sel_registerName("length"), utf8=sel_registerName("UTF8String"), len8=sel_registerName("lengthOfBytesUsingEncoding:");
    if(!class_respondsToSelector(object_getClass(source),length)||!class_respondsToSelector(object_getClass(source),utf8)||
       !class_respondsToSelector(object_getClass(source),len8))return;
    *chars=((unsigned long(*)(id,SEL))objc_msgSend)(source,length);
    *bytes=((unsigned long(*)(id,SEL,unsigned long))objc_msgSend)(source,len8,4ul); // NSUTF8StringEncoding
    if(*bytes>1024*1024){strcpy(out,"too_large");return;}
    const char *p=((const char*(*)(id,SEL))objc_msgSend)(source,utf8);
    if(p)fm_hex(p,*bytes,out);
}
static uint64_t st_begin(const char *kind, id source, id options, id path, int is_url, id descriptor) {
    uint64_t seq=__atomic_add_fetch(&st_sequence,1,__ATOMIC_RELAXED);
    if(seq>512){if(__atomic_add_fetch(&st_dropped,1,__ATOMIC_RELAXED)==1)tlog("[shader-trace] limit=512; further events omitted");return 0;}
    void *frames[32];int n=backtrace(frames,32);
    char hash[65],pathbuf[1024],name[256];unsigned long chars,bytes;
    st_source(source,hash,&chars,&bytes);
    id pathstr=is_url?st_obj(path,"absoluteString"):path;
    st_string(pathstr,pathbuf,sizeof(pathbuf));
    st_string(st_obj(descriptor,"name"),name,sizeof(name));
    id macros=st_obj(options,"preprocessorMacros");
    char macros_hash[65];unsigned long macros_chars,macros_bytes;
    st_source(st_obj(macros,"description"),macros_hash,&macros_chars,&macros_bytes);
    tlog("[shader-trace] begin id=%llu parent=%llu kind=%s source_sha256=%s chars=%lu utf8_bytes=%lu path=\"%s\" descriptor_name=\"%s\" options=%s mathMode=%ld mathFunctions=%ld languageVersion=%ld optimizationLevel=%ld libraryType=%ld preserveInvariance=%ld macros_count=%ld macros_description_sha256=%s",
         (unsigned long long)seq,(unsigned long long)st_parent,kind,hash,chars,bytes,pathbuf,name,
         options?"explicit":"nil(default)",st_int(options,"mathMode"),st_int(options,"mathFloatingPointFunctions"),
         st_int(options,"languageVersion"),st_int(options,"optimizationLevel"),st_int(options,"libraryType"),
         st_int(options,"preserveInvariance"),st_int(macros,"count"),macros_hash);
    for(int i=1;i<n;i++){
        Dl_info info={0};if(!dladdr(frames[i],&info)||!info.dli_fname)continue;
        tlog("[shader-trace] caller id=%llu frame=%d image=%s offset=0x%llx symbol=%s",
             (unsigned long long)seq,i,info.dli_fname,(unsigned long long)((uintptr_t)frames[i]-(uintptr_t)info.dli_fbase),
             info.dli_sname?info.dli_sname:"?");
    }
    if(n<=1)tlog("[shader-trace] stack_unavailable id=%llu frames=%d",(unsigned long long)seq,n);
    if(n==32)tlog("[shader-trace] stack_truncated id=%llu limit=32",(unsigned long long)seq);
    return seq;
}
static void st_data_begin(void) {
    if(st_parent)tlog("[shader-trace] nested_data parent=%llu",(unsigned long long)st_parent);
}
static void st_finish(uint64_t trace_id, const char *phase, id result, int err_present) {
    if(trace_id)tlog("[shader-trace] end id=%llu phase=%s result=%p success=%d error_present=%d",
               (unsigned long long)trace_id,phase,result,result!=nil,err_present);
}
static void st_hook_source(Class cls, int async) {
    int kind=async?ST_SOURCE_ASYNC:ST_SOURCE;
    SEL sel=sel_registerName(async?"newLibraryWithSource:options:completionHandler:":"newLibraryWithSource:options:error:");
    Method m=class_getInstanceMethod(cls,sel);if(!m)return;IMP old=method_getImplementation(m);if(st_has_imp(kind,old))return;
    IMP imp;
    if(!async){
        imp=imp_implementationWithBlock(^id(id me,id src,id opts,void **err){
            uint64_t trace_id=st_begin(st_names[kind],src,opts,nil,0,nil),parent=st_parent;if(trace_id)st_parent=trace_id;
            id result=((id(*)(id,SEL,id,id,void**))old)(me,sel,src,opts,err);st_parent=parent;
            st_finish(trace_id,"return",result,(!result&&err&&*err));return result;
        });
    }else{
        imp=imp_implementationWithBlock(^(id me,id src,id opts,void (^completion)(id,id)){
            uint64_t trace_id=st_begin(st_names[kind],src,opts,nil,0,nil),parent=st_parent;if(trace_id)st_parent=trace_id;
            if(trace_id && completion){
                void (^wrapped)(id,id)=Block_copy(^(id library,id error){st_finish(trace_id,"callback",library,error!=nil);completion(library,error);});
                ((void(*)(id,SEL,id,id,id))old)(me,sel,src,opts,wrapped);Block_release(wrapped);
            }else ((void(*)(id,SEL,id,id,id))old)(me,sel,src,opts,completion);
            st_parent=parent;if(trace_id)tlog("[shader-trace] end id=%llu phase=submitted",(unsigned long long)trace_id);
        });
    }
    st_install(cls,sel,kind,imp);
}
static void st_hook_file(Class cls, int url) {
    int kind=url?ST_URL:ST_FILE;SEL sel=sel_registerName(url?"newLibraryWithURL:error:":"newLibraryWithFile:error:");
    Method m=class_getInstanceMethod(cls,sel);if(!m)return;IMP old=method_getImplementation(m);if(st_has_imp(kind,old))return;
    IMP imp=imp_implementationWithBlock(^id(id me,id path,void **err){
        uint64_t trace_id=st_begin(st_names[kind],nil,nil,path,url,nil),parent=st_parent;if(trace_id)st_parent=trace_id;
        id result=((id(*)(id,SEL,id,void**))old)(me,sel,path,err);st_parent=parent;
        st_finish(trace_id,"return",result,(!result&&err&&*err));return result;
    });
    st_install(cls,sel,kind,imp);
}
static void st_hook_compiler(Class cls, int async) {
    int kind=async?ST_M4_ASYNC:ST_M4;SEL sel=sel_registerName(async?"newLibraryWithDescriptor:completionHandler:":"newLibraryWithDescriptor:error:");
    Method m=class_getInstanceMethod(cls,sel);if(!m)return;IMP old=method_getImplementation(m);if(st_has_imp(kind,old))return;
    IMP imp;
    if(!async){
        imp=imp_implementationWithBlock(^id(id me,id desc,void **err){
            uint64_t trace_id=st_begin(st_names[kind],st_obj(desc,"source"),st_obj(desc,"options"),nil,0,desc),parent=st_parent;if(trace_id)st_parent=trace_id;
            id result=((id(*)(id,SEL,id,void**))old)(me,sel,desc,err);st_parent=parent;
            st_finish(trace_id,"return",result,(!result&&err&&*err));return result;
        });
    }else{
        imp=imp_implementationWithBlock(^id(id me,id desc,void (^completion)(id,id)){
            uint64_t trace_id=st_begin(st_names[kind],st_obj(desc,"source"),st_obj(desc,"options"),nil,0,desc),parent=st_parent;if(trace_id)st_parent=trace_id;
            id task;
            if(trace_id && completion){
                void (^wrapped)(id,id)=Block_copy(^(id library,id error){st_finish(trace_id,"callback",library,error!=nil);completion(library,error);});
                task=((id(*)(id,SEL,id,id))old)(me,sel,desc,wrapped);Block_release(wrapped);
            }else task=((id(*)(id,SEL,id,id))old)(me,sel,desc,completion);
            st_parent=parent;st_finish(trace_id,"task",task,0);return task;
        });
    }
    st_install(cls,sel,kind,imp);
}

static void hook_binary_archive(Class cls) {
    SEL sel = @selector(newBinaryArchiveWithDescriptor:error:);
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(SRC_ARCHIVE, cur)) return;
    imp_out_err orig = (imp_out_err)cur;
    SEL s = sel;
    id (^blk)(id, id, void **) = ^id(id me, id desc, void **err) {
        int d = t_depth++;
        id r = orig(me, s, desc, err);
        if (d == 0) { pthread_mutex_lock(&g_lib_mu); g_archive_calls++; pthread_mutex_unlock(&g_lib_mu); }
        t_depth = d;
        return r;
    };
    IMP imp = imp_implementationWithBlock(blk);
    method_setImplementation(m, imp);
    mark_hooked(SRC_ARCHIVE, imp, cls);
}

// ---- pipeline 创建：同步 render/compute + Metal 4 异步 ----
typedef id (*imp_pl1)(id, SEL, id, void **);
typedef id (*imp_pl3)(id, SEL, id, cd_uword, void *, void **);   // descriptor, options, reflection*, error
typedef void (*imp_pl4_async)(id, SEL, id, id, void (^)(id, id));

static int64_t now_us(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000000 + t.tv_nsec / 1000;
}

// MTL4Compiler 的其它签名（dynamic linking / 纯 completionHandler / 纯 error）
typedef id (*imp_cs3)(id, SEL, id, cd_uword, void **);                  // (desc, a, error)
typedef id (*imp_cs4)(id, SEL, id, cd_uword, cd_uword, void **);        // (desc, a, b, error)
typedef void (*imp_ca1)(id, SEL, id, void (^)(id, id));                 // (desc, completion)
typedef void (*imp_ca3)(id, SEL, id, cd_uword, cd_uword, void (^)(id, id)); // (desc, a, b, completion)

// 通用：按 selector 的冒号个数（=参数个数）分派，只做"透传 + 计时"，不解释参数语义。
// 这样 (desc,error) / (desc,opts,error) / (desc,dl,error) / (desc,dl,opts,error) 以及对应的
// completionHandler 异步版本都能统一处理（指针/整数参数在 ARM64 上都是 8 字节，ABI 一致）。
static void hook_pipeline_generic(Class cls, SEL sel, int kind) {
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (already_hooked(kind, cur)) return;
    SEL s = sel;
    const char *nm = sel_getName(sel);
    int colons = 0;
    for (const char *p = nm; *p; p++) if (*p == ':') colons++;
    int is_async = strstr(nm, "completionHandler") != NULL;
    IMP imp = NULL;

    if (!is_async) {
        if (colons == 2) {
            imp_pl1 f = (imp_pl1)cur;
            imp = imp_implementationWithBlock(^id(id me, id desc, void **e) {
                int d = t_depth++; int64_t t0 = now_us();
                id r = f(me, s, desc, e);
                if (d == 0) note_pipeline(desc, now_us() - t0, 0);
                t_depth = d; return r;
            });
        } else if (colons == 3) {
            imp_cs3 f = (imp_cs3)cur;
            imp = imp_implementationWithBlock(^id(id me, id desc, cd_uword a, void **e) {
                int d = t_depth++; int64_t t0 = now_us();
                id r = f(me, s, desc, a, e);
                if (d == 0) note_pipeline(desc, now_us() - t0, 0);
                t_depth = d; return r;
            });
        } else {
            imp_cs4 f = (imp_cs4)cur;
            imp = imp_implementationWithBlock(^id(id me, id desc, cd_uword a, cd_uword b, void **e) {
                int d = t_depth++; int64_t t0 = now_us();
                id r = f(me, s, desc, a, b, e);
                if (d == 0) note_pipeline(desc, now_us() - t0, 0);
                t_depth = d; return r;
            });
        }
    } else {
        if (colons == 2) {
            imp_ca1 f = (imp_ca1)cur;
            imp = imp_implementationWithBlock(^void(id me, id desc, void (^cb)(id, id)) {
                int64_t t0 = now_us();
                void (^w)(id, id) = ^void(id p, id e) { note_pipeline(desc, now_us() - t0, 1); if (cb) cb(p, e); };
                f(me, s, desc, w);
            });
        } else if (colons == 3) {
            imp_pl4_async f = (imp_pl4_async)cur;
            imp = imp_implementationWithBlock(^void(id me, id desc, id a, void (^cb)(id, id)) {
                int64_t t0 = now_us();
                void (^w)(id, id) = ^void(id p, id e) { note_pipeline(desc, now_us() - t0, 1); if (cb) cb(p, e); };
                f(me, s, desc, a, w);
            });
        } else {
            imp_ca3 f = (imp_ca3)cur;
            imp = imp_implementationWithBlock(^void(id me, id desc, cd_uword a, cd_uword b, void (^cb)(id, id)) {
                int64_t t0 = now_us();
                void (^w)(id, id) = ^void(id p, id e) { note_pipeline(desc, now_us() - t0, 1); if (cb) cb(p, e); };
                f(me, s, desc, a, b, w);
            });
        }
    }
    if (imp) {
        method_setImplementation(m, imp);
        mark_hooked(kind, imp, cls);
    }
}

// 把游戏二进制里实际出现的管线选择器全部注册一遍
static void hook_all_pipeline_sels(Class cls) {
    static const char *sels[] = {
        "newRenderPipelineStateWithDescriptor:error:",
        "newRenderPipelineStateWithDescriptor:options:reflection:error:",
        "newRenderPipelineStateWithDescriptor:completionHandler:",
        "newRenderPipelineStateWithDescriptor:options:completionHandler:",
        "newRenderPipelineStateWithDescriptor:compilerTaskOptions:error:",
        "newRenderPipelineStateWithDescriptor:compilerTaskOptions:completionHandler:",
        "newRenderPipelineStateWithDescriptor:dynamicLinkingDescriptor:error:",
        "newRenderPipelineStateWithDescriptor:dynamicLinkingDescriptor:compilerTaskOptions:error:",
        "newRenderPipelineStateWithDescriptor:dynamicLinkingDescriptor:compilerTaskOptions:completionHandler:",
        "newComputePipelineStateWithDescriptor:error:",
        "newComputePipelineStateWithDescriptor:options:reflection:error:",
        "newComputePipelineStateWithDescriptor:options:completionHandler:",
        "newComputePipelineStateWithDescriptor:compilerTaskOptions:error:",
        "newComputePipelineStateWithDescriptor:compilerTaskOptions:completionHandler:",
        "newComputePipelineStateWithDescriptor:dynamicLinkingDescriptor:error:",
        "newComputePipelineStateWithDescriptor:dynamicLinkingDescriptor:compilerTaskOptions:error:",
        "newComputePipelineStateWithDescriptor:dynamicLinkingDescriptor:compilerTaskOptions:completionHandler:",
    };
    for (size_t i = 0; i < sizeof(sels) / sizeof(sels[0]); i++) {
        SEL s = sel_registerName(sels[i]);
        if (!chain_responds(cls, s)) continue;
        int is_async = strstr(sels[i], "completionHandler") != NULL;
        hook_pipeline_generic(cls, s, is_async ? SRC_PL4_ASYNC : SRC_PL_M4_SYNC);
    }
}

// ---- MetalFX 曝光覆盖：CD_FX_EXPOSURE=<ev> 时把引擎的曝光纹理换成常量 1x1 ----
// 只在 scaler 这一处替换，不碰引擎计算，可一键回退（不设变量=完全不介入）。
typedef struct { cd_uword x, y, z, w, h, d; } cd_region;   // 与 MTLRegion 同布局
typedef struct { cd_uword x, y, z; } cd_origin;           // 与 MTLOrigin 同布局
typedef struct { cd_uword width, height, depth; } cd_size3; // 与 MTLSize 同布局

static float g_fx_fixed_val;
static int g_fx_fixed_state;      // 0=未读 env，1=启用，-1=关闭
static id g_fx_fixed_tex;
static int g_fx_desc_logged;

static id make_exposure_tex(id device, float v) {
    if (!device) {
        // 不要用 [texture device]：真机纹理对象上没这个 selector（会 doesNotRecognizeSelector 崩）
        static id (*create_dev)(void) = NULL;
        if (!create_dev) create_dev = (id (*)(void))dlsym(RTLD_DEFAULT, "MTLCreateSystemDefaultDevice");
        if (create_dev) device = create_dev();
    }
    if (!device) return NULL;
    Class dcls = objc_lookUpClass("MTLTextureDescriptor");
    if (!dcls) return NULL;
    id desc = ((id (*)(id, SEL, cd_uword, cd_uword, cd_uword, BOOL))objc_msgSend)(
        (id)dcls, @selector(texture2DDescriptorWithPixelFormat:width:height:mipmapped:),
        55 /*R32Float*/, 1, 1, NO);
    if (!desc) return NULL;
    ((void (*)(id, SEL, cd_uword))objc_msgSend)(desc, @selector(setUsage:), 0x01 /*ShaderRead*/);
    ((void (*)(id, SEL, cd_uword))objc_msgSend)(desc, @selector(setStorageMode:), 0 /*Shared*/);

    t_depth++;   // 别让这张辅助纹理进探针统计
    // 注意：Metal 里没有 newTextureWithDescriptor:error:，只有 newTextureWithDescriptor:
    id tex = ((id (*)(id, SEL, id))objc_msgSend)(device, @selector(newTextureWithDescriptor:), desc);
    t_depth--;

    if (tex) {
        cd_region r = {0, 0, 0, 1, 1, 1};
        ((void (*)(id, SEL, cd_region, cd_uword, const void *, cd_uword))objc_msgSend)(
            tex, @selector(replaceRegion:mipmapLevel:withBytes:bytesPerRow:), r, 0, &v, 4);
    }
    return tex;
}

static void fx_parse_env(void) {
    if (g_fx_fixed_state != 0) return;
    const char *e = getenv("CD_FX_EXPOSURE");
    if (e && strcasecmp(e, "auto") == 0) {
        g_fx_fixed_state = 2;                 // MetalFX 官方自动曝光
    } else {
        char *end=NULL;
        float v = (e && *e) ? strtof(e, &end) : 0.0f;
        g_fx_fixed_state = (e && end && end!=e && !*end && isfinite(v) && v > 0.0f) ? 1 : -1;
        g_fx_fixed_val = v;
    }
    tlog("[metalfx] CD_FX_EXPOSURE=%s -> %s", e && *e ? e : "(unset)",
         g_fx_fixed_state == 2 ? "改用 MetalFX 自动曝光"
         : (g_fx_fixed_state > 0 ? "常量覆盖" : "不干预"));
}

// ---- 曝光回读：把引擎每帧传入的 1x1 R32Float 曝光纹理拷回 CPU ----
// HUD 的 os_log 把指标值打成 <private>，拿不到 Exposure；这里直接 blit 回读原始浮点。
// 只读不改：即使 CD_FX_EXPOSURE 在替换纹理，也照样先记下引擎的原纹理。
static id g_fx_exp_tex;              // 引擎原始曝光纹理（retain 住）
static uint64_t g_fx_exp_reads;
static int g_fx_exp_shape_logged;
static pthread_mutex_t g_fx_exp_mu = PTHREAD_MUTEX_INITIALIZER;

static void fx_capture_exposure_tex(id tex) {
    if (!tex) return;
    if (tex == g_fx_exp_tex) return;   // 绝大多数帧是同一张，避免每帧 retain/release
    id keep = (id)((id (*)(id, SEL))objc_msgSend)(tex, @selector(retain));
    pthread_mutex_lock(&g_fx_exp_mu);
    id old = g_fx_exp_tex;
    g_fx_exp_tex = keep;
    pthread_mutex_unlock(&g_fx_exp_mu);
    if (old) ((void (*)(id, SEL))objc_msgSend)(old, @selector(release));
}

static void fx_readback_exposure(void) {
    pthread_mutex_lock(&g_fx_exp_mu);
    id tex = g_fx_exp_tex;
    if (tex) ((id (*)(id, SEL))objc_msgSend)(tex, @selector(retain));
    pthread_mutex_unlock(&g_fx_exp_mu);
    if (!tex) return;

    cd_uword fmt = msg_u(tex, @selector(pixelFormat));
    cd_uword w = msg_u(tex, @selector(width));
    cd_uword h = msg_u(tex, @selector(height));
    if (!g_fx_exp_shape_logged) {
        g_fx_exp_shape_logged = 1;
        tlog("[metalfx] exposure readback 目标 fmt=%llu %llux%llu",
             (unsigned long long)fmt, (unsigned long long)w, (unsigned long long)h);
    }
    if (fmt != 55 /* R32Float */ || w != 1 || h != 1) {
        ((void (*)(id, SEL))objc_msgSend)(tex, @selector(release));
        return;
    }

    // 懒建：默认设备 + 命令队列 + 4B shared buffer
    static id dev, queue, buf;
    if (!dev) {
        static id (*create_dev)(void) = NULL;
        if (!create_dev) create_dev = (id (*)(void))dlsym(RTLD_DEFAULT, "MTLCreateSystemDefaultDevice");
        if (create_dev) dev = create_dev();
        if (dev) queue = ((id (*)(id, SEL))objc_msgSend)(dev, @selector(newCommandQueue));
        if (dev) {
            t_depth++;   // buffer 不参与纹理统计，这里只是对称保护
            buf = ((id (*)(id, SEL, cd_uword, cd_uword))objc_msgSend)(
                dev, @selector(newBufferWithLength:options:), 16, 0 /* Shared */);
            t_depth--;
        }
    }
    if (!dev || !queue || !buf) {
        ((void (*)(id, SEL))objc_msgSend)(tex, @selector(release));
        return;
    }

    id cb = ((id (*)(id, SEL))objc_msgSend)(queue, @selector(commandBuffer));
    id enc = cb ? ((id (*)(id, SEL))objc_msgSend)(cb, @selector(blitCommandEncoder)) : NULL;
    if (!enc) {
        ((void (*)(id, SEL))objc_msgSend)(tex, @selector(release));
        return;
    }
    cd_origin org = {0, 0, 0};
    cd_size3 sz = {1, 1, 1};
    ((void (*)(id, SEL, id, cd_uword, cd_uword, cd_origin, cd_size3, id,
               cd_uword, cd_uword, cd_uword))objc_msgSend)(
        enc,
        @selector(copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:toBuffer:destinationOffset:destinationBytesPerRow:destinationBytesPerImage:),
        tex, 0, 0, org, sz, buf, 0, 4, 4);
    ((void (*)(id, SEL))objc_msgSend)(enc, @selector(endEncoding));
    ((void (*)(id, SEL))objc_msgSend)(cb, @selector(commit));
    ((void (*)(id, SEL))objc_msgSend)(cb, @selector(waitUntilCompleted));

    float v = 0.0f;
    void *p = ((void *(*)(id, SEL))objc_msgSend)(buf, @selector(contents));
    if (p) memcpy(&v, p, sizeof(v));
    g_fx_exp_reads++;
    tlog("[metalfx] exposure readback #%llu = %.6f tex=%p",
         (unsigned long long)g_fx_exp_reads, (double)v, (void *)tex);
    ((void (*)(id, SEL))objc_msgSend)(tex, @selector(release));
}

// ---- MetalFX：曝光是引擎传还是让 scaler 自己算 ----
// 创建帧插值器前改写描述符的 outputWidth/Height（SDK：descriptor 上可写，实例上只读）
static void fi_patch_desc(id desc) {
    if (g_fi_mode == 0) return;
    Class c = object_getClass(desc);
    if (!chain_responds(c, @selector(outputWidth))) return;
    uint64_t ow = msg_u(desc, @selector(outputWidth));
    uint64_t oh = msg_u(desc, @selector(outputHeight));
    if (!ow || !oh) return;
    int known = 0;
    for (int i = 0; i < g_fi_orig_n; i++)
        if (g_fi_orig[i][0] == ow && g_fi_orig[i][1] == oh) known = 1;
    if (!known && g_fi_orig_n < 4) {
        g_fi_orig[g_fi_orig_n][0] = ow;
        g_fi_orig[g_fi_orig_n][1] = oh;
        g_fi_orig_n++;
    }
    if (g_fi_mode == 1) {                    // auto：跟随 drawable
        if (!g_last_dw_w || !g_last_dw_h) {
            tlog("[fi] 还没拿到 drawable 尺寸，本次跳过改写");
            return;
        }
        g_fi_tw = g_last_dw_w; g_fi_th = g_last_dw_h;
    }
    if (!g_fi_tw || g_fi_th >= oh) return;   // 只在缩小时生效
    ((void (*)(id, SEL, unsigned long))((IMP)objc_msgSend))(desc, @selector(setOutputWidth:), g_fi_tw);
    ((void (*)(id, SEL, unsigned long))((IMP)objc_msgSend))(desc, @selector(setOutputHeight:), g_fi_th);
    static int seen = 0;
    if (seen++ < 4)
        tlog("[fi] 描述符 output %llux%llu -> %llux%llu", (unsigned long long)ow,
             (unsigned long long)oh, (unsigned long long)g_fi_tw, (unsigned long long)g_fi_th);
}

// 记录 MetalFX 的输入/输出尺寸。
// 注意：inputWidth/outputWidth 是**描述符**上的属性（readwrite），scaler 实例上只有
// inputContentWidth/Height，所以尺寸要从描述符读（SDK 头 MTLFXTemporalScaler.h）。
static void fx_report_sizes(id desc, id scaler) {
    if (!desc) return;
    Class c = object_getClass(desc);
    SEL siw = @selector(inputWidth), sih = @selector(inputHeight);
    SEL sow = @selector(outputWidth), soh = @selector(outputHeight);
    if (!chain_responds(c, siw) || !chain_responds(c, sow)) return;
    uint64_t iw = msg_u(desc, siw), ih = msg_u(desc, sih);
    uint64_t ow = msg_u(desc, sow), oh = msg_u(desc, soh);
    uint64_t cw = 0, ch = 0;
    if (scaler && chain_responds(object_getClass(scaler), @selector(inputContentWidth))) {
        cw = msg_u(scaler, @selector(inputContentWidth));
        ch = msg_u(scaler, @selector(inputContentHeight));
    }
    static int seen = 0;
    if (seen < 8) {
        seen++;
        tlog("[metalfx] scaler 输入 %llux%llu (内容 %llux%llu) -> 输出 %llux%llu",
             (unsigned long long)iw, (unsigned long long)ih,
             (unsigned long long)cw, (unsigned long long)ch,
             (unsigned long long)ow, (unsigned long long)oh);
    }
}

// 帧插值（帧生成）的输入/输出尺寸：与超分 scaler 不同，输出通常等于呈现分辨率
static Class g_fi_cls[8];
static int g_fi_n = 0;
static void hook_frame_interpolator(Class cls) {
    // 必须按类去重：Metal 4 的帧插值描述符是子类（_M4FX...），
    // 用全局布尔当守卫会把子类挡掉（实测主菜单有帧生成却一次没截到）。
    for (int i = 0; i < g_fi_n; i++) if (g_fi_cls[i] == cls) return;
    if (g_fi_n >= 8) return;
    g_fi_cls[g_fi_n++] = cls;
    const char *sels[2] = {"newFrameInterpolatorWithDevice:",
                           "newFrameInterpolatorWithDevice:compiler:"};
    for (int k = 0; k < 2; k++) {
        SEL sel = sel_registerName(sels[k]);
        Method m = class_getInstanceMethod(cls, sel);
        if (!m || already_hooked(SRC_PL_M4_SYNC, method_getImplementation(m))) continue;
        IMP cur = method_getImplementation(m);
        if (k == 0) {
            id (*orig)(id, SEL, id) = (id (*)(id, SEL, id))cur;
            IMP imp = imp_implementationWithBlock(^id(id me, id dev) {
                fi_patch_desc(me);
                id r = orig(me, sel, dev);
                fx_report_sizes(me, r);
                return r;
            });
            method_setImplementation(m, imp);
        } else {
            id (*orig)(id, SEL, id, id) = (id (*)(id, SEL, id, id))cur;
            IMP imp = imp_implementationWithBlock(^id(id me, id dev, id comp) {
                fi_patch_desc(me);
                id r = orig(me, sel, dev, comp);
                fx_report_sizes(me, r);
                return r;
            });
            method_setImplementation(m, imp);
        }
        tlog("[hook] fx-interpolator     cls=%s sel=%s", class_getName(cls), sels[k]);
    }
}

// ---- CoreVideo 纹理创建：已放弃 ----
// 2026-11-08 实测：用 __DATA,__interpose 接管 CVMetalTextureCacheCreateTextureFromImage
// 会让游戏在 MetalFX 建曝光纹理后立刻 SIGBUS（exit 138）。原因是该 dylib 不链接
// CoreVideo，replacee 地址只能靠 -U 悬空解析，interpose 表拿到的不是可调用的原实现。
// 结论：不在这条路上做观测；世界贴图的去向改用「驻留集对象分类 / 形状分布」回答，
// 已经能拿到 AGXG18GFamilyTexture 的真实尺寸分布，不需要 interpose。

static void hook_metalfx(Class cls) {
    static Class hooked[64]; static unsigned hooked_n;
    for(unsigned i=0;i<hooked_n;i++)if(hooked[i]==cls)return;
    if(hooked_n==64){tlog("[metalfx] hook class limit reached; class=%s unchanged",class_getName(cls));return;}
    hooked[hooked_n++]=cls;
    // scaler 创建入口：两个都在描述符类上
    SEL mk1 = @selector(newTemporalScalerWithDevice:);
    SEL mk2 = @selector(newTemporalScalerWithDevice:compiler:);
    Method m1 = class_getInstanceMethod(cls, mk1);
    if (g_probe_on && m1 && !already_hooked(SRC_PL_M4_SYNC, method_getImplementation(m1))) {
        id (*orig)(id, SEL, id) = (id (*)(id, SEL, id))method_getImplementation(m1);
        SEL s = mk1;
        IMP imp = imp_implementationWithBlock(^id(id me, id dev) {
            id r = orig(me, s, dev);
            fx_report_sizes(me, r);
            return r;
        });
        method_setImplementation(m1, imp);
        tlog("[hook] metalfx-create1    cls=%s", class_getName(cls));
    }
    Method m2 = class_getInstanceMethod(cls, mk2);
    if (g_probe_on && m2 && !already_hooked(SRC_PL_M4_SYNC, method_getImplementation(m2))) {
        id (*orig2)(id, SEL, id, id) = (id (*)(id, SEL, id, id))method_getImplementation(m2);
        SEL s2 = mk2;
        IMP imp2 = imp_implementationWithBlock(^id(id me, id dev, id comp) {
            id r = orig2(me, s2, dev, comp);
            fx_report_sizes(me, r);
            return r;
        });
        method_setImplementation(m2, imp2);
        tlog("[hook] metalfx-create2    cls=%s", class_getName(cls));
    }

    SEL sAuto = @selector(setAutoExposureEnabled:);
    Method mAuto = class_getInstanceMethod(cls, sAuto);
    if (mAuto && !already_hooked(SRC_PL_M4_SYNC, method_getImplementation(mAuto))) {
        void (*orig)(id, SEL, BOOL) = (void (*)(id, SEL, BOOL))method_getImplementation(mAuto);
        SEL s = sAuto;
        IMP imp = imp_implementationWithBlock(^void(id me, BOOL on) {
            fx_parse_env();
            if (g_fx_fixed_state == 2) on = YES;   // auto 模式：无视引擎传的 NO
            if(g_probe_on){
                pthread_mutex_lock(&g_fx_mu);
                if (on) g_fx_auto_on++; else g_fx_auto_off++;
                pthread_mutex_unlock(&g_fx_mu);
            }
            orig(me, s, on);
        });
        method_setImplementation(mAuto, imp);
        tlog("[hook] metalfx-autoexp     cls=%s", class_getName(cls));
    }

    SEL sTex = @selector(setExposureTexture:);
    Method mTex = class_getInstanceMethod(cls, sTex);
    if (mTex) {
        void (*orig)(id, SEL, id) = (void (*)(id, SEL, id))method_getImplementation(mTex);
        SEL s = sTex;
        IMP imp = imp_implementationWithBlock(^void(id me, id tex) {
            fx_parse_env();
            if(g_probe_on)fx_capture_exposure_tex(tex); // 回读/retain仅完整取证开启
            // auto 模式：不再传引擎的曝光纹理，让 scaler 自己算
            if (g_fx_fixed_state == 2) tex = nil;
            // 第一次见到曝光纹理：记下形状，便于判断是不是 1x1 float
            if (g_probe_on && tex && !g_fx_desc_logged) {
                g_fx_desc_logged = 1;
                cd_uword fmt = ((cd_uword (*)(id, SEL))objc_msgSend)(tex, @selector(pixelFormat));
                cd_uword w = ((cd_uword (*)(id, SEL))objc_msgSend)(tex, @selector(width));
                cd_uword h = ((cd_uword (*)(id, SEL))objc_msgSend)(tex, @selector(height));
                cd_uword st = ((cd_uword (*)(id, SEL))objc_msgSend)(tex, @selector(storageMode));
                tlog("[metalfx] 曝光纹理 fmt=%llu %llux%llu storage=%llu",
                     (unsigned long long)fmt, (unsigned long long)w, (unsigned long long)h,
                     (unsigned long long)st);
            }
            if (tex && g_fx_fixed_state > 0) {
                if (!g_fx_fixed_tex) {
                    g_fx_fixed_tex = make_exposure_tex(NULL, g_fx_fixed_val);
                    if (!g_fx_fixed_tex) tlog("[metalfx] 常量曝光纹理创建失败，退回引擎值");
                }
                if (g_fx_fixed_tex) tex = g_fx_fixed_tex;
            }
            if(g_probe_on){
                pthread_mutex_lock(&g_fx_mu);
                if (tex) g_fx_tex_set++; else g_fx_tex_nil++;
                pthread_mutex_unlock(&g_fx_mu);
            }
            orig(me, s, tex);
        });
        method_setImplementation(mTex, imp);
        tlog("[hook] metalfx-expotex    cls=%s", class_getName(cls));
    }

    SEL sEx = @selector(setExposure:);
    Method mEx = class_getInstanceMethod(cls, sEx);
    if (g_probe_on && mEx) {
        void (*orig)(id, SEL, float) = (void (*)(id, SEL, float))method_getImplementation(mEx);
        SEL s = sEx;
        IMP imp = imp_implementationWithBlock(^void(id me, float v) {
            pthread_mutex_lock(&g_fx_mu);
            g_fx_expo_calls++;
            g_fx_expo_last = v;
            pthread_mutex_unlock(&g_fx_mu);
            orig(me, s, v);
        });
        method_setImplementation(mEx, imp);
        tlog("[hook] metalfx-exposure   cls=%s", class_getName(cls));
    }
}

static Protocol *g_pdev = NULL;
static Protocol *g_pheap = NULL;
static Protocol *g_pbuf = NULL;
static Protocol *g_prss = NULL;
static Protocol *g_pcomp = NULL;

// 只用元数据遍历（class_copyMethodList + superclass 链）判断某个类是否响应 selector。
// 不要用 class_getInstanceMethod：它走 lookUpImpOrForward，会触发目标类的 +initialize，
// 在游戏进程里对 SceneKit 之类无关类调用会直接抛 NSException 崩掉（已实测）。
static int chain_responds(Class cls, SEL sel) {
    for (Class c = cls; c; c = class_getSuperclass(c)) {
        unsigned int n = 0;
        Method *ml = class_copyMethodList(c, &n);
        int found = 0;
        for (unsigned int i = 0; i < n; i++) {
            if (method_getName(ml[i]) == sel) { found = 1; break; }
        }
        free(ml);
        if (found) return 1;
    }
    return 0;
}

// 协议一致时优先按协议判定（class_conformsToProtocol 同样只读元数据，不触发 +initialize）；
// 协议本身缺失（Metal 未加载的极端情况）才退回方法表遍历。
static int cls_is_device(Class cls) {
    if (g_pdev) return class_conformsToProtocol(cls, g_pdev);
    return chain_responds(cls, @selector(newCommandQueue));
}

static int cls_is_heap(Class cls) {
    if (g_pheap) return class_conformsToProtocol(cls, g_pheap);
    return chain_responds(cls, @selector(maxAvailableSizeWithAlignment:));
}

static int cls_is_buffer(Class cls) {
    if (g_pbuf) return class_conformsToProtocol(cls, g_pbuf);
    return chain_responds(cls, @selector(didModifyRange:));
}

// 真机类 AGXG18GFamilyResidencySet 不声明 MTLResidencySet 协议，所以不能只靠 conformance；
// 退路是看它是否实现了驻留集独有的两个方法（仍在 Metal/AGX 镜像内，元数据遍历安全）。
static int cls_is_residency_set(Class cls) {
    if (g_prss && class_conformsToProtocol(cls, g_prss)) return 1;
    return chain_responds(cls, @selector(requestResidency)) &&
           chain_responds(cls, @selector(addAllocations:count:));
}

// Metal 4 的编译发生在 MTL4Compiler 上，不是 MTLDevice
static int cls_is_compiler(Class cls) {
    if (g_pcomp && class_conformsToProtocol(cls, g_pcomp)) return 1;
    return chain_responds(cls, @selector(newRenderPipelineStateWithDescriptor:compilerTaskOptions:completionHandler:));
}

static int g_last_class_count = -1;

// ---- 可选：强制关闭 HiDPI（把 CAMetalLayer.contentsScale 钳到 1.0）----
// 2048x1152 点 @2x 时 drawable 是 4096x2304；钳到 1.0 后 drawable 变成点分辨率，
// 像素数降到 1/4，由合成器放大。CD_DISABLE_HIDPI=1 显式开启（默认关）。
static int g_cfg_hidpi = 0;
static int g_hidpi_hooked = 0;
static double g_orig_scale = 1.0;
// 帧生成（MetalFX frame interpolation）输出尺寸改写：0=关 1=auto(跟随 drawable) 2=显式

// 只读：记录应用请求的 drawableSize + 池大小（maximumDrawableCount），算池占用
static int g_dw_probed = 0;
static void hook_drawable_probe(Class cls) {
    SEL sds = @selector(setDrawableSize:);
    Method m = class_getInstanceMethod(cls, sds);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (cur == (IMP)hook_drawable_probe) return;   // 占位防重入（实际用标志位）
    if (g_dw_probed && cur != method_getImplementation(m)) return;
    g_dw_probed = 1;
    IMP ods = cur;
    IMP nds = imp_implementationWithBlock(^void(id me, cd_size sz) {
        // 每次都要更新（全屏/窗口切换会改尺寸），不能放在日志节流里
        if (sz.width >= 1 && sz.height >= 1) {
            g_last_dw_w = (uint64_t)sz.width;
            g_last_dw_h = (uint64_t)sz.height;
        }
        static cd_size seen_sz[8];
        static int seen = 0;
        int dup = 0;
        for (int i = 0; i < seen; i++)
            if (seen_sz[i].width == sz.width && seen_sz[i].height == sz.height) dup = 1;
        if (!dup && seen < 8 && sz.width >= 1) {
            seen_sz[seen++] = sz;
            uint64_t cnt = 0;
            SEL smc = @selector(maximumDrawableCount);
            if (chain_responds(object_getClass(me), smc))
                cnt = ((unsigned long (*)(id, SEL))((IMP)objc_msgSend))(me, smc);
            tlog("[drawable] %.0fx%.0f count=%llu pool=%.1fMB", sz.width, sz.height,
                 (unsigned long long)cnt,
                 (double)(cnt * (uint64_t)sz.width * (uint64_t)sz.height * 4) / (1024.0 * 1024.0));
        }
        ((void (*)(id, SEL, cd_size))ods)(me, sds, sz);
    });
    method_setImplementation(m, nds);
    tlog("[hook] drawable-probe      cls=%s", class_getName(cls));
}

static void hook_metal_layer(Class cls) {
    if (g_hidpi_hooked) return;
    SEL ssc = @selector(setContentsScale:);
    SEL gsc = @selector(contentsScale);
    Method mset = class_getInstanceMethod(cls, ssc);
    Method mget = class_getInstanceMethod(cls, gsc);
    if (!mset || !mget) { tlog("[hidpi] class=%s 缺 setter/getter", class_getName(cls)); return; }
    IMP oset = method_getImplementation(mset);
    IMP nset = imp_implementationWithBlock(^void(id me, double sc) {
        if (sc > g_orig_scale) g_orig_scale = sc;   // 记下引擎原本要的倍率
        if (sc != 1.0) {
            static int warned = 0;
            if (!warned) { warned = 1; tlog("[hidpi] contentsScale %.2f -> 1.0", sc); }
        }
        ((void (*)(id, SEL, double))oset)(me, ssc, 1.0);
    });
    IMP nget = imp_implementationWithBlock(^double(id me) { (void)me; return 1.0; });
    method_setImplementation(mset, nset);
    method_setImplementation(mget, nget);

    // 只读探针：记录引擎实际请求的 drawableSize（不修改），用于判断尺寸是谁定的
    {
        SEL sds = @selector(setDrawableSize:);
        Method mds = class_getInstanceMethod(cls, sds);
        if (mds) {
            IMP ods = method_getImplementation(mds);
            IMP nds = imp_implementationWithBlock(^void(id me, cd_size sz) {
                static int seen = 0;
                if (seen < 8) {
                    seen++;
                    uint64_t cnt = 0;
                    SEL smc = @selector(maximumDrawableCount);
                    if (chain_responds(object_getClass(me), smc))
                        cnt = ((unsigned long (*)(id, SEL))((IMP)objc_msgSend))(me, smc);
                    tlog("[drawable] %0.fx%0.f count=%llu pool=%.1fMB",
                         sz.width, sz.height, (unsigned long long)cnt,
                         (double)(cnt * (uint64_t)sz.width * (uint64_t)sz.height * 4) / (1024.0 * 1024.0));
                }
                ((void (*)(id, SEL, cd_size))ods)(me, sds, sz);
            });
            method_setImplementation(mds, nds);
        }
    }

    // 说明：不要钳 drawableSize。实测 contentsScale 生效后引擎自己算出的就是
    // 点分辨率（1920x1080）；再按 scale 除一次会变成 960x540（双重缩小）。
    // 之前观察到的 3840x2160 是因为该 layer 在我们的 hook 装上之前就配好了尺寸。
    // drawable 池：maximumDrawableCount 是应用可配的池大小（默认 3），
    // 配合 drawable 尺寸即可算出真正常驻的显存/内存量。
    {
        SEL smc = @selector(maximumDrawableCount);
        SEL sdsz = @selector(drawableSize);
        if (chain_responds(cls, smc) && chain_responds(cls, sdsz)) {
            IMP omc = method_getImplementation(class_getInstanceMethod(cls, smc));
            IMP odsz = method_getImplementation(class_getInstanceMethod(cls, sdsz));
            IMP ndsz = imp_implementationWithBlock(^(id me) {
                cd_size sz = ((cd_size (*)(id, SEL))odsz)(me, sdsz);
                uint64_t cnt = ((unsigned long (*)(id, SEL))omc)(me, smc);
                static int seen = 0;
                if (seen < 4 && sz.width > 0) {
                    seen++;
                    tlog("[drawable] %0.fx%0.f count=%llu pool=%.1fMB",
                         sz.width, sz.height, (unsigned long long)cnt,
                         (double)(cnt * (uint64_t)sz.width * (uint64_t)sz.height * 4) / (1024.0 * 1024.0));
                }
                return sz;
            });
            method_setImplementation(class_getInstanceMethod(cls, sdsz), ndsz);
        }
    }

    g_hidpi_hooked = 1;
    tlog("[hidpi] 已强制 1x 渲染（class=%s）", class_getName(cls));
}

#include "metalfx_auto_zero_fix.h"
#include "fps_limit.h"
static void consider_class(Class cls) {
    if (!cls) return;
    fps_hook_layer(cls);
    if(g_az_on && cls_is_device(cls))az_hook_device(cls);
    if(!g_probe_on && g_fx_fixed_state>0 &&
       (chain_responds(cls,@selector(setAutoExposureEnabled:)) ||
        chain_responds(cls,@selector(setExposureTexture:))))hook_metalfx(cls);
    if(g_shader_trace){
        if(cls_is_device(cls)){
            if(chain_responds(cls,@selector(newLibraryWithSource:options:error:)))st_hook_source(cls,0);
            if(chain_responds(cls,@selector(newLibraryWithSource:options:completionHandler:)))st_hook_source(cls,1);
            if(chain_responds(cls,@selector(newLibraryWithFile:error:)))st_hook_file(cls,0);
            if(chain_responds(cls,@selector(newLibraryWithURL:error:)))st_hook_file(cls,1);
        }
        if(cls_is_compiler(cls)){
            if(chain_responds(cls,@selector(newLibraryWithDescriptor:error:)))st_hook_compiler(cls,0);
            if(chain_responds(cls,@selector(newLibraryWithDescriptor:completionHandler:)))st_hook_compiler(cls,1);
        }
    }
    if(!g_probe_on){
        if(cls_is_device(cls)){
            if(chain_responds(cls,@selector(newLibraryWithData:error:)))hook_library_data(cls);
            if(g_fi_mode && chain_responds(cls,@selector(newTextureWithDescriptor:)))hook_device_desc(cls);
        }
        if(g_fi_mode && (chain_responds(cls,@selector(newFrameInterpolatorWithDevice:)) ||
                        chain_responds(cls,@selector(newFrameInterpolatorWithDevice:compiler:))))
            hook_frame_interpolator(cls);
        if(g_fi_mode==1 && chain_responds(cls,@selector(setDrawableSize:)) &&
           chain_responds(cls,@selector(maximumDrawableCount)))hook_drawable_probe(cls);
        if(g_cfg_hidpi && chain_responds(cls,@selector(setContentsScale:)) &&
           chain_responds(cls,@selector(contentsScale)) && chain_responds(cls,@selector(nextDrawable)))
            hook_metal_layer(cls);
        return;
    }

    // 诊断：纹理一直看不见，先把「纹理类自己提供哪些创建/初始化入口」打出来。
    // 只读元数据（class_copyMethodList 不 realize），最多 4 个类、每类 120 个 selector。
    {
        static int dump_n = 0;
        const char *cn = class_getName(cls);
        if (dump_n < 4 && cn && strstr(cn, "Texture")) {
            dump_n++;
            unsigned int mc = 0;
            Method *ms = class_copyMethodList(cls, &mc);
            tlog("[classdump] %s methods=%u", cn, mc);
            for (unsigned int i = 0; i < mc && i < 120; i++)
                tlog("   %s", sel_getName(method_getName(ms[i])));
            if (ms) free(ms);
        }
    }

    // 先按协议筛掉所有非 Metal 类
    if (chain_responds(cls, @selector(setTextureViewFromBuffer:descriptor:offset:bytesPerRow:atIndex:)) ||
        chain_responds(cls, @selector(setTextureView:descriptor:atIndex:)))
        hook_texture_view_pool(cls);

    // 先按协议筛掉所有非 Metal 类：避免对无关类调用 class_getInstanceMethod 触发 +initialize
    int is_heap = cls_is_heap(cls);
    int is_dev = !is_heap && cls_is_device(cls);
    int is_buf = !is_heap && !is_dev && cls_is_buffer(cls);
    int is_rss = !is_heap && !is_dev && !is_buf && cls_is_residency_set(cls);
    int is_comp = !is_heap && !is_dev && !is_buf && !is_rss && cls_is_compiler(cls);

    // 驻留集：不走纹理创建这条路，单独挂 add
    if (is_rss) {
        hook_residency_add(cls);
        return;
    }

    // Metal 4 编译器：管线在这里真正编译
    if (is_comp) {
        hook_all_pipeline_sels(cls);
        return;
    }

    // MetalFX 缩放器（曝光路径）：两个 setter 可能只实现在部分具体类上，用 OR 判定
    if (!is_heap && !is_dev && !is_buf &&
        (chain_responds(cls, @selector(setAutoExposureEnabled:)) ||
         chain_responds(cls, @selector(setExposureTexture:)))) {
        hook_metalfx(cls);
        return;
    }
    // 帧插值描述符：只实现 newFrameInterpolatorWithDevice:*，不实现曝光那套 setter，
    // 所以必须单独判定（否则永远挂不上，实测踩过）
    if (chain_responds(cls, @selector(newFrameInterpolatorWithDevice:)) ||
        chain_responds(cls, @selector(newFrameInterpolatorWithDevice:compiler:)))
        hook_frame_interpolator(cls);

    // CAMetalLayer：drawable 池探针（只读，始终开）+ HiDPI 关闭（可选）
    if (chain_responds(cls, @selector(setDrawableSize:)) &&
        chain_responds(cls, @selector(maximumDrawableCount)))
        hook_drawable_probe(cls);
    if (g_cfg_hidpi && chain_responds(cls, @selector(setContentsScale:)) &&
        chain_responds(cls, @selector(contentsScale)) &&
        chain_responds(cls, @selector(nextDrawable)))
        hook_metal_layer(cls);

    if (!is_heap && !is_dev && !is_buf) return;

    // 设备侧还有几个 Metal 4 / 着色器入口：tensor、驻留集、库来源
    if (is_dev) {
        if (chain_responds(cls, @selector(newTensorWithDescriptor:error:)))
            hook_device_tensor(cls);
        if (chain_responds(cls, @selector(newTensorWithDescriptor:offset:error:)))
            hook_device_tensor_offset(cls);
        if (chain_responds(cls, @selector(newResidencySetWithDescriptor:error:)))
            hook_residency_create(cls);
        if (chain_responds(cls, @selector(newLibraryWithData:error:))) hook_library_data(cls);
        if (!g_shader_trace && chain_responds(cls, @selector(newLibraryWithSource:options:error:))) hook_library_source(cls);
        if (!g_shader_trace && chain_responds(cls, @selector(newLibraryWithFile:error:))) hook_library_file(cls);
        if (chain_responds(cls, @selector(newBinaryArchiveWithDescriptor:error:))) hook_binary_archive(cls);
        if (chain_responds(cls, @selector(newBufferWithLength:options:))) hook_device_buffer(cls);
        if (chain_responds(cls, @selector(newBufferWithBytesNoCopy:length:options:deallocator:)))
            hook_device_buffer_nocopy(cls);
        if (chain_responds(cls, @selector(newBufferWithBytes:length:options:)))
            hook_device_buffer_bytes(cls);
        if (chain_responds(cls, @selector(newScratchBufferWithMinimumSize:)))
            hook_device_scratch(cls);
        if (chain_responds(cls, @selector(newHeapWithDescriptor:))) hook_device_heap_new(cls);

        // 管线创建：真编译发生在这里（Metal 4 走 MTL4Compiler，这里也兜一层 Device 上的老接口）
        hook_all_pipeline_sels(cls);
    }

    if (chain_responds(cls, @selector(newTextureViewWithPixelFormat:textureType:levels:slices:)))
        hook_texture_views(cls);

    int has_tex1 = chain_responds(cls, @selector(newTextureWithDescriptor:));
    int has_iosurf = chain_responds(cls, @selector(newTextureWithDescriptor:iosurface:plane:));
    int has_off2 = chain_responds(cls, @selector(newTextureWithDescriptor:offset:bytesPerRow:));
    if (!has_tex1 && !has_iosurf && !has_off2) return;

    if (is_heap) {
        if (has_tex1) hook_heap_desc(cls);
        if (has_off2) hook_heap_offset(cls);
        if (chain_responds(cls, @selector(newBufferWithLength:options:offset:)))
            hook_heap_buffer(cls);
    } else if (is_dev) {
        if (has_tex1) hook_device_desc(cls);
        if (has_iosurf) hook_device_iosurface(cls);
        if (has_off2) hook_device_offset(cls);
        if (chain_responds(cls, @selector(newTextureWithDescriptor:offset:bytesPerRow:bytesPerImage:)))
            hook_device_offset_img(cls);
    } else if (has_off2) {
        hook_buffer_offset(cls);
    } else if (g_conflicts < 8) {
        g_conflicts++;
        tlog("[skip] class=%s 实现了纹理创建但既非 MTLDevice/MTLHeap/MTLBuffer",
             class_getName(cls));
    }
}

// 只扫 Metal 相关镜像里的类。
// 绝对不要用 objc_getClassList：它内部会 realizeAllClasses()，在 dyld 初始化阶段把全进程
// （含 AppKit / Swift / SceneKit）的类全部 realize，触发 +[NSView initialize] →
// NSViewDebugInitializeMetricsOverlayDebugging → 无限递归 13 万层栈溢出（2026-11-07 真机实测 SIGSEGV）。
// 镜像路径 + objc_lookUpClass 都是纯元数据操作，不 realize、不触发 +initialize。
static int image_interesting(const char *p) {
    if (!p) return 0;
    if (strstr(p, "Metal.framework")) return 1;
    if (strstr(p, "MetalTools")) return 1;
    if (strstr(p, "AGX")) return 1;          // AGXMetalG18G 等 GPU 驱动 bundle
    if (strstr(p, "MTLCompiler")) return 1;
    if (strstr(p, "MetalFX")) return 1;      // MTLFXTemporalScaler 在这些镜像里
    if (strstr(p, "QuartzCore")) return 1;   // CAMetalLayer（HiDPI 开关用）
    return 0;
}

static void scan_and_hook(void) {
    hj_try_install();
    uint32_t cnt = _dyld_image_count();
    // 镜像只增不减：数量没变就没有新加载的驱动/框架，跳过整轮
    if ((int)cnt == g_last_class_count) return;
    g_last_class_count = (int)cnt;

    for (uint32_t i = 0; i < cnt; i++) {
        const char *path = _dyld_get_image_name(i);
        if (!image_interesting(path)) continue;
        unsigned int ncls = 0;
        const char **names = objc_copyClassNamesForImage(path, &ncls);
        if (!names) continue;
        for (unsigned int k = 0; k < ncls; k++) {
            Class cls = objc_lookUpClass(names[k]);
            if (cls) consider_class(cls);
        }
        // 只释放外层数组：名字串由运行时一并分配，不能逐个 free（会触发
        // "pointer being freed was not allocated" 直接 SIGABRT）
        free(names);
    }
}

// 首次扫描推迟到 main 跑起来之后（ctor 阶段 AppKit 还没准备好），之后按镜像增量补挂：
// AGXMetal* 驱动 bundle 要等 MTLCreateSystemDefaultDevice() 才加载，必须在它出现后挂上。
static void *scanner_main(void *arg) {
    (void)arg;
    usleep(50 * 1000);   // 本作启动即进图，300ms 会错过首批纹理创建
    scan_and_hook();
    {
        char hooked[320] = {0};
        for (int i = 0; i < SRC_COUNT; i++)
            snprintf(hooked + strlen(hooked), sizeof(hooked) - strlen(hooked), "%s%s=%d",
                     i ? " " : "", kSrcName[i], g_hook_classes[i]);
        tlog("[cd_plugin] first scan done, classes_hooked[%s] conflicts=%d", hooked, g_conflicts);
    }
    for (int i = 0; i < 300; i++) {
        usleep((i < 60) ? (10 * 1000) : (i < 100 ? (50 * 1000) : (500 * 1000)));
        scan_and_hook();
    }
    if(g_shader_trace)tlog("[shader-trace] scanner_done source=%u source_async=%u file=%u url=%u m4_source=%u m4_source_async=%u",
        st_hooks_n[ST_SOURCE],st_hooks_n[ST_SOURCE_ASYNC],st_hooks_n[ST_FILE],st_hooks_n[ST_URL],st_hooks_n[ST_M4],st_hooks_n[ST_M4_ASYNC]);
    return NULL;
}

// ---------------------------------------------------------------------------
// 7. 周期快照（防止进程被 SIGKILL 时丢数据）
// ---------------------------------------------------------------------------

static void *snapshot_main(void *arg) {
    (void)arg;
    for (;;) {
        sleep(10);
        if (g_log) write_report("snapshot");
    }
    return NULL;
}

// 1Hz 曝光采样：10s 报告会漏掉峰值（室内场景一秒内就可能在 900~6000 之间振荡）
static void *expo_sample_main(void *arg) {
    (void)arg;
    for (;;) {
        sleep(1);
        fx_readback_exposure();
    }
    return NULL;
}

// ---------------------------------------------------------------------------
// 8. 失焦鼠标保护（GAME-RESEARCH-PLAYBOOK §5 E5）
// ---------------------------------------------------------------------------
// 症状：窗口化时切到别的应用，鼠标被拽回游戏窗口、点不动其他窗口、光标消失。
// 做法：interpose 三个 C 函数 + swizzle +[NSCursor hide]；只在「本进程不是最前台」
// 时改行为，前台完全透传；检测到 前台→失焦 的那一刻主动复位。
// 焦点判定不依赖 AppKit（避免多线程调 NSApp）：用 CGWindowList 取最前面的
// layer-0 窗口，比对其 owner PID。结果缓存 250ms，渲染线程每帧调用也几乎零成本。
// 开关：CD_MOUSE_GUARD=0 关闭；默认开（E5「默认开，新游戏照搬建议保持」）。

static int g_mg_armed = 0;          // 是否已进入过「失焦」状态（用于只在跳变时复位）
static uint64_t g_mg_front_at = 0;
static int g_mg_nscursor_done = 0;
static CGError (*mg_orig_warp)(CGPoint);
static CGError (*mg_orig_assoc)(boolean_t);
static CGError (*mg_orig_hide)(CGDirectDisplayID);
static int mg_load_originals(void);   // 定义在下方
static pthread_once_t g_mg_once = PTHREAD_ONCE_INIT;
static int g_mg_originals_ready = 0;

static void mg_log(const char *fmt, ...) {
    if (!g_log) return;
    pthread_mutex_lock(&g_log_mu);
    va_list ap;
    va_start(ap, fmt);
    vfprintf(g_log, fmt, ap);
    va_end(ap);
    fputc('\n', g_log);
    fflush(g_log);
    pthread_mutex_unlock(&g_log_mu);
}

static void mg_show_cursor(void) {
    if (mg_orig_hide) CGDisplayShowCursor(kCGDirectMainDisplay);
    Class c = objc_getClass("NSCursor");
    if (c) {
        SEL u = sel_registerName("unhide");
        if (class_respondsToSelector(object_getClass((id)c), u))
            ((void (*)(id, SEL))objc_msgSend)((id)c, u);
    }
}

// 前台 → 失焦 的跳变：主动把系统状态复位回去（游戏可能不会再调这些 API）
static void mg_restore_if_needed(void) {
    if (!g_mg_armed) return;
    g_mg_armed = 0;
    if (mg_orig_assoc) mg_orig_assoc(1);
    mg_show_cursor();
    g_mg_restores++;
    mg_log("[mouse] 失焦：恢复鼠标关联并显示光标");
}

// 返回 1 = 本进程在最前台
static int mg_is_front(void) {
    uint64_t t = now_ms();
    if (t - g_mg_front_at < 250) return g_mg_front;
    g_mg_front_at = t;
    int front = 1;
    CFArrayRef arr = CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly,
                                                kCGNullWindowID);
    if (arr) {
        CFIndex n = CFArrayGetCount(arr);
        for (CFIndex i = 0; i < n && i < 24; i++) {
            CFDictionaryRef d = (CFDictionaryRef)CFArrayGetValueAtIndex(arr, i);
            if (!d) continue;
            CFNumberRef layer = (CFNumberRef)CFDictionaryGetValue(d, kCGWindowLayer);
            int lv = -1;
            if (layer) CFNumberGetValue(layer, kCFNumberIntType, &lv);
            if (lv != 0) continue;               // 跳过悬浮层/菜单层
            CFNumberRef pidn = (CFNumberRef)CFDictionaryGetValue(d, kCGWindowOwnerPID);
            int pid = -1;
            if (pidn) CFNumberGetValue(pidn, kCFNumberIntType, &pid);
            front = (pid == getpid());
            break;
        }
        CFRelease(arr);
    }
    if (front != g_mg_front && g_mg_front) g_mg_armed = 1;   // 刚失去焦点
    g_mg_front = front;
    mg_restore_if_needed();
    return front;
}

// 替换函数可能在 ctor 之前就被调（interpose 一旦加载即生效），所以原实现要能懒加载。
static void mg_init_once(void) { g_mg_originals_ready = mg_load_originals(); }
static int mg_ensure(void) { pthread_once(&g_mg_once, mg_init_once); return g_mg_originals_ready; }

static CGError mg_warp(CGPoint p) {
    if (!mg_ensure()) return kCGErrorFailure;
    if (!g_mg_on || mg_is_front()) return mg_orig_warp(p);
    g_mg_blocked++;
    return kCGErrorSuccess;          // 不转发：光标不再被拽回窗口
}

static CGError mg_assoc(boolean_t connected) {
    if (!mg_ensure()) return kCGErrorFailure;
    if (!g_mg_on || mg_is_front()) return mg_orig_assoc(connected);
    if (!connected) { g_mg_assoc_fix++; return mg_orig_assoc(1); }
    return mg_orig_assoc(connected);
}

static CGError mg_hide(CGDirectDisplayID d) {
    if (!mg_ensure()) return kCGErrorFailure;
    if (!g_mg_on || mg_is_front()) return mg_orig_hide(d);
    g_mg_hides++;
    return kCGErrorSuccess;          // 忽略隐藏；失焦期间光标保持可见
}

#ifdef CD_MOUSE_GUARD_TEST
// Test-only: substitute harmless original implementations and prove disabled guard
// forwards every call exactly once; never alter the user's actual cursor state.
static unsigned mg_test_w, mg_test_a, mg_test_h;
static CGError mg_test_warp(CGPoint p) { (void)p; mg_test_w++; return kCGErrorIllegalArgument; }
static CGError mg_test_assoc(boolean_t b) { (void)b; mg_test_a++; return kCGErrorInvalidConnection; }
static CGError mg_test_hide(CGDirectDisplayID d) { (void)d; mg_test_h++; return kCGErrorCannotComplete; }
__attribute__((visibility("default")))
int cd_mouse_guard_test(void) {
    if (!mg_ensure()) return 0;
    CGError (*w)(CGPoint)=mg_orig_warp; CGError (*a)(boolean_t)=mg_orig_assoc;
    CGError (*h)(CGDirectDisplayID)=mg_orig_hide;
    int on=g_mg_on; g_mg_on=0;
    mg_orig_warp=mg_test_warp; mg_orig_assoc=mg_test_assoc; mg_orig_hide=mg_test_hide;
    CGError wr=mg_warp(CGPointMake(0,0)), ar=mg_assoc(1), hr=mg_hide(0);
    mg_orig_warp=w; mg_orig_assoc=a; mg_orig_hide=h; g_mg_on=on;
    return wr==kCGErrorIllegalArgument && ar==kCGErrorInvalidConnection &&
        hr==kCGErrorCannotComplete && mg_test_w==1 && mg_test_a==1 && mg_test_h==1;
}
#endif

__attribute__((used)) static struct { const void *replacement; const void *replacee; } mg_ip_warp
    __attribute__((section("__DATA,__interpose"))) = {
        (const void *)mg_warp, (const void *)&CGWarpMouseCursorPosition };
__attribute__((used)) static struct { const void *replacement; const void *replacee; } mg_ip_assoc
    __attribute__((section("__DATA,__interpose"))) = {
        (const void *)mg_assoc, (const void *)&CGAssociateMouseAndMouseCursorPosition };
__attribute__((used)) static struct { const void *replacement; const void *replacee; } mg_ip_hide
    __attribute__((section("__DATA,__interpose"))) = {
        (const void *)mg_hide, (const void *)&CGDisplayHideCursor };

// 原实现必须绕开 interpose。实测：dyld 的 interpose 连 dlsym(RTLD_NEXT / DEFAULT /
// 镜像句柄) 的返回值都会改写，三种写法拿到的都是我们自己的替换函数（日志里三个地址
// 全 0 就是自指后被判掉的）。所以改成直接解析 CoreGraphics 镜像的 LC_SYMTAB，
// 按符号名取 n_value + slide —— 这条路完全绕过 dyld 的符号绑定。
// macOS 26B123 的这三个 CoreGraphics 导出是 N_INDR，n_value 是字符串表索引，
// 不能当地址。跟随别名到已加载的 SkyLight 镜像，限定最多4层且只接受N_SECT。
// 文件偏移 → 内存地址。symtab 的 symoff/stroff 是**文件偏移**，而 __LINKEDIT
// 的 fileoff 与 vmaddr 并不相等，直接加到 mh 上会指向非法页（实测 SIGBUS）。
static const void *mg_file_off_to_ptr(const struct mach_header_64 *mh, uint32_t off) {
    uint64_t text_vmaddr = 0;
    const struct load_command *lc =
        (const struct load_command *)((const char *)mh + sizeof(*mh));
    for (uint32_t c = 0; c < mh->ncmds; c++) {
        if (lc->cmd == LC_SEGMENT_64) {
            const struct segment_command_64 *sg = (const struct segment_command_64 *)lc;
            if (strcmp(sg->segname, "__TEXT") == 0) text_vmaddr = sg->vmaddr;
        }
        lc = (const struct load_command *)((const char *)lc + lc->cmdsize);
    }
    lc = (const struct load_command *)((const char *)mh + sizeof(*mh));
    for (uint32_t c = 0; c < mh->ncmds; c++) {
        if (lc->cmd == LC_SEGMENT_64) {
            const struct segment_command_64 *sg = (const struct segment_command_64 *)lc;
            if (off >= sg->fileoff && (uint64_t)off < sg->fileoff + sg->filesize)
                return (const char *)mh + (sg->vmaddr - text_vmaddr) + (off - sg->fileoff);
        }
        lc = (const struct load_command *)((const char *)lc + lc->cmdsize);
    }
    return NULL;
}

static void *mg_sym_in_image(const char *image_part, const char *want, char *alias, size_t alias_size) {
    for (uint32_t i = 0; i < _dyld_image_count(); i++) {
        const char *nm = _dyld_get_image_name(i);
        if (!nm || !strstr(nm, image_part)) continue;
        const struct mach_header_64 *mh =
            (const struct mach_header_64 *)_dyld_get_image_header(i);
        if (!mh || mh->magic != MH_MAGIC_64) continue;
        intptr_t slide = _dyld_get_image_vmaddr_slide(i);
        const struct load_command *lc =
            (const struct load_command *)((const char *)mh + sizeof(*mh));
        for (uint32_t c = 0; c < mh->ncmds; c++) {
            if (lc->cmd == LC_SYMTAB) {
                const struct symtab_command *st = (const struct symtab_command *)lc;
                const struct nlist_64 *syms =
                    (const struct nlist_64 *)mg_file_off_to_ptr(mh, st->symoff);
                const char *strs = (const char *)mg_file_off_to_ptr(mh, st->stroff);
                if (!syms || !strs) break;
                for (uint32_t k = 0; k < st->nsyms; k++) {
                    if (syms[k].n_type & N_STAB) continue;
                    uint32_t sx = syms[k].n_un.n_strx;
                    if (sx == 0 || sx >= st->strsize) continue;
                    const char *sn = strs + sx;
                    if (!memchr(sn, '\0', st->strsize - sx)) continue;
                    // Mach-O 里符号名带前导下划线
                    if (sn[0] != '_' || strcmp(sn + 1, want) != 0) continue;
                    if ((syms[k].n_type & N_TYPE) == N_SECT && syms[k].n_value != 0)
                        return (void *)(syms[k].n_value + slide);
                    if ((syms[k].n_type & N_TYPE) == N_INDR && syms[k].n_value < st->strsize) {
                        const char *target = strs + syms[k].n_value;
                        size_t left = st->strsize - (size_t)syms[k].n_value;
                        const char *end = memchr(target, '\0', left);
                        if (end && target[0] == '_' && end > target+1 && (size_t)(end-target) < alias_size)
                            memcpy(alias, target+1, (size_t)(end-target));
                        return NULL;
                    }
                }
                break;
            }
            lc = (const struct load_command *)((const char *)lc + lc->cmdsize);
        }
    }
    return NULL;
}

static void *mg_try_sym(const char *name, void *self) {
    char alias[256] = {0};
    void *p = mg_sym_in_image("CoreGraphics.framework", name, alias, sizeof(alias));
    for (int depth = 0; !p && alias[0] && depth < 4; depth++) {
        char next[256] = {0};
        p = mg_sym_in_image("SkyLight.framework", alias, next, sizeof(next));
        if (p) mg_log("[mouse] %s -> %s (SkyLight)", name, alias);
        memcpy(alias, next, sizeof(alias));
    }
    if (p && p != self) return p;
    p = dlsym(RTLD_NEXT, name);
    if (p && p != self) return p;
    p = dlsym(RTLD_DEFAULT, name);
    if (p && p != self) return p;
    return NULL;
}

static int mg_load_originals(void) {
    mg_orig_warp = (CGError (*)(CGPoint))mg_try_sym("CGWarpMouseCursorPosition", (void *)mg_warp);
    mg_orig_assoc = (CGError (*)(boolean_t))mg_try_sym("CGAssociateMouseAndMouseCursorPosition",
                                                       (void *)mg_assoc);
    mg_orig_hide = (CGError (*)(CGDirectDisplayID))mg_try_sym("CGDisplayHideCursor",
                                                              (void *)mg_hide);
    if (!mg_orig_warp || !mg_orig_assoc || !mg_orig_hide) {
        mg_log("[mouse] 原函数解析失败（含符号别名）；interpose 将返回失败而非虚报成功 warp=%p assoc=%p hide=%p",
               (void *)mg_orig_warp, (void *)mg_orig_assoc, (void *)mg_orig_hide);
        mg_orig_warp = NULL;
        mg_orig_assoc = NULL;
        mg_orig_hide = NULL;
        return 0;
    }
    mg_log("[mouse] 原实现 warp=%p assoc=%p hide=%p", (void *)mg_orig_warp,
           (void *)mg_orig_assoc, (void *)mg_orig_hide);
    return 1;
}

// +[NSCursor hide] 是类方法：class_method = YES，否则永远挂不上（E5 第 2 个坑）
static void mg_hook_nscursor(void) {
    if (g_mg_nscursor_done) return;
    Class c = objc_getClass("NSCursor");
    if (!c) return;
    SEL s = sel_registerName("hide");
    Method m = class_getClassMethod(c, s);
    if (!m) {
        mg_log("[mouse] 钩子安装失败：+[NSCursor hide] 不存在");
        g_mg_nscursor_done = 1;
        return;
    }
    IMP orig = method_getImplementation(m);
    IMP repl = imp_implementationWithBlock(^void(id me) {
        if (g_mg_on && !mg_is_front()) { g_mg_hides++; return; }
        ((void (*)(id, SEL))orig)(me, s);
    });
    method_setImplementation(m, repl);
    g_mg_nscursor_done = 1;
    mg_log("[mouse] +[NSCursor hide] hooked");
}

static void *mg_nscursor_poll(void *arg) {
    (void)arg;
    for (int i = 0; i < 120 && !g_mg_nscursor_done; i++) {
        mg_hook_nscursor();
        usleep(500 * 1000);
    }
    return NULL;
}

// ---- 失焦键盘保护：放行 Cmd+Tab ----
// 游戏用 AppKit 的 presentationOptions 把「进程切换」禁掉了：
//   NSApplicationPresentationDisableProcessSwitching = (1 << 5) = 0x20
// 表现就是 Cmd+Tab / Cmd+` 完全没反应（不是键盘事件被吞，而是系统级禁掉了切换）。
// 做法：swizzle -[NSApplication setPresentationOptions:] 把这一个 bit 去掉；
// 再用主队列 1Hz 看门狗兜底（AppKit 内部也可能绕过 public setter 直接应用）。
// 不碰其它位（HideDock/HideMenuBar/DisableForceQuit 都保留），否则会改变全屏观感。
// 开关：CD_KBD_GUARD=0 关闭；默认开。
#define CD_PRES_DISABLE_SWITCHING ((cd_uword)1 << 5)

static int g_kb_done = 0;
static void (*g_kb_orig_set)(id, SEL, cd_uword);

static void kb_try_hook(void) {
    if (g_kb_done) return;
    Class c = objc_getClass("NSApplication");
    if (!c) return;
    SEL s = sel_registerName("setPresentationOptions:");
    Method m = class_getInstanceMethod(c, s);
    if (!m) {
        g_kb_done = 1;
        mg_log("[kbd] 钩子安装失败：setPresentationOptions: 不存在");
        return;
    }
    g_kb_orig_set = (void (*)(id, SEL, cd_uword))method_getImplementation(m);
    IMP repl = imp_implementationWithBlock(^void(id me, cd_uword opts) {
        if (g_kb_on && (opts & CD_PRES_DISABLE_SWITCHING)) {
            opts &= ~CD_PRES_DISABLE_SWITCHING;
            g_kb_stripped++;
            static int logged = 0;
            if (!logged) {
                logged = 1;
                mg_log("[kbd] 已放行 Cmd+Tab（去掉 DisableProcessSwitching），剩余 options=0x%lx",
                       (unsigned long)opts);
            }
        }
        g_kb_orig_set(me, s, opts);
    });
    method_setImplementation(m, repl);
    g_kb_done = 1;
    mg_log("[kbd] -[NSApplication setPresentationOptions:] hooked");
}

// 主队列 1Hz 兜底：读当前 options，若仍带 0x20 就改回去
static void kb_watchdog(void) {
    if (!g_kb_on) return;
    Class c = objc_getClass("NSApplication");
    if (!c) return;
    SEL shared = sel_registerName("sharedApplication");
    id app = ((id (*)(id, SEL))objc_msgSend)((id)c, shared);
    if (!app) return;
    SEL getter = sel_registerName("presentationOptions");
    cd_uword o = ((cd_uword (*)(id, SEL))objc_msgSend)(app, getter);
    if (!(o & CD_PRES_DISABLE_SWITCHING)) return;
    SEL setter = sel_registerName("setPresentationOptions:");
    if (g_kb_orig_set) g_kb_orig_set(app, setter, o & ~CD_PRES_DISABLE_SWITCHING);
    else ((void (*)(id, SEL, cd_uword))objc_msgSend)(app, setter,
                                                     o & ~CD_PRES_DISABLE_SWITCHING);
    g_kb_stripped++;
    static int logged = 0;
    if (!logged) {
        logged = 1;
        mg_log("[kbd] 看门狗：presentationOptions 0x%lx 仍禁进程切换，已强制清位",
               (unsigned long)o);
    }
}

static void kb_start_watchdog(void) {
    dispatch_queue_t mq = dispatch_get_main_queue();
    dispatch_source_t t = dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER, 0, 0, mq);
    if (!t) return;
    dispatch_source_set_timer(t, dispatch_time(DISPATCH_TIME_NOW, 1ull * NSEC_PER_SEC),
                              1ull * NSEC_PER_SEC, 100ull * NSEC_PER_MSEC);
    dispatch_source_set_event_handler(t, ^{ kb_watchdog(); });
    dispatch_resume(t);
}

static void *kb_poll(void *arg) {
    (void)arg;
    for (int i = 0; i < 120 && !g_kb_done; i++) {
        kb_try_hook();
        if (g_kb_done) break;
        usleep(500 * 1000);
    }
    return NULL;
}

static int cd_kbd_guard_start(void) {
    const char *v = getenv("CD_KBD_GUARD");
    if (v && v[0] && strcmp(v, "0") == 0) return 0;
    g_kb_on = 1;
    if (!g_log) open_log();
    mg_log("[kbd] 失焦键盘保护已启用（CD_KBD_GUARD=0 可关）");
    kb_try_hook();
    if (!g_kb_done) {
        pthread_t th;
        pthread_create(&th, NULL, kb_poll, NULL);
        pthread_detach(th);
    }
    kb_start_watchdog();
    return 1;
}

// 返回 1 = 保护已启用
static int cd_mouse_guard_start(void) {
    const char *v = getenv("CD_MOUSE_GUARD");
    if (v && v[0] && strcmp(v, "0") == 0) return 0;   // 显式关闭
    g_mg_on = 1;
    if (!g_log) open_log();
    if (!mg_ensure()) { g_mg_on = 0; return 0; }
    g_mg_front = mg_is_front();
    mg_log("[mouse] 失焦鼠标保护已启用（CD_MOUSE_GUARD=0 可关）");
    pthread_t th;
    pthread_create(&th, NULL, mg_nscursor_poll, NULL);
    pthread_detach(th);
    return 1;
}

__attribute__((destructor)) static void on_unload(void) {
    if (!g_probe_on) {
        if(getenv("CD_FORCE_FAST_MATH") && !strcmp(getenv("CD_FORCE_FAST_MATH"),"1"))
            tlog("[fastmath] summary substituted=%llu misses=%llu fallbacks=%llu",
                (unsigned long long)__atomic_load_n(&g_fm_hits,__ATOMIC_RELAXED),
                (unsigned long long)__atomic_load_n(&g_fm_misses,__ATOMIC_RELAXED),
                (unsigned long long)__atomic_load_n(&g_fm_fallbacks,__ATOMIC_RELAXED));
        if (g_mg_on)
            mg_log("[mouse] 汇总 warps_blocked=%llu assoc_fixed=%llu hides_blocked=%llu restores=%llu",
                   (unsigned long long)g_mg_blocked, (unsigned long long)g_mg_assoc_fix,
                   (unsigned long long)g_mg_hides, (unsigned long long)g_mg_restores);
        return;   // 探针没开时不写整篇报告
    }
    write_report("destructor");
}

__attribute__((constructor)) static void cd_plugin_init(void) {
    clock_gettime(CLOCK_MONOTONIC, &g_start);

    // 失焦输入保护与探针无关：给玩家用的修复，默认开（各自 =0 可关）。
    cd_mouse_guard_start();
    cd_kbd_guard_start();

    // 完整诊断显式opt-in；轻量功能可独立挂必要hook，但不启动资源报告/曝光回读线程。
    g_probe_on = getenv("CD_TEXPROBE") && !strcmp(getenv("CD_TEXPROBE"),"1");
    g_shader_trace = getenv("CD_SHADER_TRACE") && !strcmp(getenv("CD_SHADER_TRACE"),"1");
    int fast_on=getenv("CD_FORCE_FAST_MATH") && !strcmp(getenv("CD_FORCE_FAST_MATH"),"1");
    g_hj_on=getenv("CD_HUD_JITTER_FIX") && !strcmp(getenv("CD_HUD_JITTER_FIX"),"1");
    int exposure_requested=getenv("CD_FX_EXPOSURE") && *getenv("CD_FX_EXPOSURE");
    const char *fps_env=getenv("CD_FPS_LIMIT");
    if(fps_env){char *end=NULL;double fps=strtod(fps_env,&end);if(end!=fps_env && !*end && isfinite(fps) && fps>=1 && fps<=240)g_fps_limit=fps;}
    if (!g_probe_on && !g_shader_trace && !fast_on && !g_hj_on && !exposure_requested && !fps_env && !env_on("CD_DISABLE_HIDPI") && !env_on("CD_FX_FI")) return;

    if(!g_log)open_log();
    if (!g_log) return;
    if(fps_env && !g_fps_limit && strcmp(fps_env,"0"))tlog("[fps-limit] disabled: invalid CD_FPS_LIMIT (use 0 or 1..240)");
    fx_parse_env(); // 扫描线程之前固定曝光模式；独立于完整取证
    g_az_on=g_fx_fixed_state==2 && getenv("CD_FX_AUTO_ZERO_FIX") && !strcmp(getenv("CD_FX_AUTO_ZERO_FIX"),"1");
    if(g_az_on)tlog("[auto-zero-fix] enabled: SHA-pinned system luma-only fp32 substitution; game validation pending");

    tlog("[cd_plugin] start pid=%d cwd=%s", (int)getpid(), getcwd(NULL, 0) ?: "?");
    tlog("[cd_plugin] mode=%s CD_FORCE_FAST_MATH=%s",g_probe_on?"texprobe":"lightweight",getenv("CD_FORCE_FAST_MATH")?getenv("CD_FORCE_FAST_MATH"):"unset");
    if(g_shader_trace)tlog("[shader-trace] enabled read-only max_events=512 source=sha256-only scanner_delay_ms=50");

    // CD_DISABLE_HIDPI=1：把 CAMetalLayer 的 contentsScale 钳到 1.0（drawable 降到点分辨率）
    g_cfg_hidpi = env_on("CD_DISABLE_HIDPI");
    {
        const char *fi = getenv("CD_FX_FI");
        if (fi && strcasecmp(fi, "auto") == 0) g_fi_mode = 1;
        else if (fi && *fi) {
            unsigned long ww = 0, hh = 0;
            if (sscanf(fi, "%lux%lu", &ww, &hh) == 2 && ww && hh) {
                g_fi_mode = 2; g_fi_tw = ww; g_fi_th = hh;
            }
        }
        tlog("[cd_plugin] CD_FX_FI=%s (mode=%d target=%llux%llu)",
             fi && *fi ? fi : "(unset)", g_fi_mode,
             (unsigned long long)g_fi_tw, (unsigned long long)g_fi_th);
    }
    tlog("[cd_plugin] CD_DISABLE_HIDPI=%s", g_cfg_hidpi ? "on" : "off");

    g_pdev = objc_getProtocol("MTLDevice");
    g_pheap = objc_getProtocol("MTLHeap");
    g_pbuf = objc_getProtocol("MTLBuffer");
    g_prss = objc_getProtocol("MTLResidencySet");
    g_pcomp = objc_getProtocol("MTL4Compiler");
    tlog("[cd_plugin] protocols MTLDevice=%s MTLHeap=%s MTLBuffer=%s MTLResidencySet=%s MTL4Compiler=%s",
         g_pdev ? "ok" : "MISSING", g_pheap ? "ok" : "MISSING", g_pbuf ? "ok" : "MISSING",
         g_prss ? "ok" : "MISSING", g_pcomp ? "ok" : "MISSING");

    tlog("[cd_plugin] main image slide=%p base=%p", (void *)_dyld_get_image_vmaddr_slide(0),
         (void *)_dyld_get_image_header(0));
    tlog("[cd_plugin] state ok, scanner thread starts in 300ms");

    pthread_t th;
    pthread_create(&th, NULL, scanner_main, NULL);
    pthread_detach(th);
    if(g_probe_on){
        pthread_create(&th, NULL, snapshot_main, NULL);
        pthread_detach(th);
        pthread_create(&th, NULL, expo_sample_main, NULL);
        pthread_detach(th);
    }
}
