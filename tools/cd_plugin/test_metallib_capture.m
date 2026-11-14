// Standalone capture smoke host. Does not launch or modify the game.
#import <Metal/Metal.h>
#include <dispatch/dispatch.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int main(int argc, char **argv) {
    if (argc != 2 && argc != 3) return 2;
    @autoreleasepool {
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        if (!device) return 3;
        // Allow the injected scanner to discover the driver image after device creation.
        sleep(2);
        FILE *f = fopen(argv[1], "rb");
        if (!f) return 4;
        fseek(f, 0, SEEK_END);
        long size = ftell(f);
        rewind(f);
        if (size <= 0) { fclose(f); return 5; }
        void *bytes = malloc((size_t)size);
        if (!bytes || fread(bytes, 1, (size_t)size, f) != (size_t)size) return 6;
        fclose(f);
        dispatch_data_t data = dispatch_data_create(bytes, (size_t)size, NULL,
                                                    DISPATCH_DATA_DESTRUCTOR_FREE);
        for (int i = 0; i < 2; i++) {
            NSError *error = nil;
            id<MTLLibrary> library = [device newLibraryWithData:data error:&error];
            if (!library) { fprintf(stderr, "%s\n", error.description.UTF8String); return 7; }
            if (argc == 3) {
                id<MTLFunction> function = [library newFunctionWithName:[NSString stringWithUTF8String:argv[2]]];
                if (!function) { fprintf(stderr, "Function not found\n"); return 8; }
                id<MTLComputePipelineState> pipeline = [device newComputePipelineStateWithFunction:function error:&error];
                if (!pipeline) { fprintf(stderr, "%s\n", error.description.UTF8String); return 9; }
                printf("PSO accepted function=%s iteration=%d\n", argv[2], i);
            }
        }
        printf("loaded twice pid=%d\n", getpid());
    }
    return 0;
}
