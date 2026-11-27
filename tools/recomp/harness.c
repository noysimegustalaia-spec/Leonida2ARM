/* harness.c - run one recompiled function against a static PE image.
 *
 * The image blob (tools/pe_image.py) is the address space: every RVA the
 * generated code touches is an offset into it. xr_indirect resolves the entry
 * through the dispatch table, so this harness links against whatever chunks
 * were translated, not against a fixed symbol.
 *
 * Usage: harness <image.bin> <entry-rva-hex> [max-steps]
 */
#include "runtime.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern const xr_dispatch_entry xr_dispatch_table[];
extern const unsigned xr_dispatch_count;

int main(int argc, char **argv) {
    if (argc < 3) {
        fprintf(stderr, "usage: %s <image.bin> <entry-rva-hex>\n", argv[0]);
        return 2;
    }
    FILE *f = fopen(argv[1], "rb");
    if (!f) { perror("open image"); return 2; }
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    uint8_t *mem = (uint8_t *)malloc((size_t)sz);
    if (!mem) { fprintf(stderr, "oom %ld\n", sz); return 2; }
    if (fread(mem, 1, (size_t)sz, f) != (size_t)sz) { perror("read"); return 2; }
    fclose(f);

    uint64_t entry = strtoull(argv[2], NULL, 16);
    cpu_t c;
    memset(&c, 0, sizeof(c));
    c.mem = mem;
    c.mem_size = (uint64_t)sz;
    /* Windows x64 enters a function with RSP % 16 == 8 (the return address
     * is on the stack). Point it into the pad at the top of the blob. */
    c.r[4] = (uint64_t)sz - 0x1010;
    c.rip = entry;

    if (!xr_indirect(&c, entry)) {
        fprintf(stderr, "entry 0x%llx is not in the dispatch table (%u entries)\n",
                (unsigned long long)entry, xr_dispatch_count);
        return 3;
    }

    printf("halt=%u fault=%u rip=0x%llx rax=0x%llx rcx=0x%llx rdx=0x%llx\n",
           c.halt, c.fault, (unsigned long long)c.rip,
           (unsigned long long)c.r[0], (unsigned long long)c.r[1],
           (unsigned long long)c.r[2]);
    return c.fault ? 4 : 0;
}
