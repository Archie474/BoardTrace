"""Bounded parsers for JLCEDA exports and copied .eprj3 record streams."""

from collections import Counter, defaultdict
import csv
from dataclasses import dataclass, field
import io
import json
from math import isfinite
from pathlib import Path
import re

from ...domain.constraints import Problem, digest
from ...schemas.eda import Component, Net, Pin

MAX_SOURCE = 4_000_000
MAX_COPY = 24_000_000
MAX_COMPONENTS = 3000
MAX_PINS = 15000
CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}\Z")
ROLES = {name: name for name in ("power", "ground", "input", "output", "bidirectional", "passive")}


def incomplete(message: str) -> Problem:
    return Problem(422, "EDA_PARTIAL_DATA", message)


def label(value, size=400) -> str | None:
    if not isinstance(value, str):
        return None
    return " ".join(value.split())[:size] or None


def code(value: str, prefix: str) -> str:
    return value if CODE.fullmatch(value) else prefix + digest(value.encode())[7:31]


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return result


def reject_constant(value):
    raise ValueError("Invalid JSON number")


def finite_float(value):
    number = float(value)
    return number if isfinite(number) else reject_constant(value)


def decode_json(data: bytes | str):
    if isinstance(data, bytes):
        data = data.decode("utf-8-sig")
    return json.loads(data, object_pairs_hook=unique_object, parse_constant=reject_constant, parse_float=finite_float)


@dataclass
class Topology:
    components: list[Component] = field(default_factory=list)
    pins: list[Pin] = field(default_factory=list)
    nets: list[Net] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def object_rows(value):
    if isinstance(value, dict):
        return value.values()
    return value if isinstance(value, list) else ()


def bom_fields(raw: bytes | None) -> dict[str, tuple[str | None, str | None]]:
    if raw is None:
        return {}
    try:
        text = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
        reader = csv.DictReader(io.StringIO(text), delimiter="\t" if "\t" in text.partition("\n")[0] else ",")
        result = {}
        for row in reader:
            for refdes in re.split(r"[,;\s]+", row.get("Designator") or row.get("位号") or ""):
                if CODE.fullmatch(refdes):
                    result[refdes] = (label(row.get("Manufacturer Part")), label(row.get("Footprint")))
        return result
    except (UnicodeError, csv.Error):
        return {}


def parse_netlist(raw: bytes, bom: bytes | None = None) -> Topology:
    try:
        document = decode_json(raw)
        if not isinstance(document, dict) or not isinstance(document.get("components"), (dict, list)):
            raise ValueError("Expected a JLCEDA components map")
    except (ValueError, RecursionError):
        raise incomplete("Expected a valid JLCEDA Pro JSON netlist.") from None
    rows = object_rows(document["components"])
    if len(rows) > MAX_COMPONENTS:
        raise Problem(413, "PAYLOAD_TOO_LARGE", "Netlist exceeds the component limit.")
    topology = Topology()
    members = defaultdict(list)
    names = {}
    seen = set()
    parts = bom_fields(bom)
    malformed_components = malformed_pins = 0
    for row in rows:
        props = row.get("props", {}) if isinstance(row, dict) else {}
        refdes = label(props.get("Designator")) if isinstance(props, dict) else None
        if not refdes or not CODE.fullmatch(refdes):
            malformed_components += 1
            continue
        if refdes in seen:
            raise incomplete("Netlist contains duplicate designators. Export one unambiguous board.")
        seen.add(refdes)
        part, package = parts.get(refdes, (None, None))
        component = Component(refdes=refdes, part_number=label(props.get("Manufacturer Part")) or part,
                              package=label(props.get("FootprintName")) or package, pin_ids=[], source_ref="netlist")
        pin_numbers = set()
        for entry in object_rows(row.get("pinInfoMap", row.get("pins"))):
            if not isinstance(entry, dict):
                malformed_pins += 1
                continue
            raw_number = entry.get("number")
            number = str(raw_number) if type(raw_number) is int else label(raw_number)
            if not number or not CODE.fullmatch(number):
                malformed_pins += 1
                continue
            if number in pin_numbers:
                raise incomplete("Netlist contains ambiguous duplicate pin numbers on a component.")
            pin_numbers.add(number)
            net_name = label(entry.get("net"), 1000)
            net_id = code(net_name, "net-") if net_name else None
            if net_name is not None and names.setdefault(net_id, net_name) != net_name:
                raise incomplete("Net identifiers are ambiguous after normalization.")
            pin_id = "pin-" + digest(f"{refdes}\x00{number}".encode())[7:39]
            pin_props = entry.get("props")
            role = entry.get("role") or (pin_props.get("Pin Type") if isinstance(pin_props, dict) else None)
            pin = Pin(id=pin_id, refdes=refdes, pin_number=number, pin_name=label(entry.get("name")),
                      net_id=net_id, role=ROLES.get(role.lower(), "unknown") if isinstance(role, str) else "unknown",
                      source_ref="netlist")
            topology.pins.append(pin)
            if len(topology.pins) > MAX_PINS:
                raise Problem(413, "PAYLOAD_TOO_LARGE", "Netlist exceeds the pin limit.")
            component.pin_ids.append(pin.id)
            if net_id:
                members[net_id].append(pin.id)
        topology.components.append(component)
    if not topology.components:
        raise incomplete("The export has no usable component designators.")
    topology.nets = [Net(id=key, name=names[key], pin_ids=sorted(values)) for key, values in sorted(members.items())]
    topology.components.sort(key=lambda part: part.refdes)
    topology.pins.sort(key=lambda pin: (pin.refdes, pin.pin_number))
    if malformed_components or malformed_pins:
        topology.warnings.append(f"Skipped {malformed_components} unrecognized components and {malformed_pins} pin records.")
    if any(pin.role == "unknown" for pin in topology.pins):
        topology.warnings.append("Pins without a declared electrical role remain unknown.")
    if bom and not parts:
        topology.warnings.append("BOM was retained but did not yield a supported designator table.")
    return topology


def read_local(path: Path, limit=MAX_SOURCE) -> bytes:
    if not path.is_file() or path.is_symlink() or path.is_junction():
        raise incomplete("The authorized input file is missing or redirected.")
    try:
        before = path.stat()
        if before.st_size > limit:
            raise Problem(413, "PAYLOAD_TOO_LARGE", "Authorized EDA input exceeds the size limit.")
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        after = path.stat()
        if len(data) != before.st_size or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise incomplete("The authorized copy changed while being read. Use a detached project copy.")
        return data
    except OSError:
        raise incomplete("The authorized input could not be read.") from None


def project_records(raw: bytes):
    try:
        for line in raw.decode("utf-8-sig").splitlines():
            if not line.strip():
                continue
            head, sep, data = line.partition("||")
            if not sep or not data.endswith("|"):
                raise ValueError("Invalid record delimiter")
            envelope, payload = decode_json(head), decode_json(data[:-1])
            if not isinstance(envelope, dict) or not isinstance(payload, dict):
                raise ValueError("Invalid record object")
            yield envelope, payload
    except (ValueError, RecursionError):
        raise incomplete("Unsupported or damaged EasyEDA folder project stream.") from None


def offline_inventory(pages: list[bytes]) -> Topology:
    topology = Topology(warnings=["Folder project has no native netlist export. Only placed schematic designators are available."])
    parts = []
    for raw in pages:
        in_page = False
        placed = set()
        attributes = defaultdict(dict)
        for header, data in project_records(raw):
            kind = header.get("type")
            if kind == "DOCHEAD":
                in_page = data.get("docType") == "SCH_PAGE"
            if not in_page:
                continue
            if kind == "COMPONENT" and isinstance(header.get("id"), str):
                placed.add(header["id"])
            if kind == "ATTR" and isinstance(data.get("parentId"), str) and isinstance(data.get("key"), str):
                attributes[data["parentId"]][data["key"]] = data.get("value")
        for key in placed:
            props = attributes[key]
            refdes = label(props.get("Designator"))
            if refdes and CODE.fullmatch(refdes):
                parts.append(Component(refdes=refdes, part_number=label(props.get("Manufacturer Part")),
                                       package=label(props.get("FootprintName")), pin_ids=[], source_ref="schematic"))
    counts = Counter(part.refdes for part in parts)
    if len(parts) > MAX_COMPONENTS:
        raise Problem(413, "PAYLOAD_TOO_LARGE", "Projected inventory exceeds the component limit.")
    if any(count > 1 for count in counts.values()):
        topology.warnings.append("Repeated designators were left unresolved. Export the selected board netlist to disambiguate.")
    topology.components = sorted((part for part in parts if counts[part.refdes] == 1), key=lambda part: part.refdes)
    if not topology.components:
        raise incomplete("The detached copy contains no unambiguous placed schematic designators.")
    return topology
