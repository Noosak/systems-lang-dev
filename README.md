# Systems Lang, Compiler & Simulation Plugin

Portable AI coding agent plugin covering Rust, C, and C++ systems engineering plus SIL/DST/HIL verification workflows.

## Bundled Components

- `skills/rust-c-cpp-engineering`: LSP-guided navigation, FFI boundaries, memory/concurrency safety, Compiler Explorer assembly checks, and static analysis.
- `skills/simulation-testing`: Boardless SIL closed-loop plant/FSM testing, DST fault injection, fuzzing/Miri, QEMU/`native_sim`, and live-hardware E2E/HIL test harness checks (resource conservation, target reset teardown, brown-out bisection).
- `scripts/launch_serena.py`: Portable wrapper that prepends optional `SERENA_EXTRA_PATH` and `~/.cargo/bin` before launching Serena LSP MCP.
- `scripts/fw_context_sync.py`: Portable compile-database cleaner, local LM Studio/Ollama fail-soft probe, and non-invasive `.git/hooks/post-commit` sync helper for `fw-context`.

## Optional Local MCP Setup

Local `mcp_config.json` and `venvs/` are intentionally gitignored. Configure MCP servers (`serena`, `fw_context` for `compile_commands.json` build-aware C/C++ firmware indexing, `docs_rs`, `compiler_explorer`) locally using placeholders such as `<path-to-venv-python>` and `<path-to-launcher>` without committing machine-specific paths.

## Verification

```sh
python -B scripts/verify_plugin.py --install-hooks
python -B scripts/verify_plugin.py
```
