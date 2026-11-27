# PUBLICACIÓN — preflight y procedimiento

Documento operativo. La fuente autoritativa del estado es `docs/ESTADO.md`; la
evaluación legal está en su §13 y el paquete de revisión en
`docs/REVISION_LEGAL.md`. Este documento no declara la publicación como
legalmente aprobada.

**Estado:** repositorio preparado, **no publicado**. Sin remoto y sin push; el
tag anotado `v0.1.0-phase0` existe solo en local hasta que se publique. La
publicación queda **condicionada** a la revisión legal.

---

## 1. Qué se publica

Solo código propio, herramientas y documentación. Quedan fuera el ejecutable
del juego, el paquete, assets, shaders DXBC, contenedores RPF/TTPF/XVD,
`image.bin`, los `.bin` de harvest, ZIPs y logs. La lista completa está en
`docs/VERIFICACION_RELEASE.md` §3.3 y `docs/ESTADO.md` §13.1.

## 2. Preflight desde un clon limpio

No basta con validar el árbol de trabajo: un clon nuevo aplica
`.gitattributes` y la configuración `core.autocrlf` del equipo. El preflight
debe ejecutarse sobre el clon.

```powershell
git clone <BUNDLE_O_URL> release-check
cd release-check
git status --short --ignored
git log --oneline --all
git remote -v
git tag
```

| # | Comprobación | Criterio |
|---|---|---|
| 1 | Árbol limpio | `git status --short --ignored` vacío |
| 2 | Un solo commit | `git log --all` muestra solo el commit final |
| 3 | Sin remoto | `git remote -v` vacío |
| 4 | Tag de release | `git tag` muestra solo `v0.1.0-phase0` |
| 5 | Sin binarios ni datos del juego | 0 extensiones o nombres prohibidos |
| 6 | Sin secretos | 0 coincidencias de claves o tokens |
| 7 | Sin rutas personales | 0 coincidencias |
| 8 | Sin ficheros > 1 MB | máximo por debajo del límite |
| 9 | Finales de línea | `.sh` en LF; `.ps1` en CRLF |
| 10 | Tests offline | 5 suites PASS; 2 SKIP con rc=0 |
| 11 | `stubs_pack` | `sh tests/run_tests.sh` → `EXIT_CODE=0` |
| 12 | `compileall` | rc=0 |
| 13 | Bundle | `git bundle verify` OK |
| 14 | ZIP | coincide con `git ls-files` |

## 3. Comandos

```powershell
# Finales de línea: run_tests.sh debe salir i/lf w/lf
git ls-files --eol | Select-String -Pattern '\.sh$|\.ps1$'

# Tests offline del renderer
python tools\analysis\test_cascade.py
python tools\analysis\test_taa.py
python tools\analysis\test_post.py
python tools\analysis\test_layout.py
python tools\analysis\test_bindings.py
python tools\analysis\test_spirv_v11.py
python tools\analysis\test_asm.py
python -m compileall -q tools app

# stubs_pack (WSL o Git Bash; requiere sh, python3 y gcc)
wsl sh tools/stubs_pack/tests/run_tests.sh

# Bundle
git bundle verify <BUNDLE>
```

`test_spirv_v11.py` y `test_asm.py` imprimen `SKIP` y terminan con código 0 si
faltan `spirv-as`/`spirv-val` o `ANDROID_NDK`; no es un fallo. `stubs_pack`
ejecuta 16 tests y 11 vectores contra su mock; la integración con `runtime.h`
sigue `[PENDIENTE]` y no forma parte del preflight.

Para comprobar el ZIP contra el árbol versionado:

```python
import subprocess, zipfile

with zipfile.ZipFile(r"<ZIP>") as z:
    packed = {n[len("gta6-phase0/"):] for n in z.namelist() if not n.endswith("/")}
tracked = set(subprocess.check_output(["git", "ls-files"], text=True).splitlines())
print("missing", sorted(tracked - packed))
print("extra", sorted(packed - tracked))
```

Ambas listas deben estar vacías.

## 4. Procedimiento de publicación

Solo después del gate legal:

1. Crear un repositorio vacío en el host elegido, sin README, licencia ni
   `.gitignore` iniciales.
2. `git remote add origin <REPO_URL>`.
3. `git push -u origin main`.
4. El tag anotado `v0.1.0-phase0` ya existe en local; compruébalo con
   `git show v0.1.0-phase0` y súbelo con `git push origin v0.1.0-phase0`.
5. Adjuntar el bundle y el ZIP como artefactos de release, con su SHA-256 en
   `SHA256SUMS.txt`; el cuerpo de la release se copia de `RELEASE_NOTES.md`.
6. Verificar desde otro equipo: clonar, repetir el preflight y comprobar que
   el commit y los hashes coinciden.

## 5. Rollback

- **Antes del push:** no hay nada publicado; corregir y regenerar el commit
  único.
- **Después del push:** un `git revert` no elimina los objetos ya publicados.
  Para retirar el contenido hay que cambiar el repositorio a privado o
  borrarlo, y asumir que pudo ser copiado.
- **Si falla el gate legal después de publicar:** retirar los metadatos de
  investigación (`docs/ESTADO.md` §13.1), reescribir el commit y volver a
  publicar.

## 6. Gate legal

La revisión legal formal sigue `[PENDIENTE]`: no hay dictamen ni abogado. La
publicación no se declara "limpia" ni "pública" en términos legales. El revisor
debe completar `docs/REVISION_LEGAL.md` y firmar su §7. Si el titular de los
derechos o un asesor lo solicita, el primer paso es retirar los metadatos de
investigación y volver a evaluar. El detalle está en `docs/ESTADO.md` §13.
