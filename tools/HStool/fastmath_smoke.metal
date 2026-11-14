#include <metal_stdlib>
using namespace metal;
kernel void fastmath_smoke(device float *a [[buffer(0)]], uint i [[thread_position_in_grid]]) {
    a[i] = sin(a[i]) / (a[i] + 1.0f);
}
