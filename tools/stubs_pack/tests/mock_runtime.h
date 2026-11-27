/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Copyright (C) 2026 Phase 0 contributors */
#ifndef MOCK_RUNTIME_H
#define MOCK_RUNTIME_H
#include <stdint.h>
typedef struct { uint64_t r[16]; uint32_t last_error; int halt; unsigned traces; unsigned last_idx; } cpu_t;
#define XR_STUB_SETERR(c, e) ((c)->last_error = (e))
static inline void xr_stub_trace(cpu_t *c, unsigned idx) { c->traces++; c->last_idx = idx; }
#endif
