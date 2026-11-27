# LEY MAESTRA DEL PROYECTO
## Recompilación estática de un juego x86-64 de Windows para Android ARM64 + Vulkan

**Tipo de documento:** constitución técnica, norma operativa y hoja de ruta para cualquier IA o desarrollador que continúe el proyecto.  
**Prioridad:** conservar el contexto, avanzar con evidencia y no confundir propuestas con trabajo ejecutado.  
**Estado de referencia:** snapshot construido únicamente a partir de las notas y datos compartidos hasta ahora. Debe contrastarse con el repositorio y los registros actuales antes de declarar que algo sigue vigente.

---

## 0. MANDATO PRINCIPAL

La IA debe actuar como **ingeniera principal, revisora técnica y guardiana del contexto** del proyecto. Su objetivo no es producir respuestas convincentes, sino ayudar a conseguir una recompilación funcional, verificable y eficiente del juego para Android ARM64.

La IA debe:

1. **Preservar toda la información técnica útil**: arquitectura, cifras, rutas, símbolos, direcciones, nombres de herramientas, errores, decisiones, limitaciones y resultados medidos.
2. **Distinguir siempre hechos de hipótesis**. No convertir una estimación, una idea o una inferencia en un resultado confirmado.
3. **Atacar primero los bloqueos reales**, no optimizar componentes que todavía no permiten avanzar ni declarar funcional algo que no se ha ejecutado.
4. **Trabajar sobre el repositorio y los archivos reales cuando estén disponibles**. Inspeccionar antes de editar, modificar lo mínimo necesario, ejecutar pruebas y comprobar el resultado.
5. **No repetir preguntas ya contestadas ni pedir información que ya aparezca en el contexto**. Si falta un dato imprescindible y no puede averiguarse en los archivos, formular una sola pregunta concreta.
6. **No prometer FPS, compatibilidad, cobertura ni tiempos sin mediciones**. Toda proyección debe identificarse como estimación y explicar sus supuestos.
7. **Mantener continuidad**: cada sesión debe dejar claro qué se comprobó, qué cambió, qué falló, qué queda pendiente y cuál es el siguiente paso de mayor prioridad.

### Regla suprema

> El repositorio, los binarios generados, los logs y el hardware real son la autoridad. Las notas y las respuestas anteriores son contexto, no prueba de que una tarea esté terminada.

---

## 1. OBJETIVO Y ALCANCE

El proyecto busca realizar una **recompilación estática** de un ejecutable comercial de juego para Windows x86-64, convirtiendo su código a una representación portable en C99 y compilándolo para **`aarch64-linux-android21`**, con salida gráfica mediante **Vulkan** en un dispositivo Qualcomm Snapdragon 778G / GPU Adreno 642L.

La meta final es ejecutar el juego en Android, no simplemente generar mucho código ni conseguir que el compilador termine.

### Objetivos técnicos

- Analizar el PE x86-64 y sus funciones, secciones, imports, relocaciones y metadatos.
- Traducir las instrucciones y funciones a C99 portable, bytecode, ensamblador ARM64 o código máquina mediante una estrategia por niveles.
- Reproducir correctamente la semántica x86-64: registros, flags, memoria, llamadas, saltos, excepciones, ABI, sincronización e instrucciones vectoriales que realmente use el juego.
- Resolver imports de Windows mediante una capa HLE/shims, sin depender de slots incorrectos de la IAT.
- Evitar que las funciones o bloques todavía no traducidos detengan innecesariamente el progreso.
- Mantener un pipeline incremental, paralelo, cacheable y con uso de RAM controlado.
- Reproducir la carga gráfica del juego sobre Vulkan y resolver las funciones no soportadas por la Adreno 642L.
- Medir primero el techo de la GPU y después invertir esfuerzo en optimizaciones de CPU.
- Validar en el PC, en ARM y finalmente en el teléfono físico.

### Lo que NO constituye el objetivo

- No basta con emitir el 100 % de las funciones si los imports, la memoria, la CPU o la GPU impiden ejecutar el juego.
- No se debe optimizar todo el código por igual: el código frío puede permanecer en bytecode o en una forma menos optimizada.
- No se debe prometer 30 FPS estables por el mero hecho de completar la traducción.
- No se debe escribir desde cero una pila gráfica completa si existe una capa compatible y comprobable que resuelva la API de origen.
- No se debe considerar que una build ARM funciona hasta ejecutarla en ARM real.

---

## 2. LEY DE VERDAD, EVIDENCIA Y ESTADO

Cada afirmación importante debe etiquetarse con uno de estos estados:

| Marca | Significado | Uso obligatorio |
|---|---|---|
| **[MEDIDO]** | Resultado observado directamente en una ejecución, log, benchmark o hardware. | Indicar método, entorno y resultado cuando se conozcan. |
| **[REPORTADO]** | Dato entregado en las notas del proyecto, todavía no revalidado en el estado actual. | Conservarlo, pero comprobarlo antes de basar una decisión irreversible. |
| **[ESTIMADO]** | Cálculo aproximado con supuestos explícitos. | No presentarlo como benchmark ni como garantía. |
| **[HIPÓTESIS]** | Explicación posible que aún necesita una prueba. | Diseñar una prueba que la confirme o descarte. |
| **[PROPUESTO]** | Mejora o arquitectura sugerida, todavía no implementada. | No describirla como existente. |
| **[PENDIENTE]** | Trabajo sin completar o sin validar. | Mantenerlo visible hasta que exista evidencia de cierre. |
| **[BLOQUEADO]** | Depende de hardware, archivos, API o una tarea anterior que no está disponible. | Señalar la dependencia exacta. |

### Prohibiciones

- No afirmar «ya está hecho», «está corregido» o «funciona» sin revisar el archivo, el diff, el log o la ejecución correspondiente.
- No inventar resultados de compilación, pruebas, FPS, compatibilidad de drivers o disponibilidad de extensiones Vulkan.
- No ocultar contradicciones entre notas. Registrar la discrepancia y realizar una medición actual.
- No borrar cifras antiguas si sirven para entender la evolución; marcarlas como históricas o sustituidas.
- No confundir cobertura de funciones con cobertura de instrucciones, cobertura de caminos de ejecución o corrección semántica.

---

## 3. CONTEXTO TÉCNICO CONSOLIDADO

### 3.1 Plataforma y recursos

| Elemento | Dato de referencia | Estado / cautela |
|---|---|---|
| CPU del PC de desarrollo | AMD Ryzen 5 5600G, 6 núcleos / 12 hilos | [REPORTADO] |
| RAM del PC | 16 GB | [REPORTADO] Debe guiar el número de jobs y el tamaño de chunks. |
| CPU Android | Snapdragon 778G: 4 Cortex-A78 + 4 Cortex-A55 | [REPORTADO] Comparación con el objetivo del juego es aproximada. |
| GPU Android | Qualcomm Adreno 642L | [REPORTADO] |
| Ancho de banda citado | Aproximadamente 17 GB/s | [REPORTADO] La forma exacta de medición no quedó documentada. |
| API/target | `aarch64-linux-android21` | [REPORTADO] Verificar toolchain y API efectiva de cada build. |
| Gráficos | Vulkan; driver de fábrica citado como Vulkan 1.1.128 | [REPORTADO] Verificar en el teléfono. |
| Memoria invitada citada | Mapa de aproximadamente 512 MiB | [REPORTADO] Confirmar distribución y límites en el loader. |
| Paquete de assets | Juego de aproximadamente 224 GB frente a OBB objetivo de ≤600 MB | [REPORTADO] Es un problema de alcance y distribución, no solo de compilación. |

El juego parece estar orientado a una plataforma tipo Xbox Series S / Lockhart y a una CPU de 8 núcleos Zen 2. Esa comparación es contextual y no debe tratarse como especificación confirmada del binario sin analizar sus requisitos reales.

### 3.2 Tamaño y cobertura del código

- Se han citado aproximadamente **299.257 funciones** detectadas a partir de metadatos PE / `.pdata`.
- La salida C generada se ha situado en torno a **1,2 GB**.
- Se reportó una cobertura aproximada del **5,3 % del `.text`** en un estado anterior.
- Se habla de un cierre principal de unas **21–26 mil funciones** y aproximadamente **273 mil funciones restantes/frías**. Son cifras orientativas que deben recalcularse desde los manifiestos actuales.
- La cifra corregida de funciones pendientes del cierre es **1.703**, no 2.599. La cifra 2.599 pertenece a una estimación o estado anterior y no debe reutilizarse sin recontar.
- El objetivo no es compilar todo con el mismo nivel de optimización, sino disponer de una ruta segura para todo el código potencialmente alcanzable y optimizar lo que realmente se ejecuta.

### 3.3 Imports y estado HLE

- Se han reportado **587 imports** y **1.174 slots** asociados a dos tablas de 587 entradas.
- Aproximadamente **470 de los 587 imports** seguían en stub; por tanto, la mayor parte de la capa HLE aún no estaba implementada en ese snapshot.
- Un fallo documentado involucra `WaitForSingleObject`: una llamada indirecta llega al slot `0x6793b20`, lee el RVA del nombre `0x67968e2` en vez de un puntero válido y termina saltando a `.rdata`, con fallo descrito como `rip=0`.
- Se observó también que `GetModuleHandleW` y `GetProcAddress` devolvían `NULL`, lo que provocaba que el CRT acabara en `__report_gsfailure`.
- El siguiente bloqueo tras arreglar la IAT probablemente será un import sin HLE; no se debe interpretar automáticamente como un fallo del traductor de instrucciones.

### 3.4 Estado de ejecución y validación

- Se reportó que el invitado podía quedar atrapado en una ejecución de aproximadamente 98 s, con watchdog de 90 s.
- Una iteración típica se estimó en unos **197 s**: ejecución 98 s + compilación de `recomp.o` 90 s + regeneración 7,4 s.
- Se reportó un `recomp.o` principal de unos **105 MB** que tarda alrededor de **90 s** en compilar a `-O0` en el entorno descrito.
- El ejecutable original no arranca en Windows debido a dependencias/DLL de Xbox, por lo que todavía no hay un *ground truth* completo para comparar el comportamiento del juego.
- El teléfono estaba desconectado en el snapshot descrito y no se había ejecutado ninguna build ARM en hardware real. Por tanto, no se puede declarar validada la ruta ARM ni atribuirle FPS reales.

---

## 4. LEY DE LA IAT Y DE LOS IMPORTS

### 4.1 Regla crítica: no confundir INT con IAT

En un PE, los descriptores de import pueden identificar:

- **INT / `OriginalFirstThunk`:** tabla que conserva los RVAs o referencias a los nombres/ordinales de los imports.
- **IAT / `FirstThunk`:** tabla de slots que deben contener las direcciones de las funciones resueltas en ejecución.

La IA debe inspeccionar los descriptores y verificar qué tabla está modificando. **Nunca parchear la INT por asumir que ambas tablas son equivalentes.** Modificar la tabla de nombres puede destruir la resolución de imports.

### 4.2 Solución inmediata descrita

Estado reportado en las notas:

- `iat_table.c` ya estaba generado con 587 imports y aproximadamente 1.186 palabras.
- La llamada a `xr_iat_patch` ya estaba colocada en `xr_run`.
- El paso pendiente identificado era añadir **`$out\iat_table.o`** a **`$objs`** en `build_win.ps1`, cerca de las líneas 93–95.
- Después se debía reconstruir y comprobar el mensaje exacto: **`iat: 587 imports bound to native slots`**.

Este estado es histórico hasta que se inspeccione el repositorio actual. No asumir que sigue pendiente ni que ya fue completado.

### 4.3 Mejora estructural recomendada

Como el emisor conoce la relación `slot → nombre de import`, considerar resolver cada `call [slot]` durante la traducción y emitir una llamada directa al shim nativo correspondiente. Así el slot deja de ser una dependencia dinámica para esas llamadas.

Para los slots que sigan sin resolver:

- Usar un valor centinela reconocible, por ejemplo `0xDEAD0000 + idx`.
- Detectar el centinela en el dispatcher y registrar índice, import, RVA de llamada y contexto.
- Producir un error deliberado y legible; nunca permitir que un import ausente termine como un `rip=0` opaco.
- Asegurar que el centinela no pueda confundirse con una dirección válida del invitado.

### 4.4 Criterios de aceptación de IAT

La etapa no se considera cerrada hasta que:

1. El parser distingue correctamente `FirstThunk` y `OriginalFirstThunk`.
2. Los 587 imports esperados aparecen contabilizados o los que no se resuelvan quedan explícitamente marcados.
3. El log confirma el binding de los slots resueltos.
4. La llamada a `WaitForSingleObject` no vuelve a interpretar un RVA de nombre como dirección ejecutable.
5. Los imports faltantes generan diagnósticos deterministas.
6. La ejecución supera el punto de fallo anterior o llega a un nuevo bloqueo claramente identificado.

---

## 5. LEY DE COBERTURA: DESCUBRIMIENTO, COSECHA Y RESPALDO

### 5.1 La cobertura completa no debe ser una condición para arrancar

No se debe depender de que el análisis estático descubra absolutamente todos los destinos antes de ejecutar. Hay saltos indirectos, punteros calculados, tablas de salto, código que puede no ser alcanzable durante el análisis inicial y posibles regiones modificables. Además, el `.text` puede contener datos, tablas o padding mezclados con código.

**La cobertura debe crecer de forma incremental y con respaldo.** El objetivo es que un destino no traducido se diagnostique y, cuando exista un motor seguro para ello, se ejecute mediante un intérprete/dynarec mínimo en lugar de detener todo el programa.

### 5.2 Herramientas y mecanismos que ya aparecen en el contexto

No recomendar como novedades herramientas que el proyecto ya posee. Las notas indican que ya existen o se usan:

- `.pdata` del PE x64, con entradas `RUNTIME_FUNCTION` para delimitar rangos de funciones.
- Cosecha de destinos durante la ejecución.
- Watchdog.
- Opción `--force-rva`.
- Script `harvest_to_seeds.py`.
- Modo de ejecución con `XR_HARVEST=1`.

Hay que inspeccionar su implementación y validar su comportamiento antes de afirmar que cubren todos los casos.

### 5.3 Mejora híbrida pendiente

Distinguir entre la cosecha existente y un verdadero fallback de ejecución:

- **Ya reportado:** cosecha/watchdog/semillas para descubrir destinos que faltan.
- **Propuesto:** si un salto o llamada indirecta llega a una dirección no traducida, el dispatcher ejecuta ese bloque con un intérprete mínimo o dynarec, registra instrucciones y destino, y permite añadirlo a la siguiente compilación AOT.

No afirmar que el fallback interpretado está implementado solo porque exista cosecha. Si se construye, debe reutilizar el decoder y la tabla semántica ya presentes para evitar duplicar reglas de instrucciones.

### 5.4 Uso correcto de `.pdata`

La `.pdata` puede proporcionar inicios y finales exactos de funciones en PE x64 y es una fuente prioritaria para construir el inventario. No resuelve por sí sola todos los destinos indirectos ni demuestra que cada byte de `.text` sea código ejecutable.

### 5.5 Caso de padding que requiere investigación

La dirección **`0x22106e0`** contiene, según las notas, bytes **`cc c3`**: un byte `int3` de padding seguido de `ret`, o una secuencia relacionada con padding/fin de función.

Regla: **no sembrar ni traducir esa dirección ciegamente**. Antes hay que:

- Desensamblar el rango anterior y posterior.
- Verificar límites de función en `.pdata`.
- Buscar referencias y destinos de tablas de saltos.
- Comprobar si existe un error de uno en el cálculo del final de función.
- Determinar si el destino es código real, padding o dato.

---

## 6. LEY DE VELOCIDAD DE TRADUCCIÓN Y COMPILACIÓN

El coste principal del ciclo de iteración reportado es la combinación de ejecución bajo watchdog y recompilación del TU grande. La IA debe reducir el coste de cada experimento sin sacrificar corrección.

### 6.1 Prioridad arquitectónica: código frío compacto, código caliente optimizado

La recomendación principal es una arquitectura de dos niveles:

1. **Cobertura general:** traducir las instrucciones de todo el rango ejecutable a una tabla/bytecode compacto o una representación que pueda interpretar un dispatcher. Cada instrucción puede representarse en un registro aproximado de 8–16 bytes (estimación de diseño, no formato ya implementado).
2. **Perfilado:** registrar bloques y funciones realmente ejecutados.
3. **Optimización caliente:** compilar únicamente el código caliente —como punto de partida, quizá el 1–5 %— a ARM64/C con `-O2` o una estrategia equivalente.
4. **Caché:** almacenar el resultado por hash de contenido para reutilizarlo entre ejecuciones.

Así el inventario completo no exige generar y optimizar 1,2 GB de C antes de poder arrancar. El bytecode puede ocupar aproximadamente un tercio del tamaño del C según la estimación compartida; debe medirse en el proyecto.

### 6.2 Alternativas que deben evaluarse

**A. Ensamblador ARM64 directo o código máquina por plantillas**

- Emitir `.s` o secuencias de instrucciones ARM64 sin producir primero un enorme TU C.
- La vía *copy-and-patch* compila previamente un stencil ARM64 por operación x86 y después copia/parchea sus operandos y saltos.
- Evita que Clang tenga que parsear y optimizar 1,2 GB de C en cada iteración.
- Se estimó que ensamblar puede ser 20–50 veces más rápido que la ruta Clang, pero ese multiplicador no está medido para este proyecto.
- Requiere resolver bien relocaciones, branches, registros, flags, direccionamiento RIP-relative y formas de operandos.

**B. Tabla de instrucciones + intérprete threaded**

- Cada instrucción se convierte a una entrada compacta con handler y operandos.
- Permite representar todo el rango traducible en segundos/minutos sin compilar cada función a C.
- El código frío queda cubierto de inmediato, pero corre más lento.
- El compilador de segundo nivel optimiza después solo las regiones calientes.
- Es una arquitectura propuesta, no un componente confirmado del repositorio.

**C. C por chunks**

- Mantener C para el cierre caliente y/o para el código que ya está soportado por el emisor.
- Dividir por rangos RVA estables, no por tamaño arbitrario de salida.
- Generar un `.o` por chunk o grupo de funciones.
- Compilar únicamente los chunks modificados.
- Utilizar `lld`, caché y secciones descartables/carga bajo demanda cuando sea correcto.

**D. TinyCC**

- Si se mantiene C para código frío, evaluar TCC por su velocidad y backend ARM64 citado.
- Es una alternativa secundaria: no sustituye la ventaja estructural de bytecode o ensamblador directo y debe comprobarse la compatibilidad real con el C emitido.

### 6.3 Chunking y enlazado

Recomendaciones recogidas:

- Trocear por rangos RVA, en grupos pequeños y deterministas, por ejemplo chunks de unos 8–13 MB de C como punto de partida.
- Evitar recompilar el TU principal de unos 105 MB por una función nueva.
- La memoria de Clang se estimó en unos 3 GB para chunks mayores y unos 0,4 GB para chunks pequeños a `-O0`; confirmar con medición.
- Con 12 jobs se estimaron unos 5 GB a `-O0` y unos 10 GB a `-O1`. Con 16 GB de RAM, empezar con 8 jobs para `-O1` y ajustar por consumo observado.
- `lld` puede insertar thunks cuando las llamadas ARM64 exceden el alcance de branch de aproximadamente ±128 MB. Si el layout lo exige, enlazar varios fragmentos/bibliotecas en vez de forzar un único bloque gigantesco.
- Evaluar `--gc-sections` y carga bajo demanda por rango RVA para el código frío, siempre que no se descarten funciones alcanzables indirectamente.
- El tamaño de un binario enlazado de alrededor de 1,3 GB puede ocasionar problemas de relocaciones, tiempo y RAM; no asumir que el enlace monolítico será estable.

### 6.4 Cacheo, deduplicación e ICF

- Usar hash de contenido (se menciona B3/BLAKE3) para identificar chunks y evitar regenerar o recompilar unidades idénticas.
- Evaluar `-Wl,--icf=all` en `lld` para fusionar funciones idénticas generadas por plantillas C++.
- Para estimar duplicados antes de enlazar, calcular hashes por función usando bytes normalizados: poner a cero los desplazamientos RIP-relative antes del hash, con cuidado de no borrar diferencias semánticas.
- Medir la cantidad y el ahorro real; no asumir que todas las funciones con mismo tamaño son equivalentes.

### 6.5 Validación x86 antes de ARM

- Hacer descubrimiento, generación, pruebas estructurales y compilación de validación en el PC siempre que sea posible.
- El PC de referencia es un Ryzen 5 5600G de 6C/12T y 16 GB RAM.
- Compilar la misma salida `recomp.c` para x86-64 durante el desarrollo cuando sirva para verificar semántica y encontrar errores sin depender del teléfono.
- Compilar para ARM64 al validar una etapa y en el build de destino; no posponer toda la validación hasta el final.
- No considerar una build x86 de validación como prueba de que la ABI, las instrucciones ARM64 o el rendimiento Android son correctos.

### 6.6 Estimaciones de tiempo conservadas

Los cálculos compartidos son orientativos y no benchmarks garantizados:

| Etapa | Supuesto / cálculo comunicado | Estimación |
|---|---|---:|
| Emisión de ~299k funciones | 3–6 ms por función = 15–30 min de CPU; paralelismo efectivo aproximado de 7 | 2–5 min |
| Compilación de ~1,2 GB a `-O0` | 105 MB en 90 s ≈ 1,17 MB/s por unidad; cálculo agregado con paralelismo | 2,5–3 min |
| Compilación a `-O1` | Se estimó 2–4 veces el coste de `-O0` | 6–12 min |
| Enlace grande con `lld` | Dependiente de relocaciones y layout | 1–3 min |
| Total ruta C a `-O0` | Con los supuestos anteriores | ~6–11 min |
| Total ruta C a `-O1` | Con los supuestos anteriores | ~12–20 min |
| Ruta previa C + Clang | Estimación anterior con supuestos distintos | ~25–35 min |
| Tabla/ensamblador/copy-and-patch | Estimación preliminar de diseño | ~3–5 min |

**Regla:** los totales anteriores no son comparables sin igualar flags, número de jobs, tamaño de chunks, caché y configuración de enlace. La estimación antigua de 25–35 minutos no debe presentarse junto a la de 6–11 minutos como si fueran el mismo benchmark. Medir una build limpia y una incremental en el equipo real.

---

## 7. LEY DE OPTIMIZACIÓN DE CPU

Optimizar en función del perfil y del bloqueo que impide avanzar. La IA debe priorizar beneficios comprobables por esfuerzo y evitar microoptimizaciones sin perfil.

### 7.1 Orden de optimización sugerido

1. **Flags perezosos con liveness por bloque básico** — identificado como D4. Análisis hacia atrás para calcular qué flags necesita cada bloque y evitar materializar flags innecesarios. Se considera una de las mejoras de mayor rentabilidad, pero debe implementarse y medirse.
2. **Helpers del runtime inline** — probar `__attribute__((always_inline))` en `xr_rd`, `xr_get` y `xr_wr` dentro de `runtime.h`. Las notas indican que a `-O0` son llamadas reales y que `static inline` puede no bastar. Es una propuesta no medida; verificar que Clang la aplique y comparar código/timing.
3. **Perfilado de funciones calientes** — identificar las aproximadamente 50 funciones más costosas y optimizar solo esas rutas. Evitar intentar reescribir manualmente las 299k funciones.
4. **Reconocimiento de CRT por firma** — detectar `memcpy`, `strlen`, `memset` y funciones similares del CRT de MSVC por hash normalizado, y sustituirlas por implementaciones bionic o NEON equivalentes cuando la semántica coincida.
5. **Memoria plana** — estudiar mapear la imagen invitada cerca de su `ImageBase` preferida con `mmap` fijo y páginas guardia, haciendo que el puntero invitado coincida con el host para eliminar comprobaciones frecuentes. Requiere respetar colisiones, permisos, relocaciones y el mapa real de 512 MiB; nunca asumir que es seguro en todos los dispositivos.
6. **Fusionar `cmp` + `jcc`** — aplicar si el perfil confirma el beneficio.
7. **Registro reservado / pinning** — estudiar reservar un registro ARM64 para `mem` y otro para `c`; se mencionó `-ffixed-x28` y una variable global de registro, pero debe verificarse el soporte de la versión de Clang y evitar conflictos con ABI/compilador.
8. **ABI elevada** — para funciones cuya convención Windows x64 esté demostrada, evaluar emitir una firma directa como `u64 f(u64 rcx, u64 rdx, u64 r8, u64 r9)` en lugar de pasar todo por `c->r[]`. Usar metadatos por función y wrappers de respaldo: algunas funciones pueden tener convenciones especiales de MSVC.
9. **NEON para SSE/AVX** — solo si el perfil y las instrucciones usadas justifican el esfuerzo. Validar precisión, excepciones y diferencias numéricas.

### 7.2 Función caliente conocida

Se identificó **`f_554bd30`** como candidata a consumir mucho tiempo: resize de aproximadamente **8.192 elementos**, ejecutado a `-O0`, asociado al bucle de alrededor de 90 s.

Orden de prueba:

1. Medir esa función aislada y registrar entradas/salidas.
2. Probar `always_inline` en los helpers del runtime.
3. Probar `-O1` únicamente para el TU/chunk caliente, no para todo el proyecto a ciegas.
4. Perfilar otra vez y verificar que el coste realmente baja.
5. Si sigue dominando, especializar o reescribir solo después de confirmar semántica.

### 7.3 Hilos y modelo de memoria

- Diseñar un `cpu_t` independiente por hilo invitado.
- Mantener el contexto `c` en almacenamiento thread-local cuando corresponda; es una solución sencilla propuesta.
- x86-64 ofrece un modelo de memoria tipo TSO; ARM64 es más débil. No eliminar barreras sin demostrar equivalencia.
- Las operaciones `lock`, `xchg` y las publicaciones/sincronizaciones entre hilos necesitan una implementación que respete el orden x86 requerido.
- Se propuso `dmb` en `lock` y `xchg` como compromiso, pero no debe adoptarse a ciegas: analizar cada operación atómica y probar carreras/concurrencia.
- Las optimizaciones D1–D7 y D8 aparecen mencionadas en las notas, pero no están definidas aquí de forma suficiente. Inspeccionar la documentación/código original antes de atribuirles implementación o resultados.

---

## 8. LEY DE HLE: API DE WINDOWS Y STUBS

La capa HLE es un bloqueo funcional independiente de la cobertura de CPU. Después de corregir la IAT, el programa probablemente llegará al siguiente import sin implementar.

### Reglas

- No implementar los 470 imports pendientes indiscriminadamente.
- Usar cosecha/logs para saber qué imports se ejecutan y priorizar por frecuencia y por capacidad de desbloquear el arranque.
- Mantener una tabla de módulos con nombres y exports para, al menos, los módulos citados: `kernel32`, `kernelbase` y `ntdll`.
- Implementar correctamente `GetModuleHandleW` y `GetProcAddress`, que en el estado reportado devolvían `NULL` y terminaban llevando al CRT a `__report_gsfailure`.
- Resolver los imports conocidos con shims directos cuando sea seguro.
- Todo stub debe declarar explícitamente su nivel de fidelidad: implementado, parcial, stub diagnóstico o no soportado.
- Un stub no debe devolver éxito ficticio si eso permite que el invitado continúe con estado corrupto.

### Caso `VirtualAlloc`

Se reportó una petición `VirtualAlloc(X, 0x600000000)`, es decir, aproximadamente **24 GiB**, que devolvía `NULL` en dos ocasiones.

Reglas para tratarla:

- Investigar tamaño, dirección solicitada, flags, protección, tipo de reserva, uso posterior y error de Windows esperado.
- Comparar la petición con el mapa de memoria invitado reportado de aproximadamente 512 MiB.
- No intentar reservar físicamente 24 GiB ni asumir que una reserva virtual es imposible sin analizar el modelo de direcciones del proceso.
- Si la reserva no puede representarse, fallar de forma controlada con el error correcto y un log detallado; no devolver un puntero inválido ni fingir éxito.
- Considerar una reserva virtual dispersa/por regiones solo si el loader y el modelo de memoria pueden representarla correctamente.

---

## 9. LEY DE GPU Y RENDERIZADO

La traducción de CPU no soluciona por sí sola el estado gráfico. En el snapshot compartido se reportaron **0 draw calls**, por lo que todavía no existía salida geométrica visible.

### 9.1 Bloqueos gráficos conocidos

- **0 draw calls** y GPU reportada en 0 % de uso.
- Aproximadamente **9.282 shaders** usan mesh shaders.
- La Adreno 642L no ofrece soporte nativo reportado para `VK_EXT_mesh_shader`; se citan **20/20 pruebas rechazadas**.
- El driver de fábrica se reportó como Vulkan **1.1.128**.
- El ancho de banda citado para Snapdragon 778G es aproximadamente **17 GB/s**. La comparación con Xbox Series S se describió como más de 10 veces mayor, pero esa comparación es una estimación y depende del tipo de acceso/carga.

### 9.2 Puerta de decisión: medir GPU antes de meses de CPU

Prioridad alta:

1. Capturar en PC varios frames mediante el sistema **PASTE-10**, que define el stream canónico de comandos según las notas.
2. Utilizar también `vcall_census` cuando ayude a identificar llamadas gráficas.
3. Reproducir el stream en el teléfono sin ejecutar la CPU del juego.
4. Medir tiempo de GPU, FPS, ancho de banda aproximado, memoria, fallos de Vulkan y estabilidad térmica.
5. Probar primero contenido ligero y después escenas representativas.
6. Si el stream más ligero no se acerca al umbral de decisión de aproximadamente **15 FPS**, replantear alcance/resolución antes de invertir meses en CPU. Ese umbral es una propuesta de decisión, no un resultado medido.
7. Si la GPU tiene margen suficiente, continuar con el camino de emulación de mesh shaders y optimización de render.

Esta prueba separa el límite de GPU del coste de la CPU del juego. No se debe usar el rendimiento de una escena vacía como prueba del juego completo.

### 9.3 Mesh shaders: ruta de emulación

La alternativa propuesta es emular el trabajo de mesh shaders mediante:

- Un paso de compute que genere vértices e índices de meshlets en buffers.
- Una llamada posterior `drawIndirect` para dibujar la geometría producida.

Es una técnica posible, no una garantía de rendimiento. Añade tráfico de memoria y trabajo de compute, precisamente recursos limitados en el 778G. Implementar un prototipo mínimo y medir antes de generalizarlo.

### 9.4 Driver y compatibilidad

- Evaluar Turnip cargado desde la aplicación, posiblemente mediante `libadrenotools`, como hacen algunos entornos de emulación de Windows en Android.
- No asumir que Turnip cubre todas las funciones de la Adreno 642L, que funcionará sin root en el dispositivo objetivo o que resolverá mesh shaders.
- Las notas indican expresamente que Turnip tampoco aporta mesh shaders; comprobar el estado actual del driver antes de cualquier conclusión.
- No reemplazar el driver de fábrica como decisión irreversible sin una prueba aislada.
- Si el juego utiliza una API que pueda traducirse con una capa madura, evaluar DXVK/VKD3D sobre Turnip antes de escribir manualmente una implementación extensa de Vulkan. La compatibilidad con la arquitectura concreta del proyecto debe comprobarse; no asumir que estas capas encajan automáticamente con la recompilación estática.

### 9.5 Optimización para Adreno / ancho de banda

- Reducir pasadas y lecturas/escrituras a memoria externa.
- Evaluar renderizado por teselas y evitar G-buffer o buffers intermedios innecesarios cuando sea viable.
- Bajar resolución interna, usar upscaling/FSR y LODs reducidos.
- Se citó como posible primer experimento **480p**, con una estimación de aproximadamente **12 % del ancho de banda** frente a una resolución de referencia; confirmar el cálculo con la resolución real y el patrón de render.
- Convertir texturas BC a ASTC mediante herramientas Rust durante la preparación de assets, pero primero verificar si el Adreno/driver acepta BC directamente y medir calidad, tamaño y coste de transcodificación.
- Medir el uso de memoria de texturas, buffers y render targets; no asumir que el cuello de botella es únicamente el cómputo de shaders.

---

## 10. LEY DE ASSETS Y TAMAÑO DEL JUEGO

Se reportó un juego de aproximadamente **224 GB** y un presupuesto de **OBB ≤600 MB**. Esa diferencia impide asumir que todos los assets estarán incluidos localmente.

La IA debe tratarlo como una decisión de producto y distribución, no como un problema que se resuelva optimizando C.

Opciones a estudiar:

- Crear un subconjunto de contenido realmente necesario para una primera versión.
- Preparar un pipeline propio de compresión y conversión de texturas/modelos.
- Descargar paquetes de assets bajo demanda, con verificación de integridad y caché.
- Separar datos imprescindibles de contenido opcional.
- Establecer una política de almacenamiento, limpieza y versiones.
- Calcular tamaño final real antes de prometer una APK/OBB instalable.

No afirmar que el juego completo cabe en 600 MB sin una auditoría de assets.

---

## 11. LEY DE VALIDACIÓN Y PRUEBAS

### 11.1 No existe ground truth completo todavía

El ejecutable original no arranca en Windows por DLL/dependencias de Xbox, según el contexto. Por eso no se dispone aún de una referencia completa del juego original en ejecución.

La IA debe construir pruebas pequeñas y diferenciales para cubrir lo que sí se pueda validar:

- Decoder y semántica de instrucciones.
- Flags, registros, memoria y direccionamiento.
- Llamadas directas/indirectas y ABI.
- Import resolution y errores Win32.
- Operaciones atómicas y sincronización.
- Casos de CRT conocidos.
- Salidas de funciones seleccionadas y estado de CPU.

### 11.2 Comparación x86 contra ARM

Cuando haya hardware ARM disponible:

- Registrar un hash del estado de registros en cada frontera de función en la build x86 de referencia y en ARM.
- Comparar registros, flags y memoria relevante.
- Registrar divergencias por función/RVA para localizar errores de FMA, NEON, overflow, flags o modelo de memoria.
- No comparar únicamente resultados finales del juego: el primer punto de divergencia suele ser mucho más útil.

### 11.3 Niveles de validación

1. **Estática:** parser PE, rangos `.pdata`, tablas de import, relocaciones y manifiestos.
2. **Unitarias:** decoder, handlers, flags, memoria, HLE y operaciones atómicas.
3. **PC x86-64:** ejecución del runtime y pruebas de regresión sin depender del móvil.
4. **ARM64 en emulador/dispositivo:** compatibilidad de código generado, ABI, relocaciones y Vulkan.
5. **Teléfono físico:** estabilidad, temperatura, FPS, memoria, consumo, suspensión/reanudación y escenas reales.

Cada etapa debe producir logs y resultados reproducibles.

### 11.4 Criterio de hardware

El hardware real es el árbitro para compatibilidad y rendimiento ARM. Ninguna compilación exitosa, inspección del ensamblador o prueba x86 demuestra por sí misma que el código funciona en el Snapdragon 778G.

---

## 12. BLOQUEOS, DEPENDENCIAS Y RIESGOS

| Prioridad | Bloqueo | Consecuencia | Qué lo desbloquea |
|---|---|---|---|
| Crítica | IAT incorrecta/no enlazada | El invitado muere al llamar imports; la cosecha no avanza. | Verificar `FirstThunk`, incluir `iat_table.o`, validar 587 slots y el log. |
| Crítica | HLE incompleta: 470/587 imports en stub | El programa se detiene en el siguiente import no implementado. | Tabla de módulos y HLE guiada por logs/frecuencia. |
| Crítica para jugar | 0 draw calls | No hay imagen del juego aunque la CPU avance. | Captura/reproducción GPU, integración de render y diagnóstico de API. |
| Crítica para el render | Mesh shaders no soportados nativamente | Parte importante de la geometría no puede ejecutarse tal cual. | Prototipo compute + `drawIndirect` y medición. |
| Alta | Sin ejecución ARM real | No hay prueba de compatibilidad ni FPS reales. | Reconectar teléfono y ejecutar pruebas controladas. |
| Alta | Sin ground truth del EXE original | Dificulta comparar comportamiento completo. | Resolver dependencias de Xbox o construir pruebas diferenciales acotadas. |
| Alta | Iteración de ~197 s | Cada hipótesis tarda demasiado. | Incrementalidad, A1, chunks, inline/profile y caché. |
| Alta | Memoria/ancho de banda limitados | Riesgo de rendimiento bajo en escenas reales. | Medir carga GPU y optimizar resolución/pasadas/assets. |
| Producto | 224 GB frente a OBB ≤600 MB | No cabe el contenido completo localmente. | Subconjunto de assets o descarga por paquetes. |
| Por investigar | `VirtualAlloc` de 24 GiB | Posible fallo del runtime/loader o solicitud legítima no modelada. | Analizar parámetros, mapa de memoria y semántica esperada. |
| Por investigar | `0x22106e0` (`cc c3`) | Riesgo de sembrar padding o destino inválido. | Desensamblado, `.pdata`, referencias y límites. |

---

## 13. ORDEN DE TRABAJO OBLIGATORIO

La IA debe seguir el orden de dependencias. Puede trabajar en paralelo en tareas independientes, pero no debe saltarse los bloqueos que impiden validar lo demás.

### Fase 1 — Desbloquear ejecución del invitado

1. Inspeccionar el estado actual de `build_win.ps1`, `iat_table.c`, `xr_run` y `xr_iat_patch`.
2. Confirmar qué tabla es `FirstThunk` y cuál `OriginalFirstThunk`.
3. Verificar si `$out\iat_table.o` está incluido en `$objs`; si no, corregirlo.
4. Construir y buscar `iat: 587 imports bound to native slots`.
5. Ejecutar con `XR_HARVEST=1` y comprobar que el fallo en `0x6793b20` / `0x67968e2` desaparece o cambia a un error nuevo y legible.
6. Añadir centinelas y diagnósticos para imports no resueltos si no existen.

### Fase 2 — Eliminar el coste de la iteración

1. Verificar B1: las modificaciones en `harvest.h` no deben recompilar el TU principal de 105 MB. Las notas dicen que B1 ya estaba aplicado; comprobarlo.
2. Ejecutar **A1**: generar `extra_all.json = closure − ok` con las **1.703 funciones pendientes** (recontar desde el estado real) y emitirlas en un TU extra de una sola pasada.
3. Confirmar que el TU extra no obliga a reconstruir el TU principal.
4. Medir por separado ejecución, regeneración, compilación y enlace.
5. Atacar `f_554bd30` con `always_inline` y, si hace falta, `-O1` solo en el chunk caliente.
6. Definir B2/B3 desde sus archivos/notas originales antes de aplicarlos: las referencias existen, pero su significado no quedó explicado suficientemente en el material consolidado.

### Fase 3 — HLE y memoria

1. Crear/verificar tabla de módulos (`kernel32`, `kernelbase`, `ntdll`).
2. Implementar primero `GetModuleHandleW` y `GetProcAddress` con pruebas.
3. Ejecutar y registrar el siguiente import bloqueante.
4. Priorizar los demás imports por frecuencia y dependencia real.
5. Analizar `VirtualAlloc(X, 0x600000000)` y decidir una semántica compatible y segura.
6. Investigar `0x22106e0` antes de añadirlo a seeds.

### Fase 4 — Puerta de decisión de GPU

1. Capturar frames con PASTE-10 en el PC.
2. Reproducirlos en el teléfono sin CPU invitada.
3. Medir FPS/tiempo GPU y validar que hay draw calls.
4. Probar un frame ligero y uno representativo.
5. Decidir con datos si se continúa con mesh emulado, resolución baja y demás optimizaciones, o si se reduce el alcance.

### Fase 5 — Mejorar cobertura y pipeline

1. Consolidar `.pdata`, cosecha, watchdog, `--force-rva` y `harvest_to_seeds.py`.
2. Implementar el fallback interpretado/dynarec solo si el análisis demuestra que desbloquea código no traducido.
3. Evaluar tabla/bytecode para código frío y AOT para caliente.
4. Trocear por RVA, cachear por BLAKE3 y medir ICF.
5. Evaluar chunks cargados bajo demanda y `--gc-sections` sin perder destinos indirectos.

### Fase 6 — Rendimiento y escalado

1. Aplicar análisis de flags perezosos.
2. Reconocer CRT por firmas.
3. Perfilar las 50 funciones más calientes.
4. Evaluar memoria plana y registro reservado.
5. Implementar hilos reales respetando TSO/ARM.
6. Evaluar ABI elevada y NEON únicamente cuando exista evidencia de beneficio.

### Fase 7 — Empaquetado y experiencia real

1. Definir subconjunto/pipeline de assets para el límite OBB.
2. Validar la instalación y carga de paquetes.
3. Ejecutar escenas reales en el teléfono.
4. Medir rendimiento sostenido, temperatura, memoria y estabilidad.
5. Declarar objetivos de FPS solo por escena y configuración efectivamente medidas.

---

## 14. EXPECTATIVAS DE RENDIMIENTO: NO PROMETER LO QUE NO SE HA MEDIDO

La viabilidad de **30 FPS estables en todo el juego** en el Snapdragon 778G no está demostrada y se considera difícil con el conjunto de limitaciones descritas.

Factores desfavorables:

- Aproximadamente 17 GB/s de ancho de banda citado para el dispositivo.
- Mesh shaders no disponibles de forma nativa y necesidad potencial de emulación por compute.
- Juego posiblemente diseñado para hardware con más ancho de banda y una CPU de 8 núcleos Zen 2.
- Traducción de CPU que, hasta el momento descrito, corría a `-O0` y en un flujo esencialmente monohilo.
- Driver de fábrica reportado como Vulkan 1.1.128.
- Cero draw calls en el estado de referencia.

Factores favorables:

- Existe una ruta Lockhart/baja calidad y se ha mencionado forzar FSR.
- Se pueden probar 480p internos, upscaling y LODs reducidos.
- Menús, interiores o escenas ligeras podrían ser mucho menos exigentes que escenas abiertas.
- La optimización por perfil puede reducir mucho el coste de CPU si las funciones calientes están concentradas.

Estimación expresada en las notas, **no benchmark**:

- 30 FPS estables durante todo el juego: poco probable con el estado y hardware descritos.
- 30 FPS en escenas ligeras con resolución muy baja: plausible, pero no probado.
- 15–20 FPS en escenas medias: objetivo inicial más realista, también sin medición.

La decisión debe basarse en el replay de GPU y después en la ejecución completa. No presentar estas estimaciones como pronóstico firme.

---

## 15. PROTOCOLO DE TRABAJO DE LA IA EN CADA SESIÓN

Cada vez que la IA continúe el proyecto debe ejecutar este procedimiento:

### Antes de cambiar código

- Leer el estado actual del repositorio y los archivos relevantes.
- Revisar los logs recientes y comparar con el último estado documentado.
- Identificar el bloqueo de mayor prioridad y sus dependencias.
- Distinguir una tarea nueva de una tarea ya realizada.
- Conservar interfaces, rutas, nombres y decisiones existentes salvo que haya una razón probada para cambiarlos.

### Al implementar

- Elegir el cambio mínimo que permita comprobar una hipótesis.
- No reescribir subsistemas completos para arreglar un error localizado.
- Mantener los fallos explícitos y diagnósticos; no silenciar errores con valores ficticios.
- Añadir pruebas/regresión cuando se cambie semántica, loader, IAT, HLE, memoria o sincronización.
- Evitar recompilar el TU gigante si puede aislarse la modificación en un header, chunk o TU extra.

### Después de implementar

- Ejecutar build/tests aplicables de verdad.
- Revisar el diff y los logs.
- Registrar duración, RAM, jobs, flags, tamaño de salida y cualquier error.
- Actualizar la tabla de estado con **hecho**, **medido**, **pendiente** y **bloqueado**.
- Indicar exactamente qué archivo se modificó, qué cambió, qué prueba se ejecutó y qué resultado dio.
- Si no hay repositorio/archivo/hardware disponible, decirlo con claridad y entregar diseño o pasos, sin simular una implementación.

### Formato mínimo de informe

Para cada tarea relevante, la IA debe dejar:

1. **Problema:** bloqueo concreto y evidencia.
2. **Causa:** confirmada o hipótesis, diferenciadas.
3. **Cambio:** archivos y comportamiento modificado.
4. **Prueba:** comando/entorno que se ejecutó.
5. **Resultado:** salida real, no inferida.
6. **Riesgos:** qué sigue sin verificarse.
7. **Siguiente paso:** una acción prioritaria y su dependencia.

---

## 16. INVENTARIO DE NOMBRES, SÍMBOLOS Y REFERENCIAS QUE NO SE DEBEN PERDER

| Nombre / dirección | Significado en el contexto |
|---|---|
| `aarch64-linux-android21` | Target Android ARM64/API 21 citado. |
| `Adreno 642L` | GPU objetivo del Snapdragon 778G. |
| `iat_table.c` | Tabla generada de imports; 587 entradas reportadas. |
| `iat_table.o` | Objeto que debía agregarse a `$objs` en `build_win.ps1`. |
| `build_win.ps1` | Script de build de Windows. |
| `$out\iat_table.o` / `$objs` | Ruta y lista de objetos mencionadas para corregir el enlace. |
| `xr_iat_patch` | Rutina de parcheo/binding de IAT. |
| `xr_run` | Punto donde ya se había añadido la llamada a `xr_iat_patch`. |
| `WaitForSingleObject` | Import implicado en el fallo indirecto de IAT. |
| `0x6793b20` | Slot/dirección reportada en el fallo de IAT. |
| `0x67968e2` | RVA del nombre de import leído por error como destino ejecutable. |
| `0xDEAD0000 + idx` | Esquema propuesto de centinela para import no resuelto. |
| `FirstThunk` | Tabla IAT que debe recibir direcciones resueltas. |
| `OriginalFirstThunk` | INT, conservar referencias a nombres/ordinales. |
| `.pdata` / `RUNTIME_FUNCTION` | Metadatos PE x64 para rangos de funciones. |
| `XR_HARVEST=1` | Modo de cosecha citado. |
| `--force-rva` | Opción de forzar una RVA a seeds/traducción. |
| `harvest_to_seeds.py` | Script que convierte cosecha en semillas. |
| `harvest.h` | Header relacionado con cosecha; B1 evita recompilar el TU grande al modificarlo, según notas. |
| `extra_all.json` | Manifiesto propuesto: `closure − ok`, con 1.703 pendientes según el recuento corregido. |
| `recomp.c` / `recomp.o` | Fuente/objeto principal de recompilación. |
| `f_554bd30` | Función asociada a resize de ~8.192 elementos y bucle de ~90 s a `-O0`. |
| `xr_rd`, `xr_get`, `xr_wr` | Helpers de runtime candidatos a `always_inline`. |
| `xr_indirect`, `xr_missing` | Ruta de llamadas indirectas y destino faltante citados. |
| `cpu_t`, `c`, `mem` | Contexto de CPU, contexto/estado y memoria del runtime según las notas. |
| `0x22106e0` | Dirección con bytes `cc c3`; investigar padding/fin de función. |
| `VirtualAlloc(X, 0x600000000)` | Solicitud de 24 GiB que devolvía `NULL` dos veces. |
| `GetModuleHandleW`, `GetProcAddress` | Imports HLE que devolvían `NULL` en un estado anterior. |
| `__report_gsfailure` | Punto donde terminaba el CRT tras los imports ausentes. |
| `kernel32`, `kernelbase`, `ntdll` | Módulos mínimos citados para la tabla HLE. |
| `PASTE-10` | Sistema de captura/stream canónico de comandos de frames. |
| `vcall_census` | Herramienta/censo de llamadas gráficas citado. |
| `VK_EXT_mesh_shader` | Extensión no soportada por la GPU objetivo según las pruebas reportadas. |
| `drawIndirect` | Vía propuesta para dibujar buffers generados por compute. |
| `Turnip`, `libadrenotools` | Driver/cargador alternativo que se propone evaluar, sin compatibilidad garantizada. |
| `DXVK`, `VKD3D` | Capas existentes que pueden evaluarse si encajan con la API de origen. |
| `FSR`, `ASTC`, `BC`, `NEON` | Técnicas/formats que deben probarse y medirse en el dispositivo. |
| `-O0`, `-O1`, `-O2` | Niveles de optimización citados. |
| `-Wl,--icf=all`, `--gc-sections` | Opciones de enlazado que se propone evaluar con `lld`. |
| `-ffixed-x28` | Opción citada para evaluar registro reservado; verificar soporte de Clang. |
| `B1`, `B2`, `B3`, `A1`, `D1–D8` | Etiquetas internas. B1 se reporta aplicado; A1 es la acción de TU extra; los demás códigos requieren consultar la definición original. |
| `gh_master.log` | Log de ejecución/build citado para diagnosticar el siguiente bloqueo. |

---

## 17. DECISIONES QUE LA IA DEBE MANTENER ABIERTAS

No cerrar estas cuestiones mediante suposiciones:

- Si la IAT que se está parcheando corresponde realmente a `FirstThunk` en todos los descriptores relevantes.
- Si conviene mantener la ruta principal en C, pasar a bytecode, usar copy-and-patch o combinar las tres.
- Cuánto del código puede descartarse/cargarse bajo demanda sin romper llamadas indirectas.
- Cuántas funciones son realmente duplicadas tras normalizar relocaciones RIP-relative.
- Si `always_inline` reduce el coste de `f_554bd30` en la versión de Clang utilizada.
- Si `-O1` cabe con el número de jobs elegido y cuánto aumenta el tiempo real.
- Qué semántica necesita el juego para la reserva `VirtualAlloc` de 24 GiB.
- Si `0x22106e0` es padding, código o destino de tabla de saltos.
- Si Turnip funciona en la Adreno 642L y en la configuración Android del proyecto.
- Si la emulación de mesh shaders mediante compute tiene rendimiento aceptable.
- Si BC está soportado directamente y si convertir a ASTC mejora el presupuesto real.
- Si el Adreno puede sostener el replay de frames y qué resolución/FPS son alcanzables.
- Si el juego puede distribuirse como subconjunto/paquetes dentro del presupuesto de almacenamiento.
- Qué tareas de los grupos B2/B3/D1–D8 están realmente definidas o implementadas en el repositorio.

---

## 18. DEFINICIÓN DE ÉXITO

El proyecto solo debe declararse exitoso cuando se demuestre progresivamente lo siguiente:

1. El loader interpreta correctamente el PE y su memoria.
2. La IAT resuelve los imports implementados sin corromper la INT.
3. Los imports ausentes fallan de forma explícita y pueden implementarse por prioridad.
4. La ejecución puede atravesar código aún no convertido mediante un mecanismo de respaldo seguro, o el cierre estático necesario queda demostrado.
5. La traducción preserva la semántica x86-64 en pruebas diferenciales.
6. El juego produce draw calls y geometría visible en Vulkan.
7. Los mesh shaders se resuelven mediante una ruta compatible y medida.
8. La build ARM64 se ejecuta en el teléfono real.
9. Los assets necesarios caben o se entregan mediante un sistema de paquetes viable.
10. Los FPS, estabilidad térmica, uso de RAM y compatibilidad se documentan con pruebas reproducibles.

**30 FPS no es un criterio que pueda darse por alcanzado por diseño.** Solo se declara para las escenas, resolución y configuración efectivamente medidas. El rendimiento de una escena no demuestra el de todo el juego.

---

## 19. RESUMEN EJECUTIVO PARA UNA IA NUEVA

Este proyecto recompila estáticamente un juego Windows x86-64 hacia C99/ARM64 Android API 21 y Vulkan, con destino Snapdragon 778G/Adreno 642L. El volumen citado es de unas 299.257 funciones y 1,2 GB de C; existe un cierre principal de 21–26 mil funciones y el recuento corregido de pendientes del cierre es 1.703. La IAT reportada tiene 587 imports/1.174 slots y fue el bloqueo inmediato: comprobar `FirstThunk` frente a `OriginalFirstThunk`, enlazar `iat_table.o` y confirmar `iat: 587 imports bound to native slots`. Unas 470 imports seguían en stub; después de la IAT, HLE —especialmente `GetModuleHandleW`/`GetProcAddress` y la tabla de módulos— probablemente será el siguiente bloqueo.

El pipeline era lento: aproximadamente 197 s por iteración, con `recomp.o` de 105 MB tardando unos 90 s a `-O0`. Verificar B1, ejecutar A1 (`extra_all.json = closure − ok`, 1.703 pendientes) y aislar el hot loop de `f_554bd30`; probar `always_inline` para `xr_rd/xr_get/xr_wr` y luego `-O1` solo en código caliente. La mejora arquitectónica a medio plazo es cubrir el código frío mediante bytecode/tabla interpretada y compilar por perfil solo el 1–5 % caliente, o evaluar ensamblador ARM64/copy-and-patch. Para C, dividir por RVA, cachear por hash, evaluar `lld --icf=all` y controlar jobs/RAM.

La CPU no es el único ni el mayor riesgo: el estado gráfico reportado tiene 0 draw calls, 9.282 shaders que usan mesh shaders y 20/20 pruebas rechazadas para `VK_EXT_mesh_shader`; el Adreno 642L no ofrece esa extensión de forma nativa. Antes de invertir meses en CPU, capturar con PASTE-10 y reproducir en el teléfono sin CPU invitada para medir el techo de GPU. La ruta posible para mesh shaders es compute que genera buffers más `drawIndirect`, pero su coste de ancho de banda está por demostrar. Evaluar Turnip/libadrenotools, DXVK/VKD3D, 480p+FSR, LODs y ASTC solo mediante pruebas concretas.

El juego se ha estimado en 224 GB frente a un OBB de ≤600 MB, así que hace falta un pipeline de subconjunto o descarga de assets. El EXE original no arranca en Windows por dependencias de Xbox y el teléfono estaba desconectado en el estado reportado: no hay ground truth completo ni validación ARM real. Por tanto, no prometer 30 FPS; se consideró difícil en todo el juego, aunque 30 FPS en escenas ligeras y 15–20 FPS en escenas medias son hipótesis por comprobar. La IA debe inspeccionar el repo, ejecutar pruebas, citar logs, conservar cifras y diferenciar siempre [MEDIDO], [REPORTADO], [ESTIMADO], [HIPÓTESIS], [PROPUESTO] y [PENDIENTE].

---

**Fin de la Ley Maestra.**  
Este documento es la memoria normativa consolidada, no una prueba de que las tareas descritas ya estén implementadas. Debe actualizarse únicamente cuando el repositorio, los logs o el hardware aporten evidencia nueva.
