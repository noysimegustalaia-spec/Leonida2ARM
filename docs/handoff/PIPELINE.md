# 02 — Pipeline: how the port is built and measured

## 1. Stages

```
 shipped binary (read-only, never executed)
        │
        │ tools/recomp/scan.py      enumerate .pdata, decode, rank
        ▼
 function inventory (RVA, size, instruction mix)
        │
        │ tools/recomp/recomp.py    x86-64 → C99, one function per RVA
        ▼
 recomp.c  (one translation unit, ~105 MB, ~26 000 functions)
        │
        ├── Windows: clang (mingw target) + gcc link  → gamecore.exe
        └── Android: clang --target=aarch64-linux-android21 → libgamecore.so
                                   │
                                   ▼
                        runtime.h + imports.c + com.c + proxy.c + …
```

The translated C is architecture-neutral. The PC build exists so the CPU
emulation can be iterated without a phone; it uses the same arena, the same TEB,
the same dispatch table and the same IAT shims as the ARM64 build.

## 2. Files and what owns what

| Path | Role |
|---|---|
| `tools/recomp/recomp.py` | the lifter: decode, lift, emit C |
| `tools/recomp/runtime.h` | CPU state, memory accessors, 282 `xr_` helpers |
| `tools/recomp/harness_android.c` | arena, image load, entry, `main()` |
| `tools/gen_imports.py` | generates the IAT shims from the import table |
| `build/imports/imports.c` | 587 shims, 103 implemented, the rest are stubs |
| `build/d3d12/com.c` | host-side D3D12 object model (vtable, refcount, private data) |
| `build/d3d12/proxy_gen.c` | generated thunk table + interface descriptors |
| `build/d3d12/state_tables.c` | D3D12/DXGI enum → Vulkan enum tables |
| `build/entry_test/recomp.c` | the generated translation unit |

## 3. Commands

Scan (writes the inventory and the admission ranking):

```
python tools/recomp/scan.py --exe <image> --out build/recomp2/scan_cache_cap.json
```

Lift the whole closure (the RVA list decides what is emitted):

```
python tools/recomp/recomp.py --exe <image> \
       --imports data/imports.json \
       --rva-file data/closure_rvas.json \
       --out build/entry_test/recomp.c
```

`--imports` is what turns `call qword ptr [rip+X]` into `imp_<iat_rva>(c)`; without
it the IAT calls stay indirect and every one of them halts.

`--rva-file` takes a JSON array; entries may be `0x…` strings or plain integers.
Only RVAs that are the start of a `.pdata` entry are accepted. The emitter prints
`<n> requested, <m> translatable` and then `translated: <t>, failed: <f>`.

Build for Windows:

```
powershell tools/recomp/build_win.ps1            # compile changed units + link
powershell tools/recomp/build_win.ps1 -LinkOnly   # relink only
```

Build for Android (same sources, different target):

```
clang --target=aarch64-linux-android21 -O2 -fno-strict-aliasing -fno-builtin \
      -I tools/recomp -I build/imports -c build/entry_test/recomp.c -o recomp.o
```

Run one entry point:

```
powershell tools/recomp/run_entry.ps1
```

Grow loop: run, read the halt, add the missing target as a seed, lift again,
rebuild, repeat.

```
powershell tools/recomp/grow.ps1 -MaxIters 5
```

## 4. Adding a translated function

1. Append its RVA (as `0x…`) to `build/recomp/seeds.txt`, one per line.
2. Run the extra-unit lift into `build/recomp/extra/recomp.c`. It is compiled with
   `-DXR_STRONG_EXTRA=1 -Dxr_dispatch_table=xr_dispatch_table_b
   -Dxr_dispatch_count=xr_dispatch_count_b`, so its symbols do not collide with
   the main unit and `xr_indirect` consults both tables.
3. Rebuild. The extra unit is linked next to the main one; no other change.

A direct call to an untranslated callee no longer stops translation: the emitter
routes it through `xr_indirect`, so one missing function costs one halt, not a
whole dead subtree.

## 5. Adding an instruction (the three-place rule)

A mnemonic is only "supported" when all three exist:

1. **Semantics** — a helper in `runtime.h` (`static inline`, prefixed `xr_`),
   aliasing-safe, no libc.
2. **Emission** — a branch in `recomp.py` (`emit_vec_arith`, `emit_vec_move`,
   `emit_cvt`, `emit_jmp`, …). `emit_vec_arith` has **no generic fallback**:
   every admitted mnemonic needs its own branch.
3. **Admission** — the mnemonic in the `SUPPORTED` set, keyed by the *raw*
   decoded key (`mn_id`, prefixes included), not by the bare name.

Admission is not verification. `tools/recomp/isa_audit.py` cross-checks the two
lists and reports `ok` / `bad` / `not-found`; run it after every batch.

Legacy two-operand SSE forms are rewritten to three-operand VEX by the `LEGACY2`
table (which also renames `mn` to `"v" + mn`). Three-operand-only forms such as
`palignr` are not in that table and must be emitted as-is.

## 6. Testing

| Test | What it proves |
|---|---|
| `build/vectest/diff_parity.c` | every vector helper against a scalar reference, 4 000 random cases each |
| `build/vectest/audit_runtime.c` | aliasing and upper-half behaviour at width 32 and 16 |
| `build/vectest/vcmp_emit_test.py` | all 44 `vcmp*` mnemonics hit the right predicate table |
| `tools/recomp/isa_audit.py` | every admitted mnemonic has an emitting branch |
| `build/d3d12/com_test.c` | COM object model: 251 checks |
| `state_tables` harness | ~70 enum vectors plus a real link test |

The differential rule for floating point: NaN **sign and payload** may differ
between x86 and ARM; "is NaN" must agree. Anything else must match bit for bit.

## 7. Failure classification

When the guest halts, the interesting fields are `halt_target`, the last eight
entries of `iring_t` / `iring_rax`, and `shadow[]`. Three classes:

| Class | Meaning | Fix |
|---|---|---|
| `halt_target` is a real function start | not in either dispatch table | add as a seed |
| `halt_target` is data or an IAT slot | a missed veneer | extend `xr_indirect` or the IAT map |
| `halt_target` is 0 or garbage | bad register state | bug in the emitter or a helper |

`fault = 1` without a halt means an out-of-arena access: usually a heap range the
`VirtualAlloc` layer refused.
