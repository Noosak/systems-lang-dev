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
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))
import fw_context_sync as fcs  # noqa: E402


class TestFwContextSync(unittest.TestCase):
    def test_clean_compile_commands_strips_gcc_only_in_both_arguments_and_command(self) -> None:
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
                    "file": str(repo / "main" / "cmd_unit.c"),
                    "command": "xtensa-esp32s3-elf-gcc -DKEEP=1 -mno-disable-hardware-atomics -fstack-usage -c cmd_unit.c",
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
            self.assertEqual((kept, total), (2, 3))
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
            self.assertIn("-DKEEP=1", cleaned[1]["command"])
            self.assertNotIn("-mno-disable-hardware-atomics", cleaned[1]["command"])
            self.assertNotIn("-fstack-usage", cleaned[1]["command"])

    def test_clean_compile_commands_fail_closed_preserves_existing_dst_on_zero_match(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / "other").mkdir()
            src_cc = repo / "compile_commands.json"
            src_cc.write_text(json.dumps([{"directory": str(repo), "file": str(repo / "other" / "x.c"), "arguments": ["gcc"]}]), encoding="utf-8")
            dst_cc = repo / ".fw-context" / "compile_commands_clean.json"
            dst_cc.parent.mkdir(parents=True)
            sentinel = '[{"keep": true}]\n'
            dst_cc.write_text(sentinel, encoding="utf-8")

            kept, total = fcs.clean_compile_commands(src_cc, dst_cc, repo, ["main"])
            self.assertEqual((kept, total), (0, 1))
            self.assertEqual(dst_cc.read_text(encoding="utf-8"), sentinel)

    def test_probe_embed_backend_fails_soft_when_unreachable(self) -> None:
        backend, models = fcs.probe_embed_backend(
            lmstudio_url="http://127.0.0.1:1/v1/models",
            ollama_url="http://127.0.0.1:1/api/tags",
            timeout_s=0.1,
        )
        self.assertEqual(backend, "none")
        self.assertEqual(models, [])

    def test_lock_coalesces_live_and_fresh_empty_lock_and_cleans_stale_dead_pid(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lock = Path(td) / ".sync.lock"
            dirty = Path(td) / ".sync.dirty"
            # Live PID lock -> coalesce
            self.assertTrue(fcs.acquire_lock(lock, dirty))
            self.assertFalse(fcs.acquire_lock(lock, dirty))
            self.assertTrue(dirty.exists())
            lock.unlink()
            dirty.unlink()

            # Fresh empty lock (TOCTOU window) -> must NOT unlink; mark dirty
            lock.write_text("", encoding="utf-8")
            self.assertFalse(fcs.acquire_lock(lock, dirty))
            self.assertTrue(lock.exists())
            self.assertTrue(dirty.exists())
            lock.unlink()
            dirty.unlink()

            # Dead PID lock -> reclaim cleanly
            lock.write_text("99999999\n", encoding="utf-8")
            self.assertTrue(fcs.acquire_lock(lock, dirty))
            self.assertEqual(lock.read_text(encoding="utf-8").strip(), str(os.getpid()))
            lock.unlink()

    def test_setup_repo_mocked_probe_hook_quoting_and_custom_hooks_path(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            subprocess.run(["git", "init", "-q", str(repo)], check=True, env=clean_env)
            with mock.patch.object(fcs, "probe_embed_backend", return_value=("none", [])):
                rc = fcs.setup_repo(repo, None, ["dir with space", "components"], "emb$model")
                self.assertEqual(rc, 0)
                excl = (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
                self.assertEqual(excl.count(".fw-context/"), 1)
                hook = repo / ".git" / "hooks" / "post-commit"
                hook_txt = hook.read_text(encoding="utf-8")
                self.assertIn(fcs.HOOK_MARKER, hook_txt)
                self.assertIn("--root", hook_txt)
                self.assertIn("'dir with space,components'", hook_txt)
                self.assertIn("'emb$model'", hook_txt)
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
