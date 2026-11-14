#include "compare_f32.h"
#include <Accelerate/Accelerate.h>
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

enum { CHUNK = 16384 };

static void reduce(const double *absolute_diff, size_t n,
                   double *maximum, double *absolute, double *squares) {
    if (!n) return;
    double mx, sum, sq;
    vDSP_maxmgvD(absolute_diff,1,&mx,n);
    // Nonnegative input: sum is MAE numerator, square sum is RMSE numerator.
    vDSP_sve_svesqD(absolute_diff,1,&sum,&sq,n);
    *maximum=fmax(*maximum,mx); *absolute+=sum; *squares+=sq;
}

int cd_compare_f32(const float *a, const float *b, size_t n, cd_compare_mode mode,
                   cd_compare_result *r) {
    if (!r || (n && (!a || !b))) return -1;
    memset(r,0,sizeof(*r)); r->elements=n;
    double *scratch=NULL;
    if (mode==CD_COMPARE_ACCELERATE && n) {
        scratch=malloc(CHUNK*sizeof(double));
        r->used_accelerate=scratch!=NULL;
        r->allocation_fallback=scratch==NULL;
    }
    double absolute=0,squares=0; size_t fill=0;
    for (size_t i=0;i<n;i++) {
        uint32_t x,y;memcpy(&x,a+i,4);memcpy(&y,b+i,4);
        r->bit_differences+=x!=y;
        // Classify IEEE binary32 bits once; preserve payload/zero bit comparisons.
        uint32_t ax=x&0x7fffffffU, ay=y&0x7fffffffU;
        r->nan_a+=ax>0x7f800000U;r->nan_b+=ay>0x7f800000U;
        r->inf_a+=ax==0x7f800000U;r->inf_b+=ay==0x7f800000U;
        if (ax>=0x7f800000U || ay>=0x7f800000U) continue;
        r->finite_pairs++;
        if (scratch) {
            scratch[fill++]=fabs((double)a[i]-(double)b[i]);
            if (fill==CHUNK) {
                reduce(scratch,fill,&r->max_abs,&absolute,&squares);fill=0;
            }
        } else {
            double diff=(double)a[i]-(double)b[i];
            r->max_abs=fmax(r->max_abs,fabs(diff));absolute+=fabs(diff);squares+=diff*diff;
        }
    }
    if (scratch) reduce(scratch,fill,&r->max_abs,&absolute,&squares);
    free(scratch);
    if (r->finite_pairs) {
        r->mean_abs=absolute/r->finite_pairs;
        r->rmse=sqrt(squares/r->finite_pairs);
    }
    return 0;
}
