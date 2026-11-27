# stubs_pack — stubs declarativos de imports

Genera `imx_<rva>(cpu_t*)` desde `data/stubs.rules` y un JSON de imports con
forma `[{rva,dll,name}]`. Es una herramienta independiente: no forma parte del
runtime del invitado y no incluye código ni datos del juego.

- Licencia: **GPL-3.0-or-later** (`SPDX-License-Identifier: GPL-3.0-or-later`).
- Copyright: **Phase 0 contributors**, 2026.

## Uso

```sh
python gen_stubs.py \
  --imports imports.json \
  --rules stubs.rules \
  --skip-rvas ya_hechos.txt \
  --out build/stubs_gen \
  [--all-remaining hr_fail] \
  [--rva-format %x]
```

Salidas: `stubs_gen.c`, `stubs_gen.h`, `stubs_gen_slots.txt` y
`stubs_gen_report.json`.

## Reglas

Formato: `clave | kind | retval | lasterror | fidelity | nota`.

- `clave`: `dll!nombre` en minúsculas, o solo `nombre`.
- Kinds de fallo: `bool0`, `ptr0`, `hr_fail`, `nt_fail`, `int_m1`, `ptr_m1`,
  `halt`.
- Kinds de éxito: `ok0`, `true1`, `custom`. Exigen `fidelity` igual a `deuda` o
  `parcial` y una nota; si no, la generación falla. No hay éxito falso
  silencioso: las deudas salen en `_report.json`.

## Tests

```sh
sh tests/run_tests.sh
```

Resultado medido el 27-nov-2026 en WSL:

| Comprobación | Resultado |
|---|---|
| Pruebas unitarias (`tests/test_gen.py`) | 16, 0 fallos |
| Vectores de `tests/test_stubs.c` | 11, 0 fallos |
| Determinismo | dos generaciones comparadas con `cmp`; idénticas |
| Compilación | `-std=c99 -O2 -Wall -Wextra -Werror`, sin warnings |
| Entorno | Python 3.14.4, gcc 15.2.0; `clang` ausente, paso opcional omitido |
| Código de salida | 0 |

`tests/run_tests.sh` usa `python3`, `gcc` y `cmp`; si existe `clang`, añade una
comprobación de sintaxis. No necesita teléfono, GPU ni el ejecutable del juego.

## Contrato con el runtime del repositorio

Comprobado contra `tools/recomp/runtime.h`:

- `cpu_t`, `c->r[]` y `c->halt` existen.
- `xr_stub_trace(c, idx)` y `XR_STUB_SETERR(c, e)` **no** existen en el runtime
  real; solo están definidos en `tests/mock_runtime.h`.
- El nombre `imx_<rva>` y el formato hexadecimal coinciden con
  `tools/analysis/gen_imports.py`.

Por tanto, los tests demuestran que el generador y los stubs funcionan contra el
mock, **no** que los stubs generados compilen contra el runtime actual. La
integración en `imports.c` requiere un adaptador para `xr_stub_trace`/
`XR_STUB_SETERR` o ampliar `runtime.h`. Estado: **[PENDIENTE]**.

Los stubs no tocan `c->r[4]` (comprobado en los vectores).
