---
name: simulation-testing
description: "Boardless software simulation, SIL closed-loop plant/FSM testing (motor control, digital power, control loops, fault protection), deterministic fault-injection testing (DST), fuzzing/Miri, QEMU/native_sim emulation, and live-hardware E2E/HIL integration test harnesses (shared-host resource conservation, target reset-and-run teardown, and reset-cause/brown-out bisection). Use when testing state machines, control/protocol logic, or automated SIL/HIL benches."
---

# Boardless Simulation & SIL Testing Guide

Validate state machines, control loops, protection logic, and protocol parsers in software before risking real hardware (MOSFETs, power stages, motors, or target boards).

## 1. Separate logic from hardware seams first

Make the production C/C++/Rust control algorithm, state machine, or protocol core buildable directly on the host without MCU registers:
- **Thin I/O boundary**: Feed inputs (ADC counts, currents/voltages, encoder/Hall angles, timestamps, RX frames) and collect outputs (PWM duties, gate enable/disable, fault latch flags, TX frames) through a narrow struct or trait/vtable.
- **Compile the exact production source**: Run the real state-machine and fixed-point/float math code on the host rather than rewriting a separate Python copy that drifts from firmware.

## 2. Closed-loop SIL simulation for motor & digital power control

When verifying motor drives (FOC/BLDC/PMSM) or power converters (Buck/Boost/Buck-Boost/PFC):

1. **Minimal discrete-time plant model**: Model the relevant electrical/mechanical dynamics at the control or switching timestep `dt` (e.g., RL/RLC inductor-capacitor dynamics, back-EMF + rotor inertia, load resistance/step, sensor quantization and latency).
2. **Mandatory fault-injection & protection matrix**: Drive the real protection FSM through deterministic scenarios and assert **safe-state entry within bounded ticks**:
   - Power: UVLO, OVP, OCP / short-circuit, output load step (0% <-> 100%), soft-start abort, OTP thermal trip, inductor/duty saturation, hiccup vs latch-off hysteresis and recovery.
   - Motor: locked rotor / stall, phase overcurrent, DC-bus overvoltage on regeneration/braking, Hall/encoder dropout or stuck signal, startup/open-to-closed-loop handoff, command watchdog timeout.
   - Gate safety: verify PWM force-off / Hi-Z transitions, dead-time clamping, and that no state transition re-enables outputs before faults clear and hysteresis conditions hold.
3. **Numeric & control sanity**: Verify PI/PID anti-windup clamping, Q-format/fixed-point overflow or sign-extension edge cases (pair with `smt-proof-z3` for exhaustive arithmetic bounds), and save CSV/waveform traces when diagnosing overshoot or oscillation.

## 3. Deterministic Simulation Testing (DST) for state machines & protocols

For async/event-driven state machines, retry logic, and transport protocols:
- **Virtual clock + seeded PRNG**: Never sleep in real wall-clock time; advance a virtual tick/clock explicitly and drive all fault injection (packet loss, reorder, duplication, link drop, timeout, jitter) from one logged `SEED`.
- **100% replayable failures**: Always print the failing `SEED` and step count so re-running with the same seed reproduces the bug deterministically.
- **Differential & property checks**: Compare the real implementation against a simple reference model across random valid/invalid command sequences (`proptest` in Rust, seeded driver loops in C/C++) and assert core invariants after every step.
- **Partial-header continuity across non-terminal transitions**: If a framed stream keeps its ring buffer open across pause/resume/reconfig transitions, explicitly test resuming after reading only part of a frame header (`1..hdr_len-1` bytes).
- **Cross-peer zero-mock loopback co-simulation**:
  - When a host/client protocol stack pairs with a firmware/daemon peer that already compiles for host SIL, build a lightweight headless SIL peer executable bound to an ephemeral localhost UDP/TCP/pipe endpoint (`127.0.0.1:0` printing the bound port on stdout).
  - Drive real client <-> real peer sessions end-to-end without mocks to prevent cross-repo wire/credit/state drift.
- **Metamorphic equivalence for coalescing, batching & chunking**:
  - For request coalescers, pipelined batchers, and segmented transfer engines, assert `final_state(unbatched_1_by_1) == final_state(coalesced_or_chunked)` across seeded operation streams and randomized MTU/window splits instead of static test permutations.
- **Dynamic handshake echo (no symmetric constant shortcuts)**:
  - Derive negotiated session parameters (window depth, frame/packet limits, initial sequence, epoch) dynamically from the peer's wire offer/confirm frames rather than hardcoding matching constants on both sides, so clamping and downgrade mismatches fail in DST before live integration.
- **Read-back assertions for kernel-quantized attributes**:
  - Assert `set(requested) -> expected = get() -> assert restored == expected` instead of comparing restored state against the raw requested value.
  - Account for OS schedulers and sockets quantizing timeouts and buffer sizes differently across platforms (e.g., jiffy/tick rounding or kernel buffer double-booking).

## 4. Local boardless emulation, sanitizers & fuzzing

Run these checks directly via CLI toolchain invocations:
- **QEMU multi-arch emulation**:
  - `qemu-system-arm`, `qemu-system-riscv32`, `qemu-system-xtensa`, `qemu-system-x86_64`
  - Boot real firmware ELFs headlessly with serial log capture (`-nographic`) or GDB stub (`-s -S`) for automated smoke and fault-recovery tests.
- **RTOS host SIL**:
  - Zephyr: `west build -b native_sim` and `west twister -p native_sim -T <test_dir>`
  - ESP-IDF: host-native Linux/POSIX target (`idf.py --preview set-target linux`) or host CMake test builds with Unity/CMock stubs.
- **Memory safety & fuzzing**:
  - C/C++: `clang`/`gcc` with `-fsanitize=address,undefined` for host SIL tests; `-fsanitize=fuzzer,address,undefined` for untrusted wire/frame parsers.
  - Rust: `cargo miri test` (for `unsafe` / pointer / bit-level soundness) and `cargo test` with `proptest` (reserve `loom` for isolated lock-free primitive crates).
- **Build-integrated dual-language SIL/DST test runners**:
  - C/C++ host SIL/DST: drive suites through `CMake + Ninja + CTest` (shared static core + `target_compile_definitions` variant targets + `-fsanitize=address,undefined` presets + pure-C11 `utest.h`/`Unity` assertions), retiring ad-hoc `.sh`/`.ps1` compiler-loop runners.
  - Rust protocol/state-machine DST: drive suites through `cargo nextest` (`.config/nextest.toml` process/timeout isolation, with `cargo test --locked` fallback) + declarative table macros + `proptest` seeded replay (use `loom` only on isolated lock-free primitive crates).
- **Dual-mode `libFuzzer` + `TSan` CTest gates**:
  - Compile `LLVMFuzzerTestOneInput` ingress-parser targets in two modes: `-fsanitize=fuzzer,address,undefined` with bounded `-runs=N` corpus replay inside standard `ctest` gates, plus a standalone deterministic PRNG byte-mutator fallback when built without `libFuzzer`.
  - Pair `ASan+UBSan` with a `-fsanitize=thread` (`TSan`) CTest preset driving real multi-thread producer/consumer contention across `<stdatomic.h>` / SPSC / actor handoffs.
- **Testing anti-patterns to reject**: Do not pollute production modules with `#[cfg(loom)]` shims when `TLA+` + `TSan`/DST cover concurrency; reject blind snapshot `--accept` testing and call-count mocking frameworks (`mockall`/`CMock`) that couple tests to internal call counts rather than observable contract state.
- **Network impairment**: Inject controlled packet loss, delay, jitter, and reordering against real socket stacks (e.g., OS network-emulation disciplines such as `tc netem` or deterministic user-space fault-injecting UDP/TCP proxies).
- **Cross-OS sanitizer gate portability**: Keep `ASan + UBSan + TSan + libFuzzer` mandatory on POSIX/Linux targets; on Windows hosts where endpoint-protection heuristics may quarantine ASan-instrumented socket test binaries, expose native Windows ASan as an explicit opt-in preset rather than weakening POSIX sanitizer gates.

## 5. Verification reporting

State clearly what was simulated vs what still requires real silicon:
- Exact model assumptions (`dt`, idealized switches/sensors, unmodeled EMI/switching noise or peripheral errata).
- Seed / scenario matrix run, assertions checked, and any captured failure seed converted into a permanent regression test.
- **Shared-host & HIL harness conservation**: On shared developer/CI hosts, snapshot baseline resources (virtual buses, ports, services), reclaim strictly owned IDs (`post == baseline`), and never issue global `all` detach/kill commands.
- **Target reset & brown-out bisection**:
  - When a test halts a target CPU or runs RAM loaders, reset and resume normal target CPU execution inside `finally` to restore clocks and run state.
  - When high-speed bursts drop out (`NO_ACK`) while single ID reads pass, read the target's hardware reset-cause register (`POR`/`BOR` brown-out flags) at low clock before retuning bus signal-integrity parameters.

## 6. Parallel & multi-agent test conflict isolation

Keep concurrent CI runners, multi-agent workers, and parallel test shards mutually isolated by construction:
- **Ephemeral ports & scoped temp paths**: Bind automated unit/SIL/co-simulation listeners to ephemeral loopback ports (`127.0.0.1:0` / `[::1]:0`) and print the assigned port; scope all temporary files, sockets, and named pipes under per-run `TempDir`/`tempfile` or PID/UUID-unique names (never fixed ports or shared `/tmp/<fixed>` paths).
- **Pure-software default vs. locked HIL benches**:
  - Keep default `CTest`/`nextest` suites `100%` boardless and parallel-safe.
  - Guard physical/virtual HIL bench scripts (serial, USB, virtual USB buses, debug probes) with an exclusive host-wide OS file lock (`<temp>/hil_<target_id>.lock` recording owner PID + bounded wait timeout), combined with snapshot-and-restore cleanup (`post == baseline`) and target reset-and-run.
- **Isolated worker trees & output dirs**: Parallel writing workers use separate worktrees (`Workspace: "share"|"branch"`) and distinct build/target/model-checker output directories (including OS-temp `-metadir` for TLC) so concurrent builds never overwrite artifacts or pollute `git status`.
- **No orphan daemons holding resources**: Always terminate spawned peer/bridge child processes inside `try/finally` and drain pipes via `communicate()` so failed assertions never leave background processes holding ports or hardware handles.

## Boundary & Stop Conditions

- **Out of boundary**: Host SIL/DST/QEMU cannot model real EMI, brown-out resets, crystal drift, unmodeled peripheral errata, or analog signal-integrity ringing.
- **Forbidden wrong defaults**: Never replace missing real hardware/fuzzers with mocks claiming silicon sign-off, use hardcoded ports/paths in parallel tests, run global `all` teardown, or skip HIL OS file locks.
- **Fail-closed stop**: Clearly label simulated vs. silicon-only gaps; emit `[BLOCKED_MISSING_PREREQ]` when required emulators/targets/locks are unavailable, and `[OUT_OF_BOUNDARY]` for physical phenomena requiring bench capture.
