/* harness_wasm.c - run one recompiled function inside the Node host.
 *
 * The image blob is copied by run_harness.js into mem_ptr(); run(entry) then
 * resolves the entry through the dispatch table and executes it. No libc is
 * needed: the host only reads the final cpu_t fields through result_ptr().
 */
#include "runtime.h"

#define MEM_SIZE (230u * 1024u * 1024u)
#define TEB_OFFSET (0x100000u)

static uint8_t g_mem[MEM_SIZE];
static cpu_t   g_cpu;

/* Synthetic native vtable targets: guest `call [obj+8n]` resolves here by
 * slot address. bridge_test.c defines its own copy. */
xr_native_fn xr_native_slots[XR_NATIVE_MAX];

__attribute__((export_name("mem_ptr")))
uint32_t mem_ptr(void) { return (uint32_t)(uintptr_t)g_mem; }

__attribute__((export_name("mem_size")))
uint32_t mem_size(void) { return MEM_SIZE; }

__attribute__((export_name("run")))
int run(uint32_t entry) {
    g_cpu.mem = g_mem;
    g_cpu.mem_size = MEM_SIZE;
    g_cpu.teb = (uint64_t)MEM_SIZE - TEB_OFFSET;
    g_cpu.r[4] = (uint64_t)MEM_SIZE - 0x1010;
    g_cpu.rip = entry;
    g_cpu.halt = 0;
    g_cpu.fault = 0;
    g_cpu.shadow_n = 0;
    if (!xr_indirect(&g_cpu, entry)) return 3;
    return g_cpu.fault ? 4 : 0;
}

__attribute__((export_name("cpu_halt")))  uint32_t cpu_halt(void)  { return g_cpu.halt; }
__attribute__((export_name("cpu_fault"))) uint32_t cpu_fault(void) { return g_cpu.fault; }
__attribute__((export_name("cpu_rip")))   uint32_t cpu_rip(void)   { return (uint32_t)g_cpu.rip; }
__attribute__((export_name("cpu_rax")))   uint32_t cpu_rax(void)   { return (uint32_t)g_cpu.r[0]; }
__attribute__((export_name("cpu_rsp")))   uint32_t cpu_rsp(void)   { return (uint32_t)g_cpu.r[4]; }
__attribute__((export_name("cpu_reg")))   uint32_t cpu_reg(uint32_t i) { return (uint32_t)g_cpu.r[i & 15]; }
__attribute__((export_name("cpu_teb")))   uint32_t cpu_teb(void)   { return (uint32_t)g_cpu.teb; }

__attribute__((export_name("shadow_count")))
uint32_t shadow_count(void) { return g_cpu.shadow_n; }

__attribute__((export_name("shadow_at")))
uint32_t shadow_at(uint32_t i) {
    return i < g_cpu.shadow_n ? (uint32_t)g_cpu.shadow[i] : 0;
}

static char g_trace[256];
__attribute__((export_name("trace_ptr")))
uint32_t trace_ptr(void) { return (uint32_t)(uintptr_t)g_trace; }

void xr_host_trace(const char *s) {
    int i = 0;
    while (s[i] && i < 255) { g_trace[i] = s[i]; i++; }
    g_trace[i] = 0;
}
