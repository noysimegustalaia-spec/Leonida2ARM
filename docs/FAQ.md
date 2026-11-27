# FAQ — preguntas frecuentes

Documento trasladado desde el README de Phase 0 (antigua sección 17). Las
respuestas se ajustan a lo medido; cuando algo no se ha probado, se dice.

**¿Se puede jugar?**
No. No hay primer frame, no hay draw calls y el invitado se detiene a los
398.596 ops.

**¿Incluye el juego o el ejecutable?**
No. El ejecutable, el paquete, los assets y los shaders DXBC están excluidos y
nunca se han versionado.

**¿Sirve el traductor para otros binarios?**
No está probado con otros binarios. El diseño apunta a PE x86-64 en general,
con la advertencia de que `.pdata` no basta como inventario de funciones: hay
que añadir destinos de `call rel32`, punteros a `.text` y tablas de salto.

**¿Se consideró un emulador?**
Se consideró como alternativa, pero Phase 0 eligió la recompilación AOT para
medir el coste de traducir y ejecutar con un runtime propio. No se hizo una
comparación medida contra un emulador; este repositorio no afirma que una
opción sea mejor que la otra.

**¿Por qué el halt no registra el RVA?**
Porque el emisor para `hlt`/`int`/`ud2` no lo guarda. Instrumentarlo es el
primer paso de `docs/ESTADO.md` §4.5.

**¿Qué significa "0 draw calls"?**
Que el backend Vulkan está inicializado y puede presentar, pero el invitado
nunca llega a enviar un draw. No es un problema del backend: la ejecución se
detiene antes.

**¿Por qué el 642L importa?**
Porque es el hardware objetivo y no expone `VK_EXT_mesh_shader` (20/20
rechazados). 9.282 contenedores usan mesh stage y no hay fallback con compute.

**¿Los tests necesitan el juego?**
No. Las cinco suites offline, `compileall` y `stubs_pack` funcionan sin el
ejecutable. Solo `run_entry.ps1`, `closure.py` y `pe_imports.py` necesitan una
copia legal para producir el cierre y la imagen.

**¿Por qué GPL-3.0?**
Porque el proyecto reutiliza constantes de VIctory (GPL-3.0) y quiere mantener
una licencia única para el código propio. El port de FSR 1 conserva MIT y se
atribuye en `NOTICE`.

**¿Se puede contribuir?**
Sí, siempre que la contribución sea código propio, no incluya datos del juego y
respete las etiquetas de evidencia. No hay un proceso formal de contribución
mientras el repositorio no tenga un remoto público.
