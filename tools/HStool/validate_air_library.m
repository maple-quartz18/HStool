// Isolated offline validator. No shader dispatch, game injection, or asset writes.
#import <Metal/Metal.h>
#include <dispatch/dispatch.h>
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    @autoreleasepool {
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        if (!device) return 3;
        FILE *f = fopen(argv[1], "rb");
        if (!f) return 4;
        fseek(f, 0, SEEK_END); long size = ftell(f); rewind(f);
        if (size <= 0) { fclose(f); return 4; }
        void *bytes = malloc((size_t)size);
        if (!bytes || fread(bytes, 1, (size_t)size, f) != (size_t)size) { fclose(f); free(bytes); return 4; }
        fclose(f);
        dispatch_data_t data = dispatch_data_create(bytes, (size_t)size, NULL, DISPATCH_DATA_DESTRUCTOR_FREE);
        NSError *error = nil;
        id<MTLLibrary> lib = [device newLibraryWithData:data error:&error];
        if (!lib) { fprintf(stderr, "LOAD_FAILED %s\n", error.description.UTF8String); return 5; }
        printf("LOAD_OK\n"); fflush(stdout);
        if (!lib.functionNames.count) { fprintf(stderr,"NO_ENTRY_POINTS\n"); return 6; }
        for (NSString *name in lib.functionNames) {
            id<MTLFunction> fn = [lib newFunctionWithName:name];
            if (!fn) { fprintf(stderr,"FUNCTION_FAILED %s\n",name.UTF8String);return 7; }
            if (fn.functionType == MTLFunctionTypeKernel && !fn.functionConstantsDictionary.count) {
                id<MTLComputePipelineState> pso = [device newComputePipelineStateWithFunction:fn error:&error];
                if (!pso) { fprintf(stderr,"PSO_FAILED %s %s\n",name.UTF8String,error.description.UTF8String);return 8; }
                printf("COMPUTE_PSO_OK\t%s\n",name.UTF8String);
            } else {
                // Specialization values belong to the game's PSO; never invent them.
                if (fn.functionConstantsDictionary.count)
                    printf("SPECIALIZATION_REQUIRED\t%s\n",name.UTF8String);
                printf("FUNCTION_ONLY\t%lu\t%s\n",(unsigned long)fn.functionType,name.UTF8String);
            }
            fflush(stdout);
        }
    }
    return 0;
}
