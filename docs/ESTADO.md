# ESTADO — estado final del proyecto (cierre de publicación, 27-nov-2026)

Documento autoritativo. Si este documento contradice un log, manda el log; si
contradice el código, manda el código. Las cifras sin etiqueta no se usan.

Etiquetas: **[MEDIDO]** · **[REPORTADO]** (de un informe, sin revalidar) ·
**[ESTIMADO]** · **[HIPÓTESIS]** · **[PENDIENTE]** · **[BLOQUEADO]**.

> **Este repositorio no contiene código, binarios ni datos del juego.**
> Solo se publican código propio, herramientas de análisis y documentación.
> El ejecutable, el paquete, los assets, los shaders DXBC y los contenedores
> RPF/TTPF/XVD están excluidos y nunca se han versionado.

---

## 1. Resumen

Experimento de **recompilación estática**: las funciones x86-64 de un
ejecutable de Windows se traducen a C99 en tiempo de compilación y ese C se
compila para `aarch64-linux-android21` con el NDK. El binario original no se
ejecuta como código x86: cada función se levanta a C y se enlaza con un runtime
de invitado (`tools/recomp/runtime.h`).

El objetivo era medir si una escena del juego podía llegar a ARM64/Vulkan y a
qué coste. **No hay un primer frame del juego y no hay producto jugable.** El
trabajo se detuvo en el arranque del invitado, con 0 draw calls.

El límite actual no es un import sin implementar: es una **entrada nula en una
tabla de datos** (`[0xaad45e0] = 0`) que un getter entrega a `0x4fac3c0` y que
termina en el halt del emisor para `hlt`/`int`/`ud2`, a los **398.596 ops**. La
cadena está en el §4.

**Cifras canónicas.** Si una cifra de esta tabla difiere de su sección, manda
la sección; esta tabla es solo un índice.

| Métrica | Valor canónico |
|---|---|
| Funciones traducidas | 28.341 (26.504 cuerpos únicos de función; 0 fallos del emisor) |
| Cobertura de `.pdata` | 18.775 entradas = 6,27 % |
| Imports resueltos | 130 / 587 = 22,1 % |
| Shaders: ficheros DXBC | 26.504 extraídos; 26.503 contenedores auditados |
| Shaders: nombres únicos | 8.145; 7.751 a SPIR-V = 95,2 % |
| Contenedores con mesh stage | 9.282 (no son programas únicos) |
| Programas XCL | 24.064 (otro corpus; no comparable) |
| Último run del invitado | 398.596 ops, `halt=1`, `fault=0` |
| Draw calls | 0 |

---

## 2. Proyecto

| Elemento | Valor | Estado |
|---|---|---|
| Raíz | `<REPO>` | [MEDIDO] |
| Ejecutable | 120.181.760 B, SHA-256 `E95020B2…D5A08993`; presente en `<GTA6_GAME_EXE>` y en el paquete completo (mismo tamaño) | [MEDIDO 26-nov] |
| Paquete completo | `<GTA6_PACKAGE>`: 223.880.932.870 B = 223,88 GB (208,51 GiB), 108 archivos | [MEDIDO 26-nov] |
| Codenames internos | `Scarlett` (target), `americas` / `sub_story` (proyecto) | [REPORTADO] |
| Shaders | `shaders.rpf` 411.695.600 B, RPF9; 26.504 DXBC extraídos (254.829.515 B) | [MEDIDO 26-nov] |
| `gameos.xvd` | 348.069.888 B | [MEDIDO 26-nov] |
| Imagen del invitado | `build\run\image.bin`, 201.773.056 B, indexada por RVA | [MEDIDO] |
| Target | `aarch64-linux-android21`, NDK r28c (clang 19.0.1) | [MEDIDO] |
| Build de iteración | Windows x86-64 `-O0`, enlace con gcc de w64devkit; `gamecore.exe` 156.292.642 B | [REPORTADO] |
| Teléfono | desconectado; último `2109119DG`, Adreno 642L, Vulkan 1.1.128 | [BLOQUEADO] |

**Tamaño del paquete:** la cifra vigente es 223.880.932.870 B / 108 archivos.
Documentos históricos citan 224.001.114.630 B / 109 archivos (208,62 GiB); la
diferencia no está explicada. Se usa la medición más reciente y se re-medirá
antes de convertirla en presupuesto. [PENDIENTE]

---

## 3. Cobertura de CPU

| Dato | Valor | Estado |
|---|---|---|
| Funciones en `.pdata` | 299.257 | [MEDIDO] |
| TU principal | 26.366 funciones, 105.189.108 B de C, 30–69 s a `-O0` según medición | [MEDIDO] |
| TU extra | 1.975 funciones, 32.584.769 B (regenerado 25-nov; antes 1.976) | [MEDIDO 25-nov 22:45] |
| **Total traducido** | **28.341 funciones**, 0 fallos del emisor, 26.504 cuerpos únicos de función (métrica de traducción; no son shaders) | [MEDIDO 25-nov] |
| Delta del TU extra | faltan `f_5eaba60`, `f_5f2c810`; añadido `f_22106e0`; causa sin explicar | [PENDIENTE] |
| Cobertura | 18.775 entradas `.pdata` = 6,27 %; 5.288.552 B = 5,295 % del `.text` | [MEDIDO] |
| ISA | 280.557 de 280.575 formas limpias (99,99 %); 18 bloqueadas (`insertq`×11, `vaesimc`, `enter`…) | [MEDIDO] |
| Huecos de traducción | 0 (el hueco conocido `0x22106e0` ya está traducido y el run plano lo pasa) | [MEDIDO 25-nov 22:45] |

**Dos métricas distintas:** 28.341 es el total de funciones traducidas (TU
principal + TU extra); 18.775 es el número de entradas `.pdata` distintas
cubiertas (6,27 %). No se dividen entre sí: una función fuera de `.pdata` o
duplicada cuenta en la primera y no en la segunda.

**El inventario de funciones no está completo.** `0x4810` (`xor eax,eax; ret`)
y `0x1321020` (`mov rax,[rcx+0x30]; ret`) son funciones reales sin entrada en
`.pdata`. Inventario propuesto: `.pdata` ∪ destinos `call rel32` ∪ punteros a
`.text` según `.reloc` (599.676 entradas) ∪ tablas de salto. [PENDIENTE]

**Métrica retirada:** "~88 % del cierre alcanzable". Usaba un `closure.json`
antiguo (21.374) y ya superaba el 100 %. No usar hasta recalcular el
denominador.

---

## 4. Ejecución del invitado y bloqueo actual

### 4.1 Último estado medido

**25-nov-2026 22:45 [MEDIDO]:** `exit=0`, 0,56 s, `halt=1`, `fault=0`,
`rip=0x0`, `target=0x0`, `rax=0x0`, `rsp=0x1fffeef8`, `ops=398.596`;
`run(0x56a1ec8) -> 0`; `watch[2] ra=0x4676414 rcx=0 rdx=0x1800000 r8=0`.

No es `exit`/`abort`/`TerminateProcess`/`xr_alloc` (gdb no dispara) ni un
import perdido (`[imp-disc]` ausente). La ejecución termina en el halt del
emisor para `hlt`/`int`/`ud2` (`tools/recomp/recomp.py:1126/1140`), que no
registra el RVA de la instrucción.

**No son dos causas.** La causa raíz es la entrada nula `[0xaad45e0] = 0`; el
halt es el mecanismo con el que termina el invitado cuando ese 0 llega a
`0x4fac3c0`. El halt no es un límite distinto ni un import sin implementar.

### 4.2 Cadena estática del bloqueo

1. `0x1e0a422` llama a `0x4fc99c0` con `rcx=0`, `rdx=5`.
2. `0x4fc99c0` es un getter: `movzx eax,cl`; `lea rcx,[rip+0x5b0abe6]` →
   base `0xaad45b0`; `lea rax,[rax+rax*8]` y `lea rax,[rcx+rax*8]` →
   stride 72 B; `mov rax,[rax+rcx*8+8]` → campo `+8+8*dl`.
3. Con `cl=0`, `dl=5` lee `[0xaad45e0]`, que vale **0** (también en la imagen
   estática: 8 bytes a cero).
4. `0x1e0a422` pasa ese 0 como `rcx` a `0x4fac3c0` (`rdx=0x1800000`,
   `r8=0`); el invitado termina en el halt del emisor.

La causa raíz es el paso 3 (entrada nula); el paso 4 es la consecuencia. La
entrada 0 de la tabla (`0xaad45b0–0xaad45f7`) está entera a cero en la
imagen. La entrada 1 empieza en `0xaad45f8`; su campo 5 cae en `0xaad4628`,
dentro del rango que sí inicializa `0x5b81180`. El writer de la entrada 1
existe; el de la entrada 0 no aparece.

### 4.3 Writers observados

| Función | Direcciones que escribe | ¿Toca `0xaad45e0`? |
|---|---|---|
| `0x5e51080` | `0xaad4568`, `0xaad4570`, `0xaad4578`, `0xaad4580`, `0xaad4588` | No |
| `0x5b81180` | `0xaad4600–0xaad4660` (3 stores de 32 B + `lea`) | No |

Las tablas de inicialización están ejecutadas: 1.115 entradas XC (1.114
válidas), 4 XI (3 válidas) y 1.113 constructores únicos. La hipótesis de que
`_initterm` no corrió pierde fuerza, pero no está descartada: el writer de la
entrada 0 puede depender de una ruta que no se ejecutó.

### 4.4 Hipótesis

1. **Import perdido** — descartada: no hay `[imp-disc]`, gdb no dispara en
   `exit`/`abort`/`TerminateProcess`/`xr_alloc` y el halt es el del emisor.
2. **El halt es `hlt`/`int`/`ud2` en una instrucción concreta** — sin
   confirmar: el emisor no registra el RVA, así que no se sabe cuál de las tres
   es ni en qué función está. El candidato está en la ruta de `0x4fac3c0`.
3. **La entrada 0 se rellena por una ruta no ejecutada** (constructor,
   `_initterm`, copia desde otro módulo o dependencia de un import sin
   implementar) — abierta. El writer de la entrada 1 existe; el de la 0 no se
   ha encontrado.

### 4.5 Primer paso al retomar

Instrumentar el halt del emisor para que registre el RVA de la instrucción
(`c->rip` o un campo equivalente) y repetir `run_entry.ps1`. En paralelo, poner
una trampa de escritura sobre `0xaad45e0` en el harness. Si la trampa no
dispara, instrumentar `0x4fc99c0` para registrar `cl`, `dl`, llamador y valor
leído, y buscar el constructor que debería rellenar la entrada 0.

Sin ese writer, el arranque no avanza de los 398.596 ops. Éste es el único
límite actual de ejecución.

### 4.6 Paradas de arranque ya resueltas

Cada una avanzó unos 4.000 ops. Son historia, no límites vigentes.

| Parada | Qué era | Solución |
|---|---|---|
| `0x56a1e41` | `_get_narrow_winmain_command_line` | `char**` válido |
| `0x55e2a93` | `AcquireSRWLockExclusive` | no-op con éxito |
| `0x1d10a49` | `RegisterAppStateChangeNotification` | registro nulo con éxito |
| `0x5a61172` | `WSAStartup` (ordinal 115) | WSADATA 2.2; el generador ya soporta imports por ordinal |
| `0x55e88d0` | `CreateThread` | evento señalizado permanente |
| `0x55e88e4` | `LoadLibraryW(dbghelp.dll)` | NULL + error 126 |

### 4.7 Estados anteriores que no son el límite actual

- **20:49 [REPORTADO]:** `exit=0`, 0,30 s, `halt=1`, `fault=0`,
  `rip=0x5b8a5fe`, `target=0`, `rax=0xabcc318`, `ops=408.208`; halt de un
  import sin implementar. Fue el límite de ese estado, no el actual. El halt
  vigente es el de 398.596 ops y su causa es la entrada nula `[0xaad45e0]`.
- **~14:40 [MEDIDO]:** IAT parcheada (`iat: 587 imports bound to native
  slots`); el invitado giraba 60 s a 44,9 M accesos/s tras reservas de 24 GiB y
  1,218 GB que devolvían NULL. El modelo de memoria solo colocaba rangos en
  `[0x0D800000, 0x1F000000)`; el invitado calculaba `base + size` sobre NULL y
  escribía fuera de la arena. Los informes posteriores ya no muestran ese giro
  (`fault=0`), pero **no consta que `bigmem.c` esté cerrado**: verificar la
  traza de `VirtualAlloc`. [PENDIENTE]
- **Hipótesis del mutex (`0x4b40`/`0x4d9dab0`/`0xa7c330`):** superada. El giro
  se explica mejor por el `VirtualAlloc` nulo; no se comprobó directamente. La
  estructura del mutex (TID del dueño en el dword alto, libre =
  `0xffffffff00000000`, contador en `+0x10`) sí es [MEDIDO] por desensamblado.

---

## 5. HLE

| Dato | Valor | Estado |
|---|---|---|
| Imports | 587 (1.186 palabras IAT) | [MEDIDO] |
| Resueltos | **130** = 91 implementados + 39 delegados (22,1 %) | [REPORTADO] |
| Que haltean | 457 | [REPORTADO] |
| Tocados por el arranque y sin implementar | 1 (probablemente `__stdio_common_vswprintf_s`; un informe lo marca pendiente); no es la causa del halt actual | [REPORTADO] |

Familias que faltan (de los 457): STL `msvcp140` 113, CRT 110, Win32 kernel 55,
HTTP 38, Winsock 23, Bink 23, vcruntime 20, WinHTTP 15, audio Xbox 14, xmem 7,
Media Foundation 7, BVH 7, resto 25. Estimación de los que están en el camino de
arranque: 120–150. [HIPÓTESIS]

**Deuda (stubs que mienten):**

- `CreateThread` devuelve un evento ya señalizado y el cuerpo nunca corre:
  probable origen de esperas infinitas.
- `AcquireSRWLockExclusive` no-op; `RegisterAppStateChangeNotification` con
  éxito nulo.
- `GetModuleHandleW`/`GetProcAddress` retirados de la delegación (devolvían
  NULL y llevaban a `__report_gsfailure`): falta la tabla de módulos
  (`kernel32`, `kernelbase`, `ntdll`).

### 5.1 `tools/stubs_pack`

Paquete declarativo de stubs de imports. Contiene `gen_stubs.py`, `data/`,
`tests/` y `README.md`; genera `imx_<rva>(cpu_t*)` desde reglas + un JSON de
imports. Se publica como herramienta, no como parte del runtime.

| Comprobación | Resultado |
|---|---|
| `sh tests/run_tests.sh` (WSL, 27-nov) | 16 tests + 11 vectores, 0 fallos; `EXIT_CODE=0` | [MEDIDO] |
| Entorno | Python 3.14.4, gcc 15.2.0; `clang` ausente, paso opcional omitido | [MEDIDO] |
| Determinismo | dos generaciones comparadas con `cmp`; idénticas | [MEDIDO] |
| Compilación | `-std=c99 -O2 -Wall -Wextra -Werror`, sin warnings | [MEDIDO] |
| Contrato con `runtime.h` | `cpu_t`, `r[]` y `halt` existen; `xr_stub_trace` y `XR_STUB_SETERR` no existen, solo en `tests/mock_runtime.h` | [MEDIDO] |
| Integración en `imports.c` | no realizada; requiere un adaptador o ampliar el runtime | [PENDIENTE] |

El nombre `imx_<rva>` y el formato hex coinciden con
`tools/analysis/gen_imports.py`. Los tests pasan contra el mock del paquete; no
demuestran que los stubs generados compilen contra el runtime actual.

---

## 6. GPU y shaders

| Dato | Valor | Estado |
|---|---|---|
| Draw calls | 0 | [MEDIDO] |
| COM | 13 interfaces, 263 métodos, 526 stubs `px_*` | [MEDIDO] |
| Shaders únicos | 8.145 nombres únicos; 7.751 a SPIR-V (95,2 %); muestra 93/93 válidos | [MEDIDO] |
| Mesh shaders | 9.282 contenedores usan mesh stage; Adreno 642L sin `VK_EXT_mesh_shader` (20/20 rechazados) | [MEDIDO] |
| FSR4 ML | no portable (exige Vulkan 1.2; el 642L da 1.1.128) | [MEDIDO] |
| Replay PASTE-10 | diseñado, nunca ejecutado en el teléfono | [PENDIENTE] |

### 6.1 Reconciliación de cifras de shaders

Los recuentos no comparten denominador y no deben intercambiarse:

| Recuento | Valor | Qué mide | Estado |
|---|---|---|---|
| Ficheros DXBC extraídos | 26.504 (254.829.515 B) | ficheros de `shaders.rpf` (411.695.600 B, RPF9) | [MEDIDO 26-nov] |
| Contenedores de la auditoría | 26.503 | contenedores; la diferencia de 1 con 26.504 no está explicada | [MEDIDO] / [PENDIENTE] |
| Nombres únicos | 8.145 | nombres únicos de programa; 1.377 nombres tienen variantes `~N` (hasta `~260`) | [MEDIDO] |
| Convertidos a SPIR-V | 7.751 | 95,2 % de los 8.145 únicos; muestra 93/93 válida | [MEDIDO] |
| Contenedores mesh | 9.282 | 35 % de los contenedores; no son 9.282 programas únicos | [MEDIDO] |
| Programas XCL | 24.064 | corpus y criterio propios de XCL; no comparable con 26.504/8.145 | [REPORTADO] |

Por tanto, **7.751/8.145 (95,2 %) es la fracción de nombres únicos convertidos**,
no la fracción de los 26.504 ficheros. **26.503/26.504 son recuentos de
contenedores/ficheros**, no de programas únicos. **9.282 es el número de
contenedores que usan mesh stage**, no el número de shaders distintos. XCL
reporta 24.064 programas con su propio corpus; no se usa para calcular el
porcentaje del proyecto.

---

## 7. Rendimiento

| Medición | Valor |
|---|---|
| `-O0`, chunk de 13,3 MB (3.296 funciones) | 10,0 s, pico 493 MB, objeto 18,9 MB |
| `-O1`, mismo chunk | 125,8 s, pico 1.156 MB, objeto 10,1 MB (−47 %) |
| `-O2`, mismo chunk | 152,9 s, pico 1.203 MB |
| TU único de 105 MB a `-O1` | inviable (>3 GB, pérdida de RAM) |
| Emisión | 16,0 ms/función (9,22 s para 542 funciones) |
| Invitado `-O0` | 41,4 M ops/s y 44,9 M accesos/s: contadores distintos |
| Invitado `-O1` | sin medir [PENDIENTE] |
| RAM en arranque | pico WS 370,5 MB, privada 522,4 MB (solo arranque) |
| RAM del runtime completo | 40–46 GB privados [REPORTADO]; no es la cifra de arranque |

Todas las filas de esta tabla son [MEDIDO] salvo las marcadas [PENDIENTE] o
[REPORTADO].

**Aviso:** a 16 ms/función, emitir las 299.257 funciones son ~80 min de un hilo
(~11 min con ~7 trabajadores) [ESTIMADO]. La estimación anterior de 2–5 min
usaba 3–6 ms y era optimista.

---

## 8. Qué impide hoy ejecutar el juego, y qué viene detrás

| Capa | Estado | ¿Impide ejecutar o jugar? |
|---|---|---|
| Entrada nula `[0xaad45e0]` leída por `0x4fc99c0` | halt a los 398.596 ops | **Ejecutar (límite actual)** |
| Otros ~456 imports | se descubren de uno en uno | Ejecutar |
| Memoria: reservas de 24 GiB y 1,2 GB | modelo disperso en curso, sin confirmar | Ejecutar |
| Hilos: `CreateThread` falso | el cuerpo nunca corre | Ejecutar / colgará más adelante |
| GPU: device, swapchain, command lists reales | 0 draws | **Jugar** (el juego se desbloquea en el primer draw, no en los imports) |
| Mesh shaders en el 642L | sin ruta de respaldo | Jugar |
| Teléfono desconectado | sin ARM64 real, sin FPS | Validar |
| RAM objetivo móvil 4–5 GB, streaming, resolución | sin diseñar | Jugar |

---

## 9. Siguientes pasos (en orden)

1. **Instrumentar el halt** para emitir el RVA de la instrucción y poner una
   trampa de escritura sobre `0xaad45e0`; repetir `run_entry.ps1`.
2. Si la trampa no dispara, instrumentar `0x4fc99c0` para registrar `cl`, `dl`,
   llamador y valor leído; buscar el constructor de la entrada 0.
3. Medir el coste de un ciclo completo (cambio → build → ejecución → log);
   objetivo < 2 min.
4. **Modo descubrimiento de imports:** fallo tipado + log único (nombre,
   argumentos, llamador); una ejecución da la lista completa.
5. **Stubs declarativos** (`nombre → retorno, error`) para los ~122 triviales;
   integrar `tools/stubs_pack` con un adaptador o ampliar el runtime.
6. Verificar el estado de `bigmem.c` y la traza de `VirtualAlloc`.
7. Tabla de módulos para `GetModuleHandleW`/`GetProcAddress`.
8. Ejecutar `build_split.ps1 -O1` completo y medir el invitado a `-O1` con el
   mismo contador.
9. Comprobar por qué `recomp.o` se recompila al cambiar solo `imports.c`.
10. Conectar el teléfono; captura PASTE-10 en PC y replay para medir el techo
    de GPU.
11. Hilos como corrutinas cooperativas; prototipo de mesh con compute +
    `drawIndirect`.
12. Hand-offs de ronda 2 (`cmdbuf_*`, `rootsig_parse`, `barriers_merge`) y
    gating de los UNVERIFIED de `state_tables.c`.

---

## 10. Abierto

- `0x22106e0` resuelto: sembrado con `--force-rva 0x22106e0:0x2`, traducido
  como `xr_shadow_pop; return`; el run plano ya lo pasa. [MEDIDO 25-nov 22:45]
- Halt vigente: no se sabe qué instrucción `hlt`/`int`/`ud2` es, en qué función
  está ni qué writer debería rellenar `0xaad45e0`. [PENDIENTE]
- Assets: las cifras de 170 GB y 224 GB no son comparables; la medición vigente
  del paquete es 223,88 GB. Re-medir. [PENDIENTE]
- `build_win.ps1` no invalida los `.o` al cambiar `-Opt` o los `-D`.
- Qué son exactamente B2, B3 y D1–D8 en el repo.
- Turnip/`libadrenotools` en el 778G; BC directo en Adreno o conversión a ASTC.
- STL como segundo módulo traducido: decidir tras el modo descubrimiento;
  revisar excepciones C++/SEH.
- `tools/stubs_pack`: falta el adaptador para `xr_stub_trace` y
  `XR_STUB_SETERR`; los tests actuales usan el mock. [PENDIENTE]

---

## 11. Hechos técnicos (correctitud)

- `mulx` con destinos aliaseados deja la mitad alta (verificado en hardware
  x86). [MEDIDO]
- AVX: tabla de 32 predicados confirmada; `vpandn = ~a & b` con `a = vvvv`.
  [MEDIDO]
- Convención Windows x64 en shims: enteros `r[1],r[2],r[8],r[9]`, floats
  `v[0..3]`, retorno `r[0]/v[0]`.
- `lock` es no-op solo mientras el invitado sea monohilo.
- El watchdog solo registra, vuelca estado y hace `exit(5)`. [MEDIDO]
- El `fault` de memoria se marca pero no detiene la ejecución. [MEDIDO]

---

## 12. Bloqueado

- Sin teléfono: ninguna build ARM se ha ejecutado en hardware real.
- El `.exe` no arranca en Windows (DLL de Xbox): sin ground truth.
- Mesh shaders sin soporte nativo en el 642L.
- 30 fps estables en todo el juego: no demostrado, difícil [ESTIMADO];
  15–20 fps en escenas medias es el primer objetivo realista, sin medir.
- **Revisión legal formal:** no hay abogado ni dictamen. La publicación queda
  condicionada al §13.
- **Push y remotos:** fuera de alcance por decisión del proyecto; no hay
  remoto configurado ni credenciales.

---

## 13. Nota legal y de publicación

### 13.1 Qué se publica y qué no

Se publican **solo código propio, herramientas y documentación**. No se
publican:

- el ejecutable del juego (120.181.760 B) ni el paquete completo (223,88 GB);
- assets, texturas, shaders DXBC, `.ttpf`, `.rpf`, `.xvd`, `image.bin`, los
  `.bin` de harvest, ZIPs y logs de build;
- `tools/ttpf/` (licencia de `TtpfReader.cs` no verificada);
- binarios o código de terceros no verificados (`astcenc`, `bcpack-rs`,
  `w64devkit`, `sdk`, `rust`, `sixng-bin`);
- orquestadores de la fase de teléfono/APK que dependen de esos binarios.

Los documentos conservan **metadatos de investigación**: RVAs, tamaños,
nombres de módulos, la huella parcial `E95020B2…D5A08993`, direcciones de
funciones y breves secuencias de instrucciones. Son notas factuales para
reproducir el análisis, no código ni datos del juego. Se mantienen porque sin
ellos el estado no es verificable; no se amplían con volcados, bytes de
secciones ni código descompilado.

### 13.2 Evaluación de riesgo

- **Derecho de autor:** el riesgo de los metadatos aislados se evalúa como
  bajo, pero no nulo: las direcciones y secuencias cortas podrían considerarse
  parte de una obra derivada en algunas jurisdicciones. No se distribuye nada
  que permita reconstruir el binario.
- **EULA y evasión de protecciones:** el proyecto no incluye claves, DRM,
  bypass de autenticación ni el ejecutable. El recompilador es una herramienta
  general; su uso requiere una copia legal del juego.
- **Marcas:** GTA y GTA VI son marcas de sus propietarios. El uso es
  nominativo y descriptivo; no hay afiliación, patrocinio ni respaldo.
- **Terceros:** FSR 1 se atribuye bajo MIT; las constantes de `vendor/gpu/`
  proceden de VIctory (GPL-3.0); el resto no se distribuye. `tools/stubs_pack`
  se publica bajo GPL-3.0-or-later.

### 13.3 Estado de la revisión

**No se ha obtenido una revisión legal formal.** Este documento no declara que
la publicación sea legal en todas las jurisdicciones ni sustituye a un abogado.
El cierre es una **preparación para publicación**, no una publicación: no hay
remoto, no hay push y no se ha etiquetado el repositorio como "público" o
"limpio" legalmente.

Si el titular de los derechos o un asesor lo solicita, el primer paso es
retirar los metadatos de investigación (§13.1) y volver a evaluar. Hasta
entonces, la publicación queda **condicionada**. El paquete de hechos y la
checklist para el revisor están en `docs/REVISION_LEGAL.md`; sin su firma, el
gate sigue `[PENDIENTE]`.

El preflight y el procedimiento operativo están en `docs/PUBLICACION.md`.
