// Disposable watchdog fixture. Never loads game code or touches game files.
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
__attribute__((noinline,used)) int guard_sentinel(int x) { return x+7; }
int main(void) {
    uint32_t original;memcpy(&original,(void *)guard_sentinel,4);
    printf("READY %p %08x\n",(void *)guard_sentinel,original);fflush(stdout);
    for(unsigned long count=0;count<1000;count++) {
        volatile uint32_t *p=(volatile uint32_t *)(void *)guard_sentinel;
        printf("HEARTBEAT %lu %08x\n",count,*p);fflush(stdout);
        struct timespec wait={0,20000000};nanosleep(&wait,0);
    }
    return 0;
}
