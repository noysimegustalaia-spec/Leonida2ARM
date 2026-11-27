# Recompilador x86-64 → C → ARM64 — estado y validación

**Fecha:** 2026-11-23
**Objetivo:** ejecutar lógica original de `game.exe` en ARM64/Android sin emulación, con parches invisibles.
**Naturaleza:** el `.exe` **no se ejecuta ni se emula**. Todo lo de este documento es traducción estática y pruebas con vectores sintéticos.

---

## 1. Arquitectura elegida

```
game.exe (.text x86-64)
        │  Capstone 5.0.7 + parser PE/.pdata
        ▼
recomp.py  ──►  C (una función C por función x86)
        │         runtime.h: registros, flags, memoria RVA, AVX/SSE
        ├──► wasm32  ──►  Node   (pruebas semánticas, rápidas y deterministas)
        └──► aarch64 ──►  .o     (NDK clang 19.0.1, código real para Android)
```

Decisiones:

- **RVA, no direcciones absolutas.** El código generado usa offsets desde la base de imagen; el mismo C corre en host, wasm y ARM64.
- **Sin libc en el runtime.** Bucles de bytes; `memset/memcpy` solo aparecen si el compilador los introduce (se enlazan desde `nolibc.c` en pruebas).
- **C como IR.** No se genera ARM64 directamente todavía: primero se valida semántica en wasm, luego se compila el mismo C a ARM64. Eso separa “traduje mal el x86” de “generé mal el ARM64”.

---

## 2. Cobertura medida del traductor

Sobre las **299.257** funciones con unwind info en `.pdata`:

| Resultado | Funciones | % |
|---|---:|---:|
| Soportadas por el traductor actual | 206.612 | 69,04 % |
| Descartadas por ISA no cubierta | 33.063 | 11,05 % |
| Descartadas por TLS | 11.357 | 3,80 % |
| Descartadas por tamaño | 32.103 | 10,73 % |
| Descartadas por `lock`/atomics | 16.122 | 5,39 % |

Bytes candidatos: **23.330.159** (22,25 MiB). El resto de `.text` (99,88 MB) no es traducible con la versión actual.

Clases ISA (medido antes, sigue vigente):

- **99,16 %** de las funciones necesitan SSE/AVX o instrucciones especiales.
- **1.133** funciones (132.981 B) son traducibles con un traductor escalar v1.
- **120** funciones quedan fuera del ISA v1; **7** usan `lock`; **2** usan TLS.

Conclusión: un traductor solo escalar no sirve. El mínimo realista es **SSE4.2 + AVX + AVX2 + FMA + BMI1/2**, más `lock` → LSE y TLS → `__thread`.

---

## 3. Qué se ha ejecutado de verdad

### 3.1 Prueba semántica del runtime (wasm32 + Node)

`tools/recomp/selftest.c` + `run_selftest.js`:

```
PASS 143/143 checks
```

Cubre, con valores esperados calculados a mano según el manual de Intel:

- escrituras de 8/16/32/64 bits y zero-extension de 32 bits;
- `PF`, `AF`, `CF`, `OF`, `SF`, `ZF` en suma/resta de 8 y 32 bits;
- `inc`/`dec` preservando `CF`;
- `imul` y detección de desbordamiento;
- `shl`/`shr`/`sar`, máscara de contador a 5 bits;
- `vaddps/subps/mulps/divps/minps/maxps` en 8 lanes;
- `vaddss` preservando lanes altas;
- `vshufps` (incluido `0x1b` = reverse), `vblendps`, `vblendvps`, `vcmpps`;
- `vucomiss` con NaN (`ZF=PF=CF=1`);
- `vhaddps` por lane de 128 bits;
- `vpackssdw` con saturación;
- `vbroadcastss`, `vload/vstore`, fallo fuera de rango, `vzeroupper`;
- FMA en órdenes 132/213/231 y FMS;
- `xr_rd/xr_wr` little-endian y `xr_missing`;
- `xr_indirect`: acierto en tabla, normalización de dirección absoluta (`0x14…` → RVA) y fallo con `halt`.

**Bug real encontrado y corregido:** `xr_vpackssdw` empaquetaba entrelazado (`a0,b0,a1,b1…`) en vez de por lane de 128 bits (`a0..a3, b0..b3`). El test lo detectó; la implementación se corrigió en `runtime.h`. Sin esta prueba, cualquier kernel que use `packssdw` habría producido datos sutilmente corruptos, sin crash.

### 3.2 Smoke test de funciones traducidas (wasm32 + Node)

Se tradujeron **50** funciones reales; 49 OK, 1 fallo (`indirect jmp`). El smoke test ejecuta las 49 con pila válida y registros deterministas:

```
ran=49 faults=0 halts=13 rc=0
PASS smoke
```

- **0 faults**: ninguna lectura/escritura fuera del espacio mapeado.
- **13 halts**: `xr_missing` en tail calls indirectos que el traductor aún no resuelve. Es el comportamiento diseñado: se detiene y registra la RVA, no ejecuta basura.
- Dos thunks verificados contra su desensamblado exacto:
  - `f_55e2fb3` = `add rsp,0x20 ; pop rbx ; ret` → `rbx = [rsp+0x20]`, `rsp += 0x28`.
  - `f_55e3582` = `mov rbp,[rsp+0x40]` → `rbp = [rsp+0x40]`.

### 3.3 Compilación ARM64 real

```
recomp.o: elf64-littleaarch64, 12.672 B
```

Desensamblado con `llvm-objdump`: `ldr`, `cset`, `add`, `lsr`, `eor`, `strb`… Es código AArch64 real, no un stub. El mismo C compila para `aarch64-linux-android21` con el clang del NDK 28c (19.0.1).

---

## 4. Qué falta para que esto sea útil

Por orden de impacto:

1. **Llamadas indirectas.** Implementado un despacho por tabla ordenada + búsqueda binaria (`xr_indirect`, `xr_dispatch_table`), que normaliza direcciones absolutas (`0x14…`) a RVA. Si el destino no está traducido, halta con la RVA. Falta validarlo sobre código real: la re-traducción con el emisor nuevo está pendiente. Además, el call graph demuestra que las top-20 **no** son destinos indirectos (0 referencias en datos estáticos), así que esto desbloquea a las **53.211 funciones con dirección tomada**, no a los kernels del ranking.
2. **AVX2 completo.** Hoy hay AVX/AVX2 parcial (`vaddps`, `vshufps`, `vblendps`, FMA, `vbroadcastss`, `vpackssdw`). Faltan `vpermps`, `vpermd`, `vpgather*`, `vpsllvd/vpsrlvd`, `vpmaddwd`, `vphadd*`, `vrsqrtps`/`vrcpps` con refinamiento.
3. **`lock` → LSE.** `lock cmpxchg` → `CASAL`, `lock xadd` → `LDADDAL`, `pause` → `YIELD`. Requiere comprobar `atomics` en `/proc/cpuinfo` del dispositivo (Cortex-A78/A55 lo soportan, pero no está verificado en el teléfono).
4. **TLS.** `GS:[0x58]` + `__tls_index` → `__thread` de Android o un bloque TLS propio indexado por hilo. Afecta a 11.357 funciones.
5. **Presupuesto de instrucciones.** El código generado no tiene contador de pasos. Un bucle mal traducido cuelga el hilo. Añadir un `XR_TICK()` opcional (no-op en release) para pruebas.
6. **Call graph desde el entry point.** Sin él, no se sabe qué funciones están en el bucle de frame. Es el siguiente análisis, no el siguiente código.

---

## 5. Lo que este trabajo **no** demuestra

- No demuestra que el juego arranque en Android. No hay loader, ni memoria del juego mapeada, ni imports Win32 resueltos, ni GPU.
- No demuestra que el código traducido sea correcto para todas las entradas: solo para los vectores sintéticos de `selftest.c` y las 49 funciones del smoke.
- No hay comparación diferencial contra el `.exe` real, porque ejecutarlo está prohibido en este proyecto. La validación es contra el **desensamblado**, no contra el comportamiento observado.
- Los 206.612 candidatos son “traducibles por forma”, no “traducidos”. Solo 50 se han traducido y 49 ejecutado.

---

## 6. Reproducir

```powershell
# 1. Traducir 50 funciones
python tools\recomp\recomp.py <GTA6_GAME_EXE> build\recomp --limit 50 --max-size 512

# 2. Prueba semántica del runtime
clang --target=wasm32 -O2 -nostdlib -Wl,--no-entry -Wl,--export-memory `
  -I tools\recomp tools\recomp\selftest.c tools\recomp\nolibc.c -o build\recomp\selftest.wasm
node tools\recomp\run_selftest.js build\recomp\selftest.wasm

# 3. Smoke de las funciones traducidas
python tools\recomp\gen_smoke.py
clang --target=wasm32 -O2 -nostdlib -Wl,--no-entry -Wl,--export-memory `
  -I tools\recomp build\recomp\smoke.c build\recomp\recomp.c tools\recomp\nolibc.c -o build\recomp\smoke.wasm
node tools\recomp\run_smoke.js build\recomp\smoke.wasm

# 4. Objeto ARM64
clang --target=aarch64-linux-android21 -O2 -I tools\recomp `
  -c build\recomp\recomp.c -o build\recomp\recomp.o
```

Los binarios `clang.exe` y `llvm-objdump.exe` están en `android-ndk-r28c\toolchains\llvm\prebuilt\windows-x86_64\bin\`.

---

## 6b. Reachability: el muro de los imports

Medido con `tools/recomp/callgraph.py` (622.013 aristas directas):

- Desde el entry `0x56a1ec8`: **117 funciones** alcanzables (0,04 %), 24.656 B, 6.538 instrucciones, profundidad máxima 12, **0 ciclos**.
- El grafo se corta en la IAT: `0x19b30` hace `call [rip+…]` → `0x1467934b8` y `jmp [rip+…]` → `0x1467934d8`; `0x2214c10` hace `call [rip+…]` → `0x1467939c0`.
- `tools/recomp/addr_taken.py` escaneó 15,49 MB de datos: **529.042** punteros de 8 B hacia `.text`, **160.672** a inicio de función, **53.211 funciones distintas** con dirección tomada (17,8 %).
- Las top-20 del ranking tienen **0 referencias** en datos estáticos (salvo `0x032f00f0` con 1). No son destinos de vtable: se llaman directamente.

Consecuencia: la reachability desde el entry **no** clasifica load-time vs per-frame mientras no se resuelvan imports y thread start. El despacho indirecto del traductor es necesario para las 53.211 funciones con dirección tomada, pero no cambia el estatus de los kernels del top-20.

---

## 6c. Traduccion completa y runtime NEON (2026-11-23)

- `tools/recomp/translate_all.ps1` trocea el binario en **11 chunks de 20.000 funciones** (220.000 de las 215.630 candidatas; el resto son descartes por ISA/TLS/lock/tamano). Es reanudable: si `recomp.c` existe, salta el chunk.
- El primer intento tardaba ~28 min por chunk porque cada uno volvia a ejecutar `llvm-objdump -d` sobre los 120 MB. Ahora `llvm-objdump` se ejecuta **una sola vez** a `build/full/disasm.txt` y los chunks lo leen via `RECOMP_DISASM`. El coste por chunk baja a lectura + parseo del texto.
- `--skip` se anadio a `recomp.py` para trocear sin reescribir el ranking. La cache de escaneo (`scan_cache.json`, 9,68 MB) se reutiliza entre chunks.
- `runtime.h` gana caminos **NEON** para las operaciones vectoriales (ver `STATUS.md` §17). El camino escalar se conserva para wasm32. Compilado para `aarch64-linux-android21` con NDK r28c: **exit 0**.
- Lo que esto **no** demuestra: que el codigo traducido se ejecute en el telefono. Sin loader, imports, heap, TLS ni hilos, los chunks son C compilable pero no un juego. La validacion sigue siendo wasm32 + vectores sinteticos + desensamblado.

---

## 7. Veredicto

El camino **x86-64 → C → ARM64** es viable para funciones individuales y ya produce código ARM64 válido. Lo que falta no es “escribir más C”: es cubrir las clases de instrucciones que usan el 99 % de las funciones (AVX2, `lock`, TLS, llamadas indirectas) y construir el call graph para saber qué merece la pena traducir.

Para Phase 0 nada de esto cambia el APK: Phase 0 es el renderer Vulkan propio y no ejecuta lógica del juego. Este trabajo es la base de la fase siguiente.
