// This fixes HUD measurement only. Never changes camera/scaler jitter or game memory.
// Private HUD layout is guarded by the exact loaded __text hash before any read.
#include "hud_jitter_period.h"

static int g_hj_on;
static int g_hj_state; // scanner-only: 0=pending image, 1=installed, -1=unsupported
static pthread_mutex_t g_hj_install_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t g_hj_mu = PTHREAD_MUTEX_INITIALIZER;
static const unsigned char *g_hj_context;
static cd_jitter_history g_hj_history;
static unsigned g_hj_last_correction;
static unsigned g_hj_logs;

static float hj_float_at(unsigned offset) {
    uint32_t bits=__atomic_load_n((const uint32_t *)(g_hj_context+offset),__ATOMIC_RELAXED);
    float value; memcpy(&value,&bits,sizeof(value)); return value;
}

static void hj_try_install(void) {
    if (!g_hj_on) return;
    pthread_mutex_lock(&g_hj_install_mu);
    if (g_hj_state) { pthread_mutex_unlock(&g_hj_install_mu); return; }
    for (uint32_t i=0;i<_dyld_image_count();i++) {
        const char *path=_dyld_get_image_name(i);
        if (!path || !strstr(path,"/libMTLHud.dylib")) continue;
        const struct mach_header_64 *mh=(const struct mach_header_64 *)_dyld_get_image_header(i);
        const unsigned char *text=NULL, *context=NULL;
        uint64_t text_size=0;
        if (!mh || mh->magic!=MH_MAGIC_64) continue;
        intptr_t slide=_dyld_get_image_vmaddr_slide(i);
        const struct load_command *lc=(const struct load_command *)(mh+1);
        for (uint32_t j=0;j<mh->ncmds;j++) {
            if (lc->cmd==LC_SEGMENT_64) {
                const struct segment_command_64 *sg=(const struct segment_command_64 *)lc;
                const struct section_64 *sections=(const struct section_64 *)(sg+1);
                for (uint32_t k=0;k<sg->nsects;k++) {
                    if (!strcmp(sections[k].sectname,"__text") && !strcmp(sg->segname,"__TEXT")) {
                        text=(const unsigned char *)(sections[k].addr+slide); text_size=sections[k].size;
                    }
                }
                if (!strcmp(sg->segname,"__DATA") && sg->vmaddr<=0x6f1b0 &&
                    sg->vmaddr+sg->vmsize>=0x6f1b0+0x24c)
                    context=(const unsigned char *)(0x6f1b0+slide);
            }
            lc=(const struct load_command *)((const char *)lc+lc->cmdsize);
        }
        char hash[65]={0};
        if (text && text_size==256116) fm_hex(text,(size_t)text_size,hash);
        if (!context || strcmp(hash,"474e1fd88a5dd444f519f87df3fac5107533480e2b2ffc6ce24eb2c295b04cdc")) {
            g_hj_state=-1;
            tlog("[hud-jitter-fix] unsupported HUD text/layout sha256=%s; unchanged",hash);
            break;
        }
        // Private selector/type checked against this loaded runtime, not assumed from its name.
        Class cls=objc_lookUpClass("MTLHUDService");
        SEL sel=sel_registerName("updateIntegerMetric:value:");
        Method method=cls ? class_getInstanceMethod(cls,sel) : NULL;
        if (!method || strcmp(method_getTypeEncoding(method),"v28@0:8@16i24")) {
            g_hj_state=-1; tlog("[hud-jitter-fix] unsupported metric method ABI; unchanged"); break;
        }
        void (*orig)(id,SEL,id,int)=(void (*)(id,SEL,id,int))method_getImplementation(method);
        g_hj_context=context;
        IMP replacement=imp_implementationWithBlock(^(id me,id identifier,int value) {
            if (identifier && CFStringCompare((CFStringRef)identifier,
                    CFSTR("com.apple.hud-label.metalfx.jitter.seqlen"),0)==kCFCompareEqualTo) {
                // These are the same raw coordinates/multipliers used by HUD's encoder hook.
                float x=hj_float_at(0x244)*hj_float_at(0);
                float y=hj_float_at(0x248)*hj_float_at(4);
                pthread_mutex_lock(&g_hj_mu);
                unsigned measured=cd_jitter_observe(&g_hj_history,x,y);
                if (measured && measured!=(unsigned)value && measured!=g_hj_last_correction) {
                    if (g_hj_logs++<32) tlog("[hud-jitter-fix] measured=%u native=%d; offsets unchanged",measured,value);
                    g_hj_last_correction=measured;
                }
                // 0 means reacquiring, not a forced sample count. All other metrics pass through.
                value=(int)measured;
                pthread_mutex_unlock(&g_hj_mu);
            }
            orig(me,sel,identifier,value);
        });
        if (!replacement) { g_hj_state=-1; tlog("[hud-jitter-fix] hook allocation failed; unchanged"); break; }
        method_setImplementation(method,replacement);
        g_hj_state=1;
        tlog("[hud-jitter-fix] installed measured-period tracker history=512 max_period=256; game jitter untouched");
        break;
    }
    pthread_mutex_unlock(&g_hj_install_mu);
}

#if CD_HUD_JITTER_TEST
__attribute__((visibility("default"))) int cd_hud_jitter_test_install(void) {
    hj_try_install(); return g_hj_state;
}
#endif
