/* gpu_law_test.c - vectores de la ley de las tres capas GPU.
 *
 * Cada CHECK es una regla extraida de main / 7900xtx / belobug.
 * Sin red, sin GPU, sin ejecutar el juego.
 */
#include <stdio.h>
#include <string.h>
#include "gpu_law.h"

static int fails;

#define CHECK(cond) do { \
    if (!(cond)) { \
        printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
        fails++; \
    } \
} while (0)

#define GIB (UINT64_C(1) << 30)
#define MIB (UINT64_C(1) << 20)

static void test_vram_idle(void)
{
    CHECK(gpu_law_vram_idle_ms(1000, 849, 1) == 2500);  /* 84 % */
    CHECK(gpu_law_vram_idle_ms(1000, 850, 1) == 1000);  /* 85 % */
    CHECK(gpu_law_vram_idle_ms(1000, 749, 1) == 30000); /* 74 %, keep */
    CHECK(gpu_law_vram_idle_ms(1000, 749, 0) == 5000);  /* 74 %, sin keep */
    CHECK(gpu_law_vram_idle_ms(1000, 680, 1) == 30000); /* 68 % */
    CHECK(gpu_law_vram_idle_ms(1000, 679, 1) == 600000);
    CHECK(gpu_law_vram_idle_ms(0, 0, 1) == 5000);
    CHECK(gpu_law_vram_idle_ms(1000, 1000, 1) == 1000);
}

static void test_vram_keep(void)
{
    uint64_t idle = 0, freeb = 0;

    gpu_law_vram_keep(1000, 810, &idle, &freeb);
    CHECK(idle == 600000);
    CHECK(freeb == UINT64_MAX);

    gpu_law_vram_keep(1000, 820, &idle, &freeb);
    CHECK(idle == 5000);
    CHECK(freeb == 40); /* 820 - 780 */

    gpu_law_vram_keep(1000, 899, &idle, &freeb);
    CHECK(idle == 5000);
    CHECK(freeb == 119);

    gpu_law_vram_keep(1000, 900, &idle, &freeb);
    CHECK(idle == 1500);
    CHECK(freeb == 100); /* 900 - 800 */

    gpu_law_vram_keep(0, 0, &idle, &freeb);
    CHECK(idle == 5000);
    CHECK(freeb == UINT64_MAX);

    gpu_law_vram_keep(1000, 900, NULL, NULL); /* no debe caer */
}

static void test_ram_idle(void)
{
    CHECK(gpu_law_ram_idle_ms(4 * GIB) == 10000);
    CHECK(gpu_law_ram_idle_ms(4 * GIB - 1) == 5000);
    CHECK(gpu_law_ram_idle_ms(2 * GIB) == 5000);
    CHECK(gpu_law_ram_idle_ms(2 * GIB - 1) == 2000);
    CHECK(gpu_law_ram_idle_ms(0) == 2000);
}

static void test_texture_room(void)
{
    /* Presupuesto 1000: floor = 250. */
    CHECK(gpu_law_texture_room(1000, 900, 100, 0, 0, 500, 0, 90) == 1);
    CHECK(gpu_law_texture_room(1000, 1000, 100, 0, 0, 500, 0, 90) == 0);
    CHECK(gpu_law_texture_room(1000, 1000, 100, 0, 0, 100, 0, 90) == 1);
    CHECK(gpu_law_texture_room(1000, 1000, 0, 0, 0, 500, 400, 90) == 0);
    CHECK(gpu_law_texture_room(1000, 1000, 0, 0, 0, 399, 400, 90) == 1);
    CHECK(gpu_law_texture_room(1000, 960, 0, 0, 0, 300, 0, 90) == 0);
    CHECK(gpu_law_texture_room(1000, 960, 0, 0, 0, 300, 0, 97) == 1);
    /* percent 200 se recorta a 97; percent 10 se recorta a 50. */
    CHECK(gpu_law_texture_room(1000, 980, 0, 0, 0, 300, 0, 200) == 0);
    CHECK(gpu_law_texture_room(1000, 400, 0, 0, 0, 300, 0, 10) == 1);
    /* Sin presupuesto: floor 2 GiB y luego 4 GiB. */
    CHECK(gpu_law_texture_room(0, 0, 0, 0, 0, 2 * GIB, 0, 90) == 1);
    CHECK(gpu_law_texture_room(0, 0, 0, 0, 0, 4 * GIB - 1, 0, 90) == 1);
    CHECK(gpu_law_texture_room(0, 0, 0, 0, 0, 4 * GIB, 0, 90) == 0);
    /* El suelo tambien aplica con presupuesto grande: 24 GiB -> 2 GiB. */
    CHECK(gpu_law_texture_room(24 * GIB, 24 * GIB, 0, 0, 0, 1 * GIB, 0, 90) == 1);
}

static void test_keep_shown(void)
{
    CHECK(gpu_law_keep_shown(1, 0, 0, 0, 0) == 1); /* Same siempre */
    CHECK(gpu_law_keep_shown(0, 1, 0, 1, 1) == 1);
    CHECK(gpu_law_keep_shown(0, 1, 0, 0, 1) == 0); /* sin room */
    CHECK(gpu_law_keep_shown(0, 1, 0, 1, 0) == 0); /* keep_shown 0 */
    CHECK(gpu_law_keep_shown(0, 0, 1, 1, 1) == 0); /* Other pide 2 */
    CHECK(gpu_law_keep_shown(0, 0, 1, 1, 2) == 1);
    CHECK(gpu_law_keep_shown(0, 0, 0, 1, 2) == 0); /* None */
}

static void test_crash_guard(void)
{
    CHECK(gpu_law_compiler_crash(0xC0000005u, 0xFFFF, 0x1234) == 1);
    CHECK(gpu_law_compiler_crash(0xC0000005u, 0x10000, 0x1234) == 0);
    CHECK(gpu_law_compiler_crash(0x80000003u, 0x10, 0x1234) == 0);
}

static void test_blacklist(void)
{
    char key[32];
    unsigned i;

    gpu_law_pipeline_bad_clear();
    CHECK(gpu_law_pipeline_bad_contains(gpu_law_pipeline_key("abc", 3)) == 0);
    CHECK(gpu_law_pipeline_bad_add(gpu_law_pipeline_key("abc", 3)) == 1);
    CHECK(gpu_law_pipeline_bad_contains(gpu_law_pipeline_key("abc", 3)) == 1);
    CHECK(gpu_law_pipeline_bad_add(gpu_law_pipeline_key("abc", 3)) == 1);
    CHECK(gpu_law_pipeline_bad_contains(gpu_law_pipeline_key("abd", 3)) == 0);

    gpu_law_pipeline_bad_clear();
    for (i = 0; i < 256; ++i) {
        snprintf(key, sizeof key, "pipe-%u", i);
        CHECK(gpu_law_pipeline_bad_add(gpu_law_pipeline_key(key, strlen(key))) == 1);
    }
    CHECK(gpu_law_pipeline_bad_add(gpu_law_pipeline_key("pipe-256", 8)) == 0);
    gpu_law_pipeline_bad_clear();
    CHECK(gpu_law_pipeline_bad_contains(gpu_law_pipeline_key("pipe-0", 6)) == 0);
}

static void test_profiles(void)
{
    gpu_law_env e;
    gpu_law_plan p;
    uint32_t r;

    memset(&e, 0, sizeof e);
    e.vendor_id = GPU_LAW_VENDOR_AMD;
    e.device_id = 0x744cu; /* RX 7900 XTX */
    e.api_version = GPU_LAW_VK_VERSION(1, 3, 0);
    e.vram_budget = 24 * GIB;
    e.vram_used = 12 * GIB;
    e.ram_avail = 64 * GIB;
    e.ext_bits = GPU_LAW_EXT_MESH_SHADER | GPU_LAW_EXT_FSR4;
    r = gpu_law_select(&e, &p);
    CHECK(r == GPU_LAW_PROFILE_AMD_RDNA3);
    CHECK(p.layers == GPU_LAW_LAYERS_ALL);
    CHECK((p.flags & GPU_LAW_FLAG_AMD_DESCRIPTOR_BITS) != 0);
    CHECK((p.flags & GPU_LAW_FLAG_COMPILER_GUARD) != 0);
    CHECK((p.flags & GPU_LAW_FLAG_ROOM_GATE) != 0);
    CHECK((p.flags & GPU_LAW_FLAG_MESH) != 0);
    CHECK((p.flags & GPU_LAW_FLAG_FSR4) != 0);
    CHECK(p.texture_idle_ms == 600000); /* 50 % y keep=1: banda larga */
    CHECK(p.texture_free_idle_ms == 600000);
    CHECK(p.texture_free_bytes == UINT64_MAX);
    CHECK(p.texture_floor_bytes == 2 * GIB);
    CHECK(p.max_compile_slots == 128);
    CHECK(p.crash_addr_limit == 0x10000);
    CHECK(p.book_gone_entries == 400000);
    CHECK(p.book_longest_bytes == 2 * GIB);
    CHECK(p.book_long_bytes == 64 * MIB);
    CHECK(p.allow_mesh_shader == 1);
    CHECK(p.allow_fsr4 == 1);

    e.device_id = 0x7550u; /* RX 9070 XT */
    r = gpu_law_select(&e, &p);
    CHECK(r == GPU_LAW_PROFILE_AMD_RDNA4);
    CHECK(p.layers == GPU_LAW_LAYERS_ALL);

    e.device_id = 0x73bfu; /* RDNA2 */
    r = gpu_law_select(&e, &p);
    CHECK(r == GPU_LAW_PROFILE_AMD_OTHER);
    CHECK(p.layers == GPU_LAW_LAYERS_ALL);

    memset(&e, 0, sizeof e);
    e.vendor_id = GPU_LAW_VENDOR_QUALCOMM;
    e.api_version = GPU_LAW_VK_VERSION(1, 1, 128);
    e.vram_budget = 4 * GIB;
    e.vram_used = 1 * GIB;
    r = gpu_law_select(&e, &p);
    CHECK(r == GPU_LAW_PROFILE_ADRENO);
    CHECK(p.layers == GPU_LAW_LAYERS_ALL);
    CHECK((p.flags & GPU_LAW_FLAG_AMD_DESCRIPTOR_BITS) == 0);
    CHECK(p.allow_mesh_shader == 0);
    CHECK(p.allow_fsr4 == 0);

    e.vendor_id = 0x10deu; /* NVIDIA */
    r = gpu_law_select(&e, &p);
    CHECK(r == GPU_LAW_PROFILE_GENERIC);
    CHECK(p.layers == GPU_LAW_LAYERS_ALL);

    memset(&e, 0, sizeof e);
    r = gpu_law_select(&e, &p);
    CHECK(r == GPU_LAW_PROFILE_UNKNOWN);
    CHECK(p.layers == GPU_LAW_LAYERS_ALL);
    CHECK(p.texture_idle_ms == 5000);       /* sin presupuesto */
    CHECK(p.texture_free_idle_ms == 5000);  /* vram_keep sin presupuesto */
    CHECK(p.ram_idle_ms == 2000);

    r = gpu_law_select(NULL, &p);
    CHECK(r == GPU_LAW_PROFILE_UNKNOWN);
    CHECK(p.layers == GPU_LAW_LAYERS_ALL);
}

static int log_count;
static void log_fn(const char *line)
{
    if (line && line[0]) log_count++;
}

static void test_describe(void)
{
    gpu_law_env e;
    gpu_law_plan p;
    char buf[384];

    memset(&e, 0, sizeof e);
    e.vendor_id = GPU_LAW_VENDOR_AMD;
    e.device_id = 0x744cu;
    e.vram_budget = 24 * GIB;
    e.vram_used = 18 * GIB;
    (void)gpu_law_select(&e, &p);

    CHECK(gpu_law_describe(&p, buf, sizeof buf) > 0);
    CHECK(strncmp(buf, "gpu-law: profile=amd-rdna3", 26) == 0);
    CHECK(strstr(buf, "layers=main+rdna3+rdna4") != NULL);
    CHECK(strstr(buf, "slots=128") != NULL);
    CHECK(gpu_law_describe(&p, buf, 1) == 0);
    CHECK(gpu_law_describe(NULL, buf, sizeof buf) > 0);
    CHECK(strstr(buf, "plan=null") != NULL);

    log_count = 0;
    gpu_law_set_log(log_fn);
    gpu_law_announce(&p);
    CHECK(log_count == 1);
    gpu_law_set_log(NULL);
    gpu_law_announce(&p);
    CHECK(log_count == 1);
}

int main(void)
{
    test_vram_idle();
    test_vram_keep();
    test_ram_idle();
    test_texture_room();
    test_keep_shown();
    test_crash_guard();
    test_blacklist();
    test_profiles();
    test_describe();

    if (fails) {
        printf("gpu_law_test: %d fallo(s)\n", fails);
        return 1;
    }
    printf("gpu_law_test: 0 fallos\n");
    return 0;
}
