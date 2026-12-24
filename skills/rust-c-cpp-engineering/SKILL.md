---
name: rust-c-cpp-engineering
description: "Language engineering guide and MCP workflow for Rust, C, and C++ systems programming (Serena LSP semantic navigation with rust-analyzer/clangd, Compiler Explorer assembly verification, docs.rs crate lookup, FFI boundaries, memory/concurrency safety, and static analysis). Use when writing, optimizing, debugging, or reviewing Rust, C, or C++ code."
---

# Rust / C / C++ Language Engineering Guide

## Use the connected MCP tools before guessing

1. **Semantic symbol navigation (`serena` MCP — `rust-analyzer` + `clangd`)**: Prefer symbol definitions, references, and type-aware navigation over blind text grep when exploring or refactoring multi-file Rust, C, or C++ projects.
2. **Rust crate APIs & versions (`docs_rs` MCP)**: Check exact crate versions, trait bounds, feature flags, and module paths on `crates.io` / `docs.rs` instead of relying on memory.
3. **Assembly & compiler codegen (`compiler_explorer` MCP -> `godbolt.org`)**: When optimizing hot paths, checking whether abstractions inline away, verifying SIMD/branchless codegen, or comparing `rustc`/`gcc`/`clang`/cross-compilers, compile the snippet and inspect real assembly/LLVM IR.
4. **Embedded C/C++ build-aware context (`fw_context` MCP, if enabled)**: For `#ifdef`-heavy firmware/OS trees, use `compile_commands.json` semantic indexing to verify active preprocessor branches.
   - Run `<plugin>/scripts/fw_context_sync.py --repo <dir> --setup` once per repo to build the index and install the local `post-commit` hook.
   - Before dispatching `gate-auditor` after batch edits, run `fw_context_sync.py` once (in parallel with final tests) so the auditor gets an up-to-date index; never call `reindex_file` per file.
   - Do not read large source files whole without line ranges: jump to exact line windows when symbol names are known, and use `fw_context` / `serena` to list all callers before editing shared symbols.

## Rust engineering standards

- **Verification loop & build-matrix coverage**:
  - Run `cargo check`, `cargo clippy --all-targets -- -D warnings`, and `cargo test` (plus `cargo miri test` for isolated `unsafe` logic when available).
  - Keep iteration output concise to save context: prefer `--message-format=short` for `cargo check`/`clippy` and `cargo nextest run` or `cargo test --locked -q` during inner edit loops, reserving full verbose logs for failing targets.
  - Verify `--no-default-features --all-targets` builds, gating feature-coupled tests/examples via `required-features` in `Cargo.toml`.
  - Type-check non-host OS conditional branches via `cargo check --target <triple>` whenever modifying multi-target code, or disclose uncompiled branches explicitly as `[Unverified Target Branch]`.
- **Cohesion-first modularity (anti-shallow-split)**:
  - Define module boundaries by single capability and private state ownership (`1 capability <-> 1 deep module`, `1 backend <-> 1 file`), never by arbitrary line-count caps.
  - Extract large inline `#[cfg(test)]` blocks or zero-leak stateless wire codecs first.
  - Never split a cohesive state machine into `pub(super)` / `pub(in ...)` field bags or `>= 8`-argument free helpers.
- **Standardized Rust test runner & declarative harnesses**:
  - Check in `.config/nextest.toml` with explicit per-test `slow-timeout` / `terminate-after` and leak detection (`cargo nextest run`, falling back cleanly to `cargo test --locked` when `cargo-nextest` is absent).
  - Replace repetitive copy-pasted `#[test]` permutations with declarative table-driven scenario macros and `proptest` / `loom` property harnesses.
  - Provide one deterministic project gate script with standard tiers (e.g., check/lint, fast unit tests, full suite) so low-context execution threads run standard gates without improvising flag combinations.
- **Metamorphic & cross-peer loopback verification (anti-mock-drift)**:
  - Prefer `final_state(unbatched) == final_state(coalesced/chunked)` metamorphic properties and live localhost loopback against real compiled C/Rust peer binaries over call-count mocks (`mockall`) or snapshot `--accept` workflows.
  - Avoid `#[cfg(loom)]` production source pollution unless testing an isolated self-contained lock-free primitive crate.
- **Unsafe discipline**: Minimize `unsafe` scope to narrow, auditable helpers. Every `unsafe` block must carry a `// SAFETY:` comment naming the exact invariant upheld and why callers cannot violate it.
- **Error & panic hygiene**: Use structured errors (`thiserror` in libraries, contextual errors at binary boundaries). Never use `.unwrap()` or `.expect()` on untrusted input, I/O, or runtime-recoverable paths.
- **Type modeling**: Use newtypes and enums (`struct SlotId(u16)`, explicit state enums) so invalid states cannot compile.
- **Hot-path performance**: Avoid hidden heap allocations (`Vec`/`String` cloning, `format!`) inside packet/frame loops; reuse pre-allocated buffers/slots and verify with real benchmarks (`benchmark-checklist`).
- **Async cancellation & wakeup scoping**:
  - Use level-triggered monotonic cancellation (`watch` or `CancellationToken`) rather than edge-triggered `Notify` for shutdown/cancel state so waiters cannot miss a prior transition.
  - When awaiting edge-triggered `Notify`, scope `pin!(notify.notified())` to the minimal `{ ... }` block so a cancelled wait future cannot linger across subsequent `.await` points and steal a FIFO wakeup.

## C / C++ engineering standards

- **Build database**: Keep `compile_commands.json` up to date (`-DCMAKE_EXPORT_COMPILE_COMMANDS=ON`) so `clangd` and `clang-tidy` see exact flags, defines, and include paths.
- **Types & UB avoidance**:
  - Use fixed-width types (`uint8_t`, `uint32_t`, `size_t`) at interfaces and wire formats.
  - Never cast raw byte buffers directly to packed/unaligned structs or violate strict aliasing; decode/encode with `memcpy` or explicit byte helpers.
  - Guard against signed integer overflow, shift-width UB, and unchecked buffer lengths.
- **Resource lifetime**: Use RAII in C++ and deterministic single-exit `goto cleanup` unwind labels in C.
- **Concurrency vs MMIO**: `volatile` is strictly for hardware MMIO registers or signal flags — never use `volatile` for thread/core synchronization. Use C11 `<stdatomic.h>` / C++ `<atomic>` with explicit memory ordering.
- **Explicit instance contexts & deterministic reset**:
  - Encapsulate mutable subsystem state inside explicit instance context structs rather than scattering cross-file mutable `extern` globals or function-local statics.
  - Cover stateful drivers/transports with multi-cycle re-init regression tests (`init -> active workload -> teardown -> re-init`) under `-Wall -Wextra -Werror -fsanitize=address,undefined`.
- **Sanitizers & warnings**: Build host tests with `-Wall -Wextra -Werror` and run `-fsanitize=address,undefined` whenever refactoring pointer/buffer/parser logic.
- **Standardized `CMake + Ninja + CTest` test runner (ban ad-hoc compiler scripts)**:
  - Build and execute all host C/C++ unit and SIL suites through `CMakeLists.txt` + `enable_testing()` + `CTest` (`cmake -G Ninja -DCMAKE_EXPORT_COMPILE_COMMANDS=ON` + `ctest --output-on-failure -j`).
  - Run this unified path across Windows and POSIX/Linux — **never** via hand-rolled `.sh` or `.ps1` compiler loops.
- **Sanitizer presets & `OBJECT` library deduplication**:
  - Expose CMake sanitizer presets: `none`, `asan_ubsan`, `tsan` (for multi-thread `<stdatomic.h>` handoffs), and dual-mode `libFuzzer` `-runs=N` targets with standalone deterministic PRNG fallback for non-fuzzer toolchains.
  - Group shared production `.c` files into CMake `OBJECT` libraries by identical compile-definition tuples so sources compile once without archive weak-symbol drift across COFF/ELF linkers.
- **CMake `-D` silent fallback trap**: CMake silently ignores unknown or misspelled `-D` variables and falls back to defaults (e.g., running `none` instead of `tsan` with `EXIT=0`). Verify active flags in `CMakeCache.txt` or by exact expected test counts (and run documented commands verbatim) rather than trusting exit code alone.
- **Compile-time isolation of dev/test symbols**: Strip test keys, dev provisioning hooks, and debug backdoors from release binaries via compile-time guards (`#if DEV_MODE` / `#[cfg(feature = "...")]`), never runtime `if` branches, and verify absence via release symbol-table scans.
- **Pure-C11 `NDEBUG`-immune test macros**: Use pure-C11 auto-registering single-header frameworks (`utest.h` or `Unity`) for C11 code so tests compile as genuine C11 (`-std=c11`, never compiled as C++ under `GoogleTest`/`Catch2` where `_Atomic`, designated initializers, and `void *` rules diverge), and never rely on `<assert.h>` `assert(...)` in tests.

## Rust <-> C/C++ FFI boundaries

- Pin ABI explicitly (`#[repr(C)]`, `extern "C"`, fixed-width scalars, explicit pointer + length pairs).
- Never let a Rust panic unwind across an `extern "C"` boundary (`catch_unwind` or abort).
- Document ownership across every FFI call: who allocates, who frees, and whether borrowed pointers remain valid only for the duration of the call.
- **Async kernel I/O completion drain**:
  - Once an OS async operation returns `PENDING`, drain completion on EVERY exit path—including error, cancellation, timeout, and `Drop`—before freeing, reusing, or unpinning buffers or control structs (e.g., blocking `GetOverlappedResult(..., TRUE)` after `CancelIoEx`, or reaping submitted `io_uring` CQEs).
  - If the I/O races cancellation and completes successfully, propagate the real completion status and byte count instead of discarding them as cancelled or timed out.

- **Direct signature evolution (no parallel legacy shims)**: When upgrading an API to fix a concurrency, ABA, lifetime, or safety boundary, change the existing signature and delete the old one so the compiler catches every unmigrated production caller and test—never leave an unmigrated legacy function beside a test-only `*_v2`/`*_epoch` wrapper.

## Boundary & Stop Conditions

- **Out of boundary**: Language-level tool checks (`clippy`, `clangd`, `godbolt`) do not verify hardware errata, analog bus behavior, or cross-thread protocol liveness alone.
- **Forbidden wrong defaults**: Never guess crate APIs/feature flags from memory (`docs_rs`), write `unsafe` without a `// SAFETY:` invariant, use `volatile` for thread sync, or add ad-hoc compiler-loop test scripts.
- **Fail-closed stop**: Stop and emit `[BLOCKED_MISSING_PREREQ]` when target cross-compilers/sanitizers are absent (`[Unverified Target Branch]`), or `[BLOCKED_SPEC_UNANCHORED]` when ABI/FFI ownership contracts are undefined.
