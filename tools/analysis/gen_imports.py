#!/usr/bin/env python3
"""gen_imports.py - native shim for the PE import table.

Reads the IAT census (tools/pe_imports.py) and writes:
    imports.h  one prototype per slot: void imp_<iat_rva>(cpu_t *c);
    imports.c  the implementations

The shim follows the Windows x64 convention the recompiled code already uses:
integer args in RCX, RDX, R8, R9 (r[1], r[2], r[8], r[9]), float args in
XMM0..3 (v[0..3]), integer result in RAX (r[0]), float result in XMM0.

Only symbols with a real implementation below are emulated. The rest halt
through xr_missing with their IAT RVA, so a trace shows exactly which API the
game needed next instead of failing silently.

Usage:
    python tools/gen_imports.py build/recomp2/imports.json -o build/imports
"""
import argparse
import json
import os
import re
import sys
import time

# Bodies of the shims. A(c,i) reads integer arg i, F32/F64 read a float arg,
# R32/R64 write the float return, and RAX is c->r[0].
IMPL = {
    # ---- CRT math (float args in XMM, result in XMM0) --------------------
    "atan2f": "R32(c, atan2f(F32(c,0), F32(c,1)));",
    "atan2":  "R64(c, atan2(F64(c,0), F64(c,1)));",
    "sqrtf":  "R32(c, sqrtf(F32(c,0)));",
    "sqrt":   "R64(c, sqrt(F64(c,0)));",
    "sinf":   "R32(c, sinf(F32(c,0)));",
    "cosf":   "R32(c, cosf(F32(c,0)));",
    "tanf":   "R32(c, tanf(F32(c,0)));",
    "powf":   "R32(c, powf(F32(c,0), F32(c,1)));",
    "logf":   "R32(c, logf(F32(c,0)));",
    "expf":   "R32(c, expf(F32(c,0)));",
    "fmodf":  "R32(c, fmodf(F32(c,0), F32(c,1)));",
    "floorf": "R32(c, floorf(F32(c,0)));",
    "ceilf":  "R32(c, ceilf(F32(c,0)));",
    "roundf": "R32(c, roundf(F32(c,0)));",
    "fabsf":  "R32(c, fabsf(F32(c,0)));",
    "fminf":  "R32(c, fminf(F32(c,0), F32(c,1)));",
    "fmaxf":  "R32(c, fmaxf(F32(c,0), F32(c,1)));",

    # ---- CRT string / memory --------------------------------------------
    "strlen":  "RAX(c, (uint64_t)xr_strlen(c, A(c,0)));",
    "wcslen":  "RAX(c, (uint64_t)xr_wcslen(c, A(c,0)));",
    "strcmp":  "RAX(c, (uint64_t)(int64_t)xr_strcmp(c, A(c,0), A(c,1), 0));",
    "_stricmp": "RAX(c, (uint64_t)(int64_t)xr_strcmp(c, A(c,0), A(c,1), 1));",
    "strncmp": "RAX(c, (uint64_t)(int64_t)xr_strncmp(c, A(c,0), A(c,1), A(c,2), 0));",
    "_strnicmp": "RAX(c, (uint64_t)(int64_t)xr_strncmp(c, A(c,0), A(c,1), A(c,2), 1));",
    "strncpy": "xr_strncpy(c, A(c,0), A(c,1), A(c,2)); RAX(c, A(c,0));",
    "strcpy":  "xr_strcpy(c, A(c,0), A(c,1)); RAX(c, A(c,0));",
    "memcpy":  "xr_memcpy(c, A(c,0), A(c,1), A(c,2)); RAX(c, A(c,0));",
    "memmove": "xr_memmove(c, A(c,0), A(c,1), A(c,2)); RAX(c, A(c,0));",
    "memset":  "xr_memset(c, A(c,0), (int)A(c,1), A(c,2)); RAX(c, A(c,0));",
    "memcmp":  "RAX(c, (uint64_t)(int64_t)xr_memcmp(c, A(c,0), A(c,1), A(c,2)));",

    # ---- CRT conversion --------------------------------------------------
    "atoi":       "RAX(c, (uint64_t)(int64_t)atoi(xr_cstr(c, A(c,0), 0)));",
    "atof":       "R64(c, atof(xr_cstr(c, A(c,0), 0)));",
    "strtol":     "RAX(c, (uint64_t)strtol(xr_cstr(c, A(c,0), 0), (char**)0, (int)A(c,2)));",
    "_strtoui64": "RAX(c, (uint64_t)xr_strtou64(xr_cstr(c, A(c,0), 0), (int)A(c,2)));",

    # ---- CRT misc --------------------------------------------------------
    "rand":  "RAX(c, (uint64_t)(uint32_t)rand());",
    "srand": "srand((unsigned)A(c,0));",
    "_errno": "RAX(c, c->mem_size - 64);",   # scratch slot at the end
    "_fdtest": "RAX(c, (uint64_t)xr_fdtest(F64(c,0)));",
    "_initterm": "xr_initterm(c, A(c,0), A(c,1)); RAX(c, 0);",
    "_initterm_e": "RAX(c, (uint64_t)(int64_t)xr_initterm_e(c, A(c,0), A(c,1)));",

    # ---- registry (see xr_reg_* above) -----------------------------------
    # RegOpenKeyW(hKey, lpSubKey, phkResult)
    "RegOpenKeyW": "RAX(c, xr_reg_open(c, A(c,0), A(c,1), A(c,2)));",
    # RegCloseKey(hKey)
    "RegCloseKey": "RAX(c, xr_reg_close(A(c,0)));",
    # RegQueryValueExW(hKey, lpValueName, reserved, lpType, lpData, lpcbData):
    # the 5th and 6th arguments live in the caller's shadow space.
    "RegQueryValueExW": ("RAX(c, xr_reg_query_value(c, A(c,0), A(c,1), A(c,3),"
                         " xr_rd(c, c->r[4] + 0x20ULL, 8),"
                         " xr_rd(c, c->r[4] + 0x28ULL, 8)));"),

    # ---- CRT startup (UCRT) ---------------------------------------------
    # Scratch globals live above the initial stack top, below the TEB.
    "_set_app_type": "RAX(c, 0);",
    "_set_fmode": "xr_wr(c, c->mem_size - 0x90ULL, (uint64_t)A(c,0), 4); RAX(c, 0);",
    "__p__commode": "RAX(c, c->mem_size - 0x98ULL);",
    "__p___argc": "xr_wr(c, c->mem_size - 0xa0ULL, 1, 4); RAX(c, c->mem_size - 0xa0ULL);",
    "__p___argv": "RAX(c, xr_argv_build(c));",
    "_configure_narrow_argv": "RAX(c, 0);",
    "_get_narrow_winmain_command_line": "RAX(c, xr_argv_build(c));",
    "_initialize_narrow_environment": "RAX(c, 0);",
    "__setusermatherr": "RAX(c, 0);",
    "_configthreadlocale": "RAX(c, 0);",
    "_initialize_onexit_table":
        "if (A(c,0)) { xr_wr(c, A(c,0), 0, 8); xr_wr(c, A(c,0) + 8, 0, 8); "
        "xr_wr(c, A(c,0) + 16, 0, 8); } RAX(c, 0);",
    "InitializeSListHead":
        "if (A(c,0)) { xr_wr(c, A(c,0), 0, 8); xr_wr(c, A(c,0) + 8, 0, 8); } "
        "RAX(c, 0);",
    "CreateEventW": "RAX(c, 0x100);",
    "CreateEventA": "RAX(c, 0x100);",
    "SetEvent": "RAX(c, 1);",
    "ResetEvent": "RAX(c, 1);",
    "WaitForSingleObject": "RAX(c, 0);",
    "CreateMutexW": "RAX(c, 0x104);",
    "ReleaseMutex": "RAX(c, 1);",
    "_crt_atexit": "RAX(c, 0);",
    "atexit": "RAX(c, 0);",
    "_register_onexit_function": "RAX(c, 0);",
    "_invalid_parameter_noinfo_noreturn": "xr_missing(c, 0);",
    "_invalid_parameter_noinfo": "RAX(c, 0);",

    # ---- kernel32: time, errors, sync ------------------------------------
    "QueryPerformanceCounter": "xr_wr(c, A(c,0), xr_now_ns(), 8); RAX(c, 1);",
    "QueryPerformanceFrequency": "xr_wr(c, A(c,0), 1000000000ULL, 8); RAX(c, 1);",
    "GetTickCount64": "RAX(c, xr_now_ns() / 1000000ULL);",
    "GetTickCount": "RAX(c, (xr_now_ns() / 1000000ULL) & 0xffffffffULL);",
    "GetLastError": "RAX(c, xr_last_error);",
    "SetLastError": "xr_last_error = (uint32_t)A(c,0); RAX(c, 0);",
    "OutputDebugStringA": "xr_log(xr_cstr(c, A(c,0), 0)); RAX(c, 0);",
    "CloseHandle": "RAX(c, 1);",
    "EnterCriticalSection": "RAX(c, 0);",
    "LeaveCriticalSection": "RAX(c, 0);",
    "InitializeCriticalSection": "RAX(c, 0);",
    "DeleteCriticalSection": "RAX(c, 0);",
    "AcquireSRWLockExclusive": "RAX(c, 0);",
    "ReleaseSRWLockExclusive": "RAX(c, 0);",
    # App lifecycle notifications: the guest registers a suspend/resume
    # callback. We never fire it (no suspend yet), so hand back a null
    # registration and success; Unregister accepts it.
    "RegisterAppStateChangeNotification":
        "if (A(c,2)) xr_wr(c, A(c,2), 0, 8); RAX(c, 0);",
    "UnregisterAppStateChangeNotification": "RAX(c, 0);",
    "RegisterAppConstrainedChangeNotification":
        "if (A(c,2)) xr_wr(c, A(c,2), 0, 8); RAX(c, 0);",
    "UnregisterAppConstrainedChangeNotification": "RAX(c, 0);",
    # WS2_32 ordinal-only imports (the guest links by ordinal).    # 115 = WSAStartup: hand back a 2.2 WSADATA and success. The guest only
    # checks the return value; nothing here opens a socket yet.
    "WS2_32.dll!#115":
        "if (A(c,1)) { xr_memset(c, A(c,1), 0, 408); "
        "xr_wr(c, A(c,1), 0x0202, 2); xr_wr(c, A(c,1) + 2, 0x0202, 2); } "
        "RAX(c, 0);",
    # 151 = __WSAFDIsSet: 0 = "fd not in set".
    "WS2_32.dll!#151": "RAX(c, 0);",
    # Optional modules (dbghelp, xgameruntime, ...). The guest checks the
    # handle for NULL and skips the optional feature, so report not-found.
    "LoadLibraryW": "xr_last_error = 126; RAX(c, 0);",
    "LoadLibraryA": "xr_last_error = 126; RAX(c, 0);",
    "LoadLibraryExA": "xr_last_error = 126; RAX(c, 0);",
    "LoadLibraryExW": "xr_last_error = 126; RAX(c, 0);",
    "TryEnterCriticalSection": "RAX(c, 1);",
    "Sleep": "xr_sleep_ms((unsigned)A(c,0)); RAX(c, 0);",
    "SwitchToThread": "RAX(c, 1);",
    "GetCurrentThreadId": "RAX(c, 1);",
    "GetCurrentProcessId": "RAX(c, 1);",
    # ---- guest virtual memory -------------------------------------------
    "VirtualAlloc": "RAX(c, xr_vm_alloc(c, A(c,0), A(c,1), (uint32_t)A(c,2), (uint32_t)A(c,3)));",
    "VirtualFree": "RAX(c, xr_vm_free(c, A(c,0), A(c,1), (uint32_t)A(c,2)));",
    "VirtualQueryEx": "RAX(c, xr_vm_query(c, A(c,1), A(c,2), A(c,3)));",
    # XMemVirtualAlloc is measured with the size in RDX and two flag words in
    # R8/R9 plus a fifth on the stack; the extra flag is logged, not acted on.
    "XMemVirtualAlloc": "RAX(c, xr_vm_alloc(c, A(c,0), A(c,1), (uint32_t)A(c,2), (uint32_t)A(c,3)));",
    "XMemAlloc": "RAX(c, xr_vm_alloc(c, 0, A(c,0), 0x3000u, 4u));",
    "XMemAllocDefault": "RAX(c, xr_vm_alloc(c, 0, A(c,0), 0x3000u, 4u));",
    "XMemFree": "RAX(c, xr_vm_free(c, A(c,0), 0, 0x8000u));",
    "XMemFreeDefault": "RAX(c, xr_vm_free(c, A(c,0), 0, 0x8000u));",
    # ---- Xbox D3D12 device bootstrap ------------------------------------
    "D3D12ConfigureVirtualMemoryX": "RAX(c, xr_d3d12_configure_vm(c));",
    "CreateFileW": "RAX(c, (uint64_t)-1LL);",   # fail closed, caller handles

    # ---- CRT / kernel32 startup ------------------------------------------
    "GetSystemTimeAsFileTime": "xr_wr(c, A(c,0), xr_filetime(), 8); RAX(c, 0);",
    "IsDebuggerPresent": "RAX(c, 0);",
    "GetStartupInfoW": "xr_memset(c, A(c,0), 0, 104); RAX(c, 0);",
    "GetStartupInfoA": "xr_memset(c, A(c,0), 0, 68); RAX(c, 0);",
    "GetModuleHandleW": "RAX(c, 0x140000000ULL);",
    "GetModuleHandleA": "RAX(c, 0x140000000ULL);",
    "GetModuleHandleExW": "RAX(c, 1);",
    "GetProcAddress": "RAX(c, 0);",
    "InitializeCriticalSectionEx": "RAX(c, 1);",
    "InitializeCriticalSectionAndSpinCount": "RAX(c, 1);",
    "EncodePointer": "RAX(c, A(c,0));",
    "DecodePointer": "RAX(c, A(c,0));",
    "UnhandledExceptionFilter": "RAX(c, 1);",
    "SetUnhandledExceptionFilter": "RAX(c, 0);",
    "TerminateProcess": "c->halt = 1; RAX(c, 0);",
    "ExitProcess": "c->halt = 1; RAX(c, 0);",
    "exit": "c->halt = 1; RAX(c, 0);",
    "_exit": "c->halt = 1; RAX(c, 0);",
    "_Exit": "c->halt = 1; RAX(c, 0);",
    "abort": "c->halt = 1; RAX(c, 0);",
    "GetCommandLineA": "RAX(c, c->mem_size - 256);",
    "GetCommandLineW": "RAX(c, c->mem_size - 256);",
    "GetEnvironmentStringsW": "RAX(c, 0);",
    "FreeEnvironmentStringsW": "RAX(c, 1);",
    "GetStdHandle": "RAX(c, (uint64_t)-1LL);",
    "GetFileType": "RAX(c, 0);",
    "WriteFile": "RAX(c, 1);",
    "ReadFile": "RAX(c, 0);",
    "FlushFileBuffers": "RAX(c, 1);",
    "SetHandleCount": "RAX(c, A(c,0));",
    "GetACP": "RAX(c, 1252);",
    "GetOEMCP": "RAX(c, 437);",
    "IsProcessorFeaturePresent": "RAX(c, 0);",
    "GetSystemInfo": "xr_memset(c, A(c,0), 0, 48); RAX(c, 0);",
    # The guest queries the required size first (Buffer == NULL, ReturnLength
    # on the stack), then allocates and asks again. Report 8 logical processors
    # as 8 RelationProcessorCore entries of 32 bytes. A halt stub here stopped
    # the harvest run right after the first hole (measured).
    "GetLogicalProcessorInformation": (
        "uint64_t buf = A(c,0), lenp = A(c,1);"
        "uint32_t bytes = 8u * 32u;"
        "uint32_t cap = lenp ? (uint32_t)xr_rd(c, lenp, 4) : 0;"
        "if (!buf || cap < bytes) {"
        "  if (lenp) xr_wr(c, lenp, bytes, 4);"
        "  RAX(c, 0); return; }"
        "for (uint32_t i = 0; i < 8u; i++) {"
        "  uint64_t p = buf + (uint64_t)i * 32u;"
        "  xr_wr(c, p, 1ULL << i, 8);"
        "  xr_wr(c, p + 8, 0, 4);"
        "  for (int k = 0; k < 20; k++) xr_wr(c, p + 12 + k, 0, 1);"
        "}"
        "RAX(c, 1);"
    ),
    # MEMORYSTATUSEX (64 bytes): report a phone-sized pool, not the host's.
    "GlobalMemoryStatusEx": (
        "uint64_t p = A(c,0); if (p) {"
        "xr_wr(c,p,64,4); xr_wr(c,p+4,50,4);"
        "xr_wr(c,p+8,0x200000000ULL,8); xr_wr(c,p+16,0x100000000ULL,8);"
        "xr_wr(c,p+24,0x200000000ULL,8); xr_wr(c,p+32,0x100000000ULL,8);"
        "xr_wr(c,p+40,0x40000000ULL,8); xr_wr(c,p+48,0x20000000ULL,8);"
        "xr_wr(c,p+56,0,8);} RAX(c, 1);"
    ),
    "GetVersionExW": "RAX(c, 0);",
    "GetVersion": "RAX(c, 0);",

    # ---- heap: bump allocator in the pad ---------------------------------
    "GetProcessHeap": "RAX(c, 0x140000000ULL);",
    "HeapCreate": "RAX(c, 0x140000000ULL);",
    "HeapAlloc": "RAX(c, xr_alloc(c, A(c,2)));",
    "HeapFree": "RAX(c, 1);",
    "HeapReAlloc": "RAX(c, xr_realloc(c, A(c,2), A(c,3)));",
    "malloc": "RAX(c, xr_alloc(c, A(c,0)));",
    "calloc": "RAX(c, xr_calloc(c, A(c,0), A(c,1)));",
    "free": "RAX(c, 0);",
    "realloc": "RAX(c, xr_realloc(c, A(c,0), A(c,1)));",
    # UCRT new-handler mode.  The guest's own _query_new_mode returns 0, so a
    # plain stored byte is enough to keep the setter/query pair consistent.
    "_set_new_mode": "RAX(c, (uint64_t)(int64_t)xr_set_new_mode((int)A(c,0)));",
    "_query_new_mode": "RAX(c, (uint64_t)(int64_t)xr_new_mode);",
}

# qsort needs the callback to run through the x86 dispatcher.
QSORT = r"""
static int xr_qcmp(cpu_t *c, uint64_t fn, const uint8_t *a, const uint8_t *b) {
    c->r[1] = (uint64_t)(a - c->mem);
    c->r[2] = (uint64_t)(b - c->mem);
    if (!xr_indirect(c, fn)) return 0;
    return (int)(int32_t)c->r[0];
}

static void xr_sift(cpu_t *c, uint64_t fn, uint8_t *base, size_t start,
                    size_t end, size_t sz, uint8_t *tmp) {
    size_t root = start;
    while (root * 2 + 1 <= end) {
        size_t child = root * 2 + 1;
        if (child + 1 <= end &&
            xr_qcmp(c, fn, base + child * sz, base + (child + 1) * sz) < 0)
            child++;
        if (xr_qcmp(c, fn, base + root * sz, base + child * sz) < 0) {
            xr_memcpy_raw(tmp, base + root * sz, sz);
            xr_memcpy_raw(base + root * sz, base + child * sz, sz);
            xr_memcpy_raw(base + child * sz, tmp, sz);
            root = child;
        } else {
            return;
        }
    }
}

static void xr_qsort_impl(cpu_t *c) {
    uint64_t a = A(c, 0);
    size_t n = (size_t)A(c, 1), sz = (size_t)A(c, 2);
    uint64_t fn = A(c, 3);
    uint8_t tmp[256];
    uint8_t *base;
    if (n < 2 || sz == 0) return;
    if (sz > sizeof(tmp)) { xr_missing(c, 0); return; }
    /* The element accessors are raw host pointers, so the array must be in
     * the arena.  A big-window array fails loudly instead of reading past
     * the host buffer. */
    if (a >= c->mem_size || n > (c->mem_size - a) / sz) {
        xr_trace("qsort: array outside arena");
        c->halt = 1;
        return;
    }
    base = c->mem + a;
    for (size_t start = (n - 2) / 2 + 1; start-- > 0;)
        xr_sift(c, fn, base, start, n - 1, sz, tmp);
    for (size_t end = n - 1; end > 0; end--) {
        xr_memcpy_raw(tmp, base, sz);
        xr_memcpy_raw(base, base + end * sz, sz);
        xr_memcpy_raw(base + end * sz, tmp, sz);
        xr_sift(c, fn, base, 0, end - 1, sz, tmp);
    }
}
"""

HELPERS = r"""
static void xr_memcpy_raw(void *d, const void *s, size_t n);
#if defined(__wasm__)
void xr_host_trace(const char *s);
#endif

static void xr_trace(const char *s) {
    /* A halting stub inside a guest loop can call this millions of times: the
     * guest never checks c->halt. Cap the log so a spin costs kilobytes, not
     * gigabytes. The watchdog in the harness still reports where it was. */
    static unsigned long n;
    if (n > 4096) return;
    if (n == 4096) {
        n = 4097;
#if defined(_WIN32)
        fprintf(stderr, "[imp] trace capped at 4096 lines\n");
#elif defined(__ANDROID__)
        __android_log_print(6 /* ANDROID_LOG_INFO */, "phase0",
                            "imp: trace capped at 4096 lines");
#endif
        return;
    }
    n++;
#if defined(_WIN32)
    fprintf(stderr, "[imp] %s\n", s);
#elif defined(__ANDROID__)
    __android_log_print(6 /* ANDROID_LOG_INFO */, "phase0", "imp: %s", s);
#elif defined(__wasm__)
    xr_host_trace(s);
#else
    (void)s;
#endif
}

/* ---- calling convention helpers --------------------------------------- */
static inline uint64_t A(cpu_t *c, int i) {
    static const uint8_t reg[4] = {1, 2, 8, 9};   /* rcx rdx r8 r9 */
    return c->r[reg[i]];
}
static inline void RAX(cpu_t *c, uint64_t v) { c->r[0] = v; }
static inline float F32(cpu_t *c, int i) {
    float f; xr_memcpy_raw(&f, c->v[i].b, 4); return f;
}
static inline double F64(cpu_t *c, int i) {
    double d; xr_memcpy_raw(&d, c->v[i].b, 8); return d;
}
static inline void R32(cpu_t *c, float f) { xr_memcpy_raw(c->v[0].b, &f, 4); }
static inline void R64(cpu_t *c, double d) { xr_memcpy_raw(c->v[0].b, &d, 8); }

static uint32_t xr_last_error;

/* ---- import discovery (accelerator) -----------------------------------
 * Without XR_IMPORT_DISCOVERY a missing import halts the guest, so finding
 * the next one costs a rebuild.  With it, the miss is logged once per
 * distinct slot (name, call site, arguments) and the guest continues with a
 * typed failure: 0/NULL plus ERROR_CALL_NOT_IMPLEMENTED (120).  One run then
 * yields every import the boot path actually touches, in order.
 * The return is a failure, never success: a caller that checks it takes its
 * error branch, and a caller that does not will fault on the NULL, which is
 * still visible in the log and in the fault fields. */
#define XR_IMP_MAX 512
static struct { uint32_t rva; uint32_t calls; } xr_imp_seen[XR_IMP_MAX];
static unsigned xr_imp_n;
static unsigned long xr_imp_total;
static int xr_imp_mode = -1;

static void xr_imp_log(const char *s) {
#if defined(_WIN32)
    fprintf(stderr, "%s\n", s);
#elif defined(__ANDROID__)
    __android_log_print(6, "phase0", "%s", s);
#elif defined(__wasm__)
    xr_host_trace(s);
#else
    (void)s;
#endif
}

static void xr_imp_missing(cpu_t *c, const char *name, uint32_t rva) {
    unsigned i;
    uint32_t calls = 0;
    if (xr_imp_mode < 0) {
#if defined(__wasm__)
        xr_imp_mode = 0;
#else
        const char *e = getenv("XR_IMPORT_DISCOVERY");
        xr_imp_mode = (e && e[0] == '1') ? 1 : 0;
#endif
        xr_imp_log(xr_imp_mode
            ? "[imp-disc] ON: missing imports return 0/NULL, last_error=120"
            : "[imp-disc] OFF: missing imports halt");
    }
    for (i = 0; i < xr_imp_n; i++) if (xr_imp_seen[i].rva == rva) break;
    if (i == xr_imp_n && xr_imp_n < XR_IMP_MAX) {
        xr_imp_seen[xr_imp_n].rva = rva;
        xr_imp_seen[xr_imp_n].calls = 0;
        xr_imp_n++;
    }
    if (i < xr_imp_n) calls = ++xr_imp_seen[i].calls;
    xr_imp_total++;
#if defined(_WIN32) || defined(__ANDROID__)
    if (calls && calls <= 3) {
        char line[320];
        snprintf(line, sizeof line,
                 "[imp-miss] %s rva=0x%x call=%lu rip=0x%llx "
                 "rcx=0x%llx rdx=0x%llx r8=0x%llx r9=0x%llx ops=%llu",
                 name, (unsigned)rva, (unsigned long)calls,
                 (unsigned long long)c->rip,
                 (unsigned long long)c->r[1], (unsigned long long)c->r[2],
                 (unsigned long long)c->r[8], (unsigned long long)c->r[9],
                 (unsigned long long)c->ops);
        xr_imp_log(line);
    }
#else
    (void)calls;
#endif
    if (!xr_imp_mode) { c->halt = 1; return; }
    c->r[0] = 0;
    xr_last_error = 120u;
}


/* ---- virtual registry -------------------------------------------------
 * Only three registry calls are imported (RegOpenKeyW, RegQueryValueExW,
 * RegCloseKey).  The image asks for HKLM\...\CurrentVersion\OEM\ConsoleMode
 * and nothing else was seen yet.  A clean machine answers "not found", and
 * the caller's not-found branch is a normal, supported branch, so that is the
 * answer we give.  Every probe is logged (bounded) so the next requirement is
 * measured instead of guessed. */
#define XR_REG_SUCCESS        0u
#define XR_REG_FILE_NOT_FOUND 2u
#define XR_REG_INVALID_HANDLE 6u

static void xr_reg_note(const char *call, const char *sub, uint64_t arg, int count)
{
#if defined(_WIN32) || defined(__ANDROID__)
    char line[192];
    int n, k = 0;
    const char *p = call;
    while (*p && k < 60) line[k++] = *p++;
    line[k++] = ' ';
    if (sub) {
        p = sub;
        while (*p && k < 150) line[k++] = *p++;
    }
    line[k++] = ' ';
    /* decimal of the interesting argument, small and dependency-free */
    {
        char tmp[24]; n = 0;
        if (arg == 0) tmp[n++] = '0';
        while (arg) { tmp[n++] = (char)('0' + (arg % 10u)); arg /= 10u; }
        while (n--) line[k++] = tmp[n];
    }
    line[k] = 0;
    if (count < 24) xr_trace(line);
#else
    (void)call; (void)sub; (void)arg; (void)count;
#endif
}

/* Decode a bounded guest UTF-16 string into a local buffer. */
static void xr_reg_wide(cpu_t *c, uint64_t addr, char *out, int cap)
{
    int i = 0;
    out[0] = 0;
    if (!addr) return;
    while (i + 1 < cap) {
        uint16_t w;
        if (addr + (uint64_t)i * 2u + 1u >= c->mem_size) break;
        w = (uint16_t)(c->mem[addr + (uint64_t)i * 2u] |
                       (c->mem[addr + (uint64_t)i * 2u + 1u] << 8));
        if (!w) break;
        out[i++] = (w < 0x80) ? (char)w : '?';
    }
    out[i] = 0;
}

static uint64_t xr_reg_open(cpu_t *c, uint64_t root, uint64_t sub, uint64_t out)
{
    static int calls;
    char name[100];
    xr_reg_wide(c, sub, name, (int)sizeof name);
    xr_reg_note("RegOpenKeyW", name, root, calls++);
    if (out && sub && c->mem[sub] == 0) {      /* empty subkey = the root */
        xr_wr(c, out, root, 8);
        return XR_REG_SUCCESS;
    }
    return XR_REG_FILE_NOT_FOUND;
}

static uint64_t xr_reg_close(uint64_t key)
{
    static int calls;
    xr_reg_note("RegCloseKey", (const char *)0, key, calls++);
    if ((key >> 32) == 0xffffffffu) return XR_REG_SUCCESS;      /* predefined */
    if (key >= 0x5000u && key < 0x5100u) return XR_REG_SUCCESS; /* minted here */
    return XR_REG_INVALID_HANDLE;
}

static uint64_t xr_reg_query_value(cpu_t *c, uint64_t key, uint64_t name_addr,
                                   uint64_t type_out, uint64_t data, uint64_t size_out)
{
    static int calls;
    char name[100];
    (void)type_out;
    xr_reg_wide(c, name_addr, name, (int)sizeof name);
    xr_reg_note("RegQueryValueExW", name, key, calls++);
    if (!size_out) return 87u;                 /* ERROR_INVALID_PARAMETER */
    if (data == 0) {                           /* size query on a missing value */
        xr_wr(c, size_out, 0, 4);
        return XR_REG_FILE_NOT_FOUND;
    }
    return XR_REG_FILE_NOT_FOUND;
}

/* ---- guest virtual memory ----------------------------------------------
 * Two tiers, because the guest asks for both small heap ranges and enormous
 * GPU reservations:
 *
 *  1. Arena ranges come from [XR_GMEM_BASE, XR_GMEM_END), inside the flat
 *     host buffer, so a returned pointer is directly host-addressable.
 *  2. Larger requests (24 GiB and 1.2 GiB were measured) do not fit there.
 *     They are placed in a sparse window [XR_BIG_BASE, XR_BIG_LIMIT) that is
 *     backed by 64 KiB blocks allocated only when a page is written.  Reads
 *     of untouched pages return zero, which is what Windows gives for
 *     committed demand-zero memory, and a 24 GiB reserve costs no RAM.
 *
 * A request that fits neither tier still returns NULL: failing loudly makes
 * the next requirement visible in the trace instead of silently corrupting
 * the image.  The window starts at the end of the arena (512 MiB) because the
 * measured fault address 0x489FDB98 sits at 1.2 GiB, inside a reservation
 * whose base the guest had computed; a 4 GiB base would not cover it.
 */
#define XR_GMEM_BASE   0x0D800000ULL
#define XR_GMEM_END    0x1F000000ULL
#define XR_GMEM_ALIGN  0x10000ULL
#define XR_VM_MAX      512

#define XR_BIG_BASE    0x20000000ULL
#define XR_BIG_LIMIT   0x4000000000ULL
#define XR_BIG_PAGE    0x10000ULL
#define XR_BIG_MAXBLK  8192
#define XR_BIG_HASHN   32768

#define XR_MEM_COMMIT   0x00001000u
#define XR_MEM_RESERVE  0x00002000u
#define XR_MEM_DECOMMIT 0x00004000u
#define XR_MEM_RELEASE  0x00008000u
#define XR_MEM_FREE     0x00010000u
#define XR_MEM_PRIVATE  0x00020000u

typedef struct {
    uint64_t base, size, committed;
    uint32_t protect;
    uint32_t id;        /* stable id of a sparse-window range, 0 in the arena */
} xr_vm_ent;

static xr_vm_ent xr_vm_used[XR_VM_MAX];
static int      xr_vm_nused;
static int      xr_vm_note_calls;

/* Sparse-window page table: key = (reservation id << 32) | page index. */
typedef struct {
    uint64_t key;
    uint32_t blk;
    uint8_t  state;     /* 0 empty, 1 used, 2 tombstone */
} xr_big_he;

static xr_big_he xr_big_hash[XR_BIG_HASHN];
static uint8_t  *xr_big_blk[XR_BIG_MAXBLK];
static uint32_t  xr_big_free[XR_BIG_MAXBLK];
static int       xr_big_nblk;       /* high-water block slots */
static int       xr_big_nfree;
static uint32_t  xr_big_next_id = 1;
static uint32_t  xr_big_gen = 1;    /* bumped on insert/erase */
static int       xr_big_cache_idx = -1;
static uint32_t  xr_big_cache_gen;

static void xr_memset(cpu_t *c, uint64_t d, int v, uint64_t n);

static int xr_put_dec(char *line, int k, uint64_t v)
{
    char t[24]; int n = 0;
    if (!v) t[n++] = '0';
    while (v) { t[n++] = (char)('0' + (int)(v % 10u)); v /= 10u; }
    while (n) line[k++] = t[--n];
    return k;
}

static int xr_put_hex(char *line, int k, uint64_t v, int digits)
{
    static const char hd[] = "0123456789abcdef";
    for (int i = digits - 1; i >= 0; i--) line[k++] = hd[(v >> (4 * i)) & 15u];
    return k;
}

static void xr_vm_line(const char *call, uint64_t a, uint64_t b, uint64_t rc)
{
#if defined(_WIN32) || defined(__ANDROID__)
    char line[160]; int k = 0;
    const char *p = call;
    while (*p && k < 28) line[k++] = *p++;
    line[k++] = ' '; k = xr_put_dec(line, k, a);
    line[k++] = ' '; k = xr_put_dec(line, k, b);
    line[k++] = '>'; k = xr_put_dec(line, k, rc);
    line[k] = 0;
    if (xr_vm_note_calls < 40) { xr_vm_note_calls++; xr_trace(line); }
#else
    (void)call; (void)a; (void)b; (void)rc;
#endif
}

static uint64_t xr_vm_align(uint64_t n)
{
    return (n + XR_GMEM_ALIGN - 1u) & ~(XR_GMEM_ALIGN - 1u);
}

static int xr_vm_index(uint64_t addr)
{
    for (int i = 0; i < xr_vm_nused; i++)
        if (addr >= xr_vm_used[i].base && addr < xr_vm_used[i].base + xr_vm_used[i].size)
            return i;
    return -1;
}

static void xr_vm_insert(xr_vm_ent e)
{
    int i = 0;
    while (i < xr_vm_nused && xr_vm_used[i].base < e.base) i++;
    for (int j = xr_vm_nused; j > i; j--) xr_vm_used[j] = xr_vm_used[j - 1];
    xr_vm_used[i] = e;
    xr_vm_nused++;
    xr_big_gen++;
}

static void xr_vm_erase(int i)
{
    for (int j = i; j + 1 < xr_vm_nused; j++) xr_vm_used[j] = xr_vm_used[j + 1];
    xr_vm_nused--;
    xr_big_gen++;
}

static uint64_t xr_vm_place(uint64_t addr, uint64_t size)
{
    uint64_t cursor = XR_GMEM_BASE;
    if (addr) {
        if (addr < XR_GMEM_BASE || addr + size > XR_GMEM_END) return 0;
        for (int i = 0; i < xr_vm_nused; i++) {
            if (xr_vm_used[i].id) continue;
            if (addr < xr_vm_used[i].base + xr_vm_used[i].size &&
                xr_vm_used[i].base < addr + size) return 0;
        }
        return addr;
    }
    for (int i = 0; i < xr_vm_nused; i++) {
        if (xr_vm_used[i].id) continue;
        if (xr_vm_used[i].base > cursor && xr_vm_used[i].base - cursor >= size)
            return cursor;
        if (xr_vm_used[i].base + xr_vm_used[i].size > cursor)
            cursor = xr_vm_used[i].base + xr_vm_used[i].size;
    }
    return (cursor + size <= XR_GMEM_END) ? cursor : 0;
}

/* ---- sparse window ------------------------------------------------------ */

static uint32_t xr_big_h(uint64_t key)
{
    return ((uint32_t)(key ^ (key >> 32)) * 2654435761u) & (XR_BIG_HASHN - 1);
}

static int xr_big_block_new(uint32_t *out)
{
    int slot;
    if (xr_big_nfree) slot = (int)xr_big_free[--xr_big_nfree];
    else if (xr_big_nblk < XR_BIG_MAXBLK) slot = xr_big_nblk++;
    else return 0;
    if (!xr_big_blk[slot]) {
        xr_big_blk[slot] = (uint8_t *)calloc(1, (size_t)XR_BIG_PAGE);
        if (!xr_big_blk[slot]) return 0;
    } else {
        for (uint64_t i = 0; i < XR_BIG_PAGE; i++) xr_big_blk[slot][i] = 0;
    }
    *out = (uint32_t)slot;
    return 1;
}

static uint8_t *xr_big_page(uint32_t id, uint64_t page, int create)
{
    uint64_t key = ((uint64_t)id << 32) | page;
    uint32_t h = xr_big_h(key);
    uint32_t tomb = 0xffffffffu;
    for (uint32_t i = 0; i < XR_BIG_HASHN; i++) {
        uint32_t at = (h + i) & (XR_BIG_HASHN - 1);
        xr_big_he *e = &xr_big_hash[at];
        if (e->state == 0) {
            if (!create) return 0;
            if (tomb != 0xffffffffu) e = &xr_big_hash[tomb];
            else tomb = at;
            break;
        }
        if (e->state == 1 && e->key == key) return xr_big_blk[e->blk];
        if (e->state == 2 && tomb == 0xffffffffu) tomb = at;
    }
    if (!create) return 0;
    {
        uint32_t blk;
        if (tomb == 0xffffffffu) return 0;
        if (!xr_big_block_new(&blk)) return 0;
        xr_big_hash[tomb].key = key;
        xr_big_hash[tomb].blk = blk;
        xr_big_hash[tomb].state = 1;
        return xr_big_blk[blk];
    }
}

static void xr_big_release(uint32_t id)
{
    for (uint32_t i = 0; i < XR_BIG_HASHN; i++) {
        xr_big_he *e = &xr_big_hash[i];
        if (e->state == 1 && (uint32_t)(e->key >> 32) == id) {
            uint32_t b = e->blk;
            if (xr_big_blk[b]) { free(xr_big_blk[b]); xr_big_blk[b] = 0; }
            if (xr_big_nfree < XR_BIG_MAXBLK) xr_big_free[xr_big_nfree++] = b;
            e->state = 2;
        }
    }
    xr_big_gen++;
}

static int xr_big_ent(uint64_t a)
{
    if (xr_big_cache_gen == xr_big_gen && xr_big_cache_idx >= 0) {
        xr_vm_ent *e = &xr_vm_used[xr_big_cache_idx];
        if (e->id && a >= e->base && a < e->base + e->size) return xr_big_cache_idx;
    }
    for (int i = 0; i < xr_vm_nused; i++) {
        xr_vm_ent *e = &xr_vm_used[i];
        if (e->id && a >= e->base && a < e->base + e->size) {
            xr_big_cache_idx = i;
            xr_big_cache_gen = xr_big_gen;
            return i;
        }
    }
    return -1;
}

static uint64_t xr_big_place(uint64_t addr, uint64_t size)
{
    uint64_t cursor = XR_BIG_BASE;
    if (!size || size > XR_BIG_LIMIT - XR_BIG_BASE) return 0;
    if (addr) {
        if (addr < XR_BIG_BASE || addr >= XR_BIG_LIMIT || size > XR_BIG_LIMIT - addr)
            return 0;
        for (int i = 0; i < xr_vm_nused; i++) {
            xr_vm_ent *e = &xr_vm_used[i];
            if (!e->id) continue;
            if (addr < e->base + e->size && e->base < addr + size) return 0;
        }
        return addr;
    }
    for (int i = 0; i < xr_vm_nused; i++) {
        xr_vm_ent *e = &xr_vm_used[i];
        if (!e->id) continue;
        if (e->base > cursor && e->base - cursor >= size) return cursor;
        if (e->base + e->size > cursor) cursor = e->base + e->size;
    }
    return (size <= XR_BIG_LIMIT - cursor) ? cursor : 0;
}

int xr_big_rd(cpu_t *c, uint64_t a, int n, uint64_t *out)
{
    int ei = xr_big_ent(a);
    uint32_t id;
    uint64_t base, off;
    uint64_t v = 0;
    (void)c;
    if (ei < 0) return 0;
    if ((uint64_t)n > xr_vm_used[ei].size - (a - xr_vm_used[ei].base)) return 0;
    id = xr_vm_used[ei].id;
    base = xr_vm_used[ei].base;
    for (int i = 0; i < n; i++) {
        uint8_t *p;
        off = a + (uint64_t)i - base;
        p = xr_big_page(id, off / XR_BIG_PAGE, 0);
        if (p) v |= (uint64_t)p[off % XR_BIG_PAGE] << (8 * i);
    }
    *out = v;
    return 1;
}

int xr_big_wr(cpu_t *c, uint64_t a, uint64_t v, int n)
{
    int ei = xr_big_ent(a);
    uint32_t id;
    uint64_t base, off;
    (void)c;
    if (ei < 0) return 0;
    if ((uint64_t)n > xr_vm_used[ei].size - (a - xr_vm_used[ei].base)) return 0;
    id = xr_vm_used[ei].id;
    base = xr_vm_used[ei].base;
    for (int i = 0; i < n; i++) {
        uint8_t *p;
        off = a + (uint64_t)i - base;
        p = xr_big_page(id, off / XR_BIG_PAGE, 1);
        if (!p) return 0;
        p[off % XR_BIG_PAGE] = (uint8_t)(v >> (8 * i));
    }
    return 1;
}

void xr_big_init(cpu_t *c)
{
    c->big_rd = xr_big_rd;
    c->big_wr = xr_big_wr;
}

static uint64_t xr_vm_free(cpu_t *c, uint64_t addr, uint64_t size, uint32_t type)
{
    int i = xr_vm_index(addr);
    (void)c;
    if (i < 0) { xr_vm_line("VirtualFree", addr, size, 0); return 0; }
    if (type & XR_MEM_RELEASE) {
        if (addr != xr_vm_used[i].base) { xr_vm_line("VirtualFree", addr, size, 0); return 0; }
        if (xr_vm_used[i].id) xr_big_release(xr_vm_used[i].id);
        xr_vm_erase(i);
        xr_vm_line("VirtualFree", addr, size, 1);
        return 1;
    }
    if (type & XR_MEM_DECOMMIT) {
        uint64_t off = addr - xr_vm_used[i].base;
        if (off < xr_vm_used[i].committed) xr_vm_used[i].committed = off;
        xr_vm_line("VirtualFree", addr, size, 1);
        return 1;
    }
    xr_vm_line("VirtualFree", addr, size, 0);
    return 0;
}

static uint64_t xr_vm_alloc(cpu_t *c, uint64_t addr, uint64_t size,
                            uint32_t type, uint32_t protect)
{
    uint64_t base;
    int i;

    if (type & XR_MEM_RELEASE) return xr_vm_free(c, addr, size, type);
    if (!size) { xr_vm_line("VirtualAlloc", addr, size, 0); return 0; }

    /* Commit (or recommit) of a range that is already reserved. */
    if (!(type & XR_MEM_RESERVE)) {
        i = xr_vm_index(addr);
        if (i >= 0 && (type & XR_MEM_COMMIT)) {
            xr_vm_ent *e = &xr_vm_used[i];
            uint64_t need = addr + size - e->base;
            if (need > e->size) need = e->size;
            if (need > e->committed) e->committed = need;
            if (protect) e->protect = protect;
            xr_vm_line("VirtualAlloc", addr, size, addr);
            return addr;
        }
        xr_vm_line("VirtualAlloc", addr, size, 0);
        return 0;
    }

    size = xr_vm_align(size);
    if (xr_vm_nused >= XR_VM_MAX) { xr_vm_line("VirtualAlloc", addr, size, 0); return 0; }
    if (addr >= XR_BIG_BASE) {
        base = xr_big_place(addr, size);
    } else if (addr) {
        base = xr_vm_place(addr, size);
    } else {
        base = xr_vm_place(0, size);
        if (!base) base = xr_big_place(0, size);
    }
    if (!base) { xr_vm_line("VirtualAlloc", addr, size, 0); return 0; }
    {
        xr_vm_ent e;
        e.base = base;
        e.size = size;
        e.committed = (type & XR_MEM_COMMIT) ? size : 0;
        e.protect = protect;
        e.id = (base >= XR_BIG_BASE) ? xr_big_next_id++ : 0;
        if (base >= XR_BIG_BASE && !e.id) e.id = xr_big_next_id++;
        xr_vm_insert(e);
    }
    /* Only arena commits are pre-zeroed.  A sparse commit can be 24 GiB and
     * the blocks are already zero when first touched, so writing zeros here
     * would allocate every page for nothing. */
    if ((type & XR_MEM_COMMIT) && base < XR_BIG_BASE) xr_memset(c, base, 0, size);
    xr_vm_line("VirtualAlloc", addr, size, base);
    return base;
}

static uint64_t xr_vm_query(cpu_t *c, uint64_t addr, uint64_t mbi, uint64_t len)
{
    int i;
    uint64_t base, region, state, protect;

    if (!mbi || len < 48) { xr_vm_line("VirtualQueryEx", addr, len, 0); return 0; }
    i = xr_vm_index(addr);
    if (i < 0) {
        uint64_t next, lim;
        if (addr < XR_GMEM_BASE) { xr_vm_line("VirtualQueryEx", addr, len, 0); return 0; }
        if (addr < XR_GMEM_END) lim = XR_GMEM_END;
        else if (addr < XR_BIG_BASE) lim = XR_BIG_BASE;
        else if (addr < XR_BIG_LIMIT) lim = XR_BIG_LIMIT;
        else { xr_vm_line("VirtualQueryEx", addr, len, 0); return 0; }
        next = lim;
        for (int j = 0; j < xr_vm_nused; j++)
            if (xr_vm_used[j].base > addr && xr_vm_used[j].base < next)
                next = xr_vm_used[j].base;
        base = addr; region = next - addr; state = XR_MEM_FREE; protect = 1u;
    } else {
        xr_vm_ent *e = &xr_vm_used[i];
        base = e->base;
        region = e->base + e->size - addr;
        state = (addr < e->base + e->committed) ? XR_MEM_COMMIT : XR_MEM_RESERVE;
        protect = e->protect ? e->protect : 4u;
    }
    xr_wr(c, mbi + 0, addr, 8);
    xr_wr(c, mbi + 8, base, 8);
    xr_wr(c, mbi + 16, protect, 4);
    xr_wr(c, mbi + 24, region, 8);
    xr_wr(c, mbi + 32, state, 4);
    xr_wr(c, mbi + 36, protect, 4);
    xr_wr(c, mbi + 40, state == XR_MEM_FREE ? 0u : XR_MEM_PRIVATE, 4);
    xr_vm_line("VirtualQueryEx", addr, region, 48);
    return 48;
}

/* The Xbox virtual-memory configuration entry point has no public signature.
 * The measured call passes a pointer in RCX (a descriptor that lives on the
 * caller stack).  We accept the configuration (S_OK) and dump the first 32
 * bytes once, so the next run tells us what the descriptor actually means. */
static uint64_t xr_d3d12_configure_vm(cpu_t *c)
{
    static int calls;
    uint64_t a = A(c, 0), b = A(c, 1), d = A(c, 2), e = A(c, 3);
    if (calls < 4) {
        char line[300]; int k = 0;
        const char *p = "D3D12ConfigureVirtualMemoryX";
        while (*p) line[k++] = *p++;
        line[k++] = ' '; k = xr_put_hex(line, k, a, 16);
        line[k++] = ' '; k = xr_put_hex(line, k, b, 16);
        line[k++] = ' '; k = xr_put_hex(line, k, d, 16);
        line[k++] = ' '; k = xr_put_hex(line, k, e, 16);
        if (a + 32u <= c->mem_size) {
            line[k++] = ' '; line[k++] = '[';
            for (int i = 0; i < 32; i++) {
                k = xr_put_hex(line, k, c->mem[a + (uint64_t)i], 2);
                if (i != 31) line[k++] = ' ';
            }
            line[k++] = ']';
        }
        line[k] = 0;
        xr_trace(line);
        calls++;
    }
    return 0;   /* S_OK: memory calls follow, so let the guest make them */
}

static uint64_t xr_now_ns(void) {
#if defined(__wasm__)
    static uint64_t t; t += 1000000ULL; return t;
#elif defined(_WIN32)
    LARGE_INTEGER f, c;
    QueryPerformanceFrequency(&f);
    QueryPerformanceCounter(&c);
    return (uint64_t)((double)c.QuadPart * 1e9 / (double)f.QuadPart);
#else
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
#endif
}

static void xr_sleep_ms(unsigned ms) {
#if defined(__wasm__)
    (void)ms;
#elif defined(_WIN32)
    Sleep(ms);
#else
    struct timespec ts;
    ts.tv_sec = ms / 1000u;
    ts.tv_nsec = (long)(ms % 1000u) * 1000000L;
    nanosleep(&ts, (struct timespec *)0);
#endif
}

static void xr_log(const char *s) {
#if defined(__ANDROID__)
    __android_log_print(6 /* ANDROID_LOG_INFO */, "phase0", "game: %s", s);
#else
    (void)s;
#endif
}

static void xr_memcpy_raw(void *d, const void *s, size_t n) {
    uint8_t *dd = (uint8_t *)d; const uint8_t *ss = (const uint8_t *)s;
    while (n--) *dd++ = *ss++;
}

/* The byte helpers below serve both tiers.  In-arena ranges keep the direct
 * host-pointer path; anything else goes through xr_rd/xr_wr one byte at a
 * time, which reaches the sparse window and still faults on a wild pointer. */
static int xr_in_arena(cpu_t *c, uint64_t a, uint64_t n) {
    return a < c->mem_size && n <= c->mem_size - a;
}
static uint8_t xr_byte(cpu_t *c, uint64_t a) {
    if (a < c->mem_size) return c->mem[a];
    return (uint8_t)xr_rd(c, a, 1);
}
static void xr_putb(cpu_t *c, uint64_t a, uint8_t v) {
    if (a < c->mem_size) c->mem[a] = v;
    else xr_wr(c, a, v, 1);
}
static void xr_memcpy(cpu_t *c, uint64_t d, uint64_t s, uint64_t n) {
    if (xr_in_arena(c, d, n) && xr_in_arena(c, s, n)) {
        xr_memcpy_raw(c->mem + d, c->mem + s, (size_t)n);
        return;
    }
    for (uint64_t i = 0; i < n; i++) xr_putb(c, d + i, xr_byte(c, s + i));
}
static void xr_memmove(cpu_t *c, uint64_t d, uint64_t s, uint64_t n) {
    if (xr_in_arena(c, d, n) && xr_in_arena(c, s, n)) {
        uint8_t *dd = c->mem + d; const uint8_t *ss = c->mem + s;
        if (dd < ss) { while (n--) *dd++ = *ss++; }
        else { dd += n; ss += n; while (n--) *--dd = *--ss; }
        return;
    }
    if (d <= s) { for (uint64_t i = 0; i < n; i++) xr_putb(c, d + i, xr_byte(c, s + i)); }
    else { for (uint64_t i = n; i-- > 0;) xr_putb(c, d + i, xr_byte(c, s + i)); }
}
static void xr_memset(cpu_t *c, uint64_t d, int v, uint64_t n) {
    if (xr_in_arena(c, d, n)) {
        uint8_t *p = c->mem + d; while (n--) *p++ = (uint8_t)v;
        return;
    }
    for (uint64_t i = 0; i < n; i++) xr_putb(c, d + i, (uint8_t)v);
}
static int xr_memcmp(cpu_t *c, uint64_t a, uint64_t b, uint64_t n) {
    if (xr_in_arena(c, a, n) && xr_in_arena(c, b, n)) {
        const uint8_t *p = c->mem + a, *q = c->mem + b;
        for (uint64_t i = 0; i < n; i++) if (p[i] != q[i]) return p[i] - q[i];
        return 0;
    }
    for (uint64_t i = 0; i < n; i++) {
        int x = xr_byte(c, a + i), y = xr_byte(c, b + i);
        if (x != y) return x - y;
    }
    return 0;
}
static size_t xr_strlen(cpu_t *c, uint64_t a) {
    size_t n = 0;
    if (a < c->mem_size) { while (a + n < c->mem_size && c->mem[a + n]) n++; return n; }
    while (n < 0x1000000u && xr_byte(c, a + n)) n++;
    return n;
}
static size_t xr_wcslen(cpu_t *c, uint64_t a) {
    size_t n = 0;
    while (n < 0x800000u && (xr_byte(c, a + n * 2) || xr_byte(c, a + n * 2 + 1))) n++;
    return n;
}
static int xr_strcmp(cpu_t *c, uint64_t a, uint64_t b, int ci) {
    size_t i = 0;
    for (;;) {
        int x = xr_byte(c, a + i), y = xr_byte(c, b + i);
        if (ci) { if (x >= 'A' && x <= 'Z') x += 32; if (y >= 'A' && y <= 'Z') y += 32; }
        if (x != y || !x) return x - y;
        i++;
    }
}
static int xr_strncmp(cpu_t *c, uint64_t a, uint64_t b, uint64_t n, int ci) {
    for (uint64_t i = 0; i < n; i++) {
        int x = xr_byte(c, a + i), y = xr_byte(c, b + i);
        if (ci) { if (x >= 'A' && x <= 'Z') x += 32; if (y >= 'A' && y <= 'Z') y += 32; }
        if (x != y || !x) return x - y;
    }
    return 0;
}
static void xr_strcpy(cpu_t *c, uint64_t d, uint64_t s) {
    uint64_t i = 0; uint8_t v;
    do { v = xr_byte(c, s + i); xr_putb(c, d + i, v); } while (v && ++i);
}
static void xr_strncpy(cpu_t *c, uint64_t d, uint64_t s, uint64_t n) {
    uint64_t i = 0;
    for (; i < n && xr_byte(c, s + i); i++) xr_putb(c, d + i, xr_byte(c, s + i));
    for (; i < n; i++) xr_putb(c, d + i, 0);
}
static char *xr_cstr(cpu_t *c, uint64_t a, int wide) {
    (void)wide;
    if (a < c->mem_size) return (char *)(c->mem + a);   /* image memory is host-addressable */
    xr_trace("cstr: string outside arena");
    return (char *)"";
}
static uint64_t xr_strtou64(const char *s, int base) {
    uint64_t v = 0; int neg = 0;
    while (*s == ' ' || *s == '\t') s++;
    if (*s == '-') { neg = 1; s++; } else if (*s == '+') s++;
    if (base == 0) base = (s[0] == '0' && (s[1] == 'x' || s[1] == 'X')) ? 16 : 10;
    if (base == 16 && s[0] == '0' && (s[1] == 'x' || s[1] == 'X')) s += 2;
    for (;; s++) {
        int d = (*s >= '0' && *s <= '9') ? *s - '0'
              : (*s >= 'a' && *s <= 'f') ? *s - 'a' + 10
              : (*s >= 'A' && *s <= 'F') ? *s - 'A' + 10 : -1;
        if (d < 0 || d >= base) break;
        v = v * (uint64_t)base + (uint64_t)d;
    }
    return neg ? (uint64_t)(-(int64_t)v) : v;
}
static int xr_fdtest(double d) {
    uint64_t b; xr_memcpy_raw(&b, &d, 8);
    if (((b >> 52) & 0x7ff) == 0x7ff) return (b & 0xfffffffffffffULL) ? 2 : 1;
    return 0;
}

static uint64_t xr_heap_ptr;

/* UCRT new-handler mode: the setter returns the previous value. */
static int xr_new_mode;
static int xr_set_new_mode(int v) {
    int old = xr_new_mode;
    xr_new_mode = v;
    return old;
}

/* Every block carries its rounded size in the 16 bytes before the pointer,
 * so realloc can copy the right prefix.  The header keeps 16-byte alignment. */
static uint64_t xr_alloc(cpu_t *c, uint64_t n) {
    if (!xr_heap_ptr) xr_heap_ptr = c->mem_size - 0x800000ULL;
    n = (n + 15ULL) & ~15ULL;
    if (xr_heap_ptr + n + 16ULL > c->mem_size - 0x2000ULL) { c->halt = 1; return 0; }
    uint64_t p = xr_heap_ptr + 16ULL;
    xr_heap_ptr += n + 16ULL;
    xr_wr(c, p - 16ULL, n, 8);
    xr_memset(c, p, 0, n);
    return p;
}

static uint64_t xr_calloc(cpu_t *c, uint64_t n, uint64_t sz) {
    return xr_alloc(c, n * sz);
}

static uint64_t xr_realloc(cpu_t *c, uint64_t p, uint64_t n) {
    if (!p) return xr_alloc(c, n);
    if (!n) return 0;
    uint64_t old = xr_rd(c, p - 16ULL, 8);
    uint64_t q = xr_alloc(c, n);
    if (!q) return 0;
    xr_memcpy(c, q, p, old < n ? old : n);
    return q;
}

static uint64_t xr_filetime(void) {
    /* 100 ns ticks since 1601-01-01 */
    return xr_now_ns() / 100ULL + 116444736000000000ULL;
}

/* CRT initializer tables: __xi_a..__xi_z / __xc_a..__xc_z. Entries are
 * function RVAs; each initializer is called with no arguments. */
static int xr_initterm_e(cpu_t *c, uint64_t begin, uint64_t end) {
    uint64_t p = begin;
    while (p + 8 <= end && p + 8 <= c->mem_size) {
        uint64_t fn = xr_rd(c, p, 8);
        p += 8;
        if (!fn) continue;
        c->r[4] -= 8;
        xr_wr(c, c->r[4], 0, 8);
        if (!xr_indirect(c, fn)) return 1;
        c->r[4] += 8;
        if (c->halt) return 1;
        if ((int)c->r[0] != 0) return (int)c->r[0];
    }
    return 0;
}

static void xr_initterm(cpu_t *c, uint64_t begin, uint64_t end) {
    (void)xr_initterm_e(c, begin, end);
}

/* argv for __p___argc/__p___argv. Done before main, so it must not touch the
 * synthetic heap: it uses the scratch block above the initial stack frame. */
static uint64_t xr_argv_build(cpu_t *c) {
    static const char name[] = "game.exe";
    uint64_t slot = c->mem_size - 0xb0ULL;
    uint64_t str  = c->mem_size - 0x300ULL;
    unsigned i;
    for (i = 0; i < sizeof(name); i++) c->mem[str + i] = (uint8_t)name[i];
    xr_wr(c, slot, str, 8);
    xr_wr(c, slot + 8, 0, 8);
    return slot;
}
"""


def cname(rva):
    return "imp_%x" % rva


def sanitize(s):
    return re.sub(r"[^A-Za-z0-9_]", "_", s)[:70]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("imports_json")
    ap.add_argument("-o", "--out", default="build/imports")
    args = ap.parse_args()

    data = json.load(open(args.imports_json, encoding="utf-8"))
    imps = sorted(data["imports"], key=lambda x: x["iat_rva"])

    # Slots implemented by imports_extra.c (Claude's shim pack). Those bodies
    # live in their own TU under imx_<rva>; the generated imp_<rva> here is a
    # one-line delegate, so the extra pack stays byte-identical to its delivery.
    deleg = set()
    # Delegates whose first arguments match another implemented slot: reuse it.
    alias = {0x6793ac8: 0x6793ee8}   # CreateSemaphoreExW -> CreateSemaphoreW
    dpath = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "imports_extra_slots.txt")
    if os.path.exists(dpath):
        with open(dpath, encoding="utf-8") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if line:
                    deleg.add(int(line, 16))

    outdir = os.path.dirname(os.path.abspath(args.out))
    os.makedirs(outdir, exist_ok=True)
    base = args.out

    def emit(path, text):
        """Write atomically: a reader (clang) never sees a half-written file,
        and a transient write lock on the destination cannot corrupt it.

        Skip the write when the bytes are already identical: rewriting the
        header only to change its mtime marks the 105 MB TU stale and costs
        ~65 s per regeneration for nothing."""
        try:
            with open(path, "rb") as f:
                if f.read() == text.encode("utf-8"):
                    return
        except OSError:
            pass
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        for attempt in range(20):
            try:
                os.replace(tmp, path)
                return
            except OSError:
                time.sleep(0.05)
        os.replace(tmp, path)

    h = ["/* generated by tools/gen_imports.py - do not edit */\n",
         "#pragma once\n#include \"runtime.h\"\n\n"]
    for im in imps:
        h.append("void %s(cpu_t *c);  /* %s!%s */\n" %
                 (cname(im["iat_rva"]), im["dll"], im["name"] or "#%d" % im["ordinal"]))
        if im["iat_rva"] in deleg:
            h.append("void imx_%x(cpu_t *c);  /* imports_extra.c */\n" % im["iat_rva"])
    h.append("\n")
    emit(base + ".h", "".join(h))

    implemented = 0
    delegated = 0
    c = ["/* generated by tools/gen_imports.py - do not edit */\n",
         "#include \"imports.h\"\n",
         "#include <stddef.h>\n",
         "#include <math.h>\n#include <stdlib.h>\n",
         "#if !defined(__wasm__)\n#include <time.h>\n#endif\n",
         "#if !defined(__wasm__)\n#include <stdio.h>\n#endif\n",
          "#if defined(_WIN32)\n#include <windows.h>\n#endif\n",
         "#if defined(__ANDROID__)\n#include <android/log.h>\n#endif\n",
         HELPERS, QSORT, "\n"]
    for im in imps:
        name = im["name"] or ""
        body = IMPL.get(name)
        if body is None and im["ordinal"] is not None:
            body = IMPL.get("%s!#%d" % (im["dll"], im["ordinal"]))
        c.append("/* %s!%s */\n" % (im["dll"], name or "#%d" % im["ordinal"]))
        c.append("void %s(cpu_t *c) {\n" % cname(im["iat_rva"]))
        tgt = alias.get(im["iat_rva"], im["iat_rva"])
        if im["iat_rva"] in deleg or im["iat_rva"] in alias:
            c.append("    imx_%x(c);\n" % tgt)
            delegated += 1
        elif name == "qsort":
            c.append("    xr_qsort_impl(c);\n")
            implemented += 1
        elif body:
            c.append("    " + body + "\n")
            implemented += 1
        else:
            c.append('    xr_imp_missing(c, "%s!%s", 0x%x);\n'
                     % (im["dll"], name or "#%d" % im["ordinal"], im["iat_rva"]))
        c.append("}\n\n")
    emit(base + ".c", "".join(c))

    print("wrote %s.h / %s.c: %d slots, %d implemented, %d delegated, %d traced as missing"
          % (base, base, len(imps), implemented, delegated,
             len(imps) - implemented - delegated))


if __name__ == "__main__":
    sys.exit(main())
