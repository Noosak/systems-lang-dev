---
name: rust-engineering
description: "Rust systems engineering pitfalls and MCP workflow (Serena rust-analyzer, docs.rs crate lookup, Compiler Explorer assembly, build-matrix verification, cohesion-first modularity, async cancellation and OS async I/O drain, and direct signature evolution)."
---

# Rust Systems Engineering

## MCP Tools & Reading Discipline

- **Semantic navigation (`serena` MCP)**: Call `activate_project` on the workspace root containing `Cargo.toml` first; both during read-only audits and before editing shared symbols, use `get_symbols_overview` and `find_referencing_symbols` to map structure and callers across crates, then read exact line ranges (do not read large source files whole).
- **Crate APIs (`docs_rs` MCP)**: Check exact crate versions, feature flags, and module paths on `docs.rs` instead of guessing from memory.
- **Codegen (`compiler_explorer` MCP)**: Verify inlining, SIMD, or branchless assembly directly when optimizing hot paths.

## High-Risk Pitfalls

1. **Verification matrix & short output**:
   - Use `cargo check --message-format=short`, `cargo clippy --all-targets --message-format=short -- -D warnings`, and `cargo nextest run` (falling back to `cargo test --locked -q`) in inner edit loops.
   - Verify `--no-default-features --all-targets` (gating feature-coupled tests via `required-features`), and type-check non-host OS branches with `cargo check --target <triple>` or mark them `[Unverified Target Branch]`.
2. **Cohesion-first modularity (no shallow splits)**:
   - Draw module boundaries by single capability and private state ownership (`1 capability <-> 1 deep module`, `1 backend <-> 1 file`), never by arbitrary line caps.
   - Extract large inline `#[cfg(test)]` blocks or stateless codecs first; never split a state machine into `pub(super)` field bags or `>= 8`-arg helpers.
3. **Metamorphic & real-peer loopback tests (anti-mock-drift)**:
   - Prefer `final_state(unbatched) == final_state(coalesced/chunked)` properties and live localhost loopback against real compiled peers over call-count `mockall` assertions or `--accept` snapshots.
   - Keep `#[cfg(loom)]` out of production crates unless testing an isolated lock-free primitive crate.
4. **Async cancellation & OS async I/O drain**:
   - Use level-triggered cancellation (`watch` / `CancellationToken`) rather than edge-triggered `Notify` so waiters never miss prior transitions; scope `pin!(notify.notified())` to the minimal `{ ... }` block so cancelled futures do not steal FIFO wakeups.
   - Once an OS async call returns `PENDING`, drain completion on EVERY exit path (`Drop`, cancel, timeout, error) before freeing/reusing buffers (e.g. blocking `GetOverlappedResult(..., TRUE)` after `CancelIoEx`, or reaping `io_uring` CQEs); if I/O races cancellation and succeeds, propagate real status and byte count.
5. **Direct signature evolution (no parallel legacy shims)**:
   - When upgrading an API to fix a concurrency, ABA, lifetime, or safety boundary, change the existing signature and delete the old one so `rustc` flags every unmigrated production caller and test—never leave an unmigrated legacy function beside a test-only `*_v2` wrapper.

## Stop Conditions

- Stop with `[BLOCKED_MISSING_PREREQ]` when cross-targets/sanitizers are absent (`[Unverified Target Branch]`), or `[BLOCKED_SPEC_UNANCHORED]` when FFI/ABI ownership contracts are undefined.
