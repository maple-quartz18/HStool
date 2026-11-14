// Standalone host; run with auto / 1.0 / no override, CD_TEXPROBE=0.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <MetalFX/MetalFX.h>
#include <unistd.h>
#include <stdlib.h>
#include <stdio.h>
int main(void) {@autoreleasepool {
    (void)[MTLFXTemporalScalerDescriptor class];
    usleep(1000000);
    const char *mode=getenv("CD_FX_EXPOSURE");
    BOOL autoMode=mode && !strcmp(mode,"auto");
    BOOL constant=mode && !strcmp(mode,"1.0");
    MTLFXTemporalScalerDescriptor *fd=[MTLFXTemporalScalerDescriptor new];
    fd.autoExposureEnabled=NO;
    if(fd.isAutoExposureEnabled!=autoMode)return 2;
    fd.inputWidth=16;fd.inputHeight=16;fd.outputWidth=32;fd.outputHeight=32;
    fd.colorTextureFormat=MTLPixelFormatRGBA16Float;
    fd.depthTextureFormat=MTLPixelFormatDepth32Float;
    fd.motionTextureFormat=MTLPixelFormatRG16Float;
    fd.outputTextureFormat=MTLPixelFormatRGBA16Float;
    id<MTLDevice> d=MTLCreateSystemDefaultDevice();
    id<MTLFXTemporalScaler> scaler=[fd newTemporalScalerWithDevice:d];
    if(!scaler)return 3;
    MTLTextureDescriptor *td=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatR32Float width:1 height:1 mipmapped:NO];
    td.storageMode=MTLStorageModeShared;td.usage=MTLTextureUsageShaderRead;
    id<MTLTexture> original=[d newTextureWithDescriptor:td];if(!original)return 4;
    float v=2;[original replaceRegion:MTLRegionMake2D(0,0,1,1) mipmapLevel:0 withBytes:&v bytesPerRow:4];
    scaler.exposureTexture=original;
    if(autoMode && scaler.exposureTexture!=nil)return 5;
    if(constant){
        if(!scaler.exposureTexture || scaler.exposureTexture==original)return 6;
        float actual=0;[scaler.exposureTexture getBytes:&actual bytesPerRow:4 fromRegion:MTLRegionMake2D(0,0,1,1) mipmapLevel:0];
        if(actual!=1)return 7;
    }
    if(!autoMode && !constant && scaler.exposureTexture!=original)return 8;
    puts("PASS: exposure override works without resource probe");return 0;
}}
