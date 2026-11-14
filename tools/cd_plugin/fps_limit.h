// Cap every final drawable acquisition (real and FI), not render dispatches.
// No changes to game timestamps, GPU waits/signals, or drawable ownership.
#include <mach/mach_time.h>
static double g_fps_limit;
static pthread_mutex_t fps_mu=PTHREAD_MUTEX_INITIALIZER;
static char fps_key;
static IMP fps_hooks[32];
static unsigned fps_hook_count;
static __thread int fps_depth;

struct fps_clock { pthread_mutex_t mu; uint64_t last; };
static uint64_t fps_now(void) {
    struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);
    return (uint64_t)t.tv_sec*1000000000ULL+t.tv_nsec;
}
static void fps_pace(id layer) {
    // Per-layer associated lifetime token; no retained layer/drawable tables.
    pthread_mutex_lock(&fps_mu);
    id token=objc_getAssociatedObject(layer,&fps_key);
    struct fps_clock *clock=token?((void *(*)(id,SEL))objc_msgSend)(token,sel_registerName("mutableBytes")):NULL;
    if(!clock){
        Class data=objc_lookUpClass("NSMutableData");
        token=((id(*)(id,SEL,unsigned long))objc_msgSend)((id)data,sel_registerName("dataWithLength:"),sizeof(*clock));
        if(token){
            clock=((void *(*)(id,SEL))objc_msgSend)(token,sel_registerName("mutableBytes"));
            pthread_mutex_init(&clock->mu,NULL);
            objc_setAssociatedObject(layer,&fps_key,token,OBJC_ASSOCIATION_RETAIN_NONATOMIC);
        }
    }
    pthread_mutex_unlock(&fps_mu);
    if(!clock){tlog("[fps-limit] fallback: cannot allocate per-layer clock");return;}
    pthread_mutex_lock(&clock->mu);
    uint64_t interval=(uint64_t)(1000000000.0/g_fps_limit+0.5);
    uint64_t now=fps_now(),deadline=clock->last?clock->last+interval:now;
    while(now<deadline){
        uint64_t ns=deadline-now;
        mach_timebase_info_data_t tb;
        if(mach_timebase_info(&tb)!=KERN_SUCCESS || !tb.numer){tlog("[fps-limit] fallback: timebase unavailable");break;}
        uint64_t ticks=(uint64_t)(((__uint128_t)ns*tb.denom)/tb.numer);
        kern_return_t result=mach_wait_until(mach_absolute_time()+ticks);
        if(result!=KERN_SUCCESS && result!=KERN_ABORTED){tlog("[fps-limit] fallback: wait error=%d",result);break;}
        now=fps_now();
    }
    uint64_t finished=fps_now();
    // Preserve the absolute phase across small scheduler overshoots; reset on
    // a full missed interval so a stall cannot accumulate a burst budget.
    clock->last=finished-deadline>=interval?finished:deadline;
    pthread_mutex_unlock(&clock->mu);
}
static void fps_hook_layer(Class cls) {
    if(!g_fps_limit)return;
    // Only the real CAMetalLayer class: inherited subclasses are covered,
    // unrelated nextDrawable implementations must not be throttled.
#ifndef CD_FPS_TEST_CLASS
#define CD_FPS_TEST_CLASS "CAMetalLayer"
#endif
    if(strcmp(class_getName(cls),CD_FPS_TEST_CLASS))return;
    SEL sel=sel_registerName("nextDrawable");Method m=class_getInstanceMethod(cls,sel);
    if(!m)return;
    pthread_mutex_lock(&fps_mu);
    IMP old=method_getImplementation(m);
    for(unsigned i=0;i<fps_hook_count;i++)if(fps_hooks[i]==old){pthread_mutex_unlock(&fps_mu);return;}
    if(fps_hook_count>=32){pthread_mutex_unlock(&fps_mu);tlog("[fps-limit] fallback: hook capacity");return;}
    IMP imp=imp_implementationWithBlock(^id(id me){
        int depth=fps_depth++;
        if(!depth)fps_pace(me);
        id drawable=((id(*)(id,SEL))old)(me,sel);
        fps_depth=depth;return drawable;
    });
    method_setImplementation(m,imp);fps_hooks[fps_hook_count++]=imp;
    pthread_mutex_unlock(&fps_mu);
    tlog("[fps-limit] installed final drawable acquisition cap=%.3f FPS (includes FI); actual presentation unverified",g_fps_limit);
}
