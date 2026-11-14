// Same workload and FP32 storage as FP32 baseline; only ALU accumulators are half.
// CPU reference rounds each fused FMA result to binary16.
#define CD_BENCH_FP16 1
#include "fp32_fma_bench.m"
