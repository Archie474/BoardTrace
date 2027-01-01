"""Operator-configured sources and fixed, bounded EasyEDA CLI invocations."""

from base64 import b64decode
from dataclasses import dataclass, field
from importlib.resources import as_file, files
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from ...domain.constraints import Problem, not_found
from .formats import MAX_COPY, MAX_SOURCE, decode_json, incomplete, project_records, read_local

SUPPORTED = re.compile(r"4\.1\.(\d+)(?:\.[a-zA-Z0-9]+)?\Z")
OPAQUE = re.compile(r"[a-fA-F0-9-]{1,128}\Z")
LIMIT = 10_000_000


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["live", "offline_copy", "user_export"]
    label: str
    index: str | None = None
    netlist: str | None = None
    bom: str | None = None
    session: str | None = None
    project: str | None = None

    @model_validator(mode="after")
    def check_mode(self):
        if not self.label.strip() or len(self.label) > 120 or any(c in self.label for c in "\r\n/\\"):
            raise ValueError("Invalid label")
        if self.kind == "live":
            if not all(value and OPAQUE.fullmatch(value) for value in (self.session, self.project)) or any((self.index, self.netlist, self.bom)):
                raise ValueError("Live source requires fixed session and project IDs only")
        elif self.session or self.project or (self.kind == "offline_copy") != (self.index is not None):
            raise ValueError("Invalid offline or export source")
        elif self.kind == "user_export" and not self.netlist:
            raise ValueError("An authorized native netlist export is required")
        return self


@dataclass
class Design:
    source: Literal["eda_cli", "offline_copy", "user_export"]
    name: str
    netlist: bytes | None = None
    bom: bytes | None = None
    layout: bytes | None = None
    screenshot: bytes | None = None
    pages: list[bytes] = field(default_factory=list)
    copy_files: list[bytes] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    editor: str | None = None
    cli: str | None = None
    board: str | None = None
    project: str | None = None
    ipc: bytes | None = None
    schematic: bytes | None = None


def local_path(root: Path, value: str) -> Path:
    relative = Path(value)
    if (not value or relative.anchor or ":" in value or any(part == ".." for part in relative.parts)):
        raise Problem(422, "INVALID_REQUEST", "Authorized EDA paths must be relative to the configured manifest directory.")
    candidate = root
    for part in relative.parts:
        candidate = candidate / part
        if candidate.is_symlink() or candidate.is_junction():
            raise Problem(422, "INVALID_REQUEST", "Redirected EDA input paths are unavailable.")
    if not candidate.resolve().is_relative_to(root):
        raise Problem(422, "INVALID_REQUEST", "EDA path escapes the authorized directory.")
    return candidate


def config_source(manifest: Path | None, authorization: str) -> Source:
    if manifest is None:
        raise Problem(501, "NOT_SUPPORTED", "No local operator authorization manifest is configured.")
    try:
        sources = decode_json(read_local(manifest, 262144))
        if not isinstance(sources, dict):
            raise ValueError("Invalid manifest shape")
        if authorization not in sources:
            raise not_found()
        return Source.model_validate(sources[authorization])
    except (ValueError, RecursionError, ValidationError):
        raise Problem(422, "INVALID_REQUEST", "Invalid local EDA authorization manifest.") from None


def read_copy(index: Path, source: Source, root: Path) -> Design:
    if index.suffix.lower() != ".eprj3":
        raise incomplete("Select the index inside a detached .eprj3 project folder.")
    raw = read_local(index)
    try:
        if not isinstance(decode_json(raw), dict):
            raise ValueError("Invalid project index")
    except (ValueError, RecursionError):
        raise incomplete("Unsupported .eprj3 project index.") from None
    result = Design(source="offline_copy", name=source.label, copy_files=[raw])
    total = len(raw)
    for folder, suffix in (("sch", ".esch2"), ("pcb", ".epcb2"), ("panel", ".epan2")):
        base = local_path(index.parent.resolve(), folder)
        for directory, dirs, filenames in os.walk(base, followlinks=False):
            dirs.sort()
            for name in sorted(dirs + filenames):
                item = Path(directory) / name
                if item.is_symlink() or item.is_junction():
                    raise Problem(422, "INVALID_REQUEST", "Redirected project members are unavailable.")
                if item.suffix.lower() not in {suffix, ".ecfg", ".evar"} or not item.is_file():
                    continue
                raw = read_local(item)
                total += len(raw)
                if total > MAX_COPY or len(result.copy_files) >= 128:
                    raise Problem(413, "PAYLOAD_TOO_LARGE", "The detached project copy exceeds the adapter limit.")
                result.copy_files.append(raw)
                if item.suffix.lower() == suffix:
                    if not any(head.get("type") == "DOCHEAD" for head, _ in list(project_records(raw))):
                        raise incomplete("A copied design document is missing its header.")
                    if suffix == ".esch2":
                        result.pages.append(raw)
    if not result.pages:
        raise incomplete("The project copy lacks sch/ schematic page streams. An index alone is insufficient.")
    result.netlist = read_local(local_path(root, source.netlist)) if source.netlist else None
    result.bom = read_local(local_path(root, source.bom)) if source.bom else None
    result.warnings.append("Detached PCB documents are retained; footprint transforms and geometry were not inferred from them.")
    return result


class EasyEda:
    def __init__(self, executable: Path | None, manifest: Path | None):
        self.executable = executable
        self.manifest = manifest

    def _run(self, args: list[str], timeout: int) -> dict:
        path = self.executable
        if not path or not path.is_absolute() or not path.is_file() or path.name.lower() not in {
            "lceda-pro.exe", "easyeda-pro.exe", "lceda-pro", "easyeda-pro",
        }:
            raise Problem(503, "EDA_NOT_AVAILABLE", "Configure the absolute official EasyEDA Pro CLI executable.")
        try:
            process = subprocess.run([str(path), *args], capture_output=True, stdin=subprocess.DEVNULL,
                                     timeout=timeout, shell=False)
            if len(process.stdout) > LIMIT:
                raise Problem(413, "PAYLOAD_TOO_LARGE", "EDA response exceeds the adapter limit.")
            result = decode_json(process.stdout)
            if not isinstance(result, dict) or process.returncode or result.get("ok") is not True:
                raise Problem(503, "EDA_NOT_AVAILABLE", "EDA CLI did not complete the read. Check the open document and CLI connection.")
            return result
        except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
            raise Problem(503, "EDA_NOT_AVAILABLE", "EDA CLI failed or timed out. Check the running editor and CLI access.") from None

    def doctor(self) -> dict:
        payload = self._run(["doctor"], 5).get("value")
        if not isinstance(payload, dict) or payload.get("connected") is not True:
            raise Problem(503, "EDA_NOT_AVAILABLE", "Start the EasyEDA Pro editor and check its CLI bridge.")
        version = payload.get("bridgeVersion")
        match = SUPPORTED.fullmatch(version) if isinstance(version, str) else None
        if payload.get("versionMatch") is not True or not match or int(match[1]) < 70:
            raise Problem(503, "EDA_NOT_AVAILABLE", "EasyEDA CLI and editor versions must match a supported 4.1 release.")
        return {"connected": True, "version": version, "edition": "mainland" if self.executable.name.startswith("lceda-") else "international"}

    def read(self, authorization: str, capabilities: list[str], *, prior: Design | None = None) -> Design:
        source = config_source(self.manifest, authorization)
        if source.kind == "live":
            return self.live(source, capabilities, prior)
        root = self.manifest.parent.resolve()
        if source.kind == "offline_copy":
            index = local_path(root, source.index)
            return read_copy(index, source, index.parent.resolve())
        return Design(source="user_export", name=source.label, netlist=read_local(local_path(root, source.netlist)),
                      bom=read_local(local_path(root, source.bom)) if source.bom else None)

    def live(self, source: Source, capabilities: list[str], prior: Design | None) -> Design:
        cli = self.doctor()["version"]
        sessions = self._run(["session", "list"], 5).get("value")
        if not isinstance(sessions, list) or not any(isinstance(item, dict) and item.get("sessionId") == source.session
                                                     for item in sessions):
            raise Problem(503, "EDA_NOT_AVAILABLE", "The locally approved editor session is unavailable.")
        layout_only = bool(capabilities) and set(capabilities) <= {"pcb", "locations"}
        if layout_only and (prior is None or not prior.board or not prior.netlist or prior.project != source.project):
            raise incomplete("Capture the authorized schematic netlist before capturing its PCB.")
        arguments = {"project": source.project, "action": "pcb" if layout_only else "schematic",
                     "capabilities": capabilities, "board": prior.board if layout_only else None}
        with as_file(files(__package__).joinpath("capture.js")) as script:
            reply = self._run(["invoke", "--session", source.session, "--code-file", str(script), "--args",
                               json.dumps(arguments, ensure_ascii=True), "--timeout", "22000"], 25).get("value")
        if not isinstance(reply, dict) or reply.get("status") != "ok":
            raise incomplete("Open the authorized schematic or corresponding PCB tab and retry the requested capture.")
        editor = reply.get("version")
        if not isinstance(editor, str) or not cli.startswith(editor + ".") and editor != cli:
            raise Problem(503, "EDA_NOT_AVAILABLE", "The editor changed version during capture.")
        board = reply.get("board")
        if board is not None and (not isinstance(board, str) or not OPAQUE.fullmatch(board)):
            raise incomplete("The editor returned an invalid board identity.")
        if layout_only and board != prior.board:
            raise incomplete("The PCB differs from the previously captured schematic board.")
        warnings = [item for item in reply.get("warnings", []) if isinstance(item, str)][:10]

        def blob(key: str) -> bytes | None:
            if not reply.get(key):
                return None
            try:
                data = b64decode(reply[key], validate=True)
                if len(data) > MAX_SOURCE:
                    raise ValueError("EDA blob exceeds the limit")
                return data
            except (TypeError, ValueError):
                raise incomplete("EDA returned an invalid export resource.") from None

        if layout_only:
            if not isinstance(reply.get("pads"), list) or not isinstance(reply.get("layers"), list):
                raise incomplete("The editor did not return pad and layer data.")
            layout = json.dumps({key: reply[key] for key in ("pads", "layers", "copper") if key in reply},
                                ensure_ascii=False).encode()
            return Design("eda_cli", source.label, prior.netlist, prior.bom, layout, blob("screenshot"), warnings=warnings,
                          editor=editor, cli=cli, board=board, project=source.project, ipc=blob("ipc"),
                          schematic=prior.schematic)
        if any(item in {"pcb", "locations"} for item in capabilities):
            warnings.append("For PCB pads, switch to the associated PCB tab and request pcb/locations separately.")
        netlist = blob("netlist")
        if not netlist:
            raise incomplete("No netlist was returned by the editor.")
        return Design("eda_cli", source.label, netlist, blob("bom"), warnings=warnings, editor=editor, cli=cli, board=board,
                      project=source.project, schematic=blob("schematic"))
