# LEY GPU — TRES CAPAS NATIVAS (VINCULANTE)

**Versión:** 1.0 · **Fecha:** 25-nov-2026 · **Ámbito:** backend GPU del port ARM64/Android (Vulkan) y del banco de pruebas Windows.

**Etiquetas:** [MEDIDO] código extraído y leído en disco · [PROPUESTO] decisión de ingeniería de esta ley · [PENDIENTE] falta ejecución en hardware · [BLOQUEADO] depende del teléfono.

---

## 0. Mandato

Las tres capas se usan **siempre y a la vez**. No son alternativas, no son “la que mejor encaje”, no se elige una y se tiran las otras.

```
layers = MAIN | RDNA3 | RDNA4        (siempre las tres)
```

Lo que cambia por dispositivo es **qué regla numérica se aplica**, no qué capa existe. Una capa puede quedar inactiva en un dominio concreto (p. ej. los bits de descriptor AMD en un Adreno), pero sigue declarada, sigue en el plan y sigue gobernando todo lo que sea portable.

**Prohibido:**
- Sustituir un árbol por otro (“copio `main` encima y ya”).
- Descartar `belobug` porque el teléfono no es AMD.
- Descartar `7900xtx` porque el teléfono no es RDNA3.
- Inventar umbrales nuevos cuando las tres capas ya traen un número medido.

---

## 1. Capas, roles y procedencia

Los árboles de VIctory citados en esta tabla se midieron localmente y **no se
distribuyen** en este repositorio. Solo se publica la reimplementación C de
`vendor/gpu/` y su ledger; la atribución y la licencia están en `NOTICE`.

| Capa | Árbol | Rol vinculante | Tamaño | Estado |
|---|---|---|---|---|
| `main` (DexNom RayTime) | `vendor\gpu\main\VIctory-main` | **Base y cobertura.** FSR, RT, shaderpack, writeback, FidelityFX, pipelines, 38 ficheros únicos. | 210 ficheros / 5.435.122 B | [MEDIDO] |
| `7900xtx` | `vendor\gpu\7900xtx\VIctory-7900XTX-main` | **Rendimiento RDNA3.** Libro de descriptores, pool, emisión de shaders, bandas de retención. | 246 / 7.557.855 B | [MEDIDO] |
| `belobug` (RX 9070 XT) | `vendor\gpu\belobug\VIctory-Belobug-AMD-rx9070xt` | **Robustez RDNA4.** Guard de caída del compilador, gate `room_lately()`, umbrales agresivos de VRAM. | 246 / 7.568.582 B | [MEDIDO] |

Comparación de rutas [MEDIDO]: 50 ficheros idénticos en las tres; 122 difieren; `main` aporta 38 rutas únicas; los dos forks no tienen ninguna ruta única. `belobug` y `7900xtx` difieren exactamente en 4 ficheros: `README.md`, `descriptor/host.rs`, `host.rs`, `pipeline/make.rs`.

---

## 2. Precedencia (cuando dos capas dicen cosas distintas)

| Dominio | Gana | Motivo |
|---|---|---|
| Cobertura, FSR, RT, shaderpack, writeback | `main` | Es el árbol más completo y probado. |
| Bits de descriptor AMD y libro de rangos | `7900xtx` | Semántica RDNA 2/3 medida; `belobug` no la cambia. |
| Bandas de memoria bajo presión | `belobug` | Es la versión más conservadora y la que sobrevivió a las caídas. |
| Caída del compilador de pipelines | `belobug` | Único árbol con guard implementado. |
| Reutilización de descriptores | `belobug` | Añade `room_lately()`; los otros no lo tienen. |
| Todo lo demás | `main` | Base. |

**Regla de conflicto:** en memoria gana el umbral que **libera antes**; en compilación gana `belobug`; en cobertura gana `main`; en rendimiento RDNA3 gana `7900xtx`. Nunca se borra una capa para resolver un conflicto.

---

## 3. Reglas exactas (números, no descripciones)

### 3.1. Tiempo de reposo de texturas en VRAM — `vram_idle_for`

Fuente: `belobug\...\src\host.rs:172-203` [MEDIDO]. `main` y `7900xtx` son un subconjunto (sin las dos bandas largas).

| Presión de VRAM (`used/budget`) | `keep=1` | `keep=0` |
|---|---|---|
| ≥ 85 % | 1.000 ms | 1.000 ms |
| ≥ 75 % | 2.500 ms | 2.500 ms |
| ≥ 68 % | 30.000 ms | 5.000 ms |
| < 68 % | 600.000 ms | 5.000 ms |
| sin presupuesto o `budget=0` | 5.000 ms | 5.000 ms |

`keep` es `VICTORY_TEXTURE_KEEP` (por defecto 1).

### 3.2. Cuánto liberar de golpe — `vram_keep`

Fuente: `belobug\...\src\host.rs:146-168` [MEDIDO]. Los 82/90/78/80 sustituyen a los antiguos 88/95/85.

| Condición | Reposo exigido | Bytes a liberar |
|---|---|---|
| `budget=0` | 5.000 ms | `UINT64_MAX` |
| `used < budget/100*82` | 600.000 ms | `UINT64_MAX` (nada) |
| `used < budget/100*90` | 5.000 ms | `used - budget/100*78` |
| resto | 1.500 ms | `used - budget/100*80` |

El orden de la división es el de Rust: `budget / 100 * percent`, no `budget * percent / 100`.

### 3.3. Reposo de cachés en RAM — `ram_idle_ms`

Fuente: `main\...\src\host.rs:156+` y `belobug\...\src\host.rs:376+` [MEDIDO]. Coinciden.

| RAM física disponible | Reposo |
|---|---|
| ≥ 4 GiB | 10.000 ms |
| ≥ 2 GiB | 5.000 ms |
| < 2 GiB | 2.000 ms |

### 3.4. `room()` — permiso para hacer copias de textura

Fuente: `belobug\...\src\resource.rs:1660-1760` [MEDIDO].

```
floor = budget ? min(2 GiB, budget / 4) : 2 GiB
if (limit)            return filled < limit
if (filled < floor)   return true
if (budget == 0)      return filled < 4 GiB
used_adj = max(used - texture_room, 0) + card_room_kept + targets_room_kept
return used_adj < budget / 100 * percent
```

- `percent` = 90 por defecto (`VICTORY_TEXTURE_ROOM_PERCENT`), recortado a **50..97**.
- `limit` = `VICTORY_TEXTURE_BUDGET_MB << 20` si existe.
- `targets_room_kept` = 3.072 MiB por defecto (`VICTORY_CARD_ROOM_FOR_TARGETS_MB`), tope 8.192 MiB.

### 3.5. `room_lately()` — caché de 100 ms

Fuente: `belobug\...\src\resource.rs:1742-1755` [MEDIDO].

- Se pregunta como máximo **una vez por décima de segundo**.
- Se guarda `(tenth << 1) | room` en un atómico.
- Muchas texturas por frame no llaman al sistema cada vez.

### 3.6. Gate de descriptores — `keep_shown`

Fuente: `belobug\...\src\descriptor\host.rs:2144` y `:3044`; `Kin::kept` en `:4171` [MEDIDO].

```
Same            -> true
Moved | Sized   -> keep_shown >= 1
Other           -> keep_shown >= 2
None            -> false
```

Y en `belobug` todo lo que no sea `Same` pasa además por `room_lately()`:

```
kept = Same || (room_lately() && kin.kept(keep_shown()))
```

`keep_shown` por defecto = **1** (`VICTORY_KEEP_SHOWN`).

### 3.7. Guard de caída del compilador de pipelines

Fuente: `belobug\...\src\pipeline\make.rs:103-320` [MEDIDO].

| Elemento | Valor |
|---|---|
| Slots de trabajador | **128** (`MAX_SLOTS`) |
| Código de excepción | `ACCESS_VIOLATION` = `0xC0000005` |
| Dirección de fallo aceptada | `< 0x10000` |
| Estado por slot | `CRASHED`, `FAULT_ADDR`, `FAULT_RIP` |
| Lista negra | `warm-bad.txt` junto a la biblioteca de pipelines, una clave por línea |
| Al caer | se marca la clave, se salta (`SKIPPED_BAD`), se registra `rip`/`address`, se respawnea el trabajador |
| Si no hay trabajador | se avisa y no se reintenta |

El guard **no** trata cualquier fallo como “shader malo”: solo violación de acceso con dirección baja, que es la firma del compilador del driver.

### 3.8. Libro de descriptores RDNA3 — `book.rs`

Fuente: `7900xtx\...\src\book.rs:33-37` [MEDIDO].

| Constante | Valor | Unidad |
|---|---|---|
| `GONE` | 400.000 | **entradas** (no microsegundos) |
| `LONGEST` | 2 GiB | distancia máxima bajo un dueño |
| `LONG` | 64 MiB | entradas mayores se miran una a una |

### 3.9. Aportación única de `main`

38 ficheros que no existen en los forks: FSR, trazado de rayos, shaderpack, writeback, FidelityFX, pipelines. Son la base de cobertura; no se sustituyen por los forks.

---

## 4. Selección de perfil

[PROPUESTO] La clasificación es por vendor/device y capacidades, nunca por nombre de fichero.

| Perfil | Condición | Consecuencia |
|---|---|---|
| `AMD_RDNA3` | vendor `0x1002`, device en la familia Navi 3x | Bits de descriptor AMD + bandas `belobug` + libro `7900xtx` |
| `AMD_RDNA4` | vendor `0x1002`, device en la familia Navi 4x | Bits de descriptor AMD + guard `belobug` + umbrales `belobug` |
| `AMD_OTHER` | vendor `0x1002`, otro device | Bits AMD, sin prometer bandas RDNA3 |
| `ADRENO` | vendor `0x5143` (Qualcomm) | Unión portable de las tres; sin mesh si no hay extensión; sin FSR4 si < Vulkan 1.2 |
| `GENERIC` | cualquier otro | Unión portable; sin bits AMD |
| `UNKNOWN` | sin datos | Unión portable; se registra como desconocido |

`layers` es **siempre** `MAIN|RDNA3|RDNA4` en todos los perfiles.

---

## 5. Enchufe obligatorio

1. `vendor\gpu\gpu_law.h` / `gpu_law.c`: módulo sin libc, compilable con gcc y con clang NDK aarch64.
2. `build\d3d12\proxy.c`, en `px_init()`: `gpu_law_select()` + `gpu_law_announce()`.
3. `px_gpu_law_env()`: el backend Vulkan entrega vendor, device, versión de API, VRAM y extensiones en cuanto crea el dispositivo físico.
4. `px_gpu_law()`: devuelve el plan activo para que el resto del backend lo consulte; no se duplican constantes.
5. El log de arranque debe contener una línea `gpu-law: profile=... layers=...`.

---

## 6. Criterios de aceptación

- [MEDIDO] `gpu_law.c` compila sin warnings con `gcc -std=c11 -Wall -Wextra -Werror`.
- [MEDIDO] Cross-compila con `clang --target=aarch64-linux-android21 -c`.
- [MEDIDO] Vectores de prueba: bandas 68/75/85, 82/90, RAM 2/4 GiB, `room()`, `keep_shown`, crash `<0x10000`, lista negra.
- [PENDIENTE] Línea `gpu-law:` en el log de arranque real.
- [PENDIENTE] Perfil `ADRENO` ejecutado en el 642L.
- [PENDIENTE] Guard de compilación ejercitado con un pipeline que caiga de verdad.

---

## 7. Lo que esta ley no hace

- No traduce DXIL a SPIR-V por sí sola.
- No sustituye el replay COM.
- No promete que un Adreno acepte mesh shaders.
- No convierte FSR4 ML en portable.
- No autoriza a tocar el `.exe` ni a ejecutarlo.

---

## 8. Referencias

- `vendor\gpu\inventory.json` — inventario y hashes de las tres capas.
- `vendor\gpu\gpu_law.json` — ledger máquina-legible de esta ley.
- `vendor\gpu\gpu_law.h`, `gpu_law.c`, `gpu_law_test.c` — implementación y vectores.
- `build\tmp\gpu_diffs\AB_crates_victory-gpu_src_pipeline_make.rs` — delta completo del guard.
- `build\tmp\gpu_diffs\AB_crates_victory-gpu_src_host.rs` — delta de umbrales.
- `build\tmp\gpu_diffs\AB_crates_victory-gpu_src_descriptor_host.rs` — delta de `room_lately()`.
