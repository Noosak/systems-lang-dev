#!/usr/bin/env python3
"""Unit tests for portable `scripts/fw_context_sync.py`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))
import fw_context_sync as fcs  # noqa: E402


class TestFwContextSync(unittest.TestCase):
    def test_clean_compile_commands_strips_gcc_only_preserves_macros_and_filters_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / "main").mkdir()
            (repo / "managed_components" / "vendor").mkdir(parents=True)
            src_cc = repo / "build" / "compile_commands.json"
            src_cc.parent.mkdir()
            entries = [
                {
                    "directory": str(repo / "build"),
                    "file": str(repo / "main" / "app.c"),
                    "arguments": [
                        "xtensa-esp32s3-elf-gcc",
                        "-DCONFIG_RMT_RX_ISR_CACHE_SAFE=1",
                        "-I../main",
                        "-isystem", "/sdk/include",
                        "--sysroot=/sdk",
                        "-mno-disable-hardware-atomics",
                        "-fstrict-volatile-bitfields",
                        "-fzero-init-padding-bits=all",
                        "-fstack-usage",
                        "-c", str(repo / "main" / "app.c"),
                    ],
                },
                {
                    "directory": str(repo / "build"),
                    "file": str(repo / "managed_components" / "vendor" / "lib.c"),
                    "command": "xtensa-esp32s3-elf-gcc -mno-disable-hardware-atomics -c lib.c",
                },
            ]
            src_cc.write_text(json.dumps(entries), encoding="utf-8")
            dst_cc = repo / ".fw-context" / "compile_commands_clean.json"

            kept, total = fcs.clean_compile_commands(src_cc, dst_cc, repo, ["main", "components"])
            self.assertEqual((kept, total), (1, 2))
            cleaned = json.loads(dst_cc.read_text(encoding="utf-8"))
            args = cleaned[0]["arguments"]
            self.assertIn("-DCONFIG_RMT_RX_ISR_CACHE_SAFE=1", args)
            self.assertIn("-I../main", args)
            self.assertIn("-isystem", args)
            self.assertIn("--sysroot=/sdk", args)
            for forbidden in (
                "-mno-disable-hardware-atomics",
                "-fstrict-volatile-bitfields",
                "-fzero-init-padding-bits=all",
                "-fstack-usage",
            ):
                self.assertNotIn(forbidden, args)
            # Identical content must not rewrite dst_cc (preserves mtime to avoid false staleness).
            os.utime(dst_cc, (1_700_000_000, 1_700_000_000))
            kept2, total2 = fcs.clean_compile_commands(src_cc, dst_cc, repo, ["main", "components"])
            self.assertEqual((kept2, total2), (1, 2))
            self.assertEqual(int(dst_cc.stat().st_mtime), 1_700_000_000)

    def test_probe_embed_backend_fails_soft_when_unreachable(self) -> None:
        backend, models = fcs.probe_embed_backend(
            lmstudio_url="http://127.0.0.1:1/v1/models",
            ollama_url="http://127.0.0.1:1/api/tags",
            timeout_s=0.1,
        )
        self.assertEqual(backend, "none")
        self.assertEqual(models, [])

    def test_lock_coalesces_concurrent_runs_with_dirty_flag(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lock = Path(td) / ".sync.lock"
            dirty = Path(td) / ".sync.dirty"
            self.assertTrue(fcs.acquire_lock(lock, dirty))
            self.assertFalse(dirty.exists())
            # Second concurrent attempt sees live PID, marks dirty, returns False.
            self.assertFalse(fcs.acquire_lock(lock, dirty))
            self.assertTrue(dirty.exists())
            lock.unlink()

    def test_setup_repo_is_idempotent_and_respects_custom_hooks_path(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            subprocess.run(["git", "init", "-q", str(repo)], check=True, env=clean_env)
            # First setup: installs exclude, hook, and local.toml
            rc = fcs.setup_repo(repo, None, ["main"], None)
            self.assertEqual(rc, 0)
            excl = (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
            self.assertEqual(excl.count(".fw-context/"), 1)
            hook = repo / ".git" / "hooks" / "post-commit"
            self.assertTrue(hook.is_file())
            self.assertIn(fcs.HOOK_MARKER, hook.read_text(encoding="utf-8"))
            self.assertTrue((repo / ".fw-context" / "local.toml").is_file())

            # Second setup: idempotent exclude
            fcs.setup_repo(repo, None, ["main"], None)
            excl2 = (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
            self.assertEqual(excl2.count(".fw-context/"), 1)

            # Custom core.hooksPath: must not create/clobber .git/hooks/post-commit
            hook.unlink()
            subprocess.run(["git", "-C", str(repo), "config", "core.hooksPath", ".githooks"], check=True, env=clean_env)
            fcs.setup_repo(repo, None, ["main"], None)
            self.assertFalse(hook.exists())


if __name__ == "__main__":
    unittest.main()
