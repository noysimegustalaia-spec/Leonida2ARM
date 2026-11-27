/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Copyright (C) 2026 Phase 0 contributors */
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "stubs_gen.h"
int main(int argc, char **argv) {
    if (argc < 2) return 2;
    FILE *f = fopen(argv[1], "r"); if (!f) return 2;
    char line[512]; int fails = 0, checked = 0;
    while (fgets(line, sizeof line, f)) {
        if (line[0] == '#' || line[0] == '\n') continue;
        char *p[4] = {line, 0, 0, 0}; int n = 1;
        for (char *s = line; *s && n < 4; s++) if (*s == '|') { *s = 0; p[n++] = s + 1; }
        if (n != 4) { printf("vector mal formado: %s\n", line); return 2; }
        for (char *e = p[0] + strlen(p[0]); e > p[0] && (e[-1] == ' '); ) *--e = 0;
        const xr_stub_entry *en = 0;
        for (unsigned i = 0; i < xr_stub_count; i++) if (!strcmp(xr_stub_entries[i].name, p[0])) en = &xr_stub_entries[i];
        if (!en) { printf("FALTA %s\n", p[0]); fails++; continue; }
        cpu_t c; memset(&c, 0, sizeof c); c.r[0] = 0x7777; c.r[4] = 0xabcdef; c.last_error = 0;
        en->fn(&c);
        uint64_t r0 = strtoull(p[1], 0, 0); uint32_t err = (uint32_t)strtoul(p[2], 0, 0); int halt = atoi(p[3]);
        checked++;
        if (c.r[0] != r0 || c.last_error != err || c.halt != halt || c.r[4] != 0xabcdef || c.traces != 1) {
            printf("FALLO %s r0=%llx err=%u halt=%d r4=%llx tr=%u\n", p[0], (unsigned long long)c.r[0], c.last_error, c.halt, (unsigned long long)c.r[4], c.traces);
            fails++;
        }
    }
    printf("%d vectores, %d fallos\n", checked, fails);
    return fails ? 1 : 0;
}
