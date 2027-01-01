"""Find the installed runtime independently of the Codex plugin cache."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys


def home():
    override = os.environ.get("BOARDTRACE_HOME")
    if override:
        directory = Path(override)
        if not directory.is_absolute():
            raise ValueError("BOARDTRACE_HOME must be an absolute path.")
        return directory.resolve()
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise ValueError("LOCALAPPDATA is missing.")
    return (Path(local) / "BoardTrace").resolve()


def installation(root):
    settings = json.loads((root / "installation.json").read_bytes())
    if settings.get("format") != 1 or settings.get("schema_version") != "1.0":
        raise ValueError("This installation requires a compatible BoardTrace setup.")
    release = settings.get("release")
    if not isinstance(release, str) or not re.fullmatch(r"[0-9]+.[0-9]+.[0-9]+-[a-f0-9]{16}", release):
        raise ValueError("Invalid BoardTrace release identifier.")
    releases = (root / "releases").resolve()
    target = (releases / release).resolve()
    if target.parent != releases:
        raise ValueError("BoardTrace release path is outside its installation.")
    return settings, target


def main():
    try:
        root = home()
        _, release = installation(root)
        python = release / "venv" / "Scripts" / "python.exe"
        if not python.is_file():
            raise FileNotFoundError("BoardTrace Python environment is missing.")
        return subprocess.call([str(python), "-I", "-m", "boardtrace.installed", "--home", str(root), *sys.argv[1:]])
    except (OSError, ValueError, AttributeError) as error:
        print(f"BoardTrace launcher: {error} Run scripts/setup.ps1 from the BoardTrace release.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
