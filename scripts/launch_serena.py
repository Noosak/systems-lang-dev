import os
import sys
from pathlib import Path

extra_paths: list[str] = [str(Path(sys.executable).resolve().parent)]

env_extra = os.environ.get("SERENA_EXTRA_PATH", "")
if env_extra:
    extra_paths.extend(p.strip() for p in env_extra.split(os.pathsep) if p.strip())

cargo_bin = Path.home() / ".cargo" / "bin"
if cargo_bin.is_dir():
    extra_paths.append(str(cargo_bin))

cur_path = os.environ.get("PATH", "")
cur_entries = {os.path.normcase(p) for p in cur_path.split(os.pathsep) if p}
prepend = [
    p
    for p in extra_paths
    if os.path.isdir(p) and os.path.normcase(p) not in cur_entries
]
if prepend:
    os.environ["PATH"] = os.pathsep.join(prepend) + os.pathsep + cur_path

from serena.cli import top_level

sys.argv = [
    "serena",
    "start-mcp-server",
    "--context", "ide",
    "--language-backend", "LSP",
    "--agent-interface", "tools",
    "--enable-web-dashboard", "false",
    "--open-web-dashboard", "false",
    "--enable-gui-log-window", "false",
] + sys.argv[1:]

top_level()
