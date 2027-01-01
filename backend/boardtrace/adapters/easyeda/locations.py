"""Cross-check pad identity and render a deterministic, side-specific pad map."""

from collections import defaultdict
from dataclasses import dataclass
from io import BytesIO
from math import isfinite
import re
from typing import Literal

from PIL import Image, ImageDraw, UnidentifiedImageError

from ...domain.constraints import VERSION, Problem
from ...schemas.api import LocationResult
from ...schemas.eda import CircuitSnapshot, PcbLocation
from ...schemas.planning import VisualOverlay
from .formats import MAX_PINS, code, decode_json, label

FRAME = "easyeda-pcb-mil"
SURFACES = {1: ("top", "TOP"), 2: ("bottom", "BOTTOM")}
MAX_LOCATIONS = 100
LIMIT_OVERLAYS = 500


def unknown(refdes: str, pin: str) -> PcbLocation:
    return PcbLocation(refdes=refdes, pin_number=pin, pad_id=None, side="unknown", x=None, y=None,
                       unit=None, coordinate_frame=None, mapping_status="unknown", artifact_id=None)


def point(value):
    return type(value) in {int, float} and isfinite(value) and abs(value) <= 10_000_000


def ipc_coordinates(raw: bytes | None) -> dict:
    if not raw:
        return {}
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        return {}
    units = {line.split()[-1] for line in text.splitlines()
             if re.fullmatch(r"P\s+UNITS\s+CUST\s+[01]", line.strip())}
    if len(units) != 1:
        return {}
    factor = 0.1 if units == {"0"} else 1 / 25.4
    samples = defaultdict(list)
    for line in text.splitlines():
        if line[:3] not in {"317", "327", "367"} or len(line) < 57 or line[41] != "X" or line[49] != "Y":
            continue
        fields = line[42:49].strip(), line[50:57].strip()
        if not all(re.fullmatch(r"[+-]?\d{6}", field) for field in fields):
            continue
        key = line[20:26].strip(), line[27:31].strip()
        access = line[38:41]
        samples[key].append((int(fields[0]) * factor, int(fields[1]) * factor, access))
    return {key: values[0] for key, values in samples.items() if len(values) == 1}


def pad_locations(snapshot: CircuitSnapshot, raw: bytes, ipc: bytes | None) -> tuple[list[PcbLocation], list[str]]:
    try:
        data = decode_json(raw)
        pads, layers = data["pads"], data["layers"]
        if not isinstance(pads, list) or not isinstance(layers, list) or len(pads) > MAX_PINS:
            raise ValueError("Unexpected layout table")
    except (ValueError, TypeError, KeyError, RecursionError):
        return [], ["PCB pad data could not be validated. Use designators and nets for manual lookup."]
    enabled = {item["id"] for item in layers if isinstance(item, dict) and type(item.get("id")) is int}
    indexed = defaultdict(list)
    for row in pads:
        if isinstance(row, dict) and isinstance(row.get("component"), str) and isinstance(row.get("number"), str):
            indexed[(row["component"], row["number"])].append(row)
    nets = {net.id: net.name for net in snapshot.nets}
    probe = ipc_coordinates(ipc)
    result = []
    net_matches = unresolved = coord_matches = 0
    for pin in snapshot.pins:
        matches = indexed[(pin.refdes, pin.pin_number)]
        expected = nets.get(pin.net_id)
        if len(matches) != 1 or expected is None:
            unresolved += 1
            continue
        row = matches[0]
        if label(row.get("net"), 1000) != expected:
            unresolved += 1
            continue
        net_matches += 1
        layer = row.get("layer")
        pad_id = label(row.get("id"))
        x, y = row.get("x"), row.get("y")
        measurement = probe.get((pin.refdes, pin.pin_number))
        if measurement is None or not point(x) or not point(y) or max(abs(measurement[0] - x), abs(measurement[1] - y)) > 0.11:
            continue
        coord_matches += 1
        if (type(layer) is not int or layer not in SURFACES or layer not in enabled
                or layer != row.get("componentLayer") or pad_id is None or measurement[2] != f"A0{layer}"):
            continue
        side, name = SURFACES[layer]
        result.append(PcbLocation(refdes=pin.refdes, pin_number=pin.pin_number, pad_id=code(pad_id, "pad-"),
                                  side=side, layer=name, x=x, y=y, unit="mil", coordinate_frame=FRAME,
                                  mapping_status="confirmed", artifact_id=None))
    summary = (f"PCB cross-check matched {net_matches}/{len(snapshot.pins)} schematic pin/net pairs. "
               f"{coord_matches} coordinate pairs agree with IPC-D-356A; {len(result)} have confirmed surface mapping. "
               f"{unresolved} pin/net pairs remain unresolved.")
    return result, [summary, "Multilayer, ambiguous and inaccessible pads use text lookup. Verify actual board access before measuring."]


@dataclass(frozen=True)
class PadImage:
    png: bytes
    transform: tuple[float, float, float, float, float, float]

    def overlay(self, item: PcbLocation) -> VisualOverlay:
        return VisualOverlay(coordinate_frame=item.coordinate_frame, side=item.side, layer=item.layer,
                             transform=self.transform, point=(item.x, item.y))


def project(x: float, y: float, matrix: tuple[float, ...]) -> tuple[float, float]:
    a, b, c, d, e, f = matrix
    return a * x + c * y + e, b * x + d * y + f


def pad_map(items: list[PcbLocation], side: Literal["top", "bottom"]) -> PadImage | None:
    if not items or any(item.mapping_status != "confirmed" or item.side != side or item.coordinate_frame != FRAME
                        or not point(item.x) or not point(item.y) for item in items):
        return None
    width, height, margin = 800, 560, 42
    min_x, max_x = min(item.x for item in items), max(item.x for item in items)
    min_y, max_y = min(item.y for item in items), max(item.y for item in items)
    scale = min((width - 2 * margin) / max(1, max_x - min_x), (height - 2 * margin) / max(1, max_y - min_y))
    sign = -1 if side == "bottom" else 1
    matrix = (sign * scale, 0, 0, -scale, width / 2 - sign * scale * (min_x + max_x) / 2,
              height / 2 + scale * (min_y + max_y) / 2)
    image = Image.new("RGB", (width, height), "#f4f7fb")
    draw = ImageDraw.Draw(image)
    draw.text((16, 14), f"{side.upper()} | Pad centers from EDA coordinates", fill="#24394c")
    for item in items:
        x, y = project(item.x, item.y, matrix)
        if not (0 <= x < width and 0 <= y < height):
            return None
        draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill="#147d79")
        if len(items) <= 80:
            draw.text((x + 5, y - 14), f"{item.refdes}.{item.pin_number}", fill="#24394c")
    data = BytesIO()
    image.save(data, format="PNG")
    return PadImage(data.getvalue(), matrix)


def screenshot_mime(raw: bytes) -> str | None:
    try:
        with Image.open(BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as image:
            if image.width * image.height > 16_000_000:
                return None
            image.verify()
            return Image.MIME.get(image.format)
    except (OSError, ValueError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError):
        return None


def locate(snapshot: CircuitSnapshot, refdes: str | None, pin_number: str | None, net_id: str | None) -> LocationResult:
    if not (refdes or pin_number or net_id):
        raise Problem(422, "INVALID_REQUEST", "Provide at least one location selector.")
    actual = defaultdict(list)
    for location in snapshot.pcb_locations:
        actual[(location.refdes, location.pin_number)].append(location)
    selected = [pin for pin in snapshot.pins if (not refdes or pin.refdes == refdes)
                and (not pin_number or pin.pin_number == pin_number) and (not net_id or pin.net_id == net_id)]
    if len(selected) > MAX_LOCATIONS:
        raise Problem(413, "PAYLOAD_TOO_LARGE", "Refine the location query to at most 100 pins.")
    locations = []
    for pin in selected:
        locations.extend(actual.get((pin.refdes, pin.pin_number)) or [unknown(pin.refdes, pin.pin_number)])
    if len(locations) > MAX_LOCATIONS:
        raise Problem(413, "PAYLOAD_TOO_LARGE", "Refine the location query to at most 100 results.")
    markers = {(item.artifact_id, item.x, item.y, item.side, item.layer) for item in locations if item.artifact_id}
    visuals = [ref for ref in snapshot.visual_refs if ref.overlay is None or
               (ref.artifact_id, *ref.overlay.point, ref.overlay.side, ref.overlay.layer) in markers]
    warnings = list(snapshot.warnings)
    if not locations or any(item.mapping_status == "unknown" for item in locations):
        warnings.append("Exact mapping is unavailable for at least one selector. Use the designator, pin or net in the editor.")
    return LocationResult(**VERSION, snapshot_id=snapshot.snapshot_id, project_revision=snapshot.project_revision,
                          data_mode=snapshot.data_mode, locations=locations, visuals=visuals, warnings=warnings)
