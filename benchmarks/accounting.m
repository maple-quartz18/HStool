// accounting.m — 验证「Metal 新分配是否计入 phys_footprint」（一次性实测，非交付物）
// 构建：clang -arch arm64 -fobjc-arc -O1 -framework Metal -framework Foundation accounting.m -o accounting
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

int main(void) {
    @autoreleasepool {
        id<MTLDevice> d = MTLCreateSystemDefaultDevice();
        printf("device=%s\n", [[d name] UTF8String]);
        printf("baseline                          footprint=%.1f MB\n", fp());

        // 1) private 纹理 8192x8192 RGBA8 = 256 MB，只创建不写内容
        MTLTextureDescriptor *td =
            [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                               width:8192 height:8192 mipmapped:NO];
        td.usage = MTLTextureUsageShaderRead;
        td.storageMode = MTLStorageModePrivate;
        id<MTLTexture> tp = [d newTextureWithDescriptor:td];
        printf("+private tex 256MB (只创建)        footprint=%.1f MB  ok=%d\n", fp(), tp != nil);

        // 2) private 纹理但真写一遍（走 blit 之外的写路径：用 buffer 上传是不允许的，
        //    这里改用 shared 纹理+CPU 写，单独测；下一段）
        // 3) shared 纹理 256 MB，创建后 CPU 写满
        td.storageMode = MTLStorageModeShared;
        id<MTLTexture> ts = [d newTextureWithDescriptor:td];
        printf("+shared  tex 256MB (只创建)        footprint=%.1f MB  ok=%d\n", fp(), ts != nil);

        size_t sz = 8192 * 8192 * 4;
        void *p = malloc(sz);
        memset(p, 0x5a, sz);
        [ts replaceRegion:MTLRegionMake2D(0, 0, 8192, 8192) mipmapLevel:0 withBytes:p bytesPerRow:8192 * 4];
        printf("+shared  tex 内容写满              footprint=%.1f MB\n", fp());
        free(p);

        // 4) private buffer 256 MB
        id<MTLBuffer> b = [d newBufferWithLength:256u << 20 options:MTLResourceStorageModePrivate];
        printf("+private buf 256MB                 footprint=%.1f MB  ok=%d\n", fp(), b != nil);

        // 5) 再建 3 张 256MB private 纹理 = +768 MB，看是否线性增长
        for (int i = 0; i < 3; i++) [d newTextureWithDescriptor:td];  // td 当前是 Shared，仍可建
        printf("+再 3 张 256MB (shared)            footprint=%.1f MB\n", fp());

        printf("--- 保持存活 2s 以便外部工具对照 (pid=%d) ---\n", (int)getpid());
        fflush(stdout);
        sleep(2);
    }
    return 0;
}
