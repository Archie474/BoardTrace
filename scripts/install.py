"""Install or remove the BoardTrace-owned Windows runtime and Codex entry."""

import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
import msvcrt
import os
from pathlib import Path, PurePosixPath
import platform
import re
import secrets
import shutil
import subprocess
import sys
from uuid import uuid4

PACKAGE = Path(__file__).resolve().parents[1]
MARKET = "boardtrace-local"
PLUGIN = "boardtrace@" + MARKET
CATALOG = ".agents/plugins/marketplace.json"
RELEASE_ID = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+-[a-f0-9]{16}")


def app_home():
    override = os.environ.get("BOARDTRACE_HOME")
    if override:
        return resolve_absolute(override)
    return (Path(os.environ["LOCALAPPDATA"]) / "BoardTrace").resolve()


def resolve_absolute(value):
    path = Path(value)
    if not path.is_absolute():
        raise ValueError("An absolute path is required.")
    return path.resolve()


@contextmanager
def install_lock(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / "install.lock").open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        yield


def atomic_json(path, payload):
    pending = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    try:
        pending.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def bundle():
    ledger = PACKAGE / "SHA256SUMS.txt"
    entries = {}
    for line in ledger.read_text(encoding="ascii").splitlines():
        digest, relative = line.split("  ", 1)
        location = PurePosixPath(relative)
        path = PACKAGE / location
        if (location.is_absolute() or any(part == ".." or ":" in part for part in location.parts)
                or not path.resolve().is_relative_to(PACKAGE) or relative in entries or file_hash(path) != digest):
            raise ValueError(f"Bundle checksum or path verification failed: {relative}")
        entries[relative] = digest
    release = json.loads((PACKAGE / "release.json").read_bytes())
    plugin = json.loads((PACKAGE / "plugins/boardtrace/plugin.json").read_bytes())
    if (release.get("format"), release.get("schema_version"), release.get("platform")) != (1, "1.0", "windows-x64"):
        raise ValueError("This is not a compatible BoardTrace Windows x64 bundle.")
    if plugin["name"] != "boardtrace" or plugin["version"] != release["version"]:
        raise ValueError("The bundled plugin version does not match the release.")
    release_id = f"{release['version']}-{file_hash(ledger)[:16]}"
    required = {
        "release.json", "requirements.lock.txt", CATALOG, "dist/index.html",
        "plugins/boardtrace/plugin.json", "plugins/boardtrace/mcp.json",
        "plugins/boardtrace/launcher/bootstrap.py", "plugins/boardtrace/skills/pcb-diagnosis/SKILL.md",
        f"wheelhouse/boardtrace-{release['version']}-py3-none-any.whl",
    }
    if not RELEASE_ID.fullmatch(release_id) or not required <= entries.keys():
        raise ValueError("Required files are missing from the release checksum manifest.")
    return release, release_id, entries


def release_dir(root, release):
    if not RELEASE_ID.fullmatch(release):
        raise ValueError("Invalid installed release identifier.")
    releases = root / "releases"
    directory = releases / release
    if releases.resolve() != releases or directory.resolve() != directory:
        raise ValueError("Redirected release directories are unsupported.")
    return directory


def python_at(directory):
    return directory / "venv" / "Scripts" / "python.exe"


def lifecycle(root, settings, action, *, check=True):
    python = python_at(release_dir(root, settings["release"]))
    return subprocess.run([str(python), "-I", "-m", "boardtrace.installed", "--home", str(root), action],
                          check=check).returncode


def build_runtime(root, directory, release, entries, args):
    ready = directory / "runtime.json"
    state = json.loads(ready.read_bytes()) if ready.is_file() else {}
    if state.get("release") == directory.name:
        if not python_at(directory).is_file() or not (directory / "dist/index.html").is_file():
            raise ValueError("Installed runtime is incomplete. Run uninstall with -RemoveRuntime and retry.")
        return
    if directory.exists() and any(directory.iterdir()) and state.get("staging") != directory.name:
        raise ValueError(f"Unrecognized files in the target release directory: {directory}")
    if not args.install_dependencies:
        if not sys.stdin.isatty() or input("Install verified offline dependencies for BoardTrace? [y/N] ").lower() != "y":
            raise ValueError("Use -InstallDependencies to approve the offline Python environment.")
    directory.mkdir(parents=True, exist_ok=True)
    if not ready.exists():
        atomic_json(ready, {"release": None, "staging": directory.name})
    for relative in entries:
        if relative.startswith(("dist/", "plugins/boardtrace/")) or relative == CATALOG:
            subpath = relative if relative.startswith("dist/") else f"marketplace/{relative}"
            target = directory / subpath
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(PACKAGE / relative, target)
    manifest_file = directory / "marketplace/plugins/boardtrace/mcp.json"
    manifest = json.loads(manifest_file.read_bytes())
    entry = manifest["mcpServers"]["boardtrace"]
    entry["env"] = {"BOARDTRACE_HOME": root.as_posix()}
    atomic_json(manifest_file, manifest)
    subprocess.run([sys.executable, "-I", "-m", "venv", str(directory / "venv")], check=True)
    pip = [str(python_at(directory)), "-I", "-m", "pip", "--isolated", "--disable-pip-version-check"]
    wheels = PACKAGE / "wheelhouse"
    wheel = f"boardtrace-{release['version']}-py3-none-any.whl"
    names = [relative.removeprefix("wheelhouse/") for relative in entries if relative.startswith("wheelhouse/")]
    if set(item.name for item in wheels.iterdir()) != set(names) or any("/" in name for name in names):
        raise ValueError("The wheelhouse contains unexpected files.")
    install = [*pip, "install", "--no-index", "--no-cache-dir", "--find-links", str(wheels), "--require-hashes"]
    locked = directory / "install-lock.txt"
    # A named wheel with a hash can be installed alongside the locked relative dependencies.
    locked.write_text((PACKAGE / "requirements.lock.txt").read_text(encoding="utf-8") +
                      f"\nboardtrace=={release['version']} --hash=sha256:{entries['wheelhouse/' + wheel]}\n",
                      encoding="utf-8")
    subprocess.run([*install, "-r", str(locked)], check=True)
    subprocess.run([*pip, "check"], check=True)
    subprocess.run([str(python_at(directory)), "-I", "-c",
                    "from boardtrace.knowledge.catalog import load_catalog; assert load_catalog().entries"], check=True)
    atomic_json(ready, {"release": directory.name})


class Codex:
    def __init__(self, root):
        self.command = shutil.which("codex.exe") or shutil.which("codex")
        if not self.command:
            raise ValueError("Install Codex CLI and place it on PATH. Runtime-only setup uses -Mode runtime.")
        self.root = root
        configured_home = os.environ.get("CODEX_HOME")
        self.home = Path(configured_home).resolve() if configured_home else Path.home() / ".codex"

    def call(self, *args):
        result = subprocess.run([self.command, *args, "--json"], cwd=self.root, check=False,
                                capture_output=True, text=True, encoding="utf-8", timeout=45)
        if result.returncode:
            raise RuntimeError(f"Codex command failed: {' '.join(args[:3])}. Check the local Codex configuration.")
        return json.loads(result.stdout)

    def catalog(self):
        return next((item for item in self.call("plugin", "marketplace", "list")["marketplaces"]
                     if item["name"] == MARKET), None)

    def installed(self):
        listing = self.call("plugin", "list", "--marketplace", MARKET)
        return next((item for item in listing["installed"] if item["pluginId"] == PLUGIN), None)

    def direct_mcp(self, owned):
        result = subprocess.run([self.command, "mcp", "get", "boardtrace", "--json"], cwd=self.root,
                                capture_output=True, text=True, encoding="utf-8", timeout=15)
        if result.returncode == 0:
            transport = json.loads(result.stdout).get("transport", {})
            plugin_root = (transport.get("env") or {}).get("PLUGIN_ROOT")
            owned_cache = self.home / "plugins" / "cache" / MARKET / "boardtrace"
            return not (owned and plugin_root and Path(plugin_root).resolve().parent == owned_cache.resolve())
        if "not found" not in result.stderr.lower() and "no mcp server named" not in result.stderr.lower():
            raise RuntimeError("Cannot verify existing BoardTrace MCP entries. Check 'codex mcp list'.")
        return False

    def check_owner(self, old):
        catalog = self.catalog()
        expected = release_dir(self.root, old["release"]) / "marketplace" if old and old["mode"] == "plugin" else None
        if catalog and (not expected or Path(catalog["root"]).resolve() != expected or old["codex_home"] != str(self.home)):
            raise ValueError(f"The marketplace '{MARKET}' already has a different owner or source.")
        if expected and old["codex_home"] != str(self.home):
            raise ValueError("Use the same Codex configuration that installed BoardTrace.")
        if catalog:
            plugin = self.installed()
            if plugin and Path(plugin["source"]["path"]).resolve() != expected / "plugins" / "boardtrace":
                raise ValueError(f"The plugin '{PLUGIN}' has a different source.")
        return bool(catalog)

    def register(self, directory):
        self.call("plugin", "marketplace", "add", str(directory / "marketplace"))
        self.call("plugin", "add", PLUGIN)
        plugin = self.installed()
        if not plugin or not plugin.get("enabled"):
            raise RuntimeError(f"Codex has not enabled {PLUGIN}. Check plugin policy or use -Mode project.")
        if self.direct_mcp(owned=True):
            raise RuntimeError(f"Another MCP entry overrides {PLUGIN}. Check 'codex mcp get boardtrace'.")
        self.call("mcp", "get", "boardtrace")

    def unregister(self):
        if self.installed():
            self.call("plugin", "remove", PLUGIN)
        self.call("plugin", "marketplace", "remove", MARKET)


def project_config(root, directory):
    launcher = python_at(directory).as_posix()
    args = ["-I", "-m", "boardtrace.installed", "--home", root.as_posix(), "mcp"]
    return f"[mcp_servers.boardtrace]\ncommand = {json.dumps(launcher)}\nargs = {json.dumps(args)}\n"


def project_workspace(root, directory):
    project = directory / "project"
    config = project / ".codex" / "config.toml"
    destination = project / ".agents/skills/pcb-diagnosis"
    desired = project_config(root, directory)
    if config.is_file() and config.read_text(encoding="utf-8") != desired:
        raise ValueError(f"BoardTrace fallback config has local edits: {config}")
    if not config.exists():
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(desired, encoding="utf-8")
    if not destination.exists():
        shutil.copytree(directory / "marketplace/plugins/boardtrace/skills/pcb-diagnosis", destination)
    print(f"Project fallback: codex -C \"{project}\"")


def unregister_project(root, directory):
    project = directory / "project"
    config = project / ".codex" / "config.toml"
    if config.is_file() and config.read_text(encoding="utf-8") == project_config(root, directory):
        config.unlink()
    source = directory / "marketplace/plugins/boardtrace/skills/pcb-diagnosis"
    dest = project / ".agents/skills/pcb-diagnosis"
    if dest.is_dir() and dest.resolve() == dest:
        files = [path for path in dest.rglob("*") if path.is_file()]
        if any(path.resolve() != path for path in files):
            return
        content = {path.relative_to(dest): file_hash(path) for path in files}
        originals = {path.relative_to(source): file_hash(path) for path in source.rglob("*") if path.is_file()}
        if content == originals:
            shutil.rmtree(dest)


def port_number(value):
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("Choose a port from 1 through 65535.")
    return port


def old_settings(root):
    path = root / "installation.json"
    if not path.is_file():
        return None
    settings = json.loads(path.read_bytes())
    if settings.get("format") != 1 or settings.get("schema_version") != "1.0":
        raise ValueError("Existing BoardTrace settings are incompatible.")
    release_dir(root, settings["release"])
    return settings


def ensure_token(root):
    token = root / "data/boardtrace.sqlite3.agent-token"
    token.parent.mkdir(exist_ok=True)
    try:
        descriptor = os.open(token, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if not re.fullmatch(r"[\x21-\x7E]{32,1024}", token.read_text(encoding="ascii").strip()):
            raise ValueError("Existing BoardTrace token is invalid.")
    else:
        with os.fdopen(descriptor, "w", encoding="ascii") as target:
            target.write(secrets.token_urlsafe(32) + "\n")


def install(root, args):
    release, key, entries = bundle()
    directory = release_dir(root, key)
    old = old_settings(root)
    codex = Codex(root) if args.mode != "runtime" or (old and old["mode"] == "plugin") else None
    if args.mode == "plugin" and not shutil.which("python.exe"):
        raise ValueError("Place Python on PATH for portable plugin launch, or use -Mode project.")
    owned = codex.check_owner(old) if args.mode == "plugin" or (old and old["mode"] == "plugin") else False
    if codex and args.mode in {"plugin", "project"} and codex.direct_mcp(owned):
        raise ValueError("A direct BoardTrace MCP is already configured. Use its existing setup or remove its entry first.")
    ensure_token(root)
    new = {
        "format": 1, "schema_version": "1.0", "release": key, "mode": args.mode,
        "codex_home": str(codex.home) if args.mode == "plugin" else None,
        "port": args.port if args.port else (old or {}).get("port", 8765),
        "auto_start": args.auto_start or (old or {}).get("auto_start", False),
    }
    for name in ("eda_cli", "eda_sources"):
        value = getattr(args, name)
        if value is None:
            new[name] = (old or {}).get(name)
        else:
            path = resolve_absolute(value)
            if not path.is_file():
                raise ValueError(f"{name} must refer to a file.")
            new[name] = str(path)
    build_runtime(root, directory, release, entries, args)
    if args.mode == "project":
        project_workspace(root, directory)
    if args.mode == "plugin":
        (directory / "workspace").mkdir(exist_ok=True)
    if old and old != new:
        lifecycle(root, old, "quiesce")
        if old["release"] != key:
            lifecycle(root, old, "backup")
    refresh = old is None or old["release"] != key or old["mode"] != args.mode
    removed_old = False
    registering = False
    settings_path = root / "installation.json"
    try:
        if owned and refresh:
            removed_old = True
            codex.unregister()
        if args.mode == "plugin" and (refresh or not owned or not (codex.installed() or {}).get("enabled")):
            registering = True
            codex.register(directory)
        atomic_json(settings_path, new)
    except Exception:
        if registering:
            catalog = codex.catalog()
            if catalog and Path(catalog["root"]).resolve() == directory / "marketplace":
                codex.unregister()
        if removed_old:
            codex.register(release_dir(root, old["release"]))
        raise
    if old and old["mode"] == "project" and refresh:
        unregister_project(root, release_dir(root, old["release"]))
    print(f"BoardTrace installed: {release['version']} ({args.mode})")
    print(f"Workspace: http://127.0.0.1:{new['port']}/ · scripts/start.ps1")


def uninstall(root, args):
    old = old_settings(root)
    if not old:
        print("BoardTrace is not installed.")
        return
    codex = Codex(root) if old["mode"] == "plugin" else None
    owned = codex.check_owner(old) if codex else False
    lifecycle(root, old, "quiesce")
    if owned:
        codex.unregister()
    if old["mode"] == "project":
        unregister_project(root, release_dir(root, old["release"]))
    if args.remove_runtime:
        for child in (root / "releases").iterdir():
            if child.is_dir() and RELEASE_ID.fullmatch(child.name) and release_dir(root, child.name) == child:
                marker = child / "runtime.json"
                if marker.is_file() and child.name in json.loads(marker.read_bytes()).values():
                    shutil.rmtree(child)
        (root / "installation.json").unlink()
    else:
        atomic_json(root / "installation.json", {**old, "mode": "runtime", "codex_home": None})
    print(f"Diagnostic data and backups retained in {root}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="action", required=True)
    setup = modes.add_parser("setup")
    setup.add_argument("--mode", choices=["plugin", "project", "runtime"], default="plugin")
    setup.add_argument("--port", type=port_number)
    setup.add_argument("--install-dependencies", action="store_true")
    setup.add_argument("--auto-start", action="store_true")
    setup.add_argument("--eda-cli")
    setup.add_argument("--eda-sources")
    remove = modes.add_parser("uninstall")
    remove.add_argument("--remove-runtime", action="store_true")
    args = parser.parse_args()
    if platform.machine().upper() != "AMD64" or sys.version_info[:2] != (3, 12):
        parser.error("Install Windows x64 CPython 3.12 and specify it with -Python.")
    try:
        root = app_home()
        with install_lock(root):
            (install if args.action == "setup" else uninstall)(root, args)
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, f"BoardTrace setup: {error}\n")


if __name__ == "__main__":
    main()
