// Synthetic CAMetalLayer ABI host. No game or GPU workload.
#import <Foundation/Foundation.h>
#import <objc/runtime.h>
#import <objc/message.h>
#include <pthread.h>
#include <stdint.h>
#include <time.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
static void tlog(const char *format,...) { va_list a;va_start(a,format);vfprintf(stderr,format,a);va_end(a);fputc('\n',stderr); }
#define CD_FPS_TEST_CLASS "CDFPSFakeLayer"
#include "fps_limit.h"
static unsigned calls;
static id fake_next(id me,SEL cmd) { calls++;return me; }
int main(void) { @autoreleasepool {
    Class cls=objc_allocateClassPair([NSObject class],"CDFPSFakeLayer",0);
    if(!cls)return 2;
    class_addMethod(cls,sel_registerName("nextDrawable"),(IMP)fake_next,"@@:");objc_registerClassPair(cls);
    id a=[[cls alloc] init],b=[[cls alloc] init];
    g_fps_limit=90;fps_hook_layer(cls);fps_hook_layer(cls);
    uint64_t begin=fps_now();
    for(unsigned i=0;i<46;i++) {
        id result=((id(*)(id,SEL))objc_msgSend)(a,sel_registerName("nextDrawable"));
        if(result!=a)return 3;
    }
    double elapsed=(fps_now()-begin)/1e9;
    if(elapsed<0.5 || elapsed>1.5 || calls!=46 || fps_hook_count!=1)return 4;
    begin=fps_now();fps_pace(b);
    if(fps_now()-begin>5000000ULL)return 5;
    // A long stall must not accumulate a catch-up budget.
    struct timespec wait={0,30000000};nanosleep(&wait,NULL);fps_pace(a);
    begin=fps_now();fps_pace(a);
    if(fps_now()-begin<10000000ULL)return 6;
    printf("PASS 90 FPS synthetic acquisition limiter: %.6f seconds, %u calls, independent layers and no catch-up\n",elapsed,calls);
    return 0;
} }
