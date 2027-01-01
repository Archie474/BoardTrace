from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from boardtrace.adapters.easyeda.source import Design, EasyEda
from boardtrace.api.app import create_app
from boardtrace.config import Settings
from test_local_service import Scenario, TOKEN, VERSION, uid


NATIVE = json.dumps({"version": "2.0.0", "components": {"fixture": {
    "props": {"Designator": "U1", "Manufacturer Part": "SYNTHETIC"},
    "pinInfoMap": {"p1": {"name": "IN", "number": "1", "net": "SIG", "props": {}}},
}}}).encode()


class EdaWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.manifest = self.root / "approved.json"
        self.authorization = uid()
        self.manifest.write_text(json.dumps({self.authorization: {
            "kind": "user_export", "label": "Synthetic", "netlist": "fixture.json",
        }}), encoding="utf-8")
        (self.root / "fixture.json").write_bytes(NATIVE)
        settings = Settings(self.root / "state.sqlite3", TOKEN, eda_sources=self.manifest)
        client = self.enterContext(TestClient(create_app(settings), base_url=settings.origin))
        self.flow = Scenario(client, settings.origin)
        self.flow.create("real")

    def import_body(self, **values):
        arguments = dict(source="authorized_copy", authorization_id=self.authorization,
                         artifact_id=None, confirmed_board_revision="synthetic rev")
        arguments.update(values)
        return self.flow.mutation(**arguments)

    def test_real_netlist_query_graph_and_revision_change(self):
        f = self.flow
        upload = f.upload(NATIVE, filename="native.json").json()
        body = self.import_body(source="uploaded_export", authorization_id=None, artifact_id=upload["artifact_id"])
        path = f.path + "/project/import"
        first = f.okay("POST", path, json=body)
        self.assertEqual(first, f.okay("POST", path, json=body))
        circuit = f.okay("GET", f.path + "/circuit")
        self.assertEqual(circuit["source"], "user_export")
        self.assertEqual(circuit["data_mode"], "real")
        self.assertEqual(circuit["completeness"], "partial")
        proof = circuit["provenance"][0]["artifact_id"]
        self.assertEqual(f.call("GET", f.path + f"/artifacts/{proof}?content=1", 200, user=True).content, NATIVE)
        selectors = {"snapshot_id": circuit["snapshot_id"], "refdes": "U1", "pin_number": "1"}
        point = f.okay("GET", f.path + "/eda/locations", user=True, params=selectors)
        self.assertEqual(point["locations"][0]["mapping_status"], "unknown")
        self.assertEqual(point["visuals"], [])
        graph_request = dict(VERSION, snapshot_id=circuit["snapshot_id"], project_revision=circuit["project_revision"],
                             query="neighborhood", focus="SIG")
        graph_path = f.path + "/graph/analyze"
        self.assertEqual(len(f.okay("POST", graph_path, json=graph_request)["edges"]), 2)
        path_to_device = f.okay("POST", graph_path, json=dict(graph_request, focus="ABSENT"), status=404)
        self.assertEqual(path_to_device["code"], "NOT_FOUND")
        changed = f.okay("POST", path, json=self.import_body(confirmed_board_revision="next synthetic rev"))
        self.assertNotEqual(changed["project"]["project_revision"], circuit["project_revision"])
        f.error("POST", graph_path, 409, "STALE_PROJECT", json=graph_request)
        self.assertEqual(f.okay("GET", f.path + "/circuit", params={"snapshot_id": circuit["snapshot_id"]}), circuit)

    def test_authorized_capture_keeps_source_revision_and_checks_binding(self):
        f = self.flow
        f.error("POST", f.path + "/project/import", 404, "NOT_FOUND", json=self.import_body(authorization_id=uid()))
        fake = Design("eda_cli", "Synthetic", netlist=NATIVE, editor="4.1.148", cli="4.1.148.test", board="fixture-board",
                      project="fixture-project")
        with patch.object(EasyEda, "read", return_value=fake) as read:
            first = f.okay("POST", f.path + "/project/import", json=self.import_body())
            captures = f.path + "/eda/capture"
            other = f.mutation(authorization_id=uid(), capabilities=["pcb"])
            f.error("POST", captures, 404, "NOT_FOUND", json=other)
            self.assertEqual(read.call_count, 1)
            body = f.mutation(authorization_id=self.authorization, capabilities=["netlist"])
            snapshot = f.okay("POST", captures, json=body)
            self.assertEqual(snapshot, f.okay("POST", captures, json=body))
            self.assertEqual(snapshot["snapshot_id"], first["project"]["snapshot_id"])
            self.assertEqual(f.view()["session_revision"], first["session_revision"])
            self.assertEqual(read.call_count, 2)
            read.return_value = replace(fake, board="other-board")
            changed_board = f.mutation(authorization_id=self.authorization, capabilities=["netlist"])
            f.error("POST", captures, 422, "EDA_PARTIAL_DATA", json=changed_board)
            self.assertEqual(f.view()["session_revision"], first["session_revision"])
