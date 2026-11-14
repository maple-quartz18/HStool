// Standalone Metal host: exercises six library APIs without game injection.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <dispatch/dispatch.h>
#include <stdlib.h>
#include <stdio.h>
#include <unistd.h>

static void require(BOOL value, NSString *message) {
    if(!value){fprintf(stderr,"FAIL: %s\n",message.UTF8String);exit(1);}
}
int main(int argc,char **argv){@autoreleasepool{
    if(argc!=2)return 2;
    id<MTLDevice> dev=MTLCreateSystemDefaultDevice();require(dev!=nil,@"device");
    NSError *error=nil;
    MTL4CompilerDescriptor *cd=[MTL4CompilerDescriptor new];
    id<MTL4Compiler> compiler=[dev newCompilerWithDescriptor:cd error:&error];
    require(compiler!=nil,error.description?:@"compiler");
    // Isolated host only: allow the deferred scanner to see already-loaded Metal classes.
    usleep(800000);
    NSString *source=@"#include <metal_stdlib>\nusing namespace metal;\nkernel void trace_kernel(device float *p [[buffer(0)]], uint i [[thread_position_in_grid]]) { p[i]=float(i)*0.75f; }\n";
    MTLCompileOptions *opts=[MTLCompileOptions new];opts.mathMode=MTLMathModeSafe;
    opts.preprocessorMacros=@{@"TRACE_FIXTURE":@1};
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    for (int i=0;i<64;i++) {
        __block int callback_seen=0;
        [dev newLibraryWithSource:source options:opts completionHandler:^(id<MTLLibrary> lib,NSError *err){
            if(lib && !err) callback_seen++;
            dispatch_semaphore_signal(done);
        }];
        require(dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,10*NSEC_PER_SEC))==0&&callback_seen==1,@"repeated async callback");
    }
    id<MTLLibrary> a=[dev newLibraryWithSource:source options:opts error:&error];require(a!=nil,error.description?:@"source");
    FILE *fp=fopen(argv[1],"rb");require(fp!=NULL,@"read data file");
    require(fseek(fp,0,SEEK_END)==0,@"seek");long byte_count=ftell(fp);rewind(fp);require(byte_count>0,@"data size");
    void *bytes=malloc((size_t)byte_count);require(bytes&&fread(bytes,1,(size_t)byte_count,fp)==(size_t)byte_count,@"read data");fclose(fp);
    dispatch_data_t data=dispatch_data_create(bytes,(size_t)byte_count,NULL,DISPATCH_DATA_DESTRUCTOR_FREE);
    require([dev newLibraryWithData:data error:&error]!=nil,error.description?:@"data");
    require([dev newLibraryWithSource:source options:nil error:&error]!=nil,error.description?:@"nil options");
    NSString *path=[NSString stringWithUTF8String:argv[1]];
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
    id<MTLLibrary> b=[dev newLibraryWithFile:path error:&error];
#pragma clang diagnostic pop
    require(b!=nil,error.description?:@"file");
    id<MTLLibrary> c=[dev newLibraryWithURL:[NSURL fileURLWithPath:path] error:&error];require(c!=nil,error.description?:@"url");
    __block BOOL asyncOK=NO;
    [dev newLibraryWithSource:source options:opts completionHandler:^(id<MTLLibrary> lib,NSError *err){asyncOK=(lib!=nil&&err==nil);dispatch_semaphore_signal(done);}];
    require(dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,10*NSEC_PER_SEC))==0&&asyncOK,@"source async");
    MTL4LibraryDescriptor *ld=[MTL4LibraryDescriptor new];ld.source=source;ld.options=opts;ld.name=@"trace-fixture";
    id<MTLLibrary> d=[compiler newLibraryWithDescriptor:ld error:&error];require(d!=nil,error.description?:@"metal4");
    __block BOOL metal4OK=NO;
    id<MTL4CompilerTask> task=[compiler newLibraryWithDescriptor:ld completionHandler:^(id<MTLLibrary> lib,NSError *err){metal4OK=(lib!=nil&&err==nil);dispatch_semaphore_signal(done);}];
    require(task!=nil,@"metal4 task");
    require(dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,10*NSEC_PER_SEC))==0&&metal4OK,@"metal4 async");
    NSString *invalid=@"not a valid metal shader !";
    NSError *bad=nil;require([dev newLibraryWithSource:invalid options:opts error:&bad]==nil&&bad!=nil,@"sync failure propagation");
    __block BOOL asyncFailure=NO;
    [dev newLibraryWithSource:invalid options:opts completionHandler:^(id<MTLLibrary> lib,NSError *err){asyncFailure=(lib==nil&&err!=nil);dispatch_semaphore_signal(done);}];
    require(dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,10*NSEC_PER_SEC))==0&&asyncFailure,@"async failure propagation");
    NSError *missing=nil;require([dev newLibraryWithURL:[NSURL fileURLWithPath:@"/definitely-missing-cd-shader-trace.metallib"] error:&missing]==nil&&missing!=nil,@"file failure propagation");
    printf("shader trace fixture PASS pid=%d\n",getpid());
}}
