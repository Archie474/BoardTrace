import argparse
import os
from pathlib import Path
import secrets

import uvicorn

from .api.app import create_app
from .config import Settings, data_directory


def credential(path: Path) -> str:
    configured = os.environ.get("BOARDTRACE_AGENT_TOKEN")
    if configured:
        return configured
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as target:
            target.write(secrets.token_urlsafe(32) + "\n")
    except FileExistsError:
        pass
    return path.read_text(encoding="ascii").strip()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local BoardTrace service")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--database", type=Path, default=data_directory() / "data" / "boardtrace.sqlite3")
    parser.add_argument("--dist", type=Path, default=None)
    args = parser.parse_args()
    database = args.database.resolve()
    token = credential(database.with_name(database.name + ".agent-token"))
    settings = Settings(database=database, agent_token=token, port=args.port, dist=args.dist)
    uvicorn.run(create_app(settings), host="127.0.0.1", port=args.port, workers=1, access_log=False,
                proxy_headers=False, timeout_graceful_shutdown=5)


if __name__ == "__main__":
    main()
