#include "compare_f32.h"
#include <float.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static double now(void) {
    struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec*1e-9;
}
static int close_enough(double a,double b) {return fabs(a-b)<=1e-11*fmax(1,fmax(fabs(a),fabs(b)));}
static int same(cd_compare_result a,cd_compare_result b) {
    return a.elements==b.elements && a.finite_pairs==b.finite_pairs && a.bit_differences==b.bit_differences &&
        a.nan_a==b.nan_a && a.nan_b==b.nan_b && a.inf_a==b.inf_a && a.inf_b==b.inf_b &&
        a.max_abs==b.max_abs && close_enough(a.mean_abs,b.mean_abs) && close_enough(a.rmse,b.rmse);
}
int main(int argc,char **argv) {
    size_t count=1048576;
    if(argc>1){
        char *end=NULL;unsigned long long parsed=strtoull(argv[1],&end,10);
        if(!end || *end || parsed<1048576 || parsed>33554432)return 2;
        count=(size_t)parsed;
    }
    float *a=malloc(count*4),*b=malloc(count*4);
    if(!a || !b)return 2;
    uint32_t rng=123;
    for(size_t i=0;i<count;i++) {
        rng=rng*1664525u+1013904223u;a[i]=((float)(rng>>8)-8388608)/32;
        b[i]=a[i]+(float)(i%17)*0.03125f;
    }
    const size_t sizes[]={0,1,255,16383,16384,16385,count};
    for(unsigned test=0;test<sizeof(sizes)/sizeof(*sizes);test++) {
        cd_compare_result s,v;
        if(cd_compare_f32(a,b,sizes[test],CD_COMPARE_SCALAR,&s) ||
           cd_compare_f32(a,b,sizes[test],CD_COMPARE_ACCELERATE,&v) || !same(s,v))return 3;
    }
    // Exceptional values, signed zero/payload differences, and float overflow boundaries.
    float x[]={0,-0.0f,NAN,INFINITY,-INFINITY,FLT_MAX,-FLT_MAX,1e-38f};
    float y[]={-0.0f,0,NAN,INFINITY,1,-FLT_MAX,FLT_MAX,0};
    cd_compare_result s,v;
    cd_compare_f32(x,y,8,CD_COMPARE_SCALAR,&s);cd_compare_f32(x,y,8,CD_COMPARE_ACCELERATE,&v);
    if(!same(s,v) || s.finite_pairs!=5 || s.nan_a!=1 || s.inf_a!=2 || s.inf_b!=1 || !isfinite(s.rmse))return 4;
    // Random raw binary32 patterns exercise payloads, subnormals and exponent edges.
    float raw_a[32769],raw_b[32769];
    for(size_t i=0;i<32769;i++) {
        rng=rng*1664525u+1013904223u;memcpy(raw_a+i,&rng,4);
        rng=rng*1664525u+1013904223u;memcpy(raw_b+i,&rng,4);
    }
    cd_compare_f32(raw_a,raw_b,32769,CD_COMPARE_SCALAR,&s);
    cd_compare_f32(raw_a,raw_b,32769,CD_COMPARE_ACCELERATE,&v);
    if(!same(s,v))return 6;
    for(size_t i=0;i<count;i+=10007){a[i]=NAN;b[i]=INFINITY;}
    cd_compare_f32(a,b,count,CD_COMPARE_SCALAR,&s);cd_compare_f32(a,b,count,CD_COMPARE_ACCELERATE,&v);
    if(!same(s,v))return 5;
    volatile double sink=0;
    for(int mode=0;mode<2;mode++) {
        // Warm the selected path before measuring; allocation/gather/count work included.
        cd_compare_f32(a,b,count,mode,&v);
        double start=now();
        for(int i=0;i<20;i++){cd_compare_f32(a,b,count,mode,&v);sink+=v.rmse;}
        printf("backend=%s elements=%zu ms_per_compare=%.4f finite=%zu max=%.9g mae=%.9g rmse=%.9g\n",
            mode?"Accelerate":"scalar",count,(now()-start)*1000/20,v.finite_pairs,v.max_abs,v.mean_abs,v.rmse);
    }
    printf("PASS scalar/Accelerate consistency, boundaries, NaN/Inf; sink=%.9g\n",(double)sink);
    free(a);free(b);return 0;
}
