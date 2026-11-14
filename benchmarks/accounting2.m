// accounting2.m — 精确拆解「Metal 分配在什么时刻计入 phys_footprint」
// 构建：clang -arch arm64 -fobjc-arc -O1 -framework Metal -framework Foundation accounting2.m -o accounting2
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <mach/mach.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static double fp(void) {
    task_vm_info_data_t i;
    mach_msg_type_number_t c = TASK_VM_INFO_COUNT;
    if (task_info(mach_task_self(), TASK_VM_INFO, (task_info_t)&i, &c) != KERN_SUCCESS) return -1;
    return (double)i.phys_footprint / 1048576.0;
}

#define STEP(label) printf("%-42s footprint=%8.1f MB\n", label, fp())

int main(void) {
    @autoreleasepool {
        id<MTLDevice> d = MTLCreateSystemDefaultDevice();
        MTLTextureDescriptor *td =
            [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                               width:8192 height:8192 mipmapped:NO];
        size_t sz = 8192 * 8192 * 4;   // 256 MB

        STEP("baseline");

        void *p = malloc(sz);
        memset(p, 0x5a, sz);
        STEP("malloc+memset 256MB (纯 CPU)");
        free(p);
        STEP("free 之后");

        td.usage = MTLTextureUsageShaderRead;
        td.storageMode = MTLStorageModeShared;
        id<MTLTexture> ts = [d newTextureWithDescriptor:td];
        STEP("shared tex 256MB 只创建（未写）");

        void *q = malloc(sz);
        memset(q, 0x11, sz);
        [ts replaceRegion:MTLRegionMake2D(0, 0, 8192, 8192) mipmapLevel:0 withBytes:q bytesPerRow:8192 * 4];
        free(q);
        STEP("shared tex 用 replaceRegion 写满");

        td.storageMode = MTLStorageModePrivate;
        td.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
        id<MTLTexture> tp = [d newTextureWithDescriptor:td];
        STEP("private tex 256MB 只创建（未写）");

        // 真让 GPU 写满整张：render pass clear
        MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
        rp.colorAttachments[0].texture = tp;
        rp.colorAttachments[0].loadAction = MTLLoadActionClear;
        rp.colorAttachments[0].storeAction = MTLStoreActionStore;
        rp.colorAttachments[0].clearColor = MTLClearColorMake(0.2, 0.4, 0.6, 1.0);
        id<MTLCommandQueue> q0 = [d newCommandQueue];
        id<MTLCommandBuffer> cb = [q0 commandBuffer];
        id<MTLRenderCommandEncoder> enc = [cb renderCommandEncoderWithDescriptor:rp];
        [enc endEncoding];
        [cb commit];
        [cb waitUntilCompleted];
        STEP("private tex GPU clear 写满");

        id<MTLBuffer> b = [d newBufferWithLength:sz options:MTLResourceStorageModePrivate];
        STEP("private buf 256MB 只创建");
        (void)b;

        printf("--- 保持 2s 便于外部对照 (pid=%d) ---\n", (int)getpid());
        fflush(stdout);
        sleep(8);
    }
    return 0;
}
