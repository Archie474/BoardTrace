from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from boardtrace.adapters.easyeda.formats import offline_inventory, parse_netlist
from boardtrace.adapters.easyeda.locations import locate, pad_map, project
from boardtrace.adapters.easyeda.source import Design, EasyEda, Source, local_path, read_copy
from boardtrace.domain.constraints import Problem
from boardtrace.graph.analysis import analyze
from boardtrace.schemas.api import GraphQuery
from boardtrace.workflow.projects import prepare


def native(*rows) -> bytes:
    # Synthetic instances in the observed JLCEDA 2.0.0 export shape.
    return json.dumps({"version": "2.0.0", "components": {
        f"fixture-{ref}": {"props": {"Designator": ref, "Manufacturer Part": part}, "pinInfoMap": {
            str(index): {"number": str(index), "name": name, "net": net, "role": role}
            for index, (name, net, role) in enumerate(pins, 1)
        }} for ref, part, pins in rows
    }}).encode()


def snapshot(raw: bytes, **kwargs):
    return prepare(str(uuid4()), "fixture revision", Design("eda_cli", "Synthetic fixture", netlist=raw, **kwargs), 0).snapshot


def graph(state, **kwargs):
    params = dict(schema_version="1.0", snapshot_id=state.snapshot_id, project_revision=state.project_revision, query="topology")
    params.update(kwargs)
    return analyze(state, GraphQuery(**params))


def ipc_point(refdes, pin, x, y, side):
    record = list(" " * 74)
    record[:3] = "327"
    record[20:26] = f"{refdes:<6}"
    record[27:31] = f"{pin:<4}"
    record[38:41] = side
    record[41:49] = f"X{int(x * 10):+07}"
    record[49:57] = f"Y{int(y * 10):+07}"
    return "".join(record)


class EasyEdaTests(unittest.TestCase):
    def test_jlceda_pin_map_net_name_and_bom_encoding(self):
        data = native(("R1", "", (("P", "1V2/A", "passive"), ("N", None, None))))
        bom = "Designator\tManufacturer Part\tFootprint\nR1\tSYNTHETIC\tR0603".encode("utf-16")
        parsed = parse_netlist(data, bom)
        self.assertEqual(parsed.components[0].part_number, "SYNTHETIC")
        self.assertEqual(parsed.components[0].package, "R0603")
        self.assertEqual(parsed.nets[0].name, "1V2/A")
        self.assertIsNone(parsed.pins[1].net_id)
        self.assertEqual(parsed.pins[1].role, "unknown")
        for bad in (b'{"components":[],"components":[]}', b'{"components":[],"unrelated":1e999}', b'not a netlist'):
            with self.assertRaises(Problem) as error:
                parse_netlist(bad)
            self.assertEqual(error.exception.error.code, "EDA_PARTIAL_DATA")

    def test_folder_inventory_and_incomplete_copy(self):
        page = (b'{"type":"DOCHEAD"}||{"docType":"SCH_PAGE"}|\n'
                b'{"type":"COMPONENT","id":"part"}||{}|\n'
                b'{"type":"ATTR"}||{"parentId":"part","key":"Designator","value":"R1"}|\n')
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            index = root / "fixture.eprj3"
            index.write_bytes(b'{}')
            source = Source(kind="offline_copy", label="Synthetic", index=index.name)
            with self.assertRaises(Problem) as error:
                read_copy(index, source, root)
            self.assertEqual(error.exception.error.code, "EDA_PARTIAL_DATA")
            (root / "sch").mkdir()
            file = root / "sch" / "fixture.esch2"
            file.write_bytes(page)
            original = {item.relative_to(root): item.read_bytes() for item in (index, file)}
            design = read_copy(index, source, root)
            self.assertEqual([part.refdes for part in offline_inventory(design.pages).components], ["R1"])
            state = prepare(str(uuid4()), "fixture rev", design, 0).snapshot
            self.assertEqual(state.completeness, "partial")
            self.assertEqual(state.pins, [])
            self.assertEqual({path: (root / path).read_bytes() for path in original}, original)
            for invalid in ("../other.json", "C:relative.json", "C:/elsewhere.json"):
                with self.assertRaises(Problem):
                    local_path(root, invalid)

    def test_doctor_disconnection_and_incompatible_version(self):
        cli = EasyEda(None, None)
        with self.assertRaises(Problem) as error:
            cli.doctor()
        self.assertEqual(error.exception.error.code, "EDA_NOT_AVAILABLE")
        for values in ({"connected": False}, {"connected": True, "versionMatch": True, "bridgeVersion": "3.2.9"}):
            with patch.object(cli, "_run", return_value={"value": values}), self.assertRaises(Problem) as error:
                cli.doctor()
            self.assertEqual(error.exception.error.code, "EDA_NOT_AVAILABLE")

    def test_ipc_gate_top_bottom_and_unverifiable_mapping(self):
        data = native(("R1", "", (("A", "S00", "passive"), ("B", "S01", "passive"), ("C", "S02", "passive"))))
        pads = [{"component": "R1", "number": str(i), "id": f"pad-{i}", "net": f"S0{i - 1}", "x": i * 100, "y": 20,
                 "layer": side, "componentLayer": side}
                for i, side in enumerate((1, 2, 1), start=1)]
        layout = json.dumps({"pads": pads, "layers": [{"id": 1}, {"id": 2}]}).encode()
        control = "\n".join(["P  UNITS CUST 0", ipc_point("R1", "1", 100, 20, "A01"),
                              ipc_point("R1", "2", 200, 20, "A02"), ipc_point("R1", "3", 305, 20, "A01")]).encode()
        unverified = snapshot(data, layout=layout)
        self.assertEqual(unverified.pcb_locations, [])
        mapped = snapshot(data, layout=layout, ipc=control)
        self.assertEqual([p.side for p in mapped.pcb_locations], ["top", "bottom"])
        unknown = locate(mapped, "R1", "3", None)
        self.assertIsNone(unknown.locations[0].x)
        self.assertEqual(unknown.visuals, [])
        result = locate(mapped, "R1", "2", None)
        ref = result.visuals[0]
        self.assertLess(ref.overlay.transform[0], 0)
        self.assertEqual(project(200, 20, ref.overlay.transform), (400, 280))
        self.assertIsNone(pad_map([unknown.locations[0]], "top"))


class GraphTests(unittest.TestCase):
    def test_focused_path_does_not_cross_component_pins(self):
        state = snapshot(native(("R1", "", (("P", "left", None), ("N", "right", None))),
                                ("S1", "", (("IN", "right", None),))))
        result = graph(state, query="neighborhood", focus="left", depth=8)
        self.assertEqual({node.label for node in result.nodes}, {"left", "R1.1", "R1"})
        self.assertEqual({edge.kind for edge in result.edges}, {"connects", "belongs_to"})

    def test_rc_divider_and_op_amp_ambiguity(self):
        state = snapshot(native(("R1", "", (("P", "IN", None), ("N", "TAP", None))),
                                ("R2", "", (("P", "TAP", None), ("N", "GND", None))),
                                ("R3", "", (("P", "IN", None), ("N", "FILTER", None))),
                                ("C1", "", (("P", "FILTER", None), ("N", "GND", None))),
                                ("R4", "", (("P", "FB", None), ("N", "OUT", None))),
                                ("U1", "LM358", (("IN+", "GND", "input"), ("IN-", "FB", "input"), ("OUT", "OUT", "output")))))
        modules = graph(state).modules
        labels = [module.label for module in modules]
        self.assertTrue(any("divider" in text for text in labels))
        self.assertTrue(any("low-pass" in text for text in labels))
        self.assertTrue(any("transimpedance" in text for text in labels))
        for module in modules:
            self.assertIn(module.confidence, {"tentative", "unknown"})
            self.assertTrue(module.evidence_refs)

    def test_functional_feedback_is_retained(self):
        state = snapshot(native(("U1", "STM32", (("PIN1", "A", "output"), ("PIN2", "B", "input"))),
                                ("U2", "ADS1115", (("PIN1", "B", "output"), ("PIN2", "A", "input")))))
        result = graph(state)
        self.assertEqual(len(result.dependencies), 2)
        self.assertTrue(all(link.relation == "feedback" for link in result.dependencies))
        self.assertIn("Functional graph retains 1 strongly connected groups.", result.warnings)
