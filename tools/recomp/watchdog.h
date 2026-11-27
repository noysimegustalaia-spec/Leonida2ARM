#ifndef XR_WATCHDOG_H
#define XR_WATCHDOG_H

#include <stdint.h>

/* ---- Part A: watchdog ---- */
typedef struct {
    uint32_t *ring;        /* caller-owned, ring_size entries (RIP values) */
    uint32_t  ring_size;   /* power of two, >= 64                     */
    uint32_t  ring_mask;   /* ring_size - 1                           */
    uint32_t  ring_pos;
    uint32_t  ticks;
    uint32_t  budget;      /* 0 = unlimited                           */
    uint32_t  window;      /* entries considered, <= ring_size        */
    uint32_t  check_every; /* power of two, >= 1                      */
    uint32_t  repeat_min;  /* spin if hottest count >= this           */
    uint32_t  distinct_max;/* spin if distinct RIPs <= this           */
    uint32_t  stop;        /* 1 = caller must halt                    */
    uint32_t  reason;      /* 0 none, 1 budget, 2 spin                */
    uint32_t  hot_rip;
    uint32_t  hot_count;
    uint32_t  distinct;
} xr_watchdog;

void xr_watchdog_init(xr_watchdog *w, uint32_t *ring, uint32_t ring_size,
                      uint32_t budget, uint32_t window,
                      uint32_t check_every, uint32_t repeat_min,
                      uint32_t distinct_max);
void xr_watchdog_tick(xr_watchdog *w, uint32_t rip);
uint32_t xr_watchdog_write(const xr_watchdog *w, void *buf, uint32_t buflen);

/* ---- Part B: trace limiter ---- */
typedef struct { uint32_t key, used, window_start, suppressed; } xr_trace_slot;
typedef struct {
    xr_trace_slot slots[64];
    uint32_t window;        /* ticks per window, >= 1        */
    uint32_t max_msgs;      /* messages allowed per window   */
    uint32_t total_allowed;
    uint32_t total_suppressed;
} xr_trace_limiter;

void xr_trace_init(xr_trace_limiter *l, uint32_t window, uint32_t max_msgs);
int  xr_trace_allow(xr_trace_limiter *l, uint32_t key, uint32_t ticks);
uint32_t xr_trace_report(const xr_trace_limiter *l, void *buf, uint32_t buflen);

#endif
