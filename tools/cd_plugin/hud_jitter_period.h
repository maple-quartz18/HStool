// Bounded period detection from observed offsets, not resolution-derived guesses.
#ifndef CD_HUD_JITTER_PERIOD_H
#define CD_HUD_JITTER_PERIOD_H
#include <math.h>
#include <stdint.h>

enum { CD_JITTER_HISTORY = 512, CD_JITTER_MAX_PERIOD = 256 };
typedef struct {
    float x[CD_JITTER_HISTORY], y[CD_JITTER_HISTORY];
    unsigned head, count;
} cd_jitter_history;

static int cd_jitter_close(float a, float b) {
    return isfinite(a) && isfinite(b) && fabsf(a-b) < 1.0e-6f;
}

static unsigned cd_jitter_observe(cd_jitter_history *h, float x, float y) {
    if (!isfinite(x) || !isfinite(y)) { h->head=0; h->count=0; return 0; }
    h->x[h->head]=x; h->y[h->head]=y;
    h->head=(h->head+1)%CD_JITTER_HISTORY;
    if (h->count<CD_JITTER_HISTORY) h->count++;
    unsigned last=(h->head+CD_JITTER_HISTORY-1)%CD_JITTER_HISTORY;
    unsigned limit=h->count/2;
    if (limit>CD_JITTER_MAX_PERIOD) limit=CD_JITTER_MAX_PERIOD;
    for (unsigned p=1;p<=limit;p++) {
        unsigned previous=(last+CD_JITTER_HISTORY-p)%CD_JITTER_HISTORY;
        if (!cd_jitter_close(x,h->x[previous]) || !cd_jitter_close(y,h->y[previous])) continue;
        unsigned k;
        for (k=1;k<p;k++) {
            unsigned a=(last+CD_JITTER_HISTORY-k)%CD_JITTER_HISTORY;
            unsigned b=(a+CD_JITTER_HISTORY-p)%CD_JITTER_HISTORY;
            if (!cd_jitter_close(h->x[a],h->x[b]) || !cd_jitter_close(h->y[a],h->y[b])) break;
        }
        if (k==p) return p;
    }
    return 0; // not enough evidence yet; never reuse a stale detected period
}
#endif
