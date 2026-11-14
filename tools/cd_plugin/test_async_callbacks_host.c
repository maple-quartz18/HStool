// Owned ABI/callback fixture, not a game parser or shader workload.
#include <stdint.h>
#include <stdio.h>
#include <signal.h>
#include <unistd.h>
#include <time.h>
static void record(int sig) { const char text[]="SIGNAL\n";(void)sig;(void)write(1,text,sizeof(text)-1); }
__attribute__((noinline,used)) uint64_t fixture_header(uint64_t *p) { return *p; }
__attribute__((noinline,used)) uint64_t fixture_library(uint64_t n) { return n+2; }
__attribute__((noinline,used)) uint64_t fixture_stream(uint64_t n) { return n+1; }
__attribute__((noinline,used)) uint64_t fixture_consume(void *a,void *b,void *c,void *d,uint64_t *view) {
    (void)a;(void)b;(void)c;(void)d;
    return fixture_stream(fixture_library(fixture_header(view)));
}
__attribute__((noinline,used)) void fixture_never(void) { }
int main(void) {
    struct sigaction act={0};act.sa_handler=record;sigemptyset(&act.sa_mask);
    sigaction(SIGINT,&act,0);sigaction(SIGUSR1,&act,0);
    uint32_t original=*(uint32_t *)(void *)fixture_consume;
    printf("READY %p %p %p %p %p %08x\n",(void *)fixture_consume,(void *)fixture_header,
           (void *)fixture_library,(void *)fixture_stream,(void *)fixture_never,original);fflush(stdout);
    uint64_t view=10;
    for(unsigned count=0;count<1000;count++) {
        uint64_t result=fixture_consume(0,0,0,0,&view);
        printf("HEARTBEAT %u %llu %08x\n",count,(unsigned long long)result,
               *(volatile uint32_t *)(void *)fixture_consume);fflush(stdout);
        struct timespec delay={0,20000000};nanosleep(&delay,0);
    }
    return 0;
}
