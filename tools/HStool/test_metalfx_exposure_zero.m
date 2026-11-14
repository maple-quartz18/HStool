// Isolated dispatch of unmodified system MetalFX kernels; no game attachment.
// Metal 3 encoding intentionally isolates arithmetic from V4/ANE scheduling.
#import <Metal/Metal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <unistd.h>

static id<MTLComputePipelineState> pipeline(id<MTLDevice> d, id<MTLLibrary> l,
                                           NSString *name, BOOL specialize) {
    NSError *error=nil;
    MTLFunctionConstantValues *values=[MTLFunctionConstantValues new];
    float ema=0.1f;
    [values setConstantValue:&ema type:MTLDataTypeFloat atIndex:9];
    id<MTLFunction> f=specialize ? [l newFunctionWithName:name constantValues:values error:&error]
                               : [l newFunctionWithName:name];
    if (!f) { fprintf(stderr,"function failed\n"); exit(3); }
    id<MTLComputePipelineState> p=[d newComputePipelineStateWithFunction:f error:&error];
    if (!p) { fprintf(stderr,"pipeline failed\n"); exit(4); }
    return p;
}

int main(void) { @autoreleasepool {
    const char *path="/System/Library/Frameworks/MetalFX.framework/Resources/default.metallib";
    FILE *file=fopen(path,"rb"); if (!file) return 2;
    fseek(file,0,SEEK_END); long size=ftell(file); rewind(file);
    if(size<=0) return 2;
    void *bytes=malloc((size_t)size); if(!bytes) return 2;
    if(fread(bytes,1,(size_t)size,file)!=(size_t)size) return 2;
    fclose(file);
    dispatch_data_t data=dispatch_data_create(bytes,(size_t)size,NULL,DISPATCH_DATA_DESTRUCTOR_DEFAULT);
    id<MTLDevice> d=MTLCreateSystemDefaultDevice(); NSError *error=nil;
    id<MTLLibrary> lib;
    if(getenv("CD_TEST_SYSTEM_URL")) {
        usleep(1000000); // Give the delayed plugin scanner a chance to attach.
        lib=[d newLibraryWithURL:[NSURL fileURLWithPath:@"/System/Library/Frameworks/MetalFX.framework/Resources/default.metallib"] error:&error];
    } else lib=[d newLibraryWithData:data error:&error];
    if(!d || !lib) return 3;
    id<MTLLibrary> lumaLib=lib;
    const char *fix=getenv("CD_TEST_LUMA_LIBRARY");
    if(fix) {
        FILE *fp=fopen(fix,"rb");if(!fp)return 3;
        fseek(fp,0,SEEK_END);long n=ftell(fp);rewind(fp);if(n<=0)return 3;
        void *b=malloc((size_t)n);if(!b || fread(b,1,(size_t)n,fp)!=(size_t)n)return 3;
        fclose(fp);
        dispatch_data_t dd=dispatch_data_create(b,(size_t)n,NULL,DISPATCH_DATA_DESTRUCTOR_DEFAULT);
        lumaLib=[d newLibraryWithData:dd error:&error];free(b);if(!lumaLib)return 3;
    }
    id<MTLComputePipelineState> luma=pipeline(d,lumaLib,@"luma_log_sum",getenv("CD_TEST_SPECIALIZED")!=NULL);
    id<MTLComputePipelineState> ae=pipeline(d,lib,@"luma_log_sum_to_exposure",YES);
    id<MTLCommandQueue> q=[d newCommandQueue];
    MTLTextureDescriptor *td=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA16Float width:256 height:256 mipmapped:NO];
    td.storageMode=MTLStorageModeShared;td.usage=MTLTextureUsageShaderRead;
    id<MTLTexture> tex=[d newTextureWithDescriptor:td];
    id<MTLBuffer> sums=[d newBufferWithLength:2048*4 options:MTLResourceStorageModeShared];
    id<MTLBuffer> cur=[d newBufferWithLength:16 options:MTLResourceStorageModeShared];
    id<MTLBuffer> old=[d newBufferWithLength:16 options:MTLResourceStorageModeShared];
    id<MTLBuffer> invalid=[d newBufferWithLength:16 options:MTLResourceStorageModeShared];
    if(!q || !tex || !sums || !cur || !old || !invalid) return 5;
    _Float16 *pixels=calloc(256*256*4,sizeof(_Float16)); if(!pixels) return 5;
    const float peaks[]={230,14000,15000,15100,16000,20000,20000,65504,230};
    const float pres[]={0.23f,0.23f,0.23f,0.23f,0.23f,0.23f,1.0f,0.23f,0.23f};
    const BOOL expectZero[]={NO,NO,NO,YES,YES,YES,NO,YES,NO};
    unsigned failures=0;
    for(unsigned test=0;test<sizeof(peaks)/sizeof(peaks[0]);test++) {
        for(unsigned i=0;i<256*256*4;i++) pixels[i]=(_Float16)230;
        // A single finite HDR red channel; all other pixels stay unchanged.
        pixels[0]=(_Float16)peaks[test];
        [tex replaceRegion:MTLRegionMake2D(0,0,256,256) mipmapLevel:0 withBytes:pixels bytesPerRow:256*8];
        memset(sums.contents,0,2048*4);memset(cur.contents,0,16);memset(old.contents,0,16);memset(invalid.contents,0,16);
        *(_Float16 *)cur.contents=(_Float16)0.0003f;
        *(_Float16 *)old.contents=(_Float16)0.0003f;
        uint16_t content[2]={256,256};float pre=pres[test];uint32_t count=256*256;uint8_t reset=0;
        id<MTLCommandBuffer> cb=[q commandBuffer];
        id<MTLComputeCommandEncoder> enc=[cb computeCommandEncoder];
        if(!cb || !enc) return 6;
        [enc setComputePipelineState:luma];[enc setTexture:tex atIndex:0];
        [enc setBuffer:sums offset:0 atIndex:0];
        [enc setBytes:content length:sizeof(content) atIndex:1];
        [enc setBytes:&pre length:4 atIndex:2];
        [enc dispatchThreadgroups:MTLSizeMake(32,64,1) threadsPerThreadgroup:MTLSizeMake(8,4,1)];
        [enc endEncoding];
        // Encoder boundary on a serial command buffer with tracked resources.
        enc=[cb computeCommandEncoder];if(!enc) return 6;
        [enc setComputePipelineState:ae];[enc setBuffer:sums offset:0 atIndex:0];
        [enc setBytes:&count length:4 atIndex:1];[enc setBuffer:cur offset:0 atIndex:2];
        [enc setBuffer:old offset:0 atIndex:3];[enc setBuffer:invalid offset:0 atIndex:4];
        [enc setBytes:&reset length:1 atIndex:5];
        [enc dispatchThreadgroups:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(128,1,1)];
        [enc endEncoding];[cb commit];[cb waitUntilCompleted];
        if(cb.status!=MTLCommandBufferStatusCompleted) return 7;
        uint16_t a,b;memcpy(&a,cur.contents,2);memcpy(&b,old.contents,2);
        unsigned inf=0;for(unsigned i=0;i<2048;i++) if(__builtin_isinf(((float *)sums.contents)[i])) inf++;
        printf("{\"peak\":%.9g,\"preExposure\":%.9g,\"infinite_luma_groups\":%u,\"current\":%.12g,\"previous\":%.12g,\"current_bits\":%u,\"previous_bits\":%u,\"history_invalid\":%u}\n",
               peaks[test],pre,inf,(double)*(_Float16 *)cur.contents,(double)*(_Float16 *)old.contents,a,b,*(uint8_t *)invalid.contents);
        if((fix || getenv("CD_TEST_EXPECT_FIX") || !expectZero[test]) ? (a==0 || b==0 || inf!=0) : (a!=0 || b!=0 || inf==0 || *(uint8_t *)invalid.contents!=1)) failures++;
    }
    free(pixels);free(bytes);return failures?8:0;
} }
