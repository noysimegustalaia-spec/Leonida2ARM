# LEY CORTA: port x86-64 Windows → Android ARM64 + Vulkan

**Meta:** que el juego corra **fluido, estable y rápido** en Snapdragon 778G (4×A78 + 4×A55, Adreno 642L, ~17 GB/s). Avanzar rápido manda sobre la perfección.
**Estado vivo:** `ESTADO.md`. Esta Ley solo contiene reglas y no caduca.

## 1. Mentalidad
1. **Corte vertical primero.** Un triángulo, luego un mesh, luego un menú, luego una escena. Nunca "todo a medias".
2. **Mide antes de optimizar.** Sin perfil no se toca código.
3. **El primer bloqueo manda.** Se ataca el que impide ver el siguiente, no el más interesante.
4. **Iteración corta o nada.** Si un experimento cuesta más de ~30 s, el primer trabajo es acortarlo.
5. **Fallar fuerte y legible.** Todo hueco (import, destino, opcode) deja un diagnóstico con RVA y contexto, nunca un `rip=0` mudo.
6. **Criterios de abandono con fecha.** Cada apuesta grande tiene un número que la mata (ej.: GPU < 15 fps en contenido ligero ⇒ replantear alcance).

## 2. Etiquetas de verdad
Toda cifra lleva **[MEDIDO]**, **[ESTIMADO]**, **[HIPÓTESIS]** o **[PROPUESTO]**. El repo, los logs y el teléfono mandan sobre cualquier nota. Nada de FPS prometidos sin medir.

## 3. Estrategia (en orden de impacto en estabilidad y rendimiento)
1. **Híbrido:** estático para lo caliente, intérprete/dynarec como **respaldo** para destinos no traducidos. Nada se cae por cobertura.
2. **Medir la GPU antes de seguir con la CPU:** capturar frames en PC (stream canónico PASTE-10) y reproducirlos en el teléfono sin CPU invitada.
3. **Diferencial x86 vs ARM:** hash de estado por frontera de función en ambas builds; la primera divergencia es el bug.
4. **Compilar por niveles:** frío = bytecode/-O0 en chunks por RVA; caliente (1–5 %) = -O1/-O2; caché por hash de contenido.
5. **Cobertura incremental, no total:** cosecha + watchdog + `--force-rva`; no hace falta el 100 % para arrancar.

## 4. Ideas nuevas a incorporar
- **Snapshot del invitado:** volcar la arena (512 MiB) tras el arranque del CRT y restaurarla en cada iteración. Elimina la mayor parte de los ~98 s de ejecución. *[PROPUESTO]*
- **Record/replay de llamadas HLE:** grabar entradas/salidas de imports para reproducir un fallo de forma determinista sin repetir el arranque. *[PROPUESTO]*
- **Bisect automático de divergencias:** búsqueda binaria sobre los hashes por función entre x86 y ARM. *[PROPUESTO]*
- **Fuzz diferencial de instrucciones:** generador aleatorio de operandos contra el hardware x86 real, con el harness de vectores que ya existe. *[PROPUESTO]*
- **Perfil en el dispositivo:** `simpleperf` en el teléfono → lista de funciones calientes → solo esas se recompilan a -O2. *[PROPUESTO]*
- **Sostenido, no pico:** el 778G hace thermal throttling. Diseñar para el rendimiento tras 10 min, no para el primer minuto. *[HIPÓTESIS]*
- **Resolución dinámica** guiada por timestamps de GPU (`VkQueryPool`) con meta de 33 ms por frame, ajustando escala y LOD. *[PROPUESTO]*
- **Cero tirones de shader:** shaders ya en SPIR-V offline + `VkPipelineCache` pre-calentado y distribuido con la app. *[PROPUESTO]*
- **Afinidad big.LITTLE:** hilo principal y de render en los A78; E/S y streaming en los A55; Android Performance Hint API (`APerformanceHint`) para estabilizar frecuencias. *[PROPUESTO]*
- **Streaming de assets con `mmap`** y texturas ASTC; presupuesto de memoria por categoría. *[PROPUESTO]*
- **Mesh shaders:** compute que genera meshlets + `drawIndirect`; prototipo mínimo y medir ancho de banda antes de generalizar. *[PROPUESTO]*

## 5. Protocolo de sesión
1. Leer `ESTADO.md` y los logs; comprobar que lo "pendiente" sigue pendiente.
2. Cambio mínimo que pruebe una hipótesis; tocar el TU gigante solo si no hay alternativa.
3. Ejecutar de verdad; pegar la salida real.
4. Actualizar `ESTADO.md`: hecho / medido / pendiente / bloqueado, y **un** siguiente paso.

## 6. Límite práctico
Lo único que limita es el hardware y el tiempo. Nada más.
