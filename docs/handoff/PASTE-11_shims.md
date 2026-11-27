# PASTE-11 — the next 40 IAT shims

The port reimplements imported Win32 functions as `imp_<iat_rva>(cpu_t *)`
shims. 103 of 587 exist; the rest return 0, which is indistinguishable from
success and hides bugs. This task implements the shims on the boot path.

## What to produce

**`imports_extra.c`** — one function per API below, in the style of
`src/imports.c`, plus a `NOTES.md` (≤30 lines) listing what you could not do.

For each API name, find the declaration in `src/imports.h` whose comment names
it, and implement **that symbol** (`imp_<hex>`). If `src/imports.c` already
implements it, skip it and say so in `NOTES.md`; do not define a symbol twice.

### Group A — process and time
`GetCurrentProcessId`, `GetCurrentThreadId`, `GetSystemTimeAsFileTime`,
`GetSystemTimePreciseAsFileTime`, `QueryPerformanceCounter`,
`QueryPerformanceFrequency`, `GetTickCount`, `GetTickCount64`, `Sleep`,
`GetSystemInfo`, `IsProcessorFeaturePresent`.

### Group B — files
`CreateFileW`, `GetFileSize`, `GetFileSizeEx`, `ReadFile`, `WriteFile`,
`SetFilePointer`, `SetFilePointerEx`, `CloseHandle`, `GetFileAttributesW`,
`GetFileAttributesExW`.

### Group C — synchronisation
`CreateEventW`, `SetEvent`, `ResetEvent`, `WaitForSingleObject`,
`CreateMutexW`, `ReleaseMutex`, `CreateSemaphoreW`, `ReleaseSemaphore`,
`InitializeCriticalSection`, `EnterCriticalSection`, `LeaveCriticalSection`,
`DeleteCriticalSection`, `GetCurrentThread`, `TlsAlloc`, `TlsGetValue`,
`TlsSetValue`, `TlsFree`.

### Group D — diagnostics and environment
`GetLastError`, `SetLastError`, `IsDebuggerPresent`, `OutputDebugStringA`,
`OutputDebugStringW`, `GetCommandLineA`, `GetCommandLineW`,
`GetEnvironmentVariableW`, `GetModuleFileNameA`, `GetModuleFileNameW`,
`GetModuleHandleW`, `LoadLibraryExW`, `GetProcAddress`, `FreeLibrary`,
`SetUnhandledExceptionFilter`, `TerminateProcess`, `RaiseException`,
`VirtualProtect`, `FlushInstructionCache`.

## Contract

* Arguments follow `01_ABI.md §3`: arg0 `r[1]`, arg1 `r[2]`, arg2 `r[8]`,
  arg3 `r[9]`, then the stack at `r[4]+0x28`.
* The six helpers `A`, `RAX`, `F32`, `F64`, `R32`, `R64` are **file-static inside
  `src/imports.c`** (lines 35–47). They are not exported. Reproduce them at the
  top of `imports_extra.c` with the same names and bodies, copied from
  `src/imports.c`, or give them distinct names and use those. Do not declare them
  `extern`: that would not link.
* Leave `c->r[4]` unchanged. Never abort.
* **Never fake success** for anything the guest will act on:
  * `CreateFileW` on a path that does not exist → `INVALID_HANDLE_VALUE`
    (`0xFFFFFFFFFFFFFFFF`), `GetLastError() = 2`.
  * `GetFileSizeEx` on an invalid handle → `FALSE`, size untouched.
  * `LoadLibraryExW`/`GetProcAddress` → `NULL` unless the module/function is one
    this port actually provides; keep a small static table and be honest.
  * `VirtualProtect` → `TRUE` only if the range lies inside the arena; otherwise
    `FALSE`.
* `GetSystemInfo` and `GetSystemTimeAsFileTime` write to guest memory: validate
  the pointer with the arena bounds before writing, and write nothing on failure.
* `EnterCriticalSection`/`LeaveCriticalSection` are no-ops that return: the port
  is single-threaded by contract. `InitializeCriticalSection` zeroes the 40-byte
  struct when the pointer is valid.
* `TlsAlloc` returns indices from 1 upward, never 0; `TlsGetValue` on an
  unallocated index returns 0.
* Time must be monotonic across calls even if the host clock jumps. Use a single
  static base captured at first use.
* `GetLastError`/`SetLastError` use one `static uint32_t`.

## Definition of done

`gcc -std=c99 -O2 -Wall -Wextra -c imports_extra.c` with zero warnings, and
`clang --target=aarch64-linux-android21 -c` the same. A duplicate-symbol check:
`nm -g imports_extra.o` must not intersect `nm -g imports.o`.
