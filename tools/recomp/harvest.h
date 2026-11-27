#ifndef XR_HARVEST_H
#define XR_HARVEST_H

#include <stdint.h>

typedef struct {
    uint32_t rva;      /* missing target                          */
    uint32_t caller;   /* call-site rva, 0 when unknown           */
    uint32_t hits;     /* saturating at 0xFFFFFFFF                */
    uint8_t  kind;     /* 0 direct, 1 indirect, 2 jump-table, 3 import */
    uint8_t  pad[3];
} xr_hole;             /* 16 bytes, no padding surprises          */

typedef struct {
    xr_hole *slots;        /* caller-owned, cap entries            */
    uint32_t cap;          /* power of two, >= 16                  */
    uint32_t count;        /* distinct holes stored                */
    uint32_t total;        /* every add() call, duplicates included*/
    uint32_t overflow;     /* 1 once a new hole could not be stored*/
    uint32_t max_total;    /* 0 = unlimited                        */
    uint32_t consecutive;  /* adds since the last xr_harvest_ok()  */
    uint32_t max_consecutive; /* 0 = unlimited                     */
    uint32_t stop;         /* 1 = caller must halt                 */
    uint32_t active;       /* caller-owned flag, module ignores it */
} xr_harvest;

void     xr_harvest_init(xr_harvest *h, xr_hole *slots, uint32_t cap,
                         uint32_t max_total);
int      xr_harvest_add(xr_harvest *h, uint32_t rva, uint32_t caller,
                        unsigned kind);   /* 1 new, 0 dup, -1 rejected */
void     xr_harvest_ok(xr_harvest *h);    /* consecutive = 0           */
int      xr_harvest_should_stop(const xr_harvest *h);
uint32_t xr_harvest_write(const xr_harvest *h, void *buf, uint32_t buflen);

#endif
