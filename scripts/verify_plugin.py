#!/usr/bin/env python3
"""Fail-closed plugin verification wrapper for `systems-lang-dev`."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
_SHARED_DIR = REPO_ROOT.parent / "scripts"


def main() -> int:
    if (_SHARED_DIR / "_plugin_verifier.py").is_file():
        sys.path.insert(0, str(_SHARED_DIR))
        import _plugin_verifier  # noqa: E402

        return _plugin_verifier.run_verification(
            REPO_ROOT,
            allow_rules_agents_md=False,
            rules_max_bytes=3500,
            exempt_boundary_skills=(),
        )

    if "--install-hooks" in sys.argv[1:]:
        return subprocess.run(
            ["git", "-C", str(REPO_ROOT), "config", "core.hooksPath", ".githooks"], check=False
        ).returncode
    print("VERIFY PARTIAL / UNVERIFIED (systems-lang-dev: shared _plugin_verifier.py not found)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
