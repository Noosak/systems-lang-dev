---
name: c-cpp-engineering
description: "C and C++ systems/firmware engineering pitfalls and MCP workflow (fw_context compile_commands.json indexing, Serena clangd, Compiler Explorer assembly, CMake+Ninja+CTest sanitizer presets, compile-time dev isolation, C11 NDEBUG-immune tests, and direct signature evolution)."
---

# C / C++ Systems Engineering

## MCP Tools & Reading Discipline

- **Build-aware context (`fw_context` MCP)**: Run `<plugin>/scripts/fw_context_sync.py --repo <dir> --setup` once per repo to build the index and install the local `post-commit` hook. Before dispatching `gate-auditor` after batch edits, run `fw_context_sync.py` once (in parallel with final tests) so the auditor gets an up-to-date index; never call `reindex_file` per file.
- **LSP & codegen (`serena` / `compiler_explorer` MCP)**: Use `serena` on unindexed trees and `compiler_explorer` to verify cross-compiler assembly/inlining.
- **Targeted reads & callers**: Do not read large source files whole without line ranges; both during read-only audits and before editing shared symbols, map structure and callers via `fw_context` / `serena` (`activate_project` on the repo root first) and then read exact line windows.

## High-Risk Pitfalls

1. **Unified `CMake + Ninja + CTest` & `OBJECT` library deduplication**:
   - Build and run host C/C++ unit and SIL suites via `CMakeLists.txt` + `CTest` (`cmake -G Ninja -DCMAKE_EXPORT_COMPILE_COMMANDS=ON` + `ctest --output-on-failure -j`) across Windows and POSIX—never hand-rolled `.sh`/`.ps1` compiler loops.
   - Group shared `.c` sources into `OBJECT` libraries by compile-definition tuple to avoid COFF/ELF weak-symbol drift, and expose `none`, `asan_ubsan`, `tsan`, and `libFuzzer` presets.
2. **CMake `-D` silent fallback trap**:
   - CMake silently ignores unknown or misspelled `-D` flags and falls back to defaults (e.g. running `none` instead of `tsan` with `EXIT=0`). Verify active flags in `CMakeCache.txt` or exact expected `X/Y` test counts rather than trusting exit code alone.
3. **Compile-time isolation of dev/test symbols**:
   - Strip test keys, dev provisioning hooks, and debug backdoors from release binaries via compile-time guards (`#if DEV_MODE`), never runtime `if` branches, and verify absence via release symbol-table scans.
4. **Pure-C11 `NDEBUG`-immune tests & explicit instance contexts**:
   - Use pure-C11 frameworks (`utest.h`/`Unity`, `-std=c11`, never compiled as C++ or relying on `<assert.h>` `assert()`).
   - Keep mutable subsystem state in explicit instance context structs (not scattered globals/function statics) and cover drivers/transports with `init -> workload -> teardown -> re-init` under ASan/UBSan.
5. **Direct signature evolution (no parallel legacy shims)**:
   - When upgrading an API to fix a concurrency, ABA, lifetime, or safety boundary, change the existing signature and delete the old one so the compiler flags every unmigrated production caller and test—never leave an unmigrated legacy function beside a test-only `*_v2`/`*_epoch` wrapper.

## Stop Conditions

- Stop with `[BLOCKED_MISSING_PREREQ]` when cross-compilers/sanitizers are absent (`[Unverified Target Branch]`), or `[BLOCKED_SPEC_UNANCHORED]` when ABI/FFI ownership contracts are undefined.
