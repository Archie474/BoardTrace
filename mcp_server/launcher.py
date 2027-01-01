"""Project-local arguments and redacted service checks for the stdio bridge."""

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re

from boardtrace.config import data_directory
from boardtrace.domain.constraints import wait_budget
from boardtrace.schemas.api import WaitRequest
from boardtrace.schemas.common import HostSeconds
from pydantic import TypeAdapter

from .service_client import ServiceClient, problem

HOST_DEFAULT = TypeAdapter(HostSeconds)
CONSERVATIVE_WAIT = 20
MAX_WAIT = 45
HOST_MARGIN = 10
HTTP_MARGIN = 4


def host_timeout(value: str) -> float:
    try:
        return HOST_DEFAULT.validate_python(float(value))
    except ValueError:
        raise argparse.ArgumentTypeError("Tool timeout must be a finite positive number.") from None


def local_port(value: str) -> int:
    try:
        port = int(value)
        if 1 <= port <= 65535:
            return port
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("Use a local port from 1 through 65535.")


def options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--port", type=local_port, default=8765, help="BoardTrace loopback port")
    parser.add_argument("--token-file", type=Path, help="Absolute token path for a custom data directory")
    parser.add_argument("--host-timeout-sec", type=host_timeout,
                        help="Tool timeout set on this BoardTrace MCP entry and verified in Codex")


@dataclass(frozen=True)
class Connection:
    port: int = 8765
    token_file: Path | None = None
    host_timeout_sec: float | None = None

    def credential(self) -> str:
        token = os.environ.get("BOARDTRACE_AGENT_TOKEN") if self.token_file is None else None
        if not token:
            path = self.token_file or data_directory() / "data" / "boardtrace.sqlite3.agent-token"
            if not path.is_absolute():
                raise problem("INVALID_REQUEST", "Configure an absolute local path to the BoardTrace token file.")
            try:
                with path.open(encoding="ascii") as source:
                    token = source.read(1025).strip()
            except (OSError, UnicodeError):
                raise problem("UNAUTHENTICATED", "Start FastAPI or configure its BoardTrace token file.") from None
        if not re.fullmatch(r"[\x21-\x7e]{32,1024}", token):
            raise problem("UNAUTHENTICATED", "The configured BoardTrace credential is invalid.")
        return token

    def client(self) -> ServiceClient:
        return ServiceClient(self.port, self.credential())

    def wait_budget(self, request: WaitRequest) -> float:
        return wait_budget(request, CONSERVATIVE_WAIT, MAX_WAIT, HOST_MARGIN)[0]

    def wait_timeout(self, request: WaitRequest) -> float:
        if self.host_timeout_sec is not None and self.host_timeout_sec <= HOST_MARGIN:
            return min(HTTP_MARGIN, self.host_timeout_sec / 2)
        return self.wait_budget(request) + HTTP_MARGIN

    def launch_args(self) -> list[str]:
        args = ["-m", "boardtrace_mcp.server", "--port", str(self.port)]
        if self.token_file is not None:
            args.extend(["--token-file", str(self.token_file)])
        if self.host_timeout_sec is not None:
            args.extend(["--host-timeout-sec", str(self.host_timeout_sec)])
        return args
