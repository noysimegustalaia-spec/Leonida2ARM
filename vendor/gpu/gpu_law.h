/* gpu_law.h - ley vinculante de las tres capas GPU nativas.
 *
 * main   (DexNom RayTime) : base y cobertura.
 * 7900xtx (RDNA3)         : rendimiento y libro de descriptores.
 * belobug (RDNA4)         : robustez, guard de compilacion, umbrales de VRAM.
 *
 * Las tres estan siempre activas: gpu_law_plan.layers == GPU_LAW_LAYERS_ALL.
 * El perfil solo elige que banda numerica se aplica; nunca elimina una capa.
 *
 * Sin libc: compila con gcc, clang NDK aarch64 y MSVC/clang-cl.
 */
#ifndef GPU_LAW_H
#define GPU_LAW_H

#include <stdint.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GPU_LAW_LAYER_MAIN   (1u << 0)
#define GPU_LAW_LAYER_RDNA3  (1u << 1)
#define GPU_LAW_LAYER_RDNA4  (1u << 2)
#define GPU_LAW_LAYERS_ALL   (GPU_LAW_LAYER_MAIN | GPU_LAW_LAYER_RDNA3 | GPU_LAW_LAYER_RDNA4)

#define GPU_LAW_VK_VERSION(major, minor, patch) \
    (((uint32_t)(major) << 22) | ((uint32_t)(minor) << 12) | (uint32_t)(patch))

#define GPU_LAW_VENDOR_AMD      0x1002u
#define GPU_LAW_VENDOR_QUALCOMM 0x5143u

#define GPU_LAW_EXT_MESH_SHADER (1u << 0)
#define GPU_LAW_EXT_FSR4        (1u << 1)

#define GPU_LAW_FLAG_AMD_DESCRIPTOR_BITS (1u << 0)
#define GPU_LAW_FLAG_COMPILER_GUARD      (1u << 1)
#define GPU_LAW_FLAG_ROOM_GATE           (1u << 2)
#define GPU_LAW_FLAG_MESH                (1u << 3)
#define GPU_LAW_FLAG_FSR4                (1u << 4)
#define GPU_LAW_FLAG_KEEP_LONG           (1u << 5)

enum {
    GPU_LAW_PROFILE_GENERIC = 0,
    GPU_LAW_PROFILE_AMD_RDNA3 = 1,
    GPU_LAW_PROFILE_AMD_RDNA4 = 2,
    GPU_LAW_PROFILE_AMD_OTHER = 3,
    GPU_LAW_PROFILE_ADRENO = 4,
    GPU_LAW_PROFILE_UNKNOWN = 5
};

typedef struct {
    uint32_t vendor_id;
    uint32_t device_id;
    uint32_t api_version;   /* GPU_LAW_VK_VERSION */
    uint32_t device_type;   /* VkPhysicalDeviceType */
    uint64_t vram_budget;   /* bytes; 0 = no reportado */
    uint64_t vram_used;     /* bytes */
    uint64_t ram_avail;     /* bytes */
    uint32_t ext_bits;      /* GPU_LAW_EXT_* */
} gpu_law_env;

typedef struct {
    uint32_t layers;                 /* siempre GPU_LAW_LAYERS_ALL */
    uint32_t profile;
    uint32_t flags;
    uint32_t vram_keep;              /* 1 = bandas largas de belobug */
    uint32_t keep_shown;             /* 0, 1 o 2; por defecto 1 */
    uint32_t texture_room_percent;   /* 90, recortado 50..97 */
    uint32_t max_compile_slots;      /* 128 */
    uint32_t allow_mesh_shader;
    uint32_t allow_fsr4;
    uint64_t texture_idle_ms;        /* vram_idle_for() */
    uint64_t texture_free_idle_ms;   /* vram_keep(): reposo */
    uint64_t texture_free_bytes;     /* vram_keep(): bytes a liberar */
    uint64_t ram_idle_ms;
    uint64_t texture_floor_bytes;
    uint64_t crash_addr_limit;       /* 0x10000 */
    uint64_t book_gone_entries;      /* 400000 */
    uint64_t book_longest_bytes;     /* 2 GiB */
    uint64_t book_long_bytes;        /* 64 MiB */
} gpu_law_plan;

/* Selecciona perfil y rellena el plan. Devuelve el perfil. */
uint32_t gpu_law_select(const gpu_law_env *env, gpu_law_plan *out);

/* vram_idle_for(): ms de reposo antes de soltar una textura. */
uint64_t gpu_law_vram_idle_ms(uint64_t budget, uint64_t used, int keep);

/* vram_keep(): cuanto exigir y cuanto liberar de golpe. */
void gpu_law_vram_keep(uint64_t budget, uint64_t used,
                       uint64_t *idle_ms, uint64_t *free_bytes);

/* ram_idle_ms(): reposo de caches en RAM segun RAM disponible. */
uint64_t gpu_law_ram_idle_ms(uint64_t avail_phys);

/* room(): permiso para hacer copias de textura.
 * limit=0 significa "sin VICTORY_TEXTURE_BUDGET_MB". */
int gpu_law_texture_room(uint64_t budget, uint64_t used, uint64_t texture_room,
                         uint64_t card_room_kept, uint64_t targets_room_kept,
                         uint64_t filled, uint64_t limit, uint32_t percent);

/* Gate de descriptores: Same || (room_lately && Kin::kept(keep_shown)). */
int gpu_law_keep_shown(int kin_same, int kin_moved_or_sized, int kin_other,
                       int room_lately, uint32_t keep_shown);

/* Guard del compilador: solo violacion de acceso con direccion < 0x10000. */
int gpu_law_compiler_crash(uint32_t exception_code, uint64_t fault_addr,
                           uint64_t fault_rip);

/* Lista negra de pipelines (FNV-1a 64), capacidad fija 256. */
uint64_t gpu_law_pipeline_key(const char *s, size_t n);
int gpu_law_pipeline_bad_contains(uint64_t key);
int gpu_law_pipeline_bad_add(uint64_t key);
void gpu_law_pipeline_bad_clear(void);

/* Texto del plan para el log de arranque. Devuelve la longitud escrita. */
size_t gpu_law_describe(const gpu_law_plan *plan, char *buf, size_t cap);

/* Log opcional; si no se instala, no se escribe nada. */
void gpu_law_set_log(void (*fn)(const char *line));
void gpu_law_announce(const gpu_law_plan *plan);

#ifdef __cplusplus
}
#endif

#endif /* GPU_LAW_H */
