"""Prepare immutable EDA snapshots and persist their authorized resources."""

from dataclasses import dataclass, field
from io import BytesIO
from zipfile import is_zipfile

from ..adapters.easyeda.formats import decode_json, offline_inventory, parse_netlist
from ..adapters.easyeda.locations import LIMIT_OVERLAYS, pad_locations, pad_map, screenshot_mime
from ..adapters.easyeda.source import Design
from ..domain.constraints import VERSION, Problem, canonical, digest, new_id, utc
from ..persistence.repository import Repository
from ..schemas.eda import Artifact, CircuitMetadata, CircuitSnapshot, Provenance
from ..schemas.planning import VisualReference


@dataclass
class Prepared:
    snapshot: CircuitSnapshot
    assets: list[tuple[Artifact, bytes]] = field(default_factory=list)

    def asset(self, name, media, raw) -> str:
        snapshot = self.snapshot
        item = Artifact(**VERSION, artifact_id=new_id(), session_id=snapshot.session_id, mime=media, size_bytes=len(raw),
                        sha256=digest(raw), project_revision=snapshot.project_revision, data_mode=snapshot.data_mode,
                        source="eda_capture", created_at=snapshot.metadata.captured_at, display_name=name)
        self.assets.append((item, raw))
        return item.artifact_id

    def raw(self, ref, name, kind, media, raw, detail):
        if raw is not None:
            self.snapshot.provenance.append(Provenance(source_ref=ref, kind=kind, artifact_id=self.asset(name, media, raw),
                                                       detail=detail))


def prepare(sid: str, board_revision: str, design: Design, timestamp: float) -> Prepared:
    topology = parse_netlist(design.netlist, design.bom) if design.netlist else offline_inventory(design.pages)
    try:
        layout_fingerprint = digest(canonical(decode_json(design.layout)).encode()) if design.layout else None
    except (ValueError, RecursionError):
        layout_fingerprint = digest(design.layout)
    fingerprints = {"source": design.source, "format": 1, "board_revision": board_revision, "board": design.board,
                    "netlist": digest(canonical(decode_json(design.netlist)).encode()) if design.netlist else None,
                    "bom": digest(design.bom) if design.bom else None, "layout": layout_fingerprint,
                    "ipc": digest(design.ipc) if design.ipc else None, "has_schematic_artwork": bool(design.schematic),
                    "copy": sorted(digest(raw) for raw in design.copy_files)}
    snapshot = CircuitSnapshot(**VERSION, snapshot_id=new_id(), session_id=sid, source=design.source, data_mode="real",
        project_revision=digest(canonical(fingerprints).encode()), completeness="partial",
        metadata=CircuitMetadata(project_name=design.name, eda_version=design.editor, cli_version=design.cli,
                                 board_revision=board_revision, captured_at=utc(timestamp)), components=topology.components,
        pins=topology.pins, nets=topology.nets, pcb_locations=[], visual_refs=[], warnings=[*topology.warnings, *design.warnings],
        provenance=[])
    prepared = Prepared(snapshot)
    prepared.raw("netlist", "native-netlist.json", "netlist", "application/json", design.netlist, "JLCEDA Pro native JSON export")
    prepared.raw("bom", "native-bom.tsv", "bom", "text/csv", design.bom, "Original EDA BOM export")
    prepared.raw("layout", "native-pcb-layout.json", "pcb", "application/json", design.layout, "EDA pad, copper layer and optional trace/via data")
    prepared.raw("ipc", "native-test-points.ipc", "pcb", "text/plain", design.ipc, "Independent EDA IPC-D-356A export")
    if design.schematic:
        media = screenshot_mime(design.schematic)
        if media:
            name = "eda-schematic." + media.split("/")[1]
        elif is_zipfile(BytesIO(design.schematic)):
            media, name = "application/zip", "eda-schematic-pages.zip"
        else:
            snapshot.warnings.append("EDA schematic artwork format could not be verified.")
        if media:
            prepared.raw("schematic-artwork", name, "schematic", media, design.schematic,
                         "Native EDA artwork without a calibrated overlay")
    for number, content in enumerate(design.copy_files, start=1):
        tag = "schematic" if content in design.pages else f"copy-{number}"
        if tag == "schematic" and any(item.source_ref == tag for item in snapshot.provenance):
            tag = f"copy-{number}"
        prepared.raw(tag, f"copy-member-{number}.txt", "schematic" if content in design.pages else "pcb", "text/plain", content,
                     "Detached folder-project member")
    if design.layout:
        locations, warnings = pad_locations(snapshot, design.layout, design.ipc)
        snapshot.pcb_locations.extend(locations)
        snapshot.warnings.extend(warnings)
        for side in ("top", "bottom"):
            matches = [item for item in locations if item.side == side]
            diagram = pad_map(matches, side)
            if diagram is None:
                continue
            image = prepared.asset(f"pad-centers-{side}.png", "image/png", diagram.png)
            for item in matches[:LIMIT_OVERLAYS]:
                item.artifact_id = image
                snapshot.visual_refs.append(VisualReference(artifact_id=image, project_revision=snapshot.project_revision,
                    mapping_status="confirmed", label=f"EDA pad map · {side} · {item.refdes}.{item.pin_number}", overlay=diagram.overlay(item)))
            if len(matches) > LIMIT_OVERLAYS:
                snapshot.warnings.append(f"Some {side} pad markers omitted; coordinates remain available via exact lookup.")
        if len(locations) == len(snapshot.pins) and locations and not topology.warnings and not design.warnings:
            snapshot.completeness = "complete"
    else:
        snapshot.warnings.append("PCB geometry is unavailable; only designator, pin and net information can be used.")
    if design.screenshot:
        media = screenshot_mime(design.screenshot)
        if media:
            artifact_id = prepared.asset("eda-pcb-viewport." + media.split("/")[1], media, design.screenshot)
            snapshot.provenance.append(Provenance(source_ref="pcb-viewport", kind="pcb", artifact_id=artifact_id,
                                                  detail="EDA viewport capture without a verified image transform"))
            snapshot.visual_refs.append(VisualReference(artifact_id=artifact_id, project_revision=snapshot.project_revision,
                                                        mapping_status="unknown", label="EDA viewport · no calibrated overlay"))
        else:
            snapshot.warnings.append("EDA viewport image could not be decoded safely.")
    if len(snapshot.model_dump_json().encode()) > 7_000_000:
        raise Problem(413, "PAYLOAD_TOO_LARGE", "Normalized snapshot exceeds the response budget.")
    CircuitSnapshot.model_validate_json(snapshot.model_dump_json())
    return prepared


def save_snapshot(repo: Repository, prepared: Prepared) -> CircuitSnapshot:
    snapshot = prepared.snapshot
    known = repo.db.execute("SELECT snapshot_id FROM project_snapshots WHERE session_id=? AND project_revision=?",
                            (snapshot.session_id, snapshot.project_revision)).fetchone()
    if known:
        return repo.circuit(snapshot.session_id, known["snapshot_id"])
    for item, content in prepared.assets:
        repo.save_artifact(item, content)
    repo.db.execute("INSERT INTO project_snapshots VALUES (?,?,?,?)",
                    (snapshot.snapshot_id, snapshot.session_id, snapshot.project_revision, canonical(snapshot)))
    return snapshot


def raw_from(repo: Repository, snapshot: CircuitSnapshot, kind: str) -> bytes | None:
    for source in snapshot.provenance:
        if source.source_ref == kind and source.artifact_id:
            return repo.artifact(snapshot.session_id, source.artifact_id, content=True)["content"]
    return None
