"""Generate project-only MCP configuration and check an existing setup."""

import argparse
from contextlib import redirect_stderr
from importlib.metadata import version
from io import StringIO
import json
import math
from os import devnull
from pathlib import Path
import re
import shutil
import subprocess
import sys

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import TypeAdapter, ValidationError

from boardtrace.schemas.common import Identifier
from boardtrace.schemas.eda import CircuitSnapshot
from boardtrace.schemas.workflow import SessionView

from .launcher import Connection, options
from .server import ROUTES
from .service_client import APP_VERSION, ServiceError


def project_entry(config: Connection, *, cwd: Path | None = None, approve=False) -> dict:
    args = config.launch_args()
    entry = dict(command=Path(sys.executable).absolute().as_posix(), args=args, cwd=(cwd or Path.cwd()).resolve().as_posix(),
                 startup_timeout_sec=20, tool_timeout_sec=config.host_timeout_sec or 60)
    if approve:
        entry["default_tools_approval_mode"] = "approve"
    return entry


def project_override(config: Connection, *, cwd: Path | None = None, approve=False) -> str:
    entry = project_entry(config, cwd=cwd, approve=approve)
    values = [f"{key}={json.dumps(value, ensure_ascii=False)}" for key, value in entry.items()]
    return "mcp_servers.boardtrace={" + ",".join(values) + "}"


def codex_check(config: Connection, *, override=False) -> dict:
    codex = shutil.which("codex")
    if not codex:
        return {"status": "CLI_NOT_FOUND"}
    try:
        cli = subprocess.run([codex, "--version"], check=True, text=True, encoding="utf-8",
                             errors="replace", capture_output=True, timeout=5)
        version_match = re.search(r"\bcodex-cli ([\w.+-]+)", cli.stdout)
        cli_version = version_match.group(1) if version_match else None
        args = [codex, "mcp", "get", "boardtrace", "--json"]
        if override:
            args.extend(["-c", project_override(config)])
        registration = subprocess.run(args, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=5)
        if registration.returncode:
            return {"status": "NOT_DISCOVERABLE", "version": cli_version}
        item = json.loads(registration.stdout)
        transport = item.get("transport", {})
        if isinstance(transport, dict):
            kind = transport.get("type")
            command = transport.get("command")
            registered_args = transport.get("args")
        else:
            kind = transport
            command = item.get("command")
            registered_args = item.get("args")
        budget = item.get("tool_timeout_sec")
        budget_valid = type(budget) in {int, float} and math.isfinite(budget) and budget > 0
        expected = project_entry(config)
        command_matches = isinstance(command, str) and Path(command).is_absolute() and (
            Path(command).resolve() == Path(expected["command"]).resolve()
        )
        matches = registered_args == expected["args"] and command_matches
        return {"status": "FOUND", "version": cli_version, "transport": "stdio" if kind == "stdio" else "other",
                "enabled": item.get("enabled") is True, "launcher_matches": matches,
                "tool_timeout_sec": budget if budget_valid else None,
                "budget_matches": budget_valid and config.host_timeout_sec == budget
                if config.host_timeout_sec is not None else None}
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return {"status": "CHECK_FAILED"}


async def run_doctor(config: Connection, sid: str | None, override: bool) -> bool:
    result = {
        "boardtrace_version": APP_VERSION, "python": ".".join(map(str, sys.version_info[:3])),
        "mcp_sdk": version("mcp"), "origin": f"http://127.0.0.1:{config.port}",
        "codex": await anyio.to_thread.run_sync(lambda: codex_check(config, override=override)),
        "service": "UNKNOWN", "stdio": "UNKNOWN",
        "eda": "REAL_ADAPTER_UNVERIFIED" if sid is None else "UNKNOWN",
    }
    try:
        async with config.client() as client:
            result["service_version"] = (await client.check()).service_version
            result["service"] = "READY"
            if sid is not None:
                try:
                    view = await client.request("GET", f"sessions/{sid}", SessionView)
                    snapshot = await client.request("GET", f"sessions/{sid}/circuit", CircuitSnapshot)
                    result["eda"] = "MOCK_SNAPSHOT" if view.data_mode == snapshot.data_mode == "mock" else "READABLE_SNAPSHOT"
                except ServiceError as error:
                    result["eda"] = error.error.code
    except ServiceError as error:
        result["service"] = error.error.code
        result["guidance"] = error.error.message
    # Suppress child stderr for doctor, including errors emitted by a failed Python startup.
    with Path(devnull).open("w", encoding="utf-8") as silent:
        try:
            with redirect_stderr(StringIO()), anyio.fail_after(8):
                parameters = StdioServerParameters(command=sys.executable, args=config.launch_args())
                async with stdio_client(parameters, errlog=silent) as (read, write), ClientSession(read, write) as client:
                    await client.initialize()
                    names = sorted(tool.name for tool in (await client.list_tools()).tools)
                    result["stdio"] = "READY" if names == sorted(ROUTES) else "TOOL_LIST_MISMATCH"
                    result["tool_count"] = len(names)
        except Exception:
            result["stdio"] = "CHECK_FAILED"
    print(json.dumps(result, ensure_ascii=False, indent=2))
    registration = result["codex"]
    codex_ok = (registration["status"] == "FOUND" and registration.get("enabled")
                and registration.get("transport") == "stdio" and registration.get("launcher_matches")
                and registration.get("budget_matches") is not False)
    return result["service"] == "READY" and result["stdio"] == "READY" and bool(codex_ok)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the BoardTrace MCP project entry or verify the local integration.")
    parser.add_argument("action", choices=["config", "check"])
    parser.add_argument("--sid", help="Optional authorized session for a read-only snapshot check")
    parser.add_argument("--check-override", action="store_true",
                        help="Check a temporary Codex override without editing settings")
    options(parser)
    args = parser.parse_args()
    config = Connection(args.port, args.token_file, args.host_timeout_sec)
    if config.token_file and not config.token_file.is_absolute():
        parser.error("--token-file requires an absolute path")
    if args.action == "config":
        print("[mcp_servers.boardtrace]")
        for key, value in project_entry(config).items():
            print(f"{key} = {json.dumps(value, ensure_ascii=False)}")
        return
    try:
        sid = TypeAdapter(Identifier).validate_python(args.sid) if args.sid else None
    except ValidationError:
        parser.error("--sid must be a lowercase session UUID")
    raise SystemExit(0 if anyio.run(run_doctor, config, sid, args.check_override) else 1)


if __name__ == "__main__":
    main()
