/* harness_android.c - run the recompiled image natively on ARM64.
 *
 * Two entry points share the same arena:
 *   main(argc, argv)                        standalone executable (adb shell)
 *   xr_android_run(dir, entry)              JNI/loader entry for the APK
 *
 * Addresses inside the guest are image-relative (RVA), so the arena starts at
 * RVA 0 and the flattened PE image is copied to offset 0. Everything above
 * SizeOfImage is free for the synthetic TEB, thread stack and native heap.
 */
#include "runtime.h"
#include "proxy.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if defined(_WIN32)
#include <windows.h>
#else
#include <pthread.h>
#include <unistd.h>
#endif

#if defined(__ANDROID__)
#include <android/log.h>
#define XR_LOG(...) __android_log_print(6 /* INFO */, "gamecore", __VA_ARGS__)
#else
#define XR_LOG(...) do { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } while (0)
#endif

static void xr_gpu_law_log(const char *line)
{
    XR_LOG("%s", line ? line : "gpu-law: (null)");
}

/* 512 MiB: the image is 192 MiB and the guest needs stack + synthetic heap.
 * The arena is .bss, so pages are only committed when the guest touches them. */
#define MEM_SIZE (512u * 1024u * 1024u)
#define TEB_OFFSET 0x100000u

/* The recompiled image is 201,773,056 bytes (0xC06D000) and must stay below
 * the synthetic heap and TEB regions. */
#define XR_IMAGE_MAX 0x0C070000u

static uint8_t g_mem[MEM_SIZE] __attribute__((aligned(4096)));
static cpu_t   g_cpu;
static uint32_t g_entry = 0x56a1ec8u;
static int      g_loaded;

/* runtime.h declares these; the harness owns the storage. */
xr_native_fn xr_native_slots[XR_NATIVE_MAX];
uint64_t     xr_synth_next = XR_SYNTH_BASE;

void xr_host_trace(const char *s) {
    XR_LOG("imp: %s", s ? s : "");
}

/* ---- CFG guard ---------------------------------------------------------
 *
 * The linker's Control Flow Guard thunk lives at 0x56a2090 (`jmp rax`) and the
 * IAT slot [0x678f658] points at it. `_initterm` calls every C++ initializer
 * through that slot, so the guest executes `call [0x678f658]` with rax holding
 * the initializer address. The stub itself is not in the translated closure,
 * so dispatch through it must be handled natively: jump to rax.
 */
#define XR_GUARD_IAT_RVA 0x678f658u

static void xr_guard_dispatch(cpu_t *c) {
    if (c->r[0]) {
        xr_indirect(c, c->r[0]);
    } else {
        /* Nothing to jump to: report the caller chain instead of looping. */
        c->rip = 0;
        c->halt = 1;
    }
}

/* Every import slot is rewritten to a native slot by iat_table.c.  The image
 * carries two parallel tables (the IAT and an alias copy); a call through the
 * copy used to read the raw hint/name RVA and jump into .rdata. */
extern unsigned xr_iat_patch(cpu_t *c);
extern void xr_big_init(cpu_t *c);
extern void xe_set_htrace(void (*fn)(const char *));

/* Native-slot table is per run; slot 0 is the CFG guard. */
static void xr_setup_natives(void) {
    xr_synth_next = XR_SYNTH_BASE;
    uint64_t s = xr_native_bind(0, xr_guard_dispatch);
    xr_wr(&g_cpu, XR_GUARD_IAT_RVA, s, 8);
    XR_LOG("guard dispatch: [0x%x] = 0x%llx", XR_GUARD_IAT_RVA,
           (unsigned long long)s);
}

/* ---- image and TEB ----------------------------------------------------- */

static int xr_read_file(const char *path, uint8_t *dst, size_t max, size_t *out) {
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return 0; }
    long n = ftell(f);
    if (n < 0 || (size_t)n > max) { fclose(f); return 0; }
    rewind(f);
    size_t got = fread(dst, 1, (size_t)n, f);
    fclose(f);
    if (got != (size_t)n) return 0;
    *out = got;
    return 1;
}

static int xr_load_image(const char *path) {
    size_t n = 0;
    memset(g_mem, 0, 4096);
    if (!xr_read_file(path, g_mem, XR_IMAGE_MAX, &n)) return 0;
    g_loaded = 1;
    XR_LOG("image %s: %zu bytes (0x%zx)", path, n, n);
    return 1;
}

/* Synthetic TEB laid out exactly like tools/recomp/run_harness.js.
 *
 * Writes go straight to g_mem: this runs before xr_run() initialises
 * g_cpu.mem, so xr_wr() would reject every store (mem == NULL, size == 0)
 * and the TEB would stay zero -- measured: [teb+0x58] == 0 made the guest
 * read image[0x13a8] as its allocator object and die on 0x10900. */
static void xr_poke64(uint64_t off, uint64_t v) { memcpy(g_mem + off, &v, 8); }

static int xr_setup_teb(const char *tls_path, uint32_t tls_index_rva) {
    uint64_t teb = (uint64_t)MEM_SIZE - TEB_OFFSET;
    uint64_t tls_array = teb + 0x800;
    uint64_t tls_block = teb + 0x8000;

    xr_poke64(teb + 0x30, teb);                     /* Self */
    xr_poke64(teb + 0x08, (uint64_t)MEM_SIZE - 0x1010); /* StackBase */
    xr_poke64(teb + 0x10, teb - 0x40000);           /* StackLimit */
    xr_poke64(teb + 0x40, 1);                       /* UniqueProcess */
    xr_poke64(teb + 0x48, 1);                       /* UniqueThread */
    xr_poke64(teb + 0x58, tls_array);               /* TLS pointer */
    xr_poke64(tls_array, tls_block);                /* module 0 block */

    size_t n = 0;
    if (tls_path && xr_read_file(tls_path, g_mem + tls_block, 0x8000, &n)) {
        XR_LOG("tls %s: %zu bytes at 0x%llx", tls_path, n,
               (unsigned long long)tls_block);
    } else {
        XR_LOG("tls template not loaded (continuing with zero block)");
    }
    if (tls_index_rva) {
        uint32_t zero = 0;
        memcpy(g_mem + tls_index_rva, &zero, 4);
    }
    return 1;
}

/* ---- execution --------------------------------------------------------- */

/* ---- watchdog ----------------------------------------------------------
 *
 * Translated code never checks c->halt: a stub that halts inside a guest loop
 * spins until the process is killed (measured: 747 s of CPU and 2.2 GB of
 * log). The watchdog turns that into a bounded failure: after XR_WATCHDOG_SEC
 * seconds (default 20) it dumps the same state as a normal halt and exits 5.
 */
static void xr_dump(void);
static volatile int g_run_active;
static volatile int g_watchdog_seconds = 20;

static void xr_watchdog_body(void) {
    int ticks = g_watchdog_seconds * 10;
    for (int i = 0; i < ticks; i++) {
        if (!g_run_active) return;
#if defined(_WIN32)
        Sleep(100);
#else
        usleep(100000);
#endif
    }
    if (!g_run_active) return;
    XR_LOG("watchdog: guest still running after %d s", g_watchdog_seconds);
    xr_dump();
    fflush(NULL);
    exit(5);
}

#if defined(_WIN32)
static DWORD WINAPI xr_watchdog_thread(LPVOID p) {
    (void)p;
    xr_watchdog_body();
    return 0;
}
#else
static void *xr_watchdog_thread(void *p) {
    (void)p;
    xr_watchdog_body();
    return NULL;
}
#endif

static void xr_watchdog_start(void) {
    const char *e = getenv("XR_WATCHDOG_SEC");
    if (e) {
        int v = atoi(e);
        if (v > 0) g_watchdog_seconds = v;
    }
    g_run_active = 1;
#if defined(_WIN32)
    HANDLE h = CreateThread(NULL, 0, xr_watchdog_thread, NULL, 0, NULL);
    if (h) CloseHandle(h);
#else
    pthread_t t;
    if (pthread_create(&t, NULL, xr_watchdog_thread, NULL) == 0)
        pthread_detach(t);
#endif
}

static int xr_run(uint32_t entry) {
    memset(&g_cpu, 0, sizeof(g_cpu));
    g_cpu.mem = g_mem;
    g_cpu.mem_size = MEM_SIZE;
    g_cpu.teb = (uint64_t)MEM_SIZE - TEB_OFFSET;
    g_cpu.r[4] = (uint64_t)MEM_SIZE - 0x1010;
    g_cpu.rip = entry;
    g_cpu.halt = 0;
    g_cpu.fault = 0;
    g_cpu.shadow_n = 0;
    g_cpu.iring_n = 0;
    g_cpu.halt_target = 0;
    /* Harvest and the function-granularity watchdog are opt-in so a normal
     * run keeps the old halt-on-first-miss semantics. */
    {
        const char *ht = getenv("XR_HARVEST_TOTAL");
        uint32_t max_total = ht ? (uint32_t)strtoul(ht, NULL, 0) : 0;
        const char *hc = getenv("XR_HARVEST_CONSEC");
        uint32_t max_consec = hc ? (uint32_t)strtoul(hc, NULL, 0) : 64;
        xr_harvest_init(&g_cpu.harvest, g_cpu.harvest_slots, XR_HARVEST_SLOTS,
                        max_total);
        g_cpu.harvest.max_consecutive = max_consec;
        g_cpu.harvest_mode = getenv("XR_HARVEST") ? 1 : 0;
    }
    {
        const char *wb = getenv("XR_WD_BUDGET");
        const char *wr = getenv("XR_WD_REPEAT");
        if (wb || wr) {
            uint32_t budget = wb ? (uint32_t)strtoul(wb, NULL, 0) : 0;
            uint32_t repeat = wr ? (uint32_t)strtoul(wr, NULL, 0) : 512;
            const char *ws = getenv("XR_WD_WINDOW");
            uint32_t window = ws ? (uint32_t)strtoul(ws, NULL, 0) : XR_WD_RING;
            xr_watchdog_init(&g_cpu.wd, g_cpu.wd_ring, XR_WD_RING, budget,
                             window, 256, repeat, 4);
            g_cpu.wd_on = 1;
        }
    }
    xr_setup_natives();
    {
        unsigned nb = xr_iat_patch(&g_cpu);
        XR_LOG("iat: %u imports bound to native slots", nb);
    }
    gpu_law_set_log(xr_gpu_law_log);
    px_init(&g_cpu);
    xr_big_init(&g_cpu);
    xe_set_htrace(xr_host_trace);
    xr_watchdog_start();
    int ok = xr_indirect(&g_cpu, entry);
    g_run_active = 0;
    if (!ok) return 3;
    return g_cpu.fault ? 4 : 0;
}

static void xr_harvest_dump(void) {
    const char *out = getenv("XR_HARVEST_OUT");
    uint32_t n = g_cpu.harvest.count;
    XR_LOG("harvest: count=%u total=%u overflow=%u stop=%u mode=%u stopped=%u",
           n, g_cpu.harvest.total, g_cpu.harvest.overflow,
           g_cpu.harvest.stop, (unsigned)g_cpu.harvest_mode,
           (unsigned)g_cpu.harvest_stopped);
    if (g_cpu.wd_on)
        XR_LOG("wd: ticks=%u reason=%u hot=0x%x hot_count=%u distinct=%u stopped=%u",
               g_cpu.wd.ticks, g_cpu.wd.reason, g_cpu.wd.hot_rip,
               g_cpu.wd.hot_count, g_cpu.wd.distinct, (unsigned)g_cpu.wd_stopped);
    if (!out || !n) return;
    {
        uint32_t need = 16u + 16u * n;
        uint8_t *buf = (uint8_t *)malloc(need);
        if (!buf) return;
        uint32_t got = xr_harvest_write(&g_cpu.harvest, buf, need);
        if (got) {
            FILE *f = fopen(out, "wb");
            if (f) {
                fwrite(buf, 1, got, f);
                fclose(f);
                XR_LOG("harvest: wrote %u B to %s", got, out);
            }
        }
        free(buf);
    }
}

static void xr_dump(void) {
    uint64_t teb = (uint64_t)MEM_SIZE - TEB_OFFSET;
    xr_harvest_dump();
    XR_LOG("rc halt=%u fault=%u rip=0x%llx target=0x%llx rax=0x%llx rsp=0x%llx",
           g_cpu.halt, g_cpu.fault,
           (unsigned long long)g_cpu.rip, (unsigned long long)g_cpu.halt_target,
           (unsigned long long)g_cpu.r[0], (unsigned long long)g_cpu.r[4]);
    XR_LOG("rsi=0x%llx rdi=0x%llx rbx=0x%llx rbp=0x%llx",
           (unsigned long long)g_cpu.r[6], (unsigned long long)g_cpu.r[7],
           (unsigned long long)g_cpu.r[3], (unsigned long long)g_cpu.r[5]);
    /* Throughput metric: memory accesses emulated so far (see cpu_t.ops). */
    XR_LOG("ops=%llu", (unsigned long long)g_cpu.ops);
    if (g_cpu.fault) {
        XR_LOG("fault_addr=0x%llx len=%llu fault_rip=0x%llx ret=0x%llx/0x%llx",
               (unsigned long long)g_cpu.fault_addr,
               (unsigned long long)g_cpu.fault_len,
               (unsigned long long)g_cpu.fault_rip,
               (unsigned long long)g_cpu.fault_ret0,
               (unsigned long long)g_cpu.fault_ret1);
#if defined(_WIN32)
        /* Native return addresses carry ASLR; resolve them against the module
         * base so nm -n on gamecore.exe can name the translated function. */
        {
            uint64_t mb = (uint64_t)(uintptr_t)GetModuleHandleW(NULL);
            XR_LOG("fault_off=0x%llx/0x%llx base=0x%llx",
                   (unsigned long long)(g_cpu.fault_ret0 - mb),
                   (unsigned long long)(g_cpu.fault_ret1 - mb),
                   (unsigned long long)mb);
        }
#endif
    }

    /* Bytes around the failing target, so the resolver path is visible. */
    if (g_cpu.halt_target + 32 <= MEM_SIZE) {
        char hex[3 * 16 + 1];
        const uint8_t *p = g_mem + g_cpu.halt_target;
        for (int i = 0; i < 16; i++) snprintf(hex + 3 * i, 4, "%02x ", p[i]);
        XR_LOG("bytes @target: %s", hex);
    }

    /* Full guest register file at the fault: the object pointer of a bad
     * virtual call is usually still live in rcx or rdx. */
    XR_LOG("regs: rax=%llx rcx=%llx rdx=%llx rbx=%llx rsp=%llx rbp=%llx rsi=%llx rdi=%llx",
           (unsigned long long)g_cpu.r[0], (unsigned long long)g_cpu.r[1],
           (unsigned long long)g_cpu.r[2], (unsigned long long)g_cpu.r[3],
           (unsigned long long)g_cpu.r[4], (unsigned long long)g_cpu.r[5],
           (unsigned long long)g_cpu.r[6], (unsigned long long)g_cpu.r[7]);
    XR_LOG("regs: r8=%llx r9=%llx r10=%llx r11=%llx r12=%llx r13=%llx r14=%llx r15=%llx",
           (unsigned long long)g_cpu.r[8], (unsigned long long)g_cpu.r[9],
           (unsigned long long)g_cpu.r[10], (unsigned long long)g_cpu.r[11],
           (unsigned long long)g_cpu.r[12], (unsigned long long)g_cpu.r[13],
           (unsigned long long)g_cpu.r[14], (unsigned long long)g_cpu.r[15]);

    /* Aliasing probe: 0x71b62b8 holds B3 (new(0x10), the std::_Tree object)
     * and r14 points at the wstring key, whose data buffer is E (new(0x30)).
     * If B3 == E the guest allocator handed out overlapping live blocks. */
    {
        uint64_t b3 = 0, d = 0, ws = g_cpu.r[14], wdata = 0, wsize = 0, wcap = 0;
        if (0x71b62b8u + 8u <= MEM_SIZE) memcpy(&b3, g_mem + 0x71b62b8u, 8);
        if (b3 && b3 + 8u <= MEM_SIZE) memcpy(&d, g_mem + b3, 8);
        if (ws && ws + 0x20u <= MEM_SIZE) {
            memcpy(&wdata, g_mem + ws, 8);
            memcpy(&wsize, g_mem + ws + 0x10, 8);
            memcpy(&wcap,  g_mem + ws + 0x18, 8);
        }
        XR_LOG("tree: [0x71b62b8]=0x%llx [B3]=0x%llx wstr=0x%llx data=0x%llx size=0x%llx cap=0x%llx",
               (unsigned long long)b3, (unsigned long long)d,
               (unsigned long long)ws, (unsigned long long)wdata,
               (unsigned long long)wsize, (unsigned long long)wcap);
    }

    /* Boot lock diagnostics: 0x71be5d8 is the allocator singleton lock that
     * f_4b40 cannot acquire at the first WaitForSingleObject. Print the lock
     * word, the cached TID and the TLS allocator object. */
    {
        uint64_t tls = 0, tls0 = 0, lockw = 0, alloc = 0, vtoff = 0;
        uint32_t tid = 0;
        if (teb + 0x60 <= MEM_SIZE) memcpy(&tls, g_mem + teb + 0x58, 8);
        if (tls && tls + 8 <= MEM_SIZE) memcpy(&tls0, g_mem + tls, 8);
        if (tls0 && tls0 + 0x1458 <= MEM_SIZE) {
            memcpy(&tid, g_mem + tls0 + 0x1454, 4);
            memcpy(&alloc, g_mem + tls0 + 0x13a8, 8);
        }
        if (0x71be5d8u + 0x20u <= MEM_SIZE) {
            memcpy(&lockw, g_mem + 0x71be5d8u, 8);
            memcpy(&vtoff, g_mem + 0x71be5d8u + 8, 8);
        }
        XR_LOG("boot: tls=0x%llx tls0=0x%llx tid=0x%x alloc=0x%llx",
               (unsigned long long)tls, (unsigned long long)tls0,
               (unsigned)tid, (unsigned long long)alloc);
        XR_LOG("boot: lock71be5d8=0x%llx +8=0x%llx",
               (unsigned long long)lockw, (unsigned long long)vtoff);
    }
    if (g_cpu.r[1] + 64 <= MEM_SIZE) {
        char hex[3 * 64 + 1];
        const uint8_t *p = g_mem + g_cpu.r[1];
        for (int i = 0; i < 64; i++) snprintf(hex + 3 * i, 4, "%02x ", p[i]);
        XR_LOG("obj @rcx: %s", hex);
    } else {
        XR_LOG("obj @rcx: 0x%llx outside arena", (unsigned long long)g_cpu.r[1]);
    }

    /* Singleton table read by 0x4fc99c0(cat,slot): base 0xAA9A5B0, 9 qwords
     * per row.  Dumped at the fault because it is BSS, zero in image.bin. */
    {
        char tline[512];
        int t = 0;
        t += snprintf(tline + t, sizeof(tline) - (size_t)t, "table[AA9A5B0]:");
        for (int i = 0; i < 18; i++)
            t += snprintf(tline + t, sizeof(tline) - (size_t)t, " %llx",
                          (unsigned long long)xr_rd(&g_cpu, 0xAA9A5B0ULL + (uint64_t)i * 8, 8));
        XR_LOG("%s", tline);
        XR_LOG("globals: [0x77AF008]=0x%llx [0x77AF000]=0x%llx [0x71BE5E0]=0x%llx",
               (unsigned long long)xr_rd(&g_cpu, 0x77AF008, 8),
               (unsigned long long)xr_rd(&g_cpu, 0x77AF000, 8),
               (unsigned long long)xr_rd(&g_cpu, 0x71BE5E0, 8));
    }

    /* Live emulated call chain (outermost first). */
    uint32_t n = g_cpu.shadow_n;
    char line[512];
    int at = 0;
    for (uint32_t i = 0; i < n; i += 8) {
        at = 0;
        at += snprintf(line + at, sizeof(line) - (size_t)at, "shadow[%u]:", i);
        for (uint32_t k = i; k < n && k < i + 8; k++)
            at += snprintf(line + at, sizeof(line) - (size_t)at, " 0x%llx",
                           (unsigned long long)g_cpu.shadow[k]);
        XR_LOG("%s", line);
    }

    /* Tail of indirect dispatches: target <- rax at call time. */
    uint32_t m = g_cpu.iring_n < XR_IRING_MAX ? g_cpu.iring_n : XR_IRING_MAX;
    uint32_t start = g_cpu.iring_n - m;
    uint32_t shown = m > 16 ? m - 16 : 0;
    at = 0;
    at += snprintf(line + at, sizeof(line) - (size_t)at, "iring:");
    for (uint32_t k = shown; k < m && at < (int)sizeof(line) - 40; k++) {
        uint32_t i = (uint32_t)((start + k) & (XR_IRING_MAX - 1));
        at += snprintf(line + at, sizeof(line) - (size_t)at, " 0x%llx/0x%llx",
                       (unsigned long long)g_cpu.iring_t[i],
                       (unsigned long long)g_cpu.iring_rax[i]);
    }
    XR_LOG("%s", line);

    /* Return addresses found within the first 512 bytes of the guest stack. */
    at = 0;
    at += snprintf(line + at, sizeof(line) - (size_t)at, "stack:");
    int shown_frames = 0;
    for (int i = 0; i < 64 && shown_frames < 12; i++) {
        uint64_t a = g_cpu.r[4] + (uint64_t)i * 8;
        if (a + 8 > MEM_SIZE) break;
        uint64_t v = xr_rd(&g_cpu, a, 8);
        if (v >= 0x1000 && v < 0x5f3fa00ULL) {
            at += snprintf(line + at, sizeof(line) - (size_t)at, " +%x:0x%llx",
                           i * 8, (unsigned long long)v);
            shown_frames++;
        }
    }
    if (!shown_frames) snprintf(line + at, sizeof(line) - (size_t)at, " (none)");
    XR_LOG("%s", line);

    if (g_cpu.teb) {
        uint64_t tls = xr_rd(&g_cpu, g_cpu.teb + 0x58, 8);
        XR_LOG("teb=0x%llx tls=0x%llx", (unsigned long long)g_cpu.teb,
               (unsigned long long)tls);
    }
    (void)teb;
}

/* Debug hook: entry of translated 0x4fac3c0.  ra is the native return address
 * inside the caller, which for a translated direct call is the caller body. */
__attribute__((visibility("default")))
void xr_watch(cpu_t *c, void *ra) {
    static unsigned n;
    uint64_t rcx = c->r[1], rdx = c->r[2], r8 = c->r[8];
    if (n >= 400) return;
    if (rcx < 0x200000ULL || rdx == 0x1f8ULL || n < 8) {
        uint64_t mb = (uint64_t)(uintptr_t)GetModuleHandleW(NULL);
        XR_LOG("watch[%u] ra=0x%llx rcx=0x%llx rdx=0x%llx r8=0x%llx rsp=0x%llx",
               n, (unsigned long long)((uint64_t)(uintptr_t)ra - mb),
               (unsigned long long)rcx, (unsigned long long)rdx,
               (unsigned long long)r8, (unsigned long long)c->r[4]);
        n++;
    }
}

/* ---- public entry ------------------------------------------------------ */

/* dir holds image.bin and tls.bin; entry is an RVA. Returns 0 on fault-free
 * completion, 3 when the entry was not translatable, 4 on a guest fault. */
__attribute__((visibility("default")))
int xr_android_run(const char *dir, uint32_t entry) {
    char img[1024], tls[1024];
    snprintf(img, sizeof(img), "%s/image.bin", dir ? dir : ".");
    snprintf(tls, sizeof(tls), "%s/tls.bin", dir ? dir : ".");
    if (!xr_load_image(img)) {
        XR_LOG("cannot read %s", img);
        return 2;
    }
    g_entry = entry;
    if (!g_loaded) return 2;
    xr_setup_teb(tls, 115378988u);   /* _tls_index RVA from image.json */
    int rc = xr_run(g_entry);
    XR_LOG("run(0x%x) -> %d", g_entry, rc);
    xr_dump();
    return rc;
}

__attribute__((visibility("default")))
int xr_android_status(int which) {
    switch (which) {
        case 0: return (int)g_cpu.halt;
        case 1: return (int)g_cpu.fault;
        case 2: return (int)g_cpu.rip;
        case 3: return (int)g_cpu.r[0];
        case 4: return (int)g_cpu.r[4];
        case 5: return (int)g_cpu.shadow_n;
        default: return 0;
    }
}

#if defined(__ANDROID__) && !defined(XR_NO_MAIN)
#include <jni.h>

JNIEXPORT jint JNICALL
Java_com_gta6_phase0_GameCore_run(JNIEnv *env, jclass cls, jstring dir, jint entry) {
    const char *d = dir ? (*env)->GetStringUTFChars(env, dir, NULL) : NULL;
    jint rc = (jint)xr_android_run(d ? d : ".", (uint32_t)entry);
    if (d) (*env)->ReleaseStringUTFChars(env, dir, d);
    (void)cls;
    return rc;
}
#endif

#ifndef XR_NO_MAIN
int main(int argc, char **argv) {
    const char *img = argc > 1 ? argv[1] : "image.bin";
    const char *tls = argc > 2 ? argv[2] : "tls.bin";
    uint32_t entry = argc > 3 ? (uint32_t)strtoul(argv[3], NULL, 16) : g_entry;

    if (!xr_load_image(img)) {
        XR_LOG("cannot read %s", img);
        return 2;
    }
    xr_setup_teb(tls, 115378988u);

    /* Warm-up only reports timing; correctness comes from the dump below. */
    int rc = xr_run(entry);
    XR_LOG("run(0x%x) -> %d", entry, rc);
    xr_dump();
    return rc;
}
#endif
