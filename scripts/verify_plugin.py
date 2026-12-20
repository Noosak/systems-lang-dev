#!/usr/bin/env python3
"""Fail-closed plugin verification gate and Git hook installer.

Usage:
    python scripts/verify_plugin.py
    python scripts/verify_plugin.py --install-hooks
    python scripts/verify_plugin.py --skip-external-sanitize
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
AGENTS_MAX_BYTES = 5800
AGENTS_MAX_LINE_CHARS = 400
MD_MAX_LINE_CHARS = 600
PY_MAX_LINES = 800
LF_REQUIRED_SUFFIXES = {
    ".md", ".py", ".sh", ".ps1", ".json", ".toml", ".tsv",
    ".yaml", ".yml", ".gitignore",
}
LF_REQUIRED_NAMES = {"LICENSE", ".gitignore", "pre-commit"}
FORBIDDEN_DIRS = {"venvs", ".venv", "node_modules"}
FORBIDDEN_NAMES = {".gitea_token", ".env", "mcp_config.json", "mcp_config.local.json"}
FORBIDDEN_SUFFIXES = {".token", ".key", ".pem"}


def _repo_files(root: Path) -> list[Path]:
    probe = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if probe.returncode == 0:
        out: list[Path] = []
        for rel_b in probe.stdout.split(b"\x00"):
            if not rel_b:
                continue
            p = root / rel_b.decode("utf-8", errors="surrogateescape")
            if p.is_file():
                out.append(p)
        return sorted(out)

    return sorted(
        p
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts
    )


BOUNDARY_HEADING = "## Boundary & Stop Conditions"
BOUNDARY_STOP_TOKENS = (
    "[OUT_OF_BOUNDARY]",
    "[BLOCKED_SPEC_UNANCHORED]",
    "[BLOCKED_MISSING_PREREQ]",
    "[ESCALATE_TO_PLANNER]",
    "PARTIAL / UNVERIFIED",
)


def _check_boundary_section(skill_md: Path, rel: str) -> list[str]:
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    errs: list[str] = []
    if BOUNDARY_HEADING not in text:
        errs.append(f"missing '{BOUNDARY_HEADING}' section in {rel}")
    elif not any(tok in text for tok in BOUNDARY_STOP_TOKENS):
        errs.append(f"missing canonical stop token in {rel}")
    return errs


def _check_frontmatter(skill_md: Path, rel: str) -> list[str]:
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("---\n"):
        return [f"missing YAML frontmatter opener in {rel}"]
    end = text.find("\n---\n", 4)
    if end == -1:
        return [f"unterminated YAML frontmatter in {rel}"]
    fm = text[4:end]
    errs: list[str] = []
    if not any(line.startswith("name:") for line in fm.splitlines()):
        errs.append(f"frontmatter missing name in {rel}")
    if not any(line.startswith("description:") for line in fm.splitlines()):
        errs.append(f"frontmatter missing description in {rel}")
    return errs


def check_repo(root: Path) -> list[str]:
    errors: list[str] = []
    for req in ("plugin.json", "README.md", "CONTRIBUTING.md", "LICENSE", ".githooks/pre-commit"):
        if not (root / req).is_file():
            errors.append(f"missing {req}")

    pjson = root / "plugin.json"
    if pjson.is_file():
        try:
            json.loads(pjson.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(f"invalid plugin.json: {exc}")

    agents_path = root / "rules" / "AGENTS.md"
    if agents_path.is_file():
        raw_agents = agents_path.read_bytes()
        if len(raw_agents) >= AGENTS_MAX_BYTES:
            errors.append(f"rules/AGENTS.md size {len(raw_agents)} >= {AGENTS_MAX_BYTES} B")
        agents_lines = raw_agents.decode("utf-8", errors="replace").splitlines()
        max_ag = max((len(line) for line in agents_lines), default=0)
        if max_ag >= AGENTS_MAX_LINE_CHARS:
            errors.append(f"rules/AGENTS.md max line {max_ag} >= {AGENTS_MAX_LINE_CHARS} chars")

    skills_dir = root / "skills"
    if skills_dir.is_dir():
        for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
            rel = skill_md.relative_to(root).as_posix()
            errors.extend(_check_frontmatter(skill_md, rel))
            errors.extend(_check_boundary_section(skill_md, rel))

    for item in _repo_files(root):
        rel_parts = item.relative_to(root).parts
        rel = item.relative_to(root).as_posix()
        name = item.name
        if any(part in FORBIDDEN_DIRS for part in rel_parts):
            errors.append(f"forbidden directory file visible to git: {rel}")
        if name in FORBIDDEN_NAMES or name.startswith(".env.") or (name.startswith("mcp_config") and name.endswith(".json")):
            errors.append(f"forbidden local/secret file visible to git: {rel}")
        if item.suffix.lower() in FORBIDDEN_SUFFIXES:
            errors.append(f"forbidden secret suffix visible to git: {rel}")

        suffix = item.suffix.lower()
        check_lf = (
            suffix in LF_REQUIRED_SUFFIXES
            or name in LF_REQUIRED_NAMES
            or ".githooks/" in f"/{rel}"
        )
        if check_lf and b"\r" in item.read_bytes():
            errors.append(f"CR/CRLF line endings found in {rel}")

        if suffix == ".md":
            lines = item.read_text(encoding="utf-8", errors="replace").splitlines()
            for lineno, line in enumerate(lines, 1):
                if len(line) >= MD_MAX_LINE_CHARS:
                    errors.append(
                        f"Markdown line too long ({len(line)} >= {MD_MAX_LINE_CHARS}): {rel}:{lineno}"
                    )
        elif suffix == ".py":
            line_count = len(item.read_text(encoding="utf-8", errors="replace").splitlines())
            if line_count >= PY_MAX_LINES:
                errors.append(f"Python file too large ({line_count} >= {PY_MAX_LINES} lines): {rel}")

    return errors


def find_preflight_script(root: Path) -> Path | None:
    env_path = os.environ.get("PREFLIGHT_SANITIZE_PY", "").strip()
    if env_path and Path(env_path).is_file():
        return Path(env_path)
    sibling = root.parent / "formal-verification" / "scripts" / "preflight_sanitize.py"
    if sibling.is_file():
        return sibling
    return None


def install_hooks(root: Path) -> int:
    proc = subprocess.run(
        ["git", "-C", str(root), "config", "core.hooksPath", ".githooks"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        print(f"ERROR: git config core.hooksPath failed: {proc.stderr.strip()}", file=sys.stderr)
        return proc.returncode
    print(f"Configured git core.hooksPath=.githooks for {root}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify budgets, hygiene, tests, and sanitization.")
    parser.add_argument("--install-hooks", action="store_true", help="Set git core.hooksPath=.githooks and exit")
    parser.add_argument(
        "--skip-external-sanitize",
        action="store_true",
        help="Allow running standalone without sibling formal-verification preflight_sanitize.py",
    )
    args = parser.parse_args()

    if args.install_hooks:
        return install_hooks(REPO_ROOT)

    errors = check_repo(REPO_ROOT)
    if errors:
        print("VERIFY FAILED (budget/hygiene/LF errors):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 2

    tests_dir = REPO_ROOT / "tests"
    if tests_dir.is_dir() and list(tests_dir.glob("test_*.py")):
        test_proc = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "discover", "-s", str(tests_dir), "-v"],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        print(test_proc.stdout, end="")
        if test_proc.returncode != 0 or "skipped=" in test_proc.stdout:
            print("VERIFY FAILED (unit tests failed or skipped)", file=sys.stderr)
            return 2

    preflight = find_preflight_script(REPO_ROOT)
    if preflight is None:
        if args.skip_external_sanitize:
            print(f"VERIFY PARTIAL / UNVERIFIED ({REPO_ROOT.name}: external preflight_sanitize skipped)")
            return 0
        print(
            "ERROR: preflight_sanitize.py not found in ../formal-verification/scripts or PREFLIGHT_SANITIZE_PY",
            file=sys.stderr,
        )
        return 2

    san_proc = subprocess.run(
        [sys.executable, "-B", str(preflight), "--root", str(REPO_ROOT), "--check-skill-decoupling"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    print(san_proc.stdout, end="")
    if san_proc.returncode != 0:
        print("VERIFY FAILED (preflight_sanitize rejected repo)", file=sys.stderr)
        return san_proc.returncode

    print(f"VERIFY PASSED ({REPO_ROOT.name}: budgets, leak guard, and decoupling checks clean)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
