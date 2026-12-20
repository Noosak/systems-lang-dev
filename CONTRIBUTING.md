# Contributing & Update Discipline (`systems-lang-dev`)

Keep every skill, rule, and helper script portable, deterministic, and free of machine-local assumptions:

1. **Anti-Bloat & Line-Ending Ceilings**:
   - Keep `rules/AGENTS.md` (if present) under `5,800` bytes and `< 400` chars per line.
   - Keep every `.md` line under `600` chars and every `.py` file under `800` lines.
   - Keep strict LF (`\n`, zero `\r`) across `.md`, `.py`, `.sh`, `.ps1`, `.json`, `.toml`, `.yaml`, `.yml`, `.gitignore`, `LICENSE`, and `.githooks/*`.
2. **Routing-First & Spec-Anchored Authoring**:
   - Keep skill YAML frontmatter `description` aligned `1:1` with routing triggers.
   - Anchor protocol and hardware guidance to primary specifications rather than project-specific patches.
3. **Portability & Zero Local Leaks**:
   - Never commit `mcp_config.json`, `mcp_config.local.json`, `venvs/`, `.venv/`, tokens, LAN IPs, local drive or user paths, or OS-wrapper assumptions.
4. **Fail-Closed Verification Gate & Pre-Commit Hook**:
   - Enable the tracked hook once after cloning:
     `python -B scripts/verify_plugin.py --install-hooks`
   - Run `python -B scripts/verify_plugin.py` cleanly (`VERIFY PASSED`, `0` decoupling/sanitization findings) before committing and immediately `git push origin main`.
