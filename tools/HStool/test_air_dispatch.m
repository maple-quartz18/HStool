// Execute the captured GenerateMips_1AlignedCS without altering its binding ABI.
// Metal 3 encoder is intentional: useResource declares indirect resources.
#import <Metal/Metal.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "compare_f32.h"

enum { W = 16, H = 16, OW = W/2, OH = H/2, N = OW*OH*4 };

static id<MTLComputePipelineState> load(id<MTLDevice> d, const char *path) {
    NSError *err = nil;
    NSData *bytes = [NSData dataWithContentsOfFile:[NSString stringWithUTF8String:path]];
    if (!bytes) { fprintf(stderr, "Cannot read %s\n", path); exit(2); }
    dispatch_data_t data = dispatch_data_create(bytes.bytes, bytes.length, NULL, DISPATCH_DATA_DESTRUCTOR_DEFAULT);
    id<MTLLibrary> lib = [d newLibraryWithData:data error:&err];
    if (!lib) { fprintf(stderr, "library: %s\n", err.description.UTF8String); exit(3); }
    id<MTLFunction> fn = [lib newFunctionWithName:@"GenerateMips_1AlignedCS"];
    if (!fn) exit(4);
    id<MTLComputePipelineState> pso = [d newComputePipelineStateWithFunction:fn error:&err];
    if (!pso) { fprintf(stderr, "PSO: %s\n", err.description.UTF8String); exit(5); }
    return pso;
}

static void execute(id<MTLDevice> d, id<MTLCommandQueue> q, id<MTLComputePipelineState> pso,
                    const float *input, float *output) {
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA32Float
                                                                               width:W height:H mipmapped:NO];
    td.storageMode = MTLStorageModeShared;
    td.usage = MTLTextureUsageShaderRead;
    id<MTLTexture> src = [d newTextureWithDescriptor:td];
    td.width = OW; td.height = OH; td.usage = MTLTextureUsageShaderWrite;
    id<MTLTexture> dst = [d newTextureWithDescriptor:td];
    id<MTLBuffer> desc = [d newBufferWithLength:48 options:MTLResourceStorageModeShared];
    id<MTLBuffer> top = [d newBufferWithLength:48 options:MTLResourceStorageModeShared];
    id<MTLBuffer> dummy = [d newBufferWithLength:256 options:MTLResourceStorageModeShared];
    if (!src || !dst || !desc || !top || !dummy) exit(6);
    [src replaceRegion:MTLRegionMake2D(0,0,W,H) mipmapLevel:0 withBytes:input bytesPerRow:W*16];
    float poison[N]; for (unsigned i=0;i<N;i++) poison[i] = -1234567.0f;
    [dst replaceRegion:MTLRegionMake2D(0,0,OW,OH) mipmapLevel:0 withBytes:poison bytesPerRow:OW*16];
    // AIR: top+32 -> descriptor pointer; top+40 -> descriptor pointer.
    // Each descriptor is {texture*, texture*, i64}; shader reads second handle (+8).
    memset(desc.contents,0,48); memset(top.contents,0,48); memset(dummy.contents,0,256);
    uint64_t *resources = desc.contents, *root = top.contents;
    resources[1] = src.gpuResourceID._impl;
    resources[4] = dst.gpuResourceID._impl;
    root[4] = desc.gpuAddress;
    root[5] = desc.gpuAddress + 24;
    id<MTLCommandBuffer> cb = [q commandBuffer];
    id<MTLComputeCommandEncoder> enc = [cb computeCommandEncoder];
    if (!cb || !enc) exit(7);
    [enc setComputePipelineState:pso];
    [enc setBuffer:dummy offset:0 atIndex:0];
    [enc setBuffer:dummy offset:0 atIndex:1];
    [enc setBuffer:top offset:0 atIndex:2];
    [enc useResource:desc usage:MTLResourceUsageRead];
    [enc useResource:src usage:MTLResourceUsageRead];
    [enc useResource:dst usage:MTLResourceUsageWrite];
    // Original AIR declares max_work_group_size=1.
    [enc dispatchThreads:MTLSizeMake(OW,OH,1) threadsPerThreadgroup:MTLSizeMake(1,1,1)];
    [enc endEncoding]; [cb commit]; [cb waitUntilCompleted];
    if (cb.status != MTLCommandBufferStatusCompleted) {
        fprintf(stderr,"GPU command failed: %s\n",cb.error.description.UTF8String); exit(8);
    }
    [dst getBytes:output bytesPerRow:OW*16 fromRegion:MTLRegionMake2D(0,0,OW,OH) mipmapLevel:0];
}

int main(int argc, char **argv) {
    if (argc != 4) { fprintf(stderr,"usage: host baseline.metallib repeat-or-control.metallib fast.metallib\n"); return 2; }
    @autoreleasepool {
        id<MTLDevice> d = MTLCreateSystemDefaultDevice();
        id<MTLCommandQueue> q = [d newCommandQueue];
        if (!d || !q) return 3;
        const char *accel=getenv("CD_COMPARE_ACCELERATE");
        cd_compare_mode compare_mode=(accel && !strcmp(accel,"1"))?CD_COMPARE_ACCELERATE:CD_COMPARE_SCALAR;
        id<MTLComputePipelineState> p[3];
        for (int v=0;v<3;v++) p[v]=load(d,argv[v+1]);
        const char *names[]={"constant","ramp","random","cancellation","signed_zero","small_large","nan_inf"};
        unsigned test_count=7;
#ifdef CD_FP16_DISPATCH
        const char *extended_names[]={"constant","ramp","random","cancellation","signed_zero","small_large","nan_inf",
            "half_upper_boundary","half_lower_boundary","tiny_finite","hdr_fallback"};
        test_count=11;
#endif
        unsigned failures=0;
#ifdef CD_FP16_DISPATCH
        const double tolerance=0.002;
#else
        const double tolerance=1e-5;
#endif
        for (unsigned test=0;test<test_count;test++) {
            float in[W*H*4], out[3][N]; double expected[N]; uint32_t rng=12345;
            for (unsigned i=0;i<W*H*4;i++) {
                rng=rng*1664525u+1013904223u;
                switch(test) {
                    case 0: in[i]=2.0f;break;
                    case 1: in[i]=(float)((int)i-512)/16;break;
                    case 2: in[i]=(float)((int)(rng>>8)-8388608)/8192;break;
                    case 3: { unsigned x=(i/4)%W,y=(i/4)/W; float a[]={1e10f,1,-1e10f,3};in[i]=a[(y%2)*2+x%2];break; }
                    case 4: in[i]=(i&1)?-0.0f:0.0f;break;
                    case 5: in[i]=(i%3==0)?1e-30f:((i%3==1)?1e30f:-1e30f);break;
                    case 6: {float a[]={NAN,INFINITY,-INFINITY,1};in[i]=a[(i/4)%4];break;}
#ifdef CD_FP16_DISPATCH
                    case 7: {float a[]={16376,16376.001f,-16376,-16376.001f};in[i]=a[i%4];break;}
                    case 8: {float a[]={0x1p-14f,nextafterf(0x1p-14f,0),-0x1p-14f,nextafterf(-0x1p-14f,0)};in[i]=a[i%4];break;}
                    case 9: {float a[]={0x1p-30f,-0x1p-30f,0x1p-20f,-0x1p-20f};in[i]=a[i%4];break;}
                    default: in[i]=(i%2)?-20000:20000;break;
#else
                    default: abort();
#endif
                }
            }
            for(unsigned y=0;y<OH;y++) for(unsigned x=0;x<OW;x++) for(unsigned c=0;c<4;c++) {
                unsigned a=((2*y)*W+2*x)*4+c;
                expected[(y*OW+x)*4+c]=((double)in[a]+in[a+4]+in[a+W*4]+in[a+W*4+4])*0.25;
            }
            for(int v=0;v<3;v++) execute(d,q,p[v],in,out[v]);
            unsigned diff01=0,diff02=0,nonfinite[3]={0},bad=0;double maxdelta=0,maxref=0;
            for(unsigned i=0;i<N;i++) {
                if(memcmp(&out[0][i],&out[1][i],4))diff01++;
                if(memcmp(&out[0][i],&out[2][i],4))diff02++;
                for(int v=0;v<3;v++) {
                    if(!isfinite(out[v][i]))nonfinite[v]++;
                    if(test<3 && !isfinite(out[v][i]))bad++;
#ifndef CD_FP16_DISPATCH
                    if(test>=3 && test<6 && !isfinite(out[v][i]))bad++;
#endif
                    if(test<3 && fabs((double)out[v][i]-expected[i])>tolerance*fmax(1,fabs(expected[i])))bad++;
                    if(isfinite(out[v][i])&&isfinite(expected[i]))maxref=fmax(maxref,fabs((double)out[v][i]-expected[i]));
                }
                if(isfinite(out[0][i])&&isfinite(out[2][i]))maxdelta=fmax(maxdelta,fabs((double)out[0][i]-out[2][i]));
#ifdef CD_FP16_DISPATCH
                if(test>=7) {
                    if(!isfinite(out[2][i]))bad++;
                    if(fabs((double)out[2][i]-out[0][i])>0.0005*fabs(out[0][i])+1e-35)bad++;
                    if((test==9 || test==10) && memcmp(&out[0][i],&out[2][i],4))bad++;
                }
#endif
            }
            // Cancellation and extreme magnitude are diagnostics, not strict-IEEE oracles:
            // the original already permits reassociation and ignores signed zeros.
            printf("case=%s pixels=%d baseline_vs_repeat_bits=%u baseline_vs_fast_bits=%u max_fast_delta=%.9g max_cpu_error=%.9g nonfinite=%u/%u/%u failures=%u\n",
#ifdef CD_FP16_DISPATCH
                extended_names[test],N/4,diff01,diff02,maxdelta,maxref,nonfinite[0],nonfinite[1],nonfinite[2],bad);
#else
                names[test],N/4,diff01,diff02,maxdelta,maxref,nonfinite[0],nonfinite[1],nonfinite[2],bad);
#endif
            failures+=bad;
            cd_compare_result stats;
            if(cd_compare_f32(out[0],out[2],N,compare_mode,&stats))return 9;
            printf("  compare_backend=%s finite_pairs=%zu max_abs=%.9g mae=%.9g rmse=%.9g allocation_fallback=%d\n",
                stats.used_accelerate?"Accelerate":"scalar",stats.finite_pairs,stats.max_abs,stats.mean_abs,stats.rmse,stats.allocation_fallback);
        }
        printf("finite-case failures=%u; NaN/Inf diagnostic only; no timing claim\n",failures);
        return failures?1:0;
    }
}
