#include <stdint.h>
#include <stddef.h>
#include "harvest.h"

#define XR_MAGIC 0x31485258u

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

static uint32_t get32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

void xr_harvest_init(xr_harvest *h, xr_hole *slots, uint32_t cap,
                     uint32_t max_total)
{
    uint32_t c = 0, i;
    if (!h) return;
    if (slots && cap >= 16u) {
        c = 1u;
        while (c <= cap / 2u) c <<= 1;      /* highest power of two <= cap */
    }
    h->slots = slots;
    h->cap = c;
    h->count = 0;
    h->total = 0;
    h->overflow = 0;
    h->max_total = max_total;
    h->consecutive = 0;
    h->max_consecutive = 0;
    h->stop = 0;
    /* h->active is caller-owned: not touched. */
    for (i = 0; i < c; i++) {
        slots[i].rva = 0;
        slots[i].caller = 0;
        slots[i].hits = 0;
        slots[i].kind = 0;
        slots[i].pad[0] = slots[i].pad[1] = slots[i].pad[2] = 0;
    }
}

static void after_add(xr_harvest *h)
{
    inc_sat(&h->total);
    inc_sat(&h->consecutive);
    if (h->max_consecutive && h->consecutive > h->max_consecutive)
        h->stop = 1;
}

int xr_harvest_add(xr_harvest *h, uint32_t rva, uint32_t caller,
                   unsigned kind)
{
    uint32_t mask, idx, n;

    /* Rejected without touching any state: unusable table, rva 0 (the
     * empty-slot marker), or a kind outside 0..3. */
    if (!h || h->cap == 0 || !h->slots || rva == 0 || kind > 3u) return -1;

    mask = h->cap - 1u;
    idx = (rva * 2654435761u) & mask;
    for (n = 0; n < h->cap; n++) {
        xr_hole *s = &h->slots[idx];
        if (s->rva == rva) {                 /* duplicate: first wins */
            inc_sat(&s->hits);
            after_add(h);
            return 0;
        }
        if (s->rva == 0) {                   /* free slot: store */
            s->rva = rva;
            s->caller = caller;
            s->hits = 1;
            s->kind = (uint8_t)kind;
            s->pad[0] = s->pad[1] = s->pad[2] = 0;
            h->count++;
            after_add(h);
            return 1;
        }
        idx = (idx + 1u) & mask;
    }
    h->overflow = 1;                         /* table full, rva not present */
    after_add(h);
    return -1;
}

void xr_harvest_ok(xr_harvest *h)
{
    if (h) h->consecutive = 0;
}

int xr_harvest_should_stop(const xr_harvest *h)
{
    if (!h) return 1;                        /* no state: be conservative */
    return (h->stop != 0 || (h->max_total && h->total >= h->max_total)) ? 1 : 0;
}

/* ---- in-place heapsort of 16-byte little-endian records in the output ---- */

static uint32_t rkey(const uint8_t *base, uint64_t i)
{
    return get32(base + 16u * i);
}

static void rswap(uint8_t *base, uint64_t a, uint64_t b)
{
    uint8_t *pa = base + 16u * a, *pb = base + 16u * b;
    int k;
    for (k = 0; k < 16; k++) {
        uint8_t t = pa[k];
        pa[k] = pb[k];
        pb[k] = t;
    }
}

static void sift(uint8_t *base, uint64_t root, uint64_t end)
{
    while (2u * root + 1u < end) {
        uint64_t child = 2u * root + 1u;
        if (child + 1u < end && rkey(base, child) < rkey(base, child + 1u))
            child++;
        if (rkey(base, root) < rkey(base, child)) {
            rswap(base, root, child);
            root = child;
        } else {
            return;
        }
    }
}

uint32_t xr_harvest_write(const xr_harvest *h, void *buf, uint32_t buflen)
{
    uint8_t *out = (uint8_t *)buf;
    uint8_t *rec;
    uint64_t need, i, n, seen = 0;

    if (!h || !buf || !h->slots) return 0;
    need = 16u + 16u * (uint64_t)h->count;
    if ((uint64_t)buflen < need) return 0;   /* validate before byte 0 */

    for (i = 0; i < h->cap; i++)             /* consistency check first */
        if (h->slots[i].rva != 0) seen++;
    if (seen != h->count) return 0;          /* corrupt table: never fake */

    rec = out + 16;
    n = 0;
    for (i = 0; i < h->cap; i++) {
        const xr_hole *s = &h->slots[i];
        if (s->rva == 0) continue;
        put32(rec, s->rva);
        put32(rec + 4, s->caller);
        put32(rec + 8, s->hits);
        rec[12] = s->kind;
        rec[13] = rec[14] = rec[15] = 0;
        rec += 16;
        n++;
    }
    if (n > 1) {
        uint64_t st, e;
        for (st = n / 2u; st > 0; st--) sift(out + 16, st - 1u, n);
        for (e = n - 1u; e > 0; e--) {
            rswap(out + 16, 0, e);
            sift(out + 16, 0, e);
        }
    }
    put32(out, XR_MAGIC);
    put32(out + 4, h->count);
    put32(out + 8, h->total);
    put32(out + 12, (h->overflow ? 1u : 0u) | (h->stop ? 2u : 0u));
    return (uint32_t)need;
}
