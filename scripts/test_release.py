"""Smoke-test a Windows ZIP in an isolated local Codex and BoardTrace profile."""

import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
from tempfile import mkdtemp
from urllib.request import ProxyHandler, Request, build_opener
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
MARKET = "boardtrace-local"
PLUGIN = f"boardtrace@{MARKET}"


@contextmanager
def reserved_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        yield listener.getsockname()[1]


def run(command, env, cwd, *, expected=0, timeout=180):
    response = subprocess.run(command, cwd=cwd, env=env, capture_output=True, timeout=timeout, check=False)
    stdout = response.stdout.decode("utf-8", errors="replace")
    stderr = response.stderr.decode("utf-8", errors="replace")
    if (response.returncode == 0) != (expected == 0):
        raise AssertionError(f"{Path(command[0]).name} {command[1:3]} unexpectedly exited {response.returncode}\n"
                             + "\n".join((stdout + "\n" + stderr).splitlines()[-12:]))
    return stdout + (stderr if expected else "")


def rpc_tools(transport, env):
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-11-25", "capabilities": {},
            "clientInfo": {"name": "boardtrace-smoke", "version": "0.1.0"},
        }},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_service_status", "arguments": {}}},
    ]
    proc = subprocess.Popen([transport["command"], *transport["args"]], cwd=transport["cwd"],
                            env={**env, **transport.get("env", {})}, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    from queue import Empty, Queue
    from threading import Thread
    responses = Queue()

    def reader():
        for line in proc.stdout:
            try:
                responses.put(json.loads(line))
            except ValueError:
                pass
        responses.put(None)

    def send(message):
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()

    def response(identifier):
        while True:
            try:
                item = responses.get(timeout=40)
            except Empty:
                raise AssertionError("Timed out waiting for the packaged MCP server.") from None
            if item is None:
                raise AssertionError("Packaged MCP exited: " + proc.stderr.read()[-2000:])
            if item.get("id") == identifier:
                if "error" in item:
                    raise AssertionError(item["error"])
                return item["result"]

    worker = Thread(target=reader, daemon=True)
    worker.start()
    try:
        send(messages[0])
        response(1)
        for message in messages[1:3]:
            send(message)
        advertised = response(2)["tools"]
        send(messages[3])
        health = response(3)
        assert not health.get("isError") and health["structuredContent"]["status"] == "ready", health
        return [tool["name"] for tool in advertised]
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=8)
        worker.join(timeout=5)


def alternate_bundle(package, dest):
    shutil.copytree(package, dest)
    release = dest / "release.json"
    payload = json.loads(release.read_bytes())
    payload["smoke_build"] = "second local package"
    release.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    ledger = dest / "SHA256SUMS.txt"
    entries = ledger.read_text(encoding="ascii").splitlines()
    entries = [f"{sha256(release.read_bytes()).hexdigest()}  release.json" if line.endswith("  release.json") else line
               for line in entries]
    ledger.write_text("\n".join(entries) + "\n", encoding="ascii", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--runtime-only", action="store_true", help="Skip Codex installation on CI hosts without the CLI.")
    args = parser.parse_args()
    codex = shutil.which("codex.exe") or shutil.which("codex")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    runtime = ROOT / ".runtime"
    runtime.mkdir(exist_ok=True)
    area = Path(mkdtemp(prefix="T09 空格与中文 ", dir=runtime))
    package, app, codex_profile = area / "release", area / "local data", area / "codex profile"
    with ZipFile(args.archive) as archive:
        archive.extractall(package)
    codex_profile.mkdir()
    sentinel = 'model = "test-model-sentinel"\n\n[features]\nmemories = false\n'
    (codex_profile / "config.toml").write_text(sentinel, encoding="utf-8")
    env = dict(os.environ, BOARDTRACE_HOME=str(app), CODEX_HOME=str(codex_profile), PYTHONIOENCODING="utf-8")
    mode = "runtime" if args.runtime_only else "plugin"
    if not powershell.is_file() or (not codex and not args.runtime_only):
        parser.error("Windows PowerShell and Codex CLI are required for the requested acceptance mode.")

    def ps(script, *extra, src=package, expected=0):
        return run([str(powershell), "-NoProfile", "-NonInteractive", "-File", str(src / "scripts" / f"{script}.ps1"),
                    *extra], env, area, expected=expected)

    def cli(*arguments):
        return run([codex, *arguments], env, area)

    def settings():
        return json.loads((app / "installation.json").read_bytes())

    install = ["-Python", sys.executable, "-Mode", mode, "-InstallDependencies", "-AutoStart"]
    assert "Install Windows x64" in ps("setup", "-Python", str(area / "missing-python.exe"), expected=1)
    with reserved_port() as occupied:
        ps("setup", *install, "-Port", str(occupied))
        assert "occupied" in ps("start", expected=1)
        assert "unverified" in ps("stop", expected=1)
        with socket.create_connection(("127.0.0.1", occupied), timeout=1):
            pass
        with reserved_port() as new_port:
            pass
        ps("setup", *install, "-Port", str(new_port))
        assert settings()["port"] == new_port
    print("Missing Python guidance and occupied-port refusal verified.", flush=True)
    try:
        ps("setup", *install)
        old = settings()
        ps("start")
        ps("start")
        report = json.loads(ps("doctor"))
        assert report["vue_served"] and report["eda"] == "NOT_CONFIGURED" and len(report["tools"]) > 20, report
        print(f"Installed Vue, offline wheelhouse, no-EDA mode and {len(report['tools'])} stdio tools verified.", flush=True)
        if codex and not args.runtime_only:
            listing = json.loads(cli("plugin", "list", "--marketplace", MARKET, "--json"))
            assert any(item["pluginId"] == PLUGIN and item["enabled"] for item in listing["installed"])
            prompt = cli("debug", "prompt-input", "$pcb-diagnosis")
            assert "pcb-diagnosis" in prompt and "SKILL.md" in prompt
            transport = json.loads(cli("mcp", "get", "boardtrace", "--json"))["transport"]
            assert transport["command"] == "python" and Path(transport["env"]["BOARDTRACE_HOME"]).resolve() == app
            cache = Path(transport["env"]["PLUGIN_ROOT"]).resolve()
            assert cache.is_relative_to(codex_profile / "plugins" / "cache") and Path(transport["args"][1]).is_file()
            advertised = rpc_tools(transport, env)
            assert set(advertised) == set(report["tools"]), advertised
            print("Codex discovered the packaged Skill and resolved its MCP transport; tool list and health call passed.", flush=True)
        database = app / "data/boardtrace.sqlite3"
        token = database.with_name(database.name + ".agent-token").read_text().strip()
        create = Request(f"http://127.0.0.1:{old['port']}/api/v1/sessions", method="POST",
                         headers={"Authorization": "Bearer " + token, "Content-Type": "application/json",
                                  "X-BoardTrace-Schema-Version": "1.0"},
                         data=json.dumps({"schema_version": "1.0", "data_mode": "mock",
                                          "user_request": "T09 synthetic", "request_id": "0662d835-3cea-4eac-b2ad-1c2956f52788"}).encode())
        with build_opener(ProxyHandler({})).open(create, timeout=5) as response:
            session_id = json.load(response)["session"]["session_id"]
        ps("stop")
        ps("start")
        candidate = area / "second package"
        alternate_bundle(package, candidate)
        ps("setup", *install, src=candidate)
        assert settings()["release"] != old["release"] and any((app / "backups").glob("*.sqlite3"))
        ps("start", src=candidate)
        ps("uninstall", "-Python", sys.executable, "-RemoveRuntime", src=candidate)
        assert not (app / "installation.json").exists()
        with sqlite3.connect(database) as connection:
            assert connection.execute("SELECT session_id FROM sessions").fetchone()[0] == session_id
        config = (codex_profile / "config.toml").read_text(encoding="utf-8")
        assert "test-model-sentinel" in config and "memories = false" in config and PLUGIN not in config
        print(f"Restart, update with backup, removal and retained session verified. Test files: {area}")
    finally:
        if (app / "installation.json").is_file():
            try:
                ps("stop")
            except AssertionError:
                pass


if __name__ == "__main__":
    main()
