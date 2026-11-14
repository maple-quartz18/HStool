// Disposable signal/parent-lifetime probe; no game code or GPU use.
#include <signal.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
static volatile sig_atomic_t exit_on_int;
static void record_signal(int sig) {
    char message[]="SIGNAL 00\n";
    message[7]='0'+sig/10;message[8]='0'+sig%10;
    (void)write(STDOUT_FILENO,message,sizeof(message)-1);
    if(sig==SIGINT && exit_on_int)_exit(0);
}
__attribute__((noinline,used)) int signal_sentinel(int x) { return x+11; }
int main(int argc,char **argv) {
    exit_on_int=argc>1 && !strcmp(argv[1],"exit-on-int");
    struct sigaction action;memset(&action,0,sizeof(action));
    action.sa_handler=record_signal;sigemptyset(&action.sa_mask);
    int signals[]={SIGINT,SIGHUP,SIGTERM,SIGCONT,SIGUSR1};
    for(unsigned i=0;i<sizeof(signals)/sizeof(signals[0]);i++)sigaction(signals[i],&action,0);
    uint32_t word;memcpy(&word,(void *)signal_sentinel,4);
    printf("READY %d %d %d %p %08x\n",getpid(),getppid(),getpgrp(),(void *)signal_sentinel,word);fflush(stdout);
    for(unsigned i=0;i<1000;i++) {
        printf("HEARTBEAT %u %08x\n",i,*(volatile uint32_t *)(void *)signal_sentinel);fflush(stdout);
        struct timespec wait={0,20000000};nanosleep(&wait,0);
    }
    return 0;
}
