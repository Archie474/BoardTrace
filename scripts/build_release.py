"""Build a Windows x64 release with an offline wheelhouse and static workbench."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import mkdtemp
import tomllib
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
MARKETPLACE = ".agents/plugins/marketplace.json"


def digest(path):
    with path.open("rb") as data:
        return sha256(data.read()).hexdigest()


def copy_tree(source, target, suffixes=None, *, exclude=()):
    for path in sorted(source.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts or path.name == ".gitkeep":
            continue
        if suffixes is not None and path.suffix not in suffixes:
            continue
        relative = path.relative_to(source)
        if relative.as_posix() in exclude or path.is_symlink() or any(part.startswith(".") for part in relative.parts):
            continue
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)


def capture(command):
    return subprocess.check_output(command, cwd=ROOT, text=True, encoding="utf-8").strip()


def deterministic_zip(directory, output):
    with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                entry = ZipInfo(path.relative_to(directory).as_posix(), (1980, 1, 1, 0, 0, 0))
                entry.compress_type = ZIP_DEFLATED
                archive.writestr(entry, path.read_bytes(), compresslevel=9)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--reuse-frontend", action="store_true", help="Use an already built frontend for local checks.")
    parser.add_argument("--wheel-cache", type=Path, help="Use a directory of already downloaded dependency wheels.")
    args = parser.parse_args()
    if sys.platform != "win32" or platform.machine().upper() != "AMD64" or sys.version_info[:2] != (3, 12):
        parser.error("Build on Windows x64 with Python 3.12.")
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = pyproject["project"]["version"]
    protocol = (ROOT / "contracts" / "schema_version.txt").read_text().strip()
    manifest = json.loads((ROOT / "plugins/boardtrace/plugin.json").read_bytes())
    if manifest["version"] != version or protocol != "1.0":
        parser.error("Package, plugin, and bootstrap versions must agree.")
    authored = ROOT / "skills/pcb-diagnosis"
    packaged = ROOT / "plugins/boardtrace/skills/pcb-diagnosis"
    for path in authored.rglob("*.md"):
        if path.read_bytes() != (packaged / path.relative_to(authored)).read_bytes():
            parser.error("Synchronize the repository plugin's Skill with skills/pcb-diagnosis.")
    npm = shutil.which("npm.cmd")
    uv = shutil.which("uv.exe")
    if not npm or not uv:
        parser.error("Building from source requires Node 24, npm 11 and uv 0.12.18.")
    node_version, npm_version = capture(["node", "--version"]), capture([npm, "--version"])
    if not node_version.startswith("v24.") or not npm_version.startswith("11."):
        parser.error("Use Node 24 and npm 11 to build the release.")
    if not args.reuse_frontend:
        subprocess.run([npm, "--prefix", "frontend", "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
                       cwd=ROOT, check=True)
        subprocess.run([npm, "--prefix", "frontend", "run", "build"], cwd=ROOT, check=True)
    if not (ROOT / "frontend/dist/index.html").is_file():
        parser.error("The built Vue workbench is missing.")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    work = Path(mkdtemp(prefix="build-", dir=output))
    name = f"BoardTrace-{version}-windows-x64"
    product = work / name
    wheels = product / "wheelhouse"
    wheels.mkdir(parents=True)
    env = {**os.environ, "SOURCE_DATE_EPOCH": "315532800"}
    subprocess.run([uv, "build", "--wheel", "--out-dir", str(wheels)], cwd=ROOT, env=env, check=True)
    locked = [sys.executable, "-m", "pip", "download", "--no-cache-dir", "--only-binary=:all:", "--require-hashes",
              "-r", str(ROOT / "requirements.lock.txt"), "--dest", str(wheels)]
    if args.wheel_cache:
        locked.extend(["--no-index", "--find-links", str(args.wheel_cache.resolve())])
    subprocess.run(locked, cwd=ROOT, check=True)
    for relative in ("README.md", "LICENSE", "NOTICE", "requirements.lock.txt", ".python-version", MARKETPLACE):
        destination = product / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, destination)
    for name_part in ("setup.ps1", "start.ps1", "stop.ps1", "doctor.ps1", "uninstall.ps1", "common.ps1", "install.py"):
        destination = product / "scripts" / name_part
        destination.parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / "scripts" / name_part, destination)
    for relative, destination, suffixes in (
        ("plugins/boardtrace", "plugins/boardtrace", {".json", ".py", ".md"}),
        ("skills/pcb-diagnosis", "plugins/boardtrace/skills/pcb-diagnosis", {".md", ".yaml", ".yml"}),
        ("frontend/dist", "dist", None),
        ("contracts", "contracts", {".md", ".json", ".txt"}),
        ("knowledge-base", "knowledge-base", {".md", ".json"}),
    ):
        copy_tree(ROOT / relative, product / destination, suffixes)
    copy_tree(ROOT / "docs", product / "docs", {".md"}, exclude={"BoardTrace_Development_Roadmap.md"})
    (product / "examples").mkdir(exist_ok=True)
    shutil.copyfile(ROOT / "examples/t08_demo.py", product / "examples/t08_demo.py")
    copy_tree(ROOT / "examples/t08", product / "examples/t08", {".md", ".json"})
    for line in capture([npm, "--prefix", "frontend", "ls", "--omit=dev", "--all", "--parseable"]).splitlines():
        package = Path(line)
        dependencies = ROOT / "frontend/node_modules"
        if not package.is_relative_to(dependencies):
            continue
        for license_path in package.glob("LICEN[CS]E*"):
            if license_path.is_file():
                target = product / "third-party" / package.relative_to(dependencies) / license_path.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(license_path, target)
    release = {
        "format": 1, "version": version, "schema_version": protocol,
        "platform": "windows-x64", "python": platform.python_version(),
        "node": node_version, "npm": npm_version, "uv": capture([uv, "--version"]),
        "source_revision": capture(["git", "rev-parse", "HEAD"]),
        "source_clean": capture(["git", "status", "--porcelain"]) == "",
    }
    (product / "release.json").write_text(json.dumps(release, indent=2) + "\n", encoding="utf-8")
    checksums = "".join(f"{digest(path)}  {path.relative_to(product).as_posix()}\n"
                        for path in sorted(product.rglob("*")) if path.is_file())
    (product / "SHA256SUMS.txt").write_text(checksums, encoding="ascii", newline="\n")
    zip_path = work / f"{name}.zip"
    deterministic_zip(product, zip_path)
    zip_path.replace(output / zip_path.name)
    (output / f"{name}.zip.sha256").write_text(f"{digest(output / zip_path.name)}  {zip_path.name}\n",
                                            encoding="ascii", newline="\n")
    print(f"Release: {output / zip_path.name}")


if __name__ == "__main__":
    main()
