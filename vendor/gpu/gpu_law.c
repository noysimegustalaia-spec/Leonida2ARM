/* gpu_law.c - implementacion de la ley de las tres capas GPU.
 *
 * Numeros copiados de las fuentes citadas en gpu_law.json; no se inventan
 * bandas. Sin libc: solo stdint/stddef y bucles propios.
 */
#include "gpu_law.h"

#define GPU_LAW_GIB (UINT64_C(1) << 30)
#define GPU_LAW_MIB (UINT64_C(1) << 20)
#define GPU_LAW_BAD_SLOTS 256u

static void gpu_zero(void *p, size_t n)
{
    unsigned char *b = (unsigned char *)p;
    while (n--) *b++ = 0;
}

static uint64_t gpu_min_u64(uint64_t a, uint64_t b)
{
    return a < b ? a : b;
}

static uint64_t gpu_add_sat(uint64_t a, uint64_t b)
{
    return (UINT64_MAX - a < b) ? UINT64_MAX : a + b;
}

/* Porcentaje usado, exacto y sin desbordar con presupuestos reales. */
static uint64_t gpu_pct(uint64_t used, uint64_t budget)
{
    if (budget == 0) return 0;
    if (used >= budget) return 100;
#if defined(__SIZEOF_INT128__)
    return (uint64_t)(((__uint128_t)used * 100u) / budget);
#else
    return (used / budget) * 100u + ((used % budget) * 100u) / budget;
#endif
}

/* Orden exacto de Rust: budget / 100 * percent. */
static uint64_t gpu_share(uint64_t budget, uint64_t percent)
{
    return (budget / 100u) * percent;
}

static uint32_t gpu_classify(const gpu_law_env *e)
{
    if (e->vendor_id == GPU_LAW_VENDOR_AMD) {
        uint32_t d = e->device_id;
        if (d >= 0x7440u && d <= 0x749fu) return GPU_LAW_PROFILE_AMD_RDNA3;
        if (d >= 0x7550u && d <= 0x759fu) return GPU_LAW_PROFILE_AMD_RDNA4;
        return GPU_LAW_PROFILE_AMD_OTHER;
    }
    if (e->vendor_id == GPU_LAW_VENDOR_QUALCOMM) return GPU_LAW_PROFILE_ADRENO;
    if (e->vendor_id == 0) return GPU_LAW_PROFILE_UNKNOWN;
    return GPU_LAW_PROFILE_GENERIC;
}

uint64_t gpu_law_vram_idle_ms(uint64_t budget, uint64_t used, int keep)
{
    uint64_t p;
    if (budget == 0) return 5000;
    p = gpu_pct(used, budget);
    if (p >= 85) return 1000;
    if (p >= 75) return 2500;
    if (!keep) return 5000;
    if (p >= 68) return 30000;
    return 600000;
}

void gpu_law_vram_keep(uint64_t budget, uint64_t used,
                       uint64_t *idle_ms, uint64_t *free_bytes)
{
    uint64_t idle;
    uint64_t freeb;

    if (budget == 0) {
        idle = 5000;
        freeb = UINT64_MAX;
    } else if (used < gpu_share(budget, 82)) {
        idle = 600000;
        freeb = UINT64_MAX;
    } else if (used < gpu_share(budget, 90)) {
        idle = 5000;
        freeb = used - gpu_share(budget, 78);
    } else {
        idle = 1500;
        freeb = used - gpu_share(budget, 80);
    }
    if (idle_ms) *idle_ms = idle;
    if (free_bytes) *free_bytes = freeb;
}

uint64_t gpu_law_ram_idle_ms(uint64_t avail_phys)
{
    if (avail_phys >= 4u * GPU_LAW_GIB) return 10000;
    if (avail_phys >= 2u * GPU_LAW_GIB) return 5000;
    return 2000;
}

int gpu_law_texture_room(uint64_t budget, uint64_t used, uint64_t texture_room,
                         uint64_t card_room_kept, uint64_t targets_room_kept,
                         uint64_t filled, uint64_t limit, uint32_t percent)
{
    uint64_t floor;
    uint64_t used_adj;

    if (limit != 0) return filled < limit;

    floor = budget ? gpu_min_u64(2u * GPU_LAW_GIB, budget / 4u) : 2u * GPU_LAW_GIB;
    if (filled < floor) return 1;
    if (budget == 0) return filled < 4u * GPU_LAW_GIB;

    if (percent < 50u) percent = 50u;
    else if (percent > 97u) percent = 97u;

    used_adj = used > texture_room ? used - texture_room : 0;
    used_adj = gpu_add_sat(used_adj, card_room_kept);
    used_adj = gpu_add_sat(used_adj, targets_room_kept);
    return used_adj < gpu_share(budget, percent);
}

int gpu_law_keep_shown(int kin_same, int kin_moved_or_sized, int kin_other,
                       int room_lately, uint32_t keep_shown)
{
    if (kin_same) return 1;
    if (!room_lately || keep_shown == 0) return 0;
    if (kin_moved_or_sized) return keep_shown >= 1;
    if (kin_other) return keep_shown >= 2;
    return 0;
}

int gpu_law_compiler_crash(uint32_t exception_code, uint64_t fault_addr,
                           uint64_t fault_rip)
{
    (void)fault_rip;
    return exception_code == 0xC0000005u && fault_addr < 0x10000u;
}

uint64_t gpu_law_pipeline_key(const char *s, size_t n)
{
    uint64_t h = UINT64_C(14695981039346656037);
    size_t i;
    for (i = 0; i < n; ++i) {
        h ^= (unsigned char)s[i];
        h *= UINT64_C(1099511628211);
    }
    return h;
}

static uint64_t g_bad_keys[GPU_LAW_BAD_SLOTS];
static unsigned char g_bad_used[GPU_LAW_BAD_SLOTS];

void gpu_law_pipeline_bad_clear(void)
{
    gpu_zero(g_bad_keys, sizeof g_bad_keys);
    gpu_zero(g_bad_used, sizeof g_bad_used);
}

int gpu_law_pipeline_bad_contains(uint64_t key)
{
    size_t i = (size_t)(key & (GPU_LAW_BAD_SLOTS - 1u));
    size_t n;
    for (n = 0; n < GPU_LAW_BAD_SLOTS; ++n) {
        if (!g_bad_used[i]) return 0;
        if (g_bad_keys[i] == key) return 1;
        i = (i + 1u) & (GPU_LAW_BAD_SLOTS - 1u);
    }
    return 0;
}

int gpu_law_pipeline_bad_add(uint64_t key)
{
    size_t i = (size_t)(key & (GPU_LAW_BAD_SLOTS - 1u));
    size_t n;
    for (n = 0; n < GPU_LAW_BAD_SLOTS; ++n) {
        if (g_bad_used[i]) {
            if (g_bad_keys[i] == key) return 1;
        } else {
            g_bad_keys[i] = key;
            g_bad_used[i] = 1;
            return 1;
        }
        i = (i + 1u) & (GPU_LAW_BAD_SLOTS - 1u);
    }
    return 0;
}

uint32_t gpu_law_select(const gpu_law_env *env, gpu_law_plan *out)
{
    gpu_law_env e;

    if (!out) return GPU_LAW_PROFILE_UNKNOWN;
    if (env) e = *env;
    else gpu_zero(&e, sizeof e);
    gpu_zero(out, sizeof *out);

    out->layers = GPU_LAW_LAYERS_ALL;
    out->profile = gpu_classify(&e);
    out->flags = GPU_LAW_FLAG_COMPILER_GUARD | GPU_LAW_FLAG_ROOM_GATE |
                 GPU_LAW_FLAG_KEEP_LONG;
    if (e.vendor_id == GPU_LAW_VENDOR_AMD)
        out->flags |= GPU_LAW_FLAG_AMD_DESCRIPTOR_BITS;

    out->vram_keep = 1;
    out->keep_shown = 1;
    out->texture_room_percent = 90;
    out->max_compile_slots = 128;
    out->crash_addr_limit = 0x10000u;
    out->book_gone_entries = 400000u;
    out->book_longest_bytes = 2u * GPU_LAW_GIB;
    out->book_long_bytes = 64u * GPU_LAW_MIB;

    out->texture_idle_ms = gpu_law_vram_idle_ms(e.vram_budget, e.vram_used, 1);
    gpu_law_vram_keep(e.vram_budget, e.vram_used,
                      &out->texture_free_idle_ms, &out->texture_free_bytes);
    out->ram_idle_ms = gpu_law_ram_idle_ms(e.ram_avail);
    out->texture_floor_bytes = e.vram_budget
        ? gpu_min_u64(2u * GPU_LAW_GIB, e.vram_budget / 4u)
        : 2u * GPU_LAW_GIB;

    out->allow_mesh_shader = (e.ext_bits & GPU_LAW_EXT_MESH_SHADER) != 0;
    out->allow_fsr4 = ((e.ext_bits & GPU_LAW_EXT_FSR4) != 0) &&
                      e.api_version >= GPU_LAW_VK_VERSION(1, 2, 0);
    if (out->allow_mesh_shader) out->flags |= GPU_LAW_FLAG_MESH;
    if (out->allow_fsr4) out->flags |= GPU_LAW_FLAG_FSR4;

    return out->profile;
}

static size_t gpu_put(char *buf, size_t cap, size_t at, const char *s)
{
    if (cap == 0) return 0;
    while (*s && at + 1u < cap) buf[at++] = *s++;
    buf[at] = 0;
    return at;
}

static size_t gpu_put_u64(char *buf, size_t cap, size_t at, uint64_t v)
{
    char tmp[24];
    size_t n = 0;
    if (v == 0) tmp[n++] = '0';
    while (v) {
        tmp[n++] = (char)('0' + (int)(v % 10u));
        v /= 10u;
    }
    while (n) {
        char c = tmp[--n];
        if (at + 1u < cap) buf[at++] = c;
    }
    if (cap) buf[at] = 0;
    return at;
}

static size_t gpu_put_hex(char *buf, size_t cap, size_t at, uint32_t v)
{
    static const char hex[] = "0123456789abcdef";
    char tmp[8];
    size_t n = 0;
    if (v == 0) tmp[n++] = '0';
    while (v) {
        tmp[n++] = hex[v & 0xfu];
        v >>= 4;
    }
    while (n) {
        char c = tmp[--n];
        if (at + 1u < cap) buf[at++] = c;
    }
    if (cap) buf[at] = 0;
    return at;
}

static const char *gpu_profile_name(uint32_t p)
{
    switch (p) {
    case GPU_LAW_PROFILE_AMD_RDNA3: return "amd-rdna3";
    case GPU_LAW_PROFILE_AMD_RDNA4: return "amd-rdna4";
    case GPU_LAW_PROFILE_AMD_OTHER: return "amd-other";
    case GPU_LAW_PROFILE_ADRENO: return "adreno";
    case GPU_LAW_PROFILE_GENERIC: return "generic";
    default: return "unknown";
    }
}

size_t gpu_law_describe(const gpu_law_plan *plan, char *buf, size_t cap)
{
    size_t at = 0;
    if (cap == 0) return 0;
    buf[0] = 0;
    if (!plan) {
        return gpu_put(buf, cap, 0, "gpu-law: plan=null");
    }
    at = gpu_put(buf, cap, at, "gpu-law: profile=");
    at = gpu_put(buf, cap, at, gpu_profile_name(plan->profile));
    at = gpu_put(buf, cap, at, " layers=main+rdna3+rdna4 flags=0x");
    at = gpu_put_hex(buf, cap, at, plan->flags);
    at = gpu_put(buf, cap, at, " idle_ms=");
    at = gpu_put_u64(buf, cap, at, plan->texture_idle_ms);
    at = gpu_put(buf, cap, at, " free_idle_ms=");
    at = gpu_put_u64(buf, cap, at, plan->texture_free_idle_ms);
    at = gpu_put(buf, cap, at, " free_bytes=");
    at = gpu_put_u64(buf, cap, at, plan->texture_free_bytes);
    at = gpu_put(buf, cap, at, " ram_idle_ms=");
    at = gpu_put_u64(buf, cap, at, plan->ram_idle_ms);
    at = gpu_put(buf, cap, at, " room=");
    at = gpu_put_u64(buf, cap, at, plan->texture_room_percent);
    at = gpu_put(buf, cap, at, "% keep_shown=");
    at = gpu_put_u64(buf, cap, at, plan->keep_shown);
    at = gpu_put(buf, cap, at, " slots=");
    at = gpu_put_u64(buf, cap, at, plan->max_compile_slots);
    at = gpu_put(buf, cap, at, " mesh=");
    at = gpu_put_u64(buf, cap, at, plan->allow_mesh_shader);
    at = gpu_put(buf, cap, at, " fsr4=");
    at = gpu_put_u64(buf, cap, at, plan->allow_fsr4);
    return at;
}

static void (*g_gpu_law_log)(const char *line);

void gpu_law_set_log(void (*fn)(const char *line))
{
    g_gpu_law_log = fn;
}

void gpu_law_announce(const gpu_law_plan *plan)
{
    char line[384];
    gpu_law_describe(plan, line, sizeof line);
    if (g_gpu_law_log) g_gpu_law_log(line);
}
