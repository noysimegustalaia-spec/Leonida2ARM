# REVISIÓN LEGAL — paquete de hechos y checklist

**Estado:** `[PENDIENTE]`. Este documento **no es un dictamen legal** ni
sustituye a un abogado. Es un paquete de hechos para que una persona con
cualificación jurídica revise la publicación y decida.

La fuente autoritativa del estado técnico es `docs/ESTADO.md`; el procedimiento
operativo está en `docs/PUBLICACION.md`. Si este documento contradice a
`docs/ESTADO.md` en un hecho técnico, manda `docs/ESTADO.md`.

---

## 1. Qué se pregunta

1. ¿Publicar los metadatos de investigación (RVAs, tamaños, nombres de módulos,
   direcciones de funciones y breves secuencias de instrucciones) constituye
   infracción de derechos de autor en la jurisdicción de publicación?
2. ¿La publicación del traductor y del runtime puede considerarse una medida de
   elusión o una contribución a la infracción, aunque no incluya el ejecutable,
   claves ni DRM?
3. ¿El uso nominativo de las marcas `GTA`, `GTA VI`, `Scarlett`, `americas` y
   `sub_story` es aceptable en el contexto descriptivo del proyecto?
4. ¿La combinación GPL-3.0-or-later con el port MIT de FSR 1 y las constantes
   GPL-3.0 de VIctory es compatible y está correctamente atribuida?
5. ¿Hay algún riesgo específico por el corpus de shaders (26.504 ficheros DXBC
   extraídos, 8.145 nombres únicos) aunque no se distribuya ningún bytecode?
6. ¿Qué cambios habría que hacer antes de publicar si la respuesta a cualquiera
   de las anteriores es afirmativa?

---

## 2. Qué se publica

### 2.1 Código y documentación

| Categoría | Volumen | Naturaleza |
|---|---:|---|
| Código propio | 104 ficheros | Traductor, runtime, harnesses, herramientas, demo Vulkan, `vkcap`, `stubs_pack` |
| Documentación | 42 en `docs/` + 2 en raíz | Estado, arquitectura, FAQ, glosario, handoff, notas históricas, `README.md` y notas de release |
| Datos de muestra | 3 ficheros en `tools/stubs_pack/data/` | Reglas y un JSON de imports de ejemplo, sin datos del juego |
| Constantes de GPU | 4 ficheros en `vendor/gpu/` | Reimplementación C de reglas medidas en VIctory (GPL-3.0) |
| Shaders propios | 10 en `app/shaders/` | GLSL original (`.vert`, `.frag`, `.comp`); FSR 1 es un port MIT |
| Control y licencias | 4 ficheros en raíz | `.gitattributes`, `.gitignore`, `LICENSE`, `NOTICE` |

### 2.2 Metadatos de investigación

Los documentos conservan, sin volcados ni código descompilado:

- RVAs y tamaños de funciones y secciones;
- nombres de módulos e imports;
- direcciones de funciones y tablas;
- breves secuencias de instrucciones x86-64 (una o dos líneas por caso);
- la huella parcial del ejecutable `E95020B2…D5A08993`;
- codenames internos: `Scarlett`, `americas`, `sub_story`;
- cifras agregadas: 299.257 funciones `.pdata`, 28.341 traducidas, 130/587
  imports, 26.504 ficheros DXBC, 8.145 nombres únicos, 9.282 contenedores mesh.

### 2.3 Qué no se publica

- El ejecutable del juego (120.181.760 B) ni el paquete completo (223,88 GB).
- Assets, texturas, shaders DXBC, `.ttpf`, `.rpf`, `.xvd`, `image.bin`, los
  `.bin` de harvest, ZIPs y logs de build.
- Claves, DRM, bypass de autenticación o medidas de elusión.
- Código o binarios de terceros cuya licencia no se ha verificado
  (`tools/ttpf/`, `astcenc`, `bcpack-rs`, `w64devkit`, `sdk`, `rust`,
  `sixng-bin`).
- Volcados de secciones, código descompilado completo o reconstrucciones del
  binario.

---

## 3. Hechos relevantes para el análisis

| Hecho | Valor | Fuente |
|---|---|---|
| El repositorio contiene el ejecutable | No | `git ls-files`; auditoría de prohibidos |
| El repositorio contiene assets o DXBC | No | auditoría de prohibidos |
| El repositorio contiene claves o DRM | No | auditoría de secretos |
| El recompilador requiere el ejecutable | Sí, una copia legal del usuario | `docs/PUESTA_EN_MARCHA.md` §1 |
| El recompilador distribuye el ejecutable | No | `.gitignore`, `docs/VERIFICACION_RELEASE.md` §3.3 |
| Se distribuye código descompilado completo | No | solo secuencias cortas en docs |
| Se distribuye un volcado de secciones | No | `image.bin` excluido |
| Hay afiliación con el titular | No | `NOTICE`, `README.md` (Aviso legal) |
| Hay ánimo de lucro | No | proyecto experimental, sin venta |
| Licencia del código propio | GPL-3.0-or-later | `LICENSE` |
| Licencia del port FSR 1 | MIT | `NOTICE` |
| Licencia de las constantes VIctory | GPL-3.0 | `NOTICE` |

---

## 4. Evaluación de riesgo del proyecto

Esta tabla es una evaluación interna del equipo, **no** una opinión jurídica.
El revisor puede corregirla.

| Área | Riesgo estimado | Razón | Mitigación disponible |
|---|---|---|---|
| Metadatos (RVAs, tamaños, direcciones) | Bajo, no nulo | Podrían considerarse parte de una obra derivada en algunas jurisdicciones | Retirar los metadatos de `docs/` y dejar solo cifras agregadas |
| Secuencias cortas de instrucciones | Bajo, no nulo | Son fragmentos mínimos, pero son bytes del binario | Sustituirlas por descripciones en prosa |
| Huella SHA-256 parcial | Bajo | Es un identificador, no una copia | Retirarla o publicar solo el prefijo |
| Codenames | Bajo | Uso nominativo y descriptivo | Sustituirlos por alias |
| Traductor y runtime | Bajo | Herramienta general; no incluye el binario ni claves | Añadir aviso de uso legítimo |
| Shaders DXBC | Bajo | No se distribuye bytecode; solo recuentos y nombres de programa | Publicar solo agregados |
| Marcas | Bajo | Uso nominativo, sin afiliación | Mantener el descargo de `NOTICE` |
| GPL/MIT/VIctory | Bajo | Atribuciones completas en `NOTICE` | Revisar compatibilidad si se mezcla código |
| Jurisdicción | Desconocido | Las normas de ingeniería inversa varían | Elegir jurisdicción y revisar antes de publicar |

**Conclusión interna:** el riesgo se evalúa como bajo pero no nulo. La
publicación queda condicionada a la revisión. No se declara el repositorio
"limpio" ni "público" en términos legales.

---

## 5. Checklist de revisión

Marcar cada punto con `[x]` solo cuando el revisor lo haya comprobado.

### 5.1 Contenido

- [ ] Confirmar que no hay ejecutable, paquete, assets, DXBC, RPF/TTPF/XVD,
      `image.bin`, harvest `.bin`, ZIPs ni logs versionados.
- [ ] Confirmar que no hay claves, tokens, DRM ni bypass de autenticación.
- [ ] Confirmar que las secuencias de instrucciones son breves y descriptivas,
      no volcados.
- [ ] Confirmar que los metadatos son necesarios para reproducir el estado y no
      permiten reconstruir el binario.
- [ ] Confirmar que los datos de muestra de `tools/stubs_pack/data/` no derivan
      del juego.

### 5.2 Derechos de autor

- [ ] Decidir si los RVAs, tamaños y direcciones son hechos no protegidos o
      parte de una obra derivada en la jurisdicción elegida.
- [ ] Decidir si las secuencias cortas de instrucciones deben retirarse o
      reescribirse.
- [ ] Decidir si la huella parcial debe retirarse.
- [ ] Revisar el régimen de ingeniería inversa aplicable (por ejemplo, art. 6
      de la Directiva 2009/24/CE en la UE, o la doctrina de fair use en EE. UU.).
- [ ] Revisar si el EULA del juego prohíbe la publicación de metadatos con
      independencia de la ley de derechos de autor.

### 5.3 Medidas de protección

- [ ] Confirmar que el proyecto no distribuye claves ni herramientas de
      descifrado.
- [ ] Confirmar que el recompilador no incorpora el binario ni lo redistribuye.
- [ ] Evaluar si la publicación del traductor puede considerarse una
      contribución a la infracción.
- [ ] Confirmar que el aviso de uso legítimo es suficiente.

### 5.4 Marcas y terceros

- [ ] Revisar el uso de `GTA`, `GTA VI`, `Scarlett`, `americas` y `sub_story`.
- [ ] Confirmar que el descargo de afiliación es suficiente.
- [ ] Revisar la compatibilidad GPL-3.0-or-later + MIT (FSR 1).
- [ ] Revisar la atribución GPL-3.0 de VIctory.
- [ ] Confirmar que no se distribuyen componentes de terceros no verificados.

### 5.5 Decisión

- [ ] **Aprobado sin cambios.**
- [ ] **Aprobado con cambios** (detallar en §6).
- [ ] **No aprobado** (detallar en §6).

---

## 6. Cambios exigidos por la revisión

Rellenar solo si la decisión es "aprobado con cambios" o "no aprobado".

| # | Cambio | Documento o ruta | Hecho |
|---|---|---|---|
| 1 | | | [ ] |
| 2 | | | [ ] |
| 3 | | | [ ] |

Si el cambio consiste en retirar metadatos, el procedimiento es:

1. Eliminar las secciones afectadas de `docs/`.
2. Sustituir las secuencias de instrucciones por descripciones en prosa.
3. Revisar `docs/VERIFICACION_RELEASE.md` §3.3 y `docs/ESTADO.md` §13.1.
4. Reescribir el commit único, regenerar bundle y ZIP, y repetir el preflight.
5. Volver a evaluar antes de publicar.

---

## 7. Firma

| Campo | Valor |
|---|---|
| Revisor | |
| Cualificación | |
| Jurisdicción | |
| Fecha | |
| Decisión | |
| Observaciones | |

Sin esta firma, el estado de la publicación sigue siendo **preparado, no
publicado** y el gate legal sigue `[PENDIENTE]`.
