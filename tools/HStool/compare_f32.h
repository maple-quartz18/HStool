#ifndef CD_COMPARE_F32_H
#define CD_COMPARE_F32_H
#include <stddef.h>
typedef enum { CD_COMPARE_SCALAR, CD_COMPARE_ACCELERATE } cd_compare_mode;
typedef struct {
    size_t elements, finite_pairs, bit_differences, nan_a, nan_b, inf_a, inf_b;
    double max_abs, mean_abs, rmse;
    int used_accelerate, allocation_fallback;
} cd_compare_result;
// Non-finite pairs are counted but excluded from numerical error metrics.
// Arithmetic uses double, avoiding float overflow for +/-FLT_MAX differences.
// If finite_pairs==0, zero error metrics are placeholders, NOT proof of agreement.
int cd_compare_f32(const float *a, const float *b, size_t n, cd_compare_mode mode,
                   cd_compare_result *result);
#endif
