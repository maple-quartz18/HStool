// Ordinary scalar FP32 FMA throughput; no matrix/tensor/ANE APIs.
// Build: clang -O2 -fobjc-arc -framework Foundation -framework Metal FILE -o OUT
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

static void require(BOOL ok, const char *what) {
    if (!ok) { fprintf(stderr, "FAIL: %s\n", what); exit(1); }
}
int main(void) { @autoreleasepool {
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
    require(dev != nil, "device");
    id<MTLCommandQueue> queue = [dev newCommandQueue];
    require(queue != nil, "queue");
#ifdef CD_BENCH_FP16
    const char *type="half";
#else
    const char *type="float";
#endif
    printf("device=%s; %s scalar fma; FMA=2 FLOPs; fastMath=NO\n", dev.name.UTF8String,type);
    for (unsigned chains = 8; chains <= 32; chains *= 2) {
        char source[32768]; size_t pos = 0;
#define APP(...) pos += snprintf(source + pos, sizeof(source)-pos, __VA_ARGS__)
        APP("#include <metal_stdlib>\nusing namespace metal;\nkernel void bench(device const float *in [[buffer(0)]], device float *out [[buffer(1)]], constant uint &iters [[buffer(2)]], uint tid [[thread_position_in_grid]]) {\n%s a=%s(in[0]), b=%s(in[1]);\n",type,type,type);
        for (unsigned c=0;c<chains;c++) APP("%s x%u=%s(in[2+tid*%u+%u]);\n", type,c,type,chains,c);
        APP("for(uint i=0;i<iters;i++) {\n");
        for(unsigned u=0;u<8;u++)
            for(unsigned c=0;c<chains;c++) APP("x%u=fma(x%u,a,b);\n", c,c);
        APP("}\n");
        for(unsigned c=0;c<chains;c++) APP("out[tid*%u+%u]=x%u;\n",chains,c,c);
        APP("}\n");
        MTLCompileOptions *opts = [MTLCompileOptions new];
        opts.fastMathEnabled = NO;
        NSError *err = nil;
        id<MTLLibrary> lib = [dev newLibraryWithSource:@(source) options:opts error:&err];
        if (!lib) fprintf(stderr,"%s\n",err.description.UTF8String);
        require(lib != nil,"library");
        id<MTLFunction> fn = [lib newFunctionWithName:@"bench"];
        id<MTLComputePipelineState> pso = [dev newComputePipelineStateWithFunction:fn error:&err];
        require(pso != nil,"PSO");
        for(unsigned n=32768;n<=131072;n*=4) {
            id<MTLBuffer> input=[dev newBufferWithLength:(2+(size_t)n*chains)*4 options:MTLResourceStorageModeShared];
            id<MTLBuffer> output=[dev newBufferWithLength:(size_t)n*chains*4 options:MTLResourceStorageModeShared];
            id<MTLBuffer> params=[dev newBufferWithLength:4 options:MTLResourceStorageModeShared];
            require(input && output && params,"buffers");
             float *in=input.contents; in[0]=0.99999f; in[1]=0.000003f;
#ifdef CD_BENCH_FP16
             in[0]=0.9990234375f; in[1]=0.000244140625f;
#endif
            for(size_t i=0;i<(size_t)n*chains;i++) in[2+i]=0.1f+(float)(i%997)*0.0001f;
            for(unsigned iters=512;iters<=2048;iters*=4) {
                *(unsigned *)params.contents=iters;
                for(unsigned tg=64;tg<=256;tg*=4) {
                    if(tg>pso.maxTotalThreadsPerThreadgroup) continue;
                    double best=0,total=0;
                    for(unsigned run=0;run<8;run++) { @autoreleasepool {
                        id<MTLCommandBuffer> cb=[queue commandBuffer];
                        id<MTLComputeCommandEncoder> enc=[cb computeCommandEncoder];
                        require(cb && enc,"encoding");
                        [enc setComputePipelineState:pso];
                        [enc setBuffer:input offset:0 atIndex:0];
                        [enc setBuffer:output offset:0 atIndex:1];
                        [enc setBuffer:params offset:0 atIndex:2];
                        [enc dispatchThreads:MTLSizeMake(n,1,1) threadsPerThreadgroup:MTLSizeMake(tg,1,1)];
                        [enc endEncoding]; [cb commit]; [cb waitUntilCompleted];
                        if(cb.error) fprintf(stderr,"%s\n",cb.error.description.UTF8String);
                        require(cb.status==MTLCommandBufferStatusCompleted,"GPU completion");
                        double sec=cb.GPUEndTime-cb.GPUStartTime;
                        require(sec>0,"GPU timestamp");
                        double t=(double)n*chains*8*iters*2/sec/1e12;
                        printf("sample chains=%u threads=%u iterations=%u tg=%u run=%u GPU_seconds=%.9f FLOPs=%.0f TFLOPS=%.6f\n",chains,n,iters,tg,run,sec,(double)n*chains*8*iters*2,t);
                        if(run) {total+=t;if(t>best)best=t;}
                    }}
                    float *out=output.contents;
                    for(unsigned sample=0;sample<3;sample++) {
                        unsigned tid=sample==0?0:sample==1?n/2:n-1;
                        for(unsigned c=0;c<chains;c++) {
                            float expected=in[2+(size_t)tid*chains+c];
#ifdef CD_BENCH_FP16
                            expected=(float)(_Float16)expected;
                            for(unsigned j=0;j<iters*8;j++)expected=(float)(_Float16)fmaf(expected,(float)(_Float16)in[0],(float)(_Float16)in[1]);
#else
                            for(unsigned j=0;j<iters*8;j++)expected=fmaf(expected,in[0],in[1]);
#endif
                            require(isfinite(out[(size_t)tid*chains+c]) && out[(size_t)tid*chains+c]==expected,"CPU fmaf output comparison");
                        }
                    }
                    printf("chains=%u threads=%u iterations=%u unroll=8 tg=%u mean_TFLOPS=%.4f best_TFLOPS=%.4f check=PASS\n",chains,n,iters,tg,total/7,best);
                    fflush(stdout);
                }
            }
        }
    }
    return 0;
}}
