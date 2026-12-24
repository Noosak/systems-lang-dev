#!/usr/bin/env python3
"""Portable, zero-dependency `fw-context` compile_commands cleaner and sync runner.

Design:
- Keeps target business repositories 100% clean (`.fw-context/` lives in `.git/info/exclude`).
- Strips GCC-only codegen flags that break libclang/`clang -dM -E` while preserving all
  `-D`/`-I`/`-isystem`/`--sysroot`/`--target`/ABI flags.
- Probes local embedding servers (LM Studio 127.0.0.1:1234 -> Ollama 127.0.0.1:11434)
  with a 200 ms timeout and falls back cleanly to `--no-analyze --no-embeddings`.
- Uses a non-blocking lock file + `.sync.dirty` coalescing flag to avoid lock storms.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent

GCC_ONLY_EXACT = frozenset({
    "-mno-disable-hardware-atomics",
    "-mdisable-hardware-atomics",
    "-fstrict-volatile-bitfields",
    "-fno-tree-switch-conversion",
    "-fno-malloc-dce",
    "-fstack-usage",
    "-mlongcalls",
    "-mtext-section-literals",
    "-fconserve-stack",
    "-fno-var-tracking-assignments",
    "-fno-printf-return-value",
    "-fno-reorder-functions",
    "-freorder-blocks-algorithm=stc",
})
GCC_ONLY_PREFIXES = ("-fzero-init-padding-bits=",)
HOOK_MARKER = "# managed-by: fw_context_sync"
LOCK_STALE_SECS = 600


def find_fw_context() -> str | None:
    sub = ("Scripts", "fw-context.exe") if os.name == "nt" else ("bin", "fw-context")
    bundled = PLUGIN_ROOT / "venvs" / "fw-context-mcp" / sub[0] / sub[1]
    if bundled.is_file():
        return str(bundled)
    return shutil.which("fw-context")


def _strip_gcc_flags(tokens: list[str]) -> list[str]:
    return [
        t for t in tokens
        if t not in GCC_ONLY_EXACT and not t.startswith(GCC_ONLY_PREFIXES)
    ]


def clean_compile_commands(
    src_cc: Path,
    dst_cc: Path,
    repo_root: Path,
    include_dirs: list[str] | None = None,
) -> tuple[int, int]:
    """Filter and sanitize compile_commands.json atomically. Returns (kept, total)."""
    raw = json.loads(src_cc.read_text(encoding="utf-8"))
    prefixes = [
        (repo_root / d.strip()).resolve().as_posix().lower().rstrip("/") + "/"
        for d in (include_dirs or [])
        if d.strip()
    ]
    cleaned: list[dict] = []
    for entry in raw:
        fpath = Path(entry.get("file", ""))
        if not fpath.is_absolute() and entry.get("directory"):
            fpath = Path(entry["directory"]) / fpath
        f_norm = fpath.resolve().as_posix().lower() if fpath.parts else ""
        if prefixes and not any(f_norm.startswith(p) for p in prefixes):
            continue
        item = dict(entry)
        if isinstance(item.get("arguments"), list):
            item["arguments"] = _strip_gcc_flags([str(a) for a in item["arguments"]])
        elif isinstance(item.get("command"), str):
            toks = shlex.split(item["command"], posix=(os.name != "nt"))
            kept_toks = _strip_gcc_flags(toks)
            item["command"] = " ".join(kept_toks) if os.name == "nt" else shlex.join(kept_toks)
        cleaned.append(item)

    if not cleaned and raw:
        return 0, len(raw)

    dst_cc.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(cleaned, indent=2) + "\n"
    if dst_cc.is_file() and dst_cc.read_text(encoding="utf-8") == payload:
        return len(cleaned), len(raw)
    tmp = dst_cc.with_suffix(".json.tmp")
    tmp.write_text(payload, encoding="utf-8", newline="\n")
    os.replace(tmp, dst_cc)
    return len(cleaned), len(raw)


def discover_compile_commands(repo_root: Path, explicit: Path | None) -> Path | None:
    if explicit is not None:
        return explicit if explicit.is_file() else None
    candidates: list[Path] = []
    for base in (repo_root, repo_root / ".build", repo_root / "build", repo_root / "out"):
        if not base.exists():
            continue
        if base == repo_root:
            f = base / "compile_commands.json"
            if f.is_file():
                candidates.append(f)
        else:
            for f in base.rglob("compile_commands.json"):
                if ".fw-context" not in f.parts and ".git" not in f.parts:
                    candidates.append(f)
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def _http_get_json(url: str, timeout_s: float) -> dict | None:
    """Direct loopback HTTP GET (bypasses system proxy and Windows SSL cert store)."""
    u = urllib.parse.urlsplit(url)
    host = u.hostname or "127.0.0.1"
    port = u.port or (443 if u.scheme == "https" else 80)
    path = u.path + (f"?{u.query}" if u.query else "")
    conn = http.client.HTTPConnection(host, port, timeout=timeout_s)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        if resp.status != 200:
            return None
        return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None
    finally:
        conn.close()


def probe_embed_backend(
    lmstudio_url: str = "http://127.0.0.1:1234/v1/models",
    ollama_url: str = "http://127.0.0.1:11434/api/tags",
    timeout_s: float = 0.25,
) -> tuple[str, list[str]]:
    """Return ('lmstudio'|'ollama'|'none', model_ids)."""
    data = _http_get_json(lmstudio_url, timeout_s)
    if isinstance(data, dict):
        ids = [m.get("id", "") for m in data.get("data", []) if isinstance(m, dict)]
        return "lmstudio", [i for i in ids if i]
    data = _http_get_json(ollama_url, timeout_s)
    if isinstance(data, dict):
        ids = [m.get("name", "") for m in data.get("models", []) if isinstance(m, dict)]
        return "ollama", [i for i in ids if i]
    return "none", []


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        # Never call os.kill(pid, 0) on Windows: signal 0 maps to CTRL_C_EVENT!
        import ctypes

        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong(0)
            if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def acquire_lock(lock_path: Path, dirty_path: Path) -> bool:
    """Non-blocking lock; if held by a live process, mark dirty and return False."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(f"{os.getpid()}\n")
            return True
        except FileExistsError:
            try:
                age = time.time() - lock_path.stat().st_mtime
                stale = age > LOCK_STALE_SECS
                pid_txt = lock_path.read_text(encoding="utf-8").strip()
                if not pid_txt and age < 5.0:
                    dirty_path.write_text("1\n", encoding="utf-8")
                    return False
                pid = int(pid_txt) if pid_txt.isdigit() else -1
                if stale or not _pid_alive(pid):
                    lock_path.unlink(missing_ok=True)
                    continue
            except OSError:
                continue
            dirty_path.write_text("1\n", encoding="utf-8")
            return False
    return False


def setup_repo(
    repo_root: Path,
    cc_arg: Path | None,
    include_dirs: list[str],
    embed_model: str | None,
) -> int:
    """Configure .git/info/exclude, non-blocking post-commit hook, and .fw-context/local.toml."""
    git_dir = repo_root / ".git"
    if not git_dir.is_dir():
        print(f"[SKIP] {repo_root} has no .git directory; skipping hook/exclude setup")
        return 0

    exclude = git_dir / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
    if ".fw-context/" not in existing.splitlines():
        sep = "" if (not existing or existing.endswith("\n")) else "\n"
        exclude.write_text(existing + sep + ".fw-context/\n", encoding="utf-8", newline="\n")
        print(f"[OK] Added .fw-context/ to {exclude}")

    # Respect custom core.hooksPath; never clobber user hooks.
    clean_git_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    hp = subprocess.run(
        ["git", "-C", str(repo_root), "config", "--get", "core.hooksPath"],
        capture_output=True, text=True, check=False, env=clean_git_env,
    )
    if hp.returncode == 0 and hp.stdout.strip():
        print(f"[WARN] core.hooksPath is set ({hp.stdout.strip()}); skipping .git/hooks/post-commit")
    else:
        hook = git_dir / "hooks" / "post-commit"
        if hook.is_file() and HOOK_MARKER not in hook.read_text(encoding="utf-8", errors="replace"):
            print(f"[WARN] Existing custom post-commit hook at {hook}; not overwriting")
        else:
            cc_flag = f" --cc {shlex.quote(cc_arg.resolve().as_posix())}" if cc_arg else ""
            inc_arg = f" --include-dirs {shlex.quote(','.join(include_dirs))}" if include_dirs else ""
            emb_arg = f" --embed-model {shlex.quote(embed_model)}" if embed_model else ""
            py_q = shlex.quote(Path(sys.executable).resolve().as_posix())
            script_q = shlex.quote(Path(__file__).resolve().as_posix())
            repo_q = shlex.quote(repo_root.resolve().as_posix())
            fw_dir_q = shlex.quote((repo_root / ".fw-context").resolve().as_posix())
            log_q = shlex.quote((repo_root / ".fw-context" / "last_sync.log").resolve().as_posix())
            body = (
                "#!/bin/sh\n"
                f"{HOOK_MARKER}\n"
                "CHANGED=$(git diff-tree --root --no-commit-id --name-only -r HEAD 2>/dev/null "
                "| grep -E '\\.(c|h|cc|cpp|hpp)$|CMakeLists\\.txt$|sdkconfig|Kconfig')\n"
                "[ -z \"$CHANGED\" ] && exit 0\n"
                f"mkdir -p {fw_dir_q}\n"
                f"{py_q} -B {script_q} --repo {repo_q}{cc_flag}{inc_arg}{emb_arg} "
                f">{log_q} 2>&1 &\n"
            )
            hook.parent.mkdir(parents=True, exist_ok=True)
            hook.write_text(body, encoding="utf-8", newline="\n")
            try:
                os.chmod(hook, 0o755)
            except OSError:
                pass
            print(f"[OK] Installed non-blocking post-commit hook at {hook}")

    local_toml = repo_root / ".fw-context" / "local.toml"
    if not local_toml.is_file():
        backend, models = probe_embed_backend()
        chosen = embed_model or next((m for m in models if "embed" in m.lower()), "")
        local_toml.parent.mkdir(parents=True, exist_ok=True)
        if backend in ("lmstudio", "ollama") and chosen:
            prof = "lmstudio" if backend == "lmstudio" else "local"
            content = (
                "[llm]\n"
                "enabled = true\n"
                "analyze_symbols = false\n"
                f'embed_profile = "{prof}"\n'
                f'embed_model = "{chosen}"\n'
            )
        else:
            content = "[llm]\nenabled = false\nanalyze_symbols = false\n"
        local_toml.write_text(content, encoding="utf-8", newline="\n")
        print(f"[OK] Wrote {local_toml} (backend={backend}, embed_model={chosen or 'none'})")
    return 0


def run_sync_once(
    repo_root: Path,
    cc_arg: Path | None,
    include_dirs: list[str],
    embed_model: str | None,
    ensure_lms: bool,
    dry_run: bool,
) -> int:
    fw_bin = find_fw_context()
    if not fw_bin and not dry_run:
        print("[SKIP] fw-context executable not found; skipping index sync")
        return 0
    src_cc = discover_compile_commands(repo_root, cc_arg)
    if not src_cc:
        print(f"[SKIP] No compile_commands.json found under {repo_root}")
        return 0

    dst_cc = repo_root / ".fw-context" / "compile_commands_clean.json"
    kept, total = clean_compile_commands(src_cc, dst_cc, repo_root, include_dirs)
    if kept == 0:
        print(f"[ERROR] 0/{total} TUs matched --include-dirs for {src_cc}; refusing to wipe existing index", file=sys.stderr)
        return 2
    backend, models = probe_embed_backend()
    if backend == "none" and ensure_lms and shutil.which("lms"):
        subprocess.run(["lms", "daemon", "up"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["lms", "server", "start"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        backend, models = probe_embed_backend(timeout_s=1.0)

    has_embed = backend != "none" and (
        (embed_model in models) if embed_model else any("embed" in m.lower() for m in models)
    )
    if not has_embed:
        print(
            "[NOTICE] Local embedding server (127.0.0.1:1234 / 11434) unavailable or model missing — "
            "degrading to AST-only (--no-embeddings). Start headless when needed: lms daemon up && lms server start"
        )
    emb_flag = "--embeddings" if has_embed else "--no-embeddings"
    cmd = [fw_bin or "fw-context", "index", "--project", str(repo_root), "--no-analyze", emb_flag, str(dst_cc)]
    print(f"[SYNC] kept={kept}/{total} TUs | backend={backend} | mode={emb_flag}")
    if dry_run:
        print("[DRY-RUN]", " ".join(cmd))
        return 0
    rc = subprocess.run(cmd, check=False).returncode
    if rc != 0 and has_embed:
        # Fail-soft fallback to AST-only indexing if embedding call fails mid-run.
        fallback = [fw_bin, "index", "--project", str(repo_root), "--no-analyze", "--no-embeddings", str(dst_cc)]
        print("[WARN] Embedding index failed; falling back to --no-embeddings")
        rc = subprocess.run(fallback, check=False).returncode
    return rc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Portable fw-context cleaner & sync runner")
    ap.add_argument("--repo", type=Path, default=Path.cwd(), help="Target repository root")
    ap.add_argument("--cc", type=Path, default=None, help="Explicit compile_commands.json path")
    ap.add_argument("--include-dirs", default="", help="Comma-separated repo-relative dir prefixes to keep")
    ap.add_argument("--embed-model", default=None, help="Expected embedding model ID (optional)")
    ap.add_argument("--ensure-lms", action="store_true", help="Start headless lms daemon/server if stopped")
    ap.add_argument("--setup", action="store_true", help="Install exclude, post-commit hook, and local.toml")
    ap.add_argument("--dry-run", action="store_true", help="Clean compile_commands and print command without indexing")
    a = ap.parse_args(argv)

    repo = a.repo.resolve()
    inc = [d.strip() for d in a.include_dirs.split(",") if d.strip()]
    if a.setup:
        setup_repo(repo, a.cc, inc, a.embed_model)

    lock_path = repo / ".fw-context" / ".sync.lock"
    dirty_path = repo / ".fw-context" / ".sync.dirty"
    if not acquire_lock(lock_path, dirty_path):
        print("[COALESCED] Sync already running; marked dirty for follow-up pass")
        return 0
    try:
        rc = 0
        while True:
            dirty_path.unlink(missing_ok=True)
            rc = run_sync_once(repo, a.cc, inc, a.embed_model, a.ensure_lms, a.dry_run)
            if not dirty_path.exists():
                break
        return rc
    finally:
        lock_path.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
