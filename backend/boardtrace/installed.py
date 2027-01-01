"""Lifecycle of the installed Windows service and its stdio client."""

import argparse
from contextlib import closing
from hashlib import sha256
import hmac
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
from time import monotonic, sleep

import anyio
from fastapi import HTTPException
import httpx
import uvicorn

from .api.app import create_app
from .config import Settings
from .knowledge.catalog import load_catalog
from .persistence.database import exclusive_service
from .schemas.common import SCHEMA_VERSION

CONTROL = "/__boardtrace/managed"
APP_VERSION = version("boardtrace")
HEX = re.compile(r"[a-f0-9]{32}")


def proof(token, action, instance, pid, challenge=""):
    message = f"BoardTrace:{action}:{instance}:{pid}:{challenge}"
    return hmac.new(token.encode("ascii"), message.encode("ascii"), sha256).hexdigest()


class Installed:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.config = json.loads((self.root / "installation.json").read_bytes())
        release = self.config["release"]
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+-[a-f0-9]{16}", release):
            raise ValueError("Invalid release identifier.")
        self.release = self.root / "releases" / release
        self.port = self.config["port"]
        self.origin = f"http://127.0.0.1:{self.port}"
        self.database = self.root / "data" / "boardtrace.sqlite3"
        self.token_file = self.database.with_name(self.database.name + ".agent-token")
        self.token = self.token_file.read_text(encoding="ascii").strip()

    def identity(self, client):
        challenge = secrets.token_hex(16)
        try:
            with client.stream("GET", self.origin + CONTROL, params={"challenge": challenge},
                               headers={"Accept-Encoding": "identity"}) as response:
                if not response.is_success:
                    return None
                payload = bytearray()
                for chunk in response.iter_raw():
                    payload.extend(chunk)
                    if len(payload) > 2048:
                        return None
            data = json.loads(payload)
            pid, instance = data["pid"], data["instance"]
            if type(pid) is not int or pid <= 0 or not HEX.fullmatch(instance):
                return None
            expected = proof(self.token, "identify", instance, pid, challenge)
            if hmac.compare_digest(expected, data["proof"]):
                return data
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            pass
        return None

    def start(self):
        with exclusive_service(self.root / "start.lock"), httpx.Client(timeout=0.75, trust_env=False) as client:
            existing = self.identity(client)
            if existing:
                if existing["release"] != self.config["release"]:
                    raise RuntimeError("Stop the previous BoardTrace service before starting this release.")
                return existing
            with socket.socket() as check:
                if os.name == "nt":
                    check.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                try:
                    check.bind(("127.0.0.1", self.port))
                except OSError:
                    raise RuntimeError(f"Port {self.port} is occupied by an unverified process. Choose another port.") from None
            log = self.root / "service.log"
            with log.open("ab") as sink:
                process = subprocess.Popen(
                    [sys.executable, "-I", "-m", "boardtrace.installed", "--home", str(self.root), "serve"],
                    cwd=self.release, stdin=subprocess.DEVNULL, stdout=sink, stderr=sink,
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                    start_new_session=os.name != "nt",
                )
            deadline = monotonic() + 12
            while process.poll() is None and monotonic() < deadline:
                identity = self.identity(client)
                if identity and identity["release"] == self.config["release"]:
                    # The Windows venv redirector can make the child PID differ from Popen.pid.
                    return identity
                sleep(0.1)
            raise RuntimeError(f"BoardTrace did not start. Inspect {log}.")

    def stop(self, *, allow_foreign=False):
        with exclusive_service(self.root / "start.lock"), httpx.Client(timeout=1, trust_env=False) as client:
            identity = self.identity(client)
            if identity is None:
                with socket.socket() as check:
                    check.settimeout(0.5)
                    if check.connect_ex(("127.0.0.1", self.port)) == 0 and not allow_foreign:
                        raise RuntimeError("Port is occupied by an unverified process. No stop request was sent.")
                with exclusive_service(self.database.with_suffix(".sqlite3.service-lock")):
                    return False
            pid, instance = identity["pid"], identity["instance"]
            response = client.post(self.origin + CONTROL, json={"pid": pid, "instance": instance,
                                                               "proof": proof(self.token, "stop", instance, pid)})
            response.raise_for_status()
            deadline = monotonic() + 12
            while monotonic() < deadline:
                current = self.identity(client)
                if not current or current["instance"] != instance:
                    try:
                        with exclusive_service(self.database.with_suffix(".sqlite3.service-lock")):
                            return True
                    except RuntimeError:
                        pass
                sleep(0.1)
            raise RuntimeError("BoardTrace did not finish shutting down.")

    def serve(self):
        settings = Settings(self.database, self.token, self.port, self.release / "dist",
                            eda_executable=Path(self.config["eda_cli"]) if self.config.get("eda_cli") else None,
                            eda_sources=Path(self.config["eda_sources"]) if self.config.get("eda_sources") else None)
        app = create_app(settings)
        instance, pid = secrets.token_hex(16), os.getpid()
        server = uvicorn.Server(uvicorn.Config(
            app, host="127.0.0.1", port=self.port, workers=1, access_log=False,
            proxy_headers=False, timeout_graceful_shutdown=3,
        ))

        @app.get(CONTROL)
        def identify(challenge: str):
            if not HEX.fullmatch(challenge):
                raise HTTPException(400)
            return {"pid": pid, "instance": instance, "release": self.config["release"], "version": APP_VERSION,
                    "schema_version": SCHEMA_VERSION, "proof": proof(self.token, "identify", instance, pid, challenge)}

        @app.post(CONTROL)
        def shutdown(body: dict):
            expected = proof(self.token, "stop", instance, pid)
            if (body.get("pid"), body.get("instance")) != (pid, instance) or not hmac.compare_digest(
                str(body.get("proof", "")), expected,
            ):
                raise HTTPException(403)
            server.should_exit = True
            return {"status": "stopping"}

        server.run()

    def doctor(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from boardtrace_mcp.server import ROUTES

        async def check_mcp():
            params = StdioServerParameters(command=sys.executable, args=[
                "-I", "-m", "boardtrace_mcp.server", "--port", str(self.port), "--token-file", str(self.token_file),
            ])
            with anyio.fail_after(12), open(os.devnull, "w") as silent:
                async with stdio_client(params, errlog=silent) as streams, ClientSession(*streams) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    return sorted(tool.name for tool in tools.tools if tool.name in ROUTES)

        status = {
            "boardtrace": APP_VERSION, "protocol": SCHEMA_VERSION, "python": ".".join(map(str, sys.version_info[:3])),
            "codex_cli_found": shutil.which("codex") is not None, "mode": self.config["mode"],
            "dist_present": (self.release / "dist" / "index.html").is_file(),
            "knowledge_rules": len(load_catalog().entries), "wait_default_sec": 20,
            "tools": anyio.run(check_mcp), "origin": self.origin,
        }
        status["codex_registration"] = "NOT_CHECKED"
        codex = shutil.which("codex")
        if codex and self.config["mode"] != "runtime":
            cwd = self.release / "project" if self.config["mode"] == "project" else self.release
            try:
                registration = subprocess.run([codex, "mcp", "get", "boardtrace", "--json"],
                                              cwd=cwd, timeout=10, capture_output=True, check=True)
                resolved = json.loads(registration.stdout)
                transport = resolved["transport"]
                expected = self.release / "venv/Scripts/python.exe"
                if self.config["mode"] == "plugin":
                    environment = transport.get("env") or {}
                    matched = bool(environment.get("PLUGIN_ROOT")) and (
                        Path(environment.get("BOARDTRACE_HOME", "")).resolve() == self.root and transport["command"] == "python"
                    )
                else:
                    matched = Path(transport["command"]).resolve() == expected
                status["codex_registration"] = (
                    "ENABLED" if resolved["enabled"] and matched else "DIFFERENT_OR_DISABLED"
                )
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                status["codex_registration"] = "NOT_DISCOVERED"
        with httpx.Client(timeout=2, trust_env=False) as client:
            identity = self.identity(client)
            status["service"] = identity["version"] if identity else "STOPPED_OR_UNVERIFIED"
            status["vue_served"] = bool(identity and client.get(self.origin).content ==
                                        (self.release / "dist" / "index.html").read_bytes())
        cli = self.config.get("eda_cli")
        status["eda"] = "NOT_CONFIGURED"
        if cli:
            from .adapters.easyeda.source import EasyEda
            try:
                EasyEda(Path(cli), None).doctor()
                status["eda"] = "CONNECTED"
            except Exception:
                status["eda"] = "UNAVAILABLE"
        return status

    def backup(self):
        if not self.database.is_file():
            return
        folder = self.root / "backups"
        folder.mkdir(exist_ok=True)
        target = folder / f"boardtrace-{secrets.token_hex(8)}.sqlite3"
        with exclusive_service(self.database.with_suffix(".sqlite3.service-lock")):
            with closing(sqlite3.connect(self.database)) as source, closing(sqlite3.connect(target)) as backup:
                source.backup(backup)
        print(f"Database backup: {target}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("action", choices=["start", "stop", "doctor", "serve", "mcp", "backup", "quiesce"])
    args = parser.parse_args()
    try:
        app = Installed(args.home)
        match args.action:
            case "mcp":
                from boardtrace_mcp.launcher import Connection
                from boardtrace_mcp.server import run
                if app.config["auto_start"]:
                    app.start()
                anyio.run(run, Connection(app.port, app.token_file))
            case "start":
                info = app.start()
                print(f"BoardTrace {info['version']} · {app.origin}")
            case "stop":
                print("BoardTrace stopped." if app.stop() else "BoardTrace is not running.")
            case "quiesce":
                app.stop(allow_foreign=True)
            case "doctor":
                print(json.dumps(app.doctor(), ensure_ascii=False, indent=2))
            case "serve":
                app.serve()
            case "backup":
                app.backup()
    except (OSError, ValueError, KeyError, RuntimeError, httpx.HTTPError) as error:
        print(f"BoardTrace: {error}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
