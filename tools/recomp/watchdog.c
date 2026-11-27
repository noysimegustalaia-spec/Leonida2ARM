#include <stdint.h>
#include <stddef.h>
#include "watchdog.h"

#define WD_MAGIC 0x31445758u
#define TR_MAGIC 0x31525458u
#define WD_TBL   512u   /* scan hash table entries (stack)           */
#define WD_DMAX  256u   /* largest distinct_max the scan honours     */

static void inc_sat(uint32_t *v)
{
    if (*v != 0xFFFFFFFFu) (*v)++;
}

static void put32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
    p[2] = (uint8_t)((v >> 16) & 0xFFu);
    p[3] = (uint8_t)((v >> 24) & 0xFFu);
}

/* ------------------------------ Part A ------------------------------ */

static uint32_t pow2_floor(uint32_t v)   /* v >= 1 */
{
    uint32_t c = 1u;
    while (c <= v / 2u) c <<= 1;
    return c;
}

void xr_watchdog_init(xr_watchdog *w, uint32_t *ring, uint32_t ring_size,
                      uint32_t budget, uint32_t window,
                      uint32_t check_every, uint32_t repeat_min,
                      uint32_t distinct_max)
{
    uint32_t rs = 0, i;
    if (!w) return;
    if (ring && ring_size >= 64u) rs = pow2_floor(ring_size);
    w->ring = ring;
    w->ring_size = rs;
    w->ring_mask = rs ? rs - 1u : 0u;
    w->ring_pos = 0;
    w->ticks = 0;
    w->budget = budget;
    w->window = (window == 0 || window > rs) ? rs : window;
    w->check_every = check_every ? pow2_floor(check_every) : 1u;
    w->repeat_min = repeat_min;
    w->distinct_max = distinct_max;
    w->stop = 0;
    w->reason = 0;
    w->hot_rip = 0;
    w->hot_count = 0;
    w->distinct = 0;
    for (i = 0; i < rs; i++) ring[i] = 0;
}

/* Scan the last `window` RIPs. Returns 1 when distinct <= distinct_max
 * (clamped to WD_DMAX) and fills the outputs; returns 0 as soon as the
 * distinct count exceeds the limit. O(window), no allocation. */
static int scan(const xr_watchdog *w, uint32_t *hot_rip, uint32_t *hot_cnt,
                uint32_t *dist)
{
    uint32_t trip[WD_TBL], tcnt[WD_TBL];
    uint32_t dmax = w->distinct_max > WD_DMAX ? WD_DMAX : w->distinct_max;
    uint32_t distinct = 0, i, best = 0, bestrip = 0;

    for (i = 0; i < WD_TBL; i++) { trip[i] = 0; tcnt[i] = 0; }

    for (i = 0; i < w->window; i++) {
        uint32_t rip = w->ring[(w->ring_pos - 1u - i) & w->ring_mask];
        uint32_t h = (rip * 2654435761u) >> 23;      /* 9 bits */
        while (tcnt[h] != 0 && trip[h] != rip) h = (h + 1u) & (WD_TBL - 1u);
        if (tcnt[h] == 0) {
            distinct++;
            if (distinct > dmax) return 0;
            trip[h] = rip;
        }
        tcnt[h]++;
    }
    for (i = 0; i < WD_TBL; i++) {
        if (tcnt[i] == 0) continue;
        if (tcnt[i] > best || (tcnt[i] == best && trip[i] < bestrip)) {
            best = tcnt[i];
            bestrip = trip[i];
        }
    }
    *hot_rip = bestrip;
    *hot_cnt = best;
    *dist = distinct;
    return 1;
}

void xr_watchdog_tick(xr_watchdog *w, uint32_t rip)
{
    uint32_t hr, hc, d;
    if (!w || w->ring_size == 0 || !w->ring) return;

    w->ring[w->ring_pos & w->ring_mask] = rip;
    w->ring_pos++;                    /* wraps; only used through the mask */
    inc_sat(&w->ticks);

    if (w->budget && w->ticks > w->budget) {
        if (!w->stop) { w->stop = 1; w->reason = 1; }   /* first reason wins */
        return;
    }
    if (w->stop) return;
    if ((w->ticks & (w->check_every - 1u)) != 0) return;
    if (w->ticks < w->ring_size) return;

    if (scan(w, &hr, &hc, &d) && d <= w->distinct_max && hc >= w->repeat_min) {
        w->stop = 1;
        w->reason = 2;
        w->hot_rip = hr;
        w->hot_count = hc;
        w->distinct = d;
    }
}

uint32_t xr_watchdog_write(const xr_watchdog *w, void *buf, uint32_t buflen)
{
    uint8_t *o = (uint8_t *)buf;
    if (!w || !buf || buflen < 24u) return 0;
    put32(o, WD_MAGIC);
    put32(o + 4, w->ticks);
    put32(o + 8, w->reason);
    put32(o + 12, w->reason == 2 ? w->hot_rip : 0u);
    put32(o + 16, w->reason == 2 ? w->hot_count : 0u);
    put32(o + 20, w->reason == 2 ? w->distinct : 0u);
    return 24u;
}

/* ------------------------------ Part B ------------------------------ */

void xr_trace_init(xr_trace_limiter *l, uint32_t window, uint32_t max_msgs)
{
    uint32_t i;
    if (!l) return;
    for (i = 0; i < 64u; i++) {
        l->slots[i].key = 0;
        l->slots[i].used = 0;
        l->slots[i].window_start = 0;
        l->slots[i].suppressed = 0;
    }
    l->window = window ? window : 1u;
    l->max_msgs = max_msgs;
    l->total_allowed = 0;
    l->total_suppressed = 0;
}

int xr_trace_allow(xr_trace_limiter *l, uint32_t key, uint32_t ticks)
{
    xr_trace_slot *s;
    if (!l) return 0;
    s = &l->slots[((key * 2654435761u) >> 26) & 63u];

    /* Different key, or a never-touched slot: start fresh at `ticks`. */
    if (s->key != key || (s->used == 0 && s->suppressed == 0)) {
        s->key = key;
        s->used = 0;
        s->window_start = ticks;
        s->suppressed = 0;
    }
    if (ticks - s->window_start >= l->window) {   /* also true if ticks went back */
        s->used = 0;
        s->window_start = ticks;
    }
    if (s->used < l->max_msgs) {
        s->used++;
        inc_sat(&l->total_allowed);
        return 1;
    }
    inc_sat(&s->suppressed);
    inc_sat(&l->total_suppressed);
    return 0;
}

uint32_t xr_trace_report(const xr_trace_limiter *l, void *buf, uint32_t buflen)
{
    uint8_t *o = (uint8_t *)buf;
    uint32_t i, used = 0;
    if (!l || !buf || buflen < 16u) return 0;
    for (i = 0; i < 64u; i++)
        if (l->slots[i].used != 0 || l->slots[i].suppressed != 0) used++;
    put32(o, TR_MAGIC);
    put32(o + 4, l->total_allowed);
    put32(o + 8, l->total_suppressed);
    put32(o + 12, used);
    return 16u;
}
