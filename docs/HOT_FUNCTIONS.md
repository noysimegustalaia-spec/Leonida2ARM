# Ranking estático de funciones calientes — `game.exe`

**Fecha:** 2026-11-23
**Binario:** `<GTA6_GAME_EXE>` (120.181.760 B, SHA-256 `E95020B2…D5A08993`)
**Naturaleza:** análisis **estático**. El `.exe` no se ha ejecutado ni emulado.
**Herramientas:** `llvm-objdump`, Capstone 5.0.7, parser propio de PE/`.pdata`, Ghidra 12.1.4 (decompilación quirúrgica de 20 funciones), NDK clang 19.0.1.

---

## 1. Qué se ha medido y qué no

Lo que **sí** está medido:

- 299.257 funciones con unwind info en `.pdata`.
- 26.723.593 instrucciones desensambladas.
- Tamaño, número de instrucciones, instrucciones dentro de bucles (back-edges), densidad vectorial, sitios atómicos (`lock`/`cmpxchg`/`xadd`), llamadas directas y fan-in directo de cada función.
- Strings referenciadas, imports llamados, vtables RTTI y pseudocódigo de las 20 primeras.

Lo que **no** se puede medir sin ejecutar el juego:

- Tiempo de CPU/GPU real por función.
- Frecuencia real de llamada por frame.
- Contención real de locks.
- Qué funciones dominan el frame en la Xbox Series X|S.

Por tanto, este ranking es un **proxy estático**, no un perfil. Un parser de 129 KB que se ejecuta una vez al cargar puede salir nº 12 y no costar nada por frame; un allocator de 12 KB llamado 1.807 veces sí puede costar. La columna “fase” de la tabla separa ambos casos con la evidencia disponible.

### Fórmula usada

```
score = (insns + 4·loop_insns) · (1 + min(fan_in,64)/8)
        + 60·atomic_sites
        + 6·calls
        + 0.25·vector_insns
```

El peso fuerte está en trabajo dentro de bucles y en fan-in. Los atómicos pesan porque implican contención potencial. Es una elección deliberada: en un juego, el coste suele estar en bucles y en estructuras compartidas, no en funciones grandes de inicialización.

---

## 2. Cobertura del ranking

| Corte | Funciones | Bytes | Instrucciones | % de 26,72 M insns | Atómicos | Llamadas |
|---|---:|---:|---:|---:|---:|---:|
| Top 20 | 20 | 980.517 | 207.103 | 0,78 % | 844 | 16.665 |
| Top 50 | 50 | 1.628.513 | 349.404 | 1,31 % | 2.783 | 25.245 |
| Top 100 | 100 | 2.302.041 | 492.739 | 1,84 % | 3.920 | 33.267 |
| Top 200 | 200 | 3.317.330 | 708.437 | 2,65 % | 5.475 | 44.758 |
| Top 500 | 500 | 5.420.517 | 1.155.881 | 4,33 % | 8.905 | 67.057 |

El top 200 concentra el 2,65 % de las instrucciones estáticas. Eso **no** significa que sea el 2,65 % del tiempo: precisamente porque el ranking prioriza bucles y fan-in, es esperable que concentre bastante más tiempo que su peso en bytes.

---

## 3. Top 20 con interpretación

La columna “fase” es una hipótesis basada en evidencia (strings, imports, forma del código, llamadas a registro por hash). No es una medición.

| # | RVA | Bytes | Insns | Bucle | Vec | Atóm | Fan-in | Interpretación | Fase |
|---:|---|---:|---:|---:|---:|---:|---:|---|---|
| 1 | `0x04e40a00` | 12.078 | 2.541 | 2.512 | 64 | 144 | 1.807 | TLS + 144 atómicos + `vcvtps2ph`/`vcvtdq2ps`; familia con `0x04fe4920`, `0x04fc1290`. Runtime por hilo con CAS y conversión vectorial. Candidato a allocator/transform packer, **no confirmado**. | runtime |
| 2 | `0x01f128f0` | 88.196 | 19.186 | 16.081 | 0 | 4 | 1 | Cluster `0x1ef8b50–0x1f45850`, 2.109 llamadas, sin vectores. Ghidra: timeout. Parser/serializador generado. | load |
| 3 | `0x00096f50` | 93.281 | 16.319 | 16.066 | 9.967 | 0 | 1 | Kernel vectorial: 620 `vbroadcastss`, 633 `vshufps`, 478 FMA, `atan2f`. Animación/audio/física. | runtime |
| 4 | `0x03873b60` | 41.497 | 9.448 | 9.342 | 1.069 | 582 | 1 | 582 atómicos, `PAUSE`, TLS, `memcpy/memmove`. Estructura concurrente o allocator de contención alta. | runtime |
| 5 | `0x027252a0` | 63.078 | 13.562 | 13.095 | 33 | 0 | 1 | Registra callbacks por hash (`0x99552c76`, `0x17b1caa1`, `0x1192d233`) y usa `EnterCriticalSection`. Registro de eventos/nativos. | load/init |
| 6 | `0x03f599a0` | 66.338 | 14.384 | 9.656 | 6 | 0 | 1 | 2.079 llamadas, sin imports, 9,6k insns en bucle. Dispatcher/registro generado. | load/init |
| 7 | `0x04fe4920` | 7.160 | 1.497 | 1.468 | 20 | 68 | 172 | Mismo prólogo exacto que nº 1 (`param_1[1] & ~0xf`, `vcvtps2ph`, TLS). Familia del mismo runtime. | runtime |
| 8 | `0x03910450` | 71.216 | 15.115 | 8.343 | 42 | 0 | 1 | 1.760 llamadas, sin imports. Dispatcher generado. | load/init |
| 9 | `0x021d0cf0` | 55.549 | 11.993 | 8.744 | 35 | 0 | 1 | 1.236 llamadas, `memcpy/memset`. Carga/serialización. | load |
| 10 | `0x01c58950` | 62.360 | 13.838 | 9.262 | 4.219 | 0 | 1 | `sinf/cosf/powf`, 548 FMA, 672 `vbroadcastss`. Kernel matemático (audio o animación). | runtime |
| 11 | `0x017cbb00` | 62.700 | 13.981 | 9.095 | 4.193 | 0 | 1 | Duplicado casi exacto de nº 10 (dos instancias de plantilla o dos canales). | runtime |
| 12 | `0x01f45850` | 129.632 | 28.252 | 0 | 0 | 0 | 1 | 3.869 llamadas, 0 bucles, 129 KB. Mismo cluster que nº 2. Parser generado de datos. Ghidra: timeout. | load |
| 13 | `0x0096d100` | 9.808 | 1.868 | 1.810 | 1.450 | 0 | 38 | 207 `vbroadcastss`, 178 `vmulps`, 131 `vshufps`, 80 `vblendps`, 73 FMA, 20 `vrsqrtps`. Kernel float4/matriz. | runtime |
| 14 | `0x04e80070` | 36.550 | 8.161 | 8.123 | 424 | 0 | 1 | 417 `and`, 374 `shr`, 414 llamadas. Manipulación de bits / hash / serialización. | runtime/load |
| 15 | `0x02763010` | 34.028 | 8.312 | 8.290 | 396 | 0 | 1 | Strings `common:/data/ModelTags.meta`, `ModelTagMappings.meta`; 1.347 saltos, 590 `shl`. Parser de metadatos. | load |
| 16 | `0x01d7b380` | 23.160 | 5.313 | 5.263 | 0 | 0 | 5 | Tabla hash con máscara `0xd3cdcac8` y centinela `0x4672013ed3cdcac8`; guard de init global. Búsqueda/registro. | init/runtime |
| 17 | `0x04f048e0` | 38.322 | 8.022 | 7.945 | 3.248 | 0 | 1 | 333 `vhaddps`, 328 `vmulps`, 206 FMA, 63 `vrsqrtps`. DSP/audio o blend de animación. | runtime |
| 18 | `0x032f00f0` | 45.626 | 7.351 | 7.162 | 29 | 0 | 0 | 1.644 llamadas, 2.493 `lea`, constante `0x55bb7816`. Dispatcher/registro generado. Ghidra: buffer excedido. | load/init |
| 19 | `0x04fc1290` | 3.821 | 941 | 920 | 30 | 46 | 104 | 46 atómicos, 104 llamadas. Familia runtime de nº 1/7. | runtime |
| 20 | `0x00ff0120` | 36.117 | 7.019 | 6.989 | 769 | 0 | 1 | TLS, 550 llamadas, 286 `vzeroupper`. Runtime vectorial / math library. | runtime |

### Lo importante del top 20

1. **El nº 1 no es el renderer.** Es una función de 12 KB con 144 atómicos y 1.807 llamadores. Eso es infraestructura runtime, no un pase de render.
2. **El cluster de 0x1ef8b50–0x1f45850 es el mayor bloque de código del top**: ~350 KB y ~100.000 instrucciones, con miles de llamadas y sin vectores. Tiene strings de `"Flee Decisions Tuning"`, `"Animals"`, `"Behaviour Actions"`, `"A.I."`. Es **carga/parseo de tuning de IA**, no un bucle de frame.
3. **Los kernels matemáticos reales** son `0x00096f50`, `0x01c58950/0x017cbb00`, `0x0096d100`, `0x04f048e0`. Estos sí son candidatos a coste por frame.
4. **La contención** está en `0x03873b60` (582 atómicos), `0x024de8b0` (330), `0x0387fc40` (275), `0x0124f690` (262), `0x038289a0` (261), `0x026da030` (232). Es el grupo que más importa para el objetivo de latencia.
5. **Ghidra confirma** que `0x027252a0` registra callbacks por hash, `0x02763010` parsea `ModelTags.meta` y `0x01d7b380` hace una búsqueda en tabla hash con centinela. Tres etiquetas con evidencia, no adivinadas.

---

## 4. Top 50 (compacto)

| # | RVA | Bytes | Insns | Bucle | Vec | Atóm | Llamadas | Fan-in | Categoría |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | `0x04e40a00` | 12.078 | 2.541 | 2.512 | 64 | 144 | 115 | 1.807 | runtime/TLS+CAS |
| 2 | `0x01f128f0` | 88.196 | 19.186 | 16.081 | 0 | 4 | 2.109 | 1 | parser IA |
| 3 | `0x00096f50` | 93.281 | 16.319 | 16.066 | 9.967 | 0 | 87 | 1 | kernel vectorial |
| 4 | `0x03873b60` | 41.497 | 9.448 | 9.342 | 1.069 | 582 | 196 | 1 | contención/allocator |
| 5 | `0x027252a0` | 63.078 | 13.562 | 13.095 | 33 | 0 | 1.428 | 1 | registro de eventos |
| 6 | `0x03f599a0` | 66.338 | 14.384 | 9.656 | 6 | 0 | 2.079 | 1 | dispatcher generado |
| 7 | `0x04fe4920` | 7.160 | 1.497 | 1.468 | 20 | 68 | 79 | 172 | runtime/TLS+CAS |
| 8 | `0x03910450` | 71.216 | 15.115 | 8.343 | 42 | 0 | 1.760 | 1 | dispatcher generado |
| 9 | `0x021d0cf0` | 55.549 | 11.993 | 8.744 | 35 | 0 | 1.236 | 1 | carga/serialización |
| 10 | `0x01c58950` | 62.360 | 13.838 | 9.262 | 4.219 | 0 | 191 | 1 | kernel matemático |
| 11 | `0x017cbb00` | 62.700 | 13.981 | 9.095 | 4.193 | 0 | 194 | 1 | kernel matemático |
| 12 | `0x01f45850` | 129.632 | 28.252 | 0 | 0 | 0 | 3.869 | 1 | parser IA |
| 13 | `0x0096d100` | 9.808 | 1.868 | 1.810 | 1.450 | 0 | 41 | 38 | kernel float4 |
| 14 | `0x04e80070` | 36.550 | 8.161 | 8.123 | 424 | 0 | 414 | 1 | hash/bits |
| 15 | `0x02763010` | 34.028 | 8.312 | 8.290 | 396 | 0 | 16 | 1 | parser meta |
| 16 | `0x01d7b380` | 23.160 | 5.313 | 5.263 | 0 | 0 | 546 | 5 | tabla hash |
| 17 | `0x04f048e0` | 38.322 | 8.022 | 7.945 | 3.248 | 0 | 84 | 1 | DSP/matemático |
| 18 | `0x032f00f0` | 45.626 | 7.351 | 7.162 | 29 | 0 | 1.644 | 0 | dispatcher generado |
| 19 | `0x04fc1290` | 3.821 | 941 | 920 | 30 | 46 | 27 | 104 | runtime/CAS |
| 20 | `0x00ff0120` | 36.117 | 7.019 | 6.989 | 769 | 0 | 550 | 1 | math library |
| 21 | `0x01127fb0` | 17.379 | 4.093 | 4.050 | 194 | 0 | 318 | 8 | Scaleform UI |
| 22 | `0x01f28180` | 120.524 | 26.198 | 14 | 0 | 0 | 2.714 | 0 | parser IA |
| 23 | `0x050387a0` | 9.951 | 2.548 | 2.532 | 362 | 0 | 34 | 18 | hash/compare |
| 24 | `0x0596b5e0` | 28.724 | 6.590 | 6.541 | 0 | 0 | 704 | 1 | blend/material |
| 25 | `0x05072460` | 4.370 | 910 | 860 | 67 | 3 | 50 | 76 | runtime |
| 26 | `0x053664e0` | 4.327 | 883 | 858 | 10 | 0 | 80 | 79 | runtime |
| 27 | `0x00379cb0` | 7.385 | 1.728 | 913 | 4 | 119 | 71 | 39 | contención |
| 28 | `0x024de8b0` | 15.309 | 3.845 | 3.733 | 31 | 330 | 68 | 0 | contención |
| 29 | `0x028b05e0` | 29.650 | 6.895 | 6.878 | 47 | 0 | 701 | 0 | serialización |
| 30 | `0x038289a0` | 17.023 | 3.952 | 3.891 | 316 | 261 | 113 | 1 | contención |
| 31 | `0x03de2550` | 30.299 | 7.330 | 7.286 | 472 | 0 | 157 | 0 | runtime |
| 32 | `0x028a13e0` | 28.098 | 6.552 | 6.535 | 47 | 0 | 663 | 0 | serialización |
| 33 | `0x0061d090` | 23.526 | 4.332 | 3.928 | 1.707 | 8 | 174 | 5 | kernel vectorial |
| 34 | `0x03ca5090` | 23.164 | 4.680 | 4.187 | 2.241 | 0 | 189 | 4 | kernel vectorial |
| 35 | `0x0124f690` | 12.604 | 3.145 | 3.108 | 9 | 262 | 57 | 1 | contención |
| 36 | `0x0387fc40` | 11.685 | 2.972 | 2.909 | 0 | 275 | 43 | 1 | contención |
| 37 | `0x026da030` | 13.424 | 3.294 | 3.186 | 65 | 232 | 104 | 1 | contención |
| 38 | `0x05c875b0` | 26.776 | 5.301 | 5.286 | 558 | 0 | 386 | 1 | runtime |
| 39 | `0x00b308f0` | 30.030 | 5.792 | 5.432 | 4.263 | 0 | 0 | 1 | kernel vectorial |
| 40 | `0x02f247d0` | 30.030 | 5.792 | 5.432 | 4.263 | 0 | 0 | 1 | kernel vectorial (duplicado) |
| 41 | `0x05955ac0` | 25.154 | 5.177 | 5.111 | 61 | 69 | 323 | 0 | runtime |
| 42 | `0x017bd7f0` | 22.344 | 4.310 | 4.060 | 395 | 0 | 508 | 3 | runtime |
| 43 | `0x04e44170` | 8.382 | 1.720 | 1.688 | 235 | 72 | 78 | 17 | runtime/CAS |
| 44 | `0x011bdf50` | 4.852 | 1.003 | 973 | 443 | 0 | 13 | 41 | kernel vectorial |
| 45 | `0x02aacb90` | 15.646 | 4.251 | 4.193 | 240 | 0 | 87 | 3 | runtime |
| 46 | `0x0386c750` | 13.332 | 3.128 | 3.084 | 354 | 192 | 57 | 1 | contención |
| 47 | `0x01cdeb00` | 26.692 | 5.170 | 4.641 | 1.403 | 0 | 355 | 1 | kernel vectorial |
| 48 | `0x04e00000` | 12.366 | 2.410 | 2.379 | 314 | 0 | 278 | 10 | runtime |
| 49 | `0x02611090` | 19.691 | 5.204 | 4.916 | 339 | 0 | 78 | 1 | runtime |
| 50 | `0x05194b30` | 15.259 | 3.096 | 3.035 | 128 | 116 | 177 | 2 | contención |

El listado completo hasta el top 200 está en `build/recomp/top200.csv`.

---

## 5. Clusters identificados

### 5.1 Parser de tuning de IA — `0x1ee5670` … `0x1f45850`

Evidencia:

- `0x01ee5670` referencia `"Flee Decisions Tuning"`.
- `0x01e2b0f0` referencia `"Animals"`, `"Behaviour Actions"`, `"A.I."`.
- `0x01ef8b50`, `0x01f04cd0`, `0x01f128f0`, `0x01f28180`, `0x01f45850` son contiguos, de 49–129 KB, con 1.386–3.869 llamadas y **cero** instrucciones vectoriales.
- La forma es la de un parser/serializador generado: miles de llamadas pequeñas, sin bucles vectoriales, con `movzx`/`mov`/`lea` dominantes.

Conclusión: es el mayor bloque de código del top por tamaño, pero es **load-time**. No debe ser la primera prioridad de recompilación para el objetivo de latencia.

### 5.2 Runtime con TLS y CAS — `0x04e40a00`, `0x04fe4920`, `0x04fc1290`, `0x04e44170`

Evidencia:

- Acceso a `GS:[0x58]` + `__tls_index`.
- 46–144 instrucciones atómicas.
- `vcvtps2ph` / `vcvtdq2ps` (conversión float↔half/int).
- Fan-in alto (1.807 en el nº 1).
- `0x04e40a00` y `0x04fe4920` comparten prólogo exacto.

Conclusión: misma familia de runtime. Es el grupo más importante para latencia porque combina alta frecuencia de llamada con contención.

### 5.3 Contención — `0x03873b60` y compañía

- `0x03873b60`: 582 atómicos, 9.342 insns en bucle, `PAUSE`, TLS, `memcpy/memmove`.
- `0x024de8b0`: 330 atómicos, 3.733 en bucle.
- `0x0387fc40`: 275; `0x0124f690`: 262; `0x038289a0`: 261; `0x026da030`: 232.

Conclusión: estructuras concurrentes (allocator, cola de trabajos, mapas). En ARM64, `lock cmpxchg` → `CASAL`; `pause` → `YIELD`. Cortex-A78/A55 soportan LSE (ARMv8.2), pero **no está verificado en el dispositivo**. Hay que probar `atomics` en `/proc/cpuinfo`.

### 5.4 Kernels matemáticos

- `0x00096f50`: 9.967 vectoriales, 620 broadcasts, 633 shuffles, 478 FMA, `atan2f`.
- `0x01c58950` / `0x017cbb00`: 4.219/4.193 vectoriales, 548 FMA, `sinf/cosf/powf`.
- `0x0096d100`: 1.450 vectoriales, 207 broadcasts, 178 `vmulps`, 131 `vshufps`, 80 `vblendps`, 73 FMA, 20 `vrsqrtps`.
- `0x04f048e0`: 333 `vhaddps`, 328 `vmulps`, 206 FMA, 63 `vrsqrtps`.
- `0x00b308f0` / `0x02f247d0`: 4.263 vectoriales cada uno, duplicados exactos.

Conclusión: son los candidatos reales a coste por frame. En ARM64, AVX de 256 bits se parte en dos registros NEON de 128 bits; FMA mapea a `FMLA`. Es donde el traductor necesita más cobertura ISA.

### 5.5 UI y metadatos

- `0x01127fb0`: `scaleform.gfx`, `fmod`, `strncmp`; Scaleform UI.
- `0x0596b5e0`: strings `"normal"`, `"alpha"`, `"multiply"`; parser de blend states/materiales.
- `0x02763010`: `ModelTags.meta`, `ModelTagMappings.meta`; parser de metadatos.

Conclusión: load-time o UI, no render pesado.

### 5.6 Registro por hash

- `0x027252a0`: registra callbacks con hashes `0x99552c76`, `0x17b1caa1`, `0x1192d233` mediante `FUN_141c86590(hash, 0)`.
- `0x01d7b380`: tabla hash con máscara `0xd3cdcac8` y centinela `0x4672013ed3cdcac8`.

Conclusión: sistema de eventos/nativos y registro de handlers. Init-time, con búsquedas en runtime.

---

## 6. Ghidra: qué se hizo exactamente

- Importación del PE con `-noanalysis` (sin auto-análisis de 299.257 funciones).
- Creación manual de las 20 funciones top a partir de `.pdata` (start/size).
- Desensamblado y decompilación con `DecompInterface`.
- Resultado: **17/20 decompiladas**; 3 fallos:
  - `0x01f128f0`: timeout del decompilador (88 KB, 19k insns).
  - `0x01f45850`: timeout (129 KB, 28k insns).
  - `0x032f00f0`: buffer de respuesta excedido (45 KB).
- Salida: `build/recomp/ghidra_top.c` (6,1 MB).

No se usó Ghidra para el ranking completo porque analizar 120 MB con auto-análisis habría tardado horas y no habría añadido precisión al ranking. Se usó donde aporta: pseudocódigo de las funciones que dominan el score.

---

## 7. Qué significa para el port

1. **No recompilar primero los parsers de IA.** Son el 350 KB más grande del top, pero se ejecutan al cargar. Recompilarlos da sensación de progreso y no mejora el frame.
2. **Prioridad real de latencia:** `0x04e40a00` y familia, `0x03873b60` y familia, y los kernels matemáticos. Ahí es donde el traductor x86-64→C→ARM64 necesita cubrir AVX/FMA y CAS.
3. **El traductor actual (S2 + `call` + RIP-relative) cubre el 79,6 % de las funciones**, pero no cubre AVX2/BMI completo. Para estos kernels hace falta:
   - AVX de 256 bits → dos NEON de 128 bits.
   - `vfmadd*` → `FMLA`.
   - `vshufps`/`vpermps` → `TBL`/`ZIP`/`UZP`.
   - `vrsqrtps`/`vrcpps` → `FRSQRTE`/`FRECPE` + refinamiento.
   - `lock cmpxchg` → `CASAL`; `pause` → `YIELD`.
4. **Para Phase 0 nada de esto cambia el APK actual.** Phase 0 no ejecuta lógica del juego: es el renderer Vulkan propio. Este ranking es para la fase de recompilación, no para el entregable de 30 fps.

---

## 7b. Reachability y direcciones tomadas (medido)

Dos análisis nuevos, ambos estáticos, responden a la pregunta “¿estas funciones se ejecutan por frame?” con más precisión que el tamaño.

### 7b.1 Call graph directo desde el entry point

Desde `0x56a1ec8`:

| Métrica | Valor |
|---|---:|
| Funciones alcanzables | **117** de 299.257 (0,04 %) |
| Bytes alcanzables | 24.656 |
| Instrucciones alcanzables | 6.538 |
| Profundidad máxima | 12 |
| SCCs | 117 |
| Funciones en ciclos | **0** |

El grafo se corta en la frontera de imports. Ejemplos medidos:

- `0x00019b30`: `call qword ptr [rip+0x677997e]` → `0x1467934b8`, luego `jmp qword ptr [rip+0x6779989]` → `0x1467934d8`.
- `0x02214c10`: `call qword ptr [rip+0x457eda3]` → `0x1467939c0`.

Son thunks de la IAT, no código del juego. El `main` real se alcanza por un puntero de función o un callback de hilo que no está en el grafo directo. **Conclusión: la reachability desde el entry no sirve para separar load-time de per-frame mientras no se resuelvan imports y entradas de hilo.**

### 7b.2 Direcciones de función almacenadas en datos estáticos

Escaneados 15.490.602 B de `.rdata`, `.data` y `.tls`:

| Métrica | Valor |
|---|---:|
| Punteros de 8 B hacia `.text` | 529.042 |
| Punteros a inicio de función | 160.672 |
| Funciones distintas referenciadas | **53.211** (17,8 %) |
| Punteros dentro de función (no inicio) | 713 en 48 funciones |

Reparto: `.rdata` 160.599, `.data` 72, `.tls` 1.

Las top-20 del ranking **no aparecen** en esas tablas:

| # | RVA | Refs en datos |
|---:|---|---:|
| 1 | `0x04e40a00` | 0 |
| 2 | `0x01f128f0` | 0 |
| 3 | `0x00096f50` | 0 |
| 4 | `0x03873b60` | 0 |
| 5 | `0x027252a0` | 0 |
| 6 | `0x03f599a0` | 0 |
| 7 | `0x04fe4920` | 0 |
| 8 | `0x03910450` | 0 |
| 9 | `0x021d0cf0` | 0 |
| 10 | `0x01c58950` | 0 |
| 11 | `0x017cbb00` | 0 |
| 12 | `0x01f45850` | 0 |
| 13 | `0x0096d100` | 0 |
| 14 | `0x04e80070` | 0 |
| 15 | `0x02763010` | 0 |
| 16 | `0x01d7b380` | 0 |
| 17 | `0x04f048e0` | 0 |
| 18 | `0x032f00f0` | 1 |
| 19 | `0x04fc1290` | 0 |
| 20 | `0x00ff0120` | 0 |

Interpretación: **no son destinos de vtable ni callbacks registrados**. Se llaman de forma directa. Por eso el despacho indirecto del traductor no las desbloquea: lo que las bloquea es que el grafo directo está fragmentado y su componente no toca el entry.

Lo que sí desbloquea el despacho indirecto son las **53.211 funciones con dirección tomada**, que son los candidatos reales a `call [reg+disp]` / `call [rip+X]` en vtables y tablas. Esa es la población a la que hay que apuntar cuando se traduzca un subsistema cerrado.

### 7b.3 Qué cambia en el plan

1. El “call graph desde el entry” **no** es la bala de plata que se esperaba: sin resolver imports y el thread start, solo cubre 117 funciones.
2. Para clasificar las top-20 hay que usar otra vía: quién las llama directamente (1.333 llamadores en `0x04e40a00`) y en qué componente débilmente conexa viven.
3. El despacho indirecto del traductor sigue siendo necesario, pero su valor está en las 53.211 funciones con dirección tomada, no en las top-20.
4. El siguiente análisis útil es **componentes débilmente conexas** del grafo directo completo (622.013 aristas): identifica el “continente” de cada subsistema y sus funciones raíz (sin llamadores), que son las entradas reales de cada subsistema.

---

## 8. Próximos pasos concretos

1. **Call graph desde el entry point** (`0x56a1ec8`) y detección de ciclos: identificar las funciones que están dentro del bucle de frame. Eso separa definitivamente load-time de per-frame.
2. **Decompilar los 3 timeouts** con más tiempo o con `DecompilerParameterID` desactivado, o por rangos.
3. **Recompilar primero** `0x04e40a00`, `0x03873b60`, `0x0096d100` y `0x00096f50`; son el 80/20 del coste potencial y ejercitan todo el traductor (TLS, CAS, AVX, FMA).
4. **Tests wasm32 + Node** con vectores sintéticos para validar la semántica de AVX/FMA antes de ARM64.
5. **Medir en dispositivo** cuando vuelva el teléfono: `atomics` en `/proc/cpuinfo`, `latency.ps1`, A/B `pacer=0`, soak de 20 min.

---

## 9. Salvedades

- “Runtime” y “load” son **hipótesis basadas en evidencia**, no mediciones.
- El fan-in es de llamadas **directas**; las llamadas indirectas (vtables, punteros a función) no se contabilizan.
- Los atómicos incluyen `lock`, `cmpxchg`, `xadd`; no se ha medido contención real.
- Las instrucciones dentro de bucles se calculan por back-edges; bucles con múltiples entradas pueden sobreestimarse.
- El binario no se ha ejecutado. Cualquier afirmación de tiempo real sería inventada.
