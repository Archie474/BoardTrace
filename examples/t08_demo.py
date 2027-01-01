"""Exercise the installed BoardTrace service and stdio bridge with local data."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
from tempfile import mkdtemp
from uuid import uuid4

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
V = {"schema_version": "1.0"}
HEADERS = {"X-BoardTrace-Schema-Version": "1.0"}


def identifier():
    return str(uuid4())


def fixture(name):
    return json.loads((ROOT / "contracts" / "fixtures" / "valid" / f"{name}.json").read_bytes())


class Demo:
    def __init__(self, mcp, browser, mode):
        self.mcp = mcp
        self.browser = browser
        self.mode = mode
        self.project = None

    async def tool(self, name, **args):
        response = await self.mcp.call_tool(name, args)
        data = response.structuredContent
        if response.isError:
            raise RuntimeError(f"{name}: {data.get('code')} · {data.get('message')}")
        print(name, flush=True)
        return data

    async def request(self, method, path, **kwargs):
        response = await self.browser.request(method, "/api/v1" + path, **kwargs)
        response.raise_for_status()
        return response

    async def start(self, description):
        await self.tool("get_service_status")
        created = await self.tool("create_session", **V, request_id=identifier(), user_request=description, data_mode=self.mode)
        self.sid = created["session"]["session_id"]
        self.path = "/sessions/" + self.sid
        ticket = await self.tool("issue_workspace_ticket", sid=self.sid)
        exchange = await self.request("POST", "/browser/exchange", json=dict(V, ticket=ticket["ticket"]))
        self.browser.headers["X-BoardTrace-CSRF"] = exchange.json()["csrf_token"]

    async def mutation(self):
        view = await self.tool("get_session", sid=self.sid)
        return dict(V, sid=self.sid, request_id=identifier(), expected_session_revision=view["session_revision"])

    async def import_design(self, authorization, board_revision):
        if self.mode == "mock":
            circuit = fixture("design-knowledge")["circuit"]
            circuit["pins"][1]["net_id"] = "N2"
            circuit["nets"].append({"id": "N2", "name": "GND", "pin_ids": ["U2:2"]})
            uploaded = await self.request(
                "POST", self.path + "/attachments",
                files={"file": ("mock-snapshot.json", json.dumps(circuit), "application/json")},
                data={"meta": json.dumps(dict(V, request_id=identifier(), project_revision=None))},
            )
            source, artifact = "uploaded_export", uploaded.json()["artifact_id"]
        else:
            source, artifact = "authorized_copy", None
        result = await self.tool("import_project", **await self.mutation(), source=source,
                                 authorization_id=authorization, artifact_id=artifact, confirmed_board_revision=board_revision)
        self.project = result["project"]
        snapshot = self.project["snapshot_id"]
        for section in ("components", "pins", "nets"):
            page = await self.tool("read_eda_project", sid=self.sid, snapshot_id=snapshot, section=section, limit=3)
            print(f"  {section}={page['counts'][section]}")
        await self.tool("analyze_topology", **V, sid=self.sid, snapshot_id=snapshot,
                        project_revision=self.project["project_revision"], query="modules")
        await self.tool("lookup_knowledge", **V, query="mock" if self.mode == "mock" else "power",
                        tags=[], available_instruments=[], data_mode=self.mode)

    def plan(self, name, version, *, phase=None):
        plan = fixture("plan-" + name)
        plan.update(session_id=self.sid, plan_version=version, data_mode=self.mode,
                    project_revision=self.project["project_revision"] if self.project else None)
        if phase:
            plan.update(phase=phase, stage_id=identifier())
        for task in plan["tasks"]:
            task["visual_refs"] = []
            if task["test_point"]:
                task["test_point"].update(refdes="U2", net="IN+")
        if self.mode == "real":
            plan.update(title="核对真实设计资料", summary="已导入授权资料。PCB 位置、实板症状和测量条件待用户核对。")
            plan["tasks"][0]["instructions"] = ["填写已知现象、可用仪器和已确认工况，保留未知信息。"]
        return plan

    async def feedback(self, fixture_key, *, event_type=None, replay=False):
        draft = (await self.request("GET", self.path + "/drafts")).json()
        body = fixture("feedback-workflow")["events"][fixture_key]
        body.update({key: value for key, value in draft.items() if key != "results"})
        body["submission_id"] = identifier()
        if event_type:
            body["event_type"] = event_type
        receipt = (await self.request("POST", self.path + "/events", json=body)).json()
        if replay:
            duplicate = await self.request("POST", self.path + "/events", json=body)
            assert duplicate.status_code == 200 and duplicate.json() == receipt
            assert receipt["manual_resume_required"] == "yes"
            pending = await self.tool("get_pending_feedback", sid=self.sid, event_id=receipt["event_id"])
            assert pending["items"][0]["event_id"] == receipt["event_id"]
        grant = await self.tool("claim_feedback", **V, sid=self.sid, event_id=receipt["event_id"],
                                request_id=identifier(), owner_instance=identifier())
        claim = grant["claim"]
        await self.tool("begin_analysis", **V, sid=self.sid, request_id=identifier(), event_id=claim["event_id"],
                        claim_id=claim["claim_id"], owner_instance=claim["owner_instance"],
                        expected_lease_revision=claim["lease_revision"])
        return grant

    async def commit(self, grant, phase, outcome, advice, *, plan=None, updates=(), finish=None):
        claim, submitted = grant["claim"], grant["evidence"]["submitted"]
        await self.tool(
            "commit_analysis", **V, session_id=self.sid, analysis_id=identifier(), event_id=claim["event_id"],
            claim_id=claim["claim_id"], owner_instance=claim["owner_instance"], data_mode=self.mode,
            based_on_plan_version=submitted["plan_version"], based_on_project_revision=submitted["project_revision"],
            proposed_phase=phase, outcome=outcome, advice=advice, next_plan=plan, candidate_updates=list(updates),
            report_updates=[], safety_flags=[], finish_reason=finish,
        )

    async def mock(self):
        await self.start("T08 合成案例。模拟输入网络未达到夹具预期。")
        await self.import_design(None, "synthetic-v1")
        await self.tool("publish_stage", **await self.mutation(), plan=self.plan("intake", 1))
        intake = await self.feedback("intake")
        await self.commit(intake, "DESIGN_REVIEW", "continue", "先按合成拓扑核对设计边界。",
                          plan=self.plan("intake", 2, phase="DESIGN_REVIEW"))
        design = await self.feedback("intake", event_type="stage_submission")
        power = self.plan("power", 3)
        candidate = power["candidates"][0]
        candidate.update(label="模拟输入网络偏离预期", rule_ids=["MOCK-FIXTURE-001"])
        power["tasks"][0]["title"] = "观察模拟输入器件装配"
        power["tasks"][1]["title"] = "核对模拟输入网络读数"
        await self.commit(design, "PHYSICAL_TEST", "continue", "模拟设计资料只说明连接关系。", plan=power)
        consultation = await self.feedback("consultation")
        await self.commit(consultation, "PHYSICAL_TEST", "advice_only", "按工作台顺序完成装配核对，再提交模拟读数。")
        measurement = await self.feedback("power_stage")
        update = dict(candidate_id=candidate["candidate_id"], state="supported", priority=candidate["priority"],
                      supports=[measurement["evidence"]["evidence_snapshot_id"]], contradicts=[],
                      reason="合成夹具在所报工况的 0 V 支持读数偏离，故障位置仍未知。")
        await self.commit(measurement, "REPAIR", "propose_repair", "先核对模拟连接与装配记录，待原因明确后再改动。",
                          plan=self.plan("repair", 4), updates=[update])
        repair = await self.feedback("repair")
        verify = self.plan("verify", 5)
        verify["candidates"] = []
        await self.commit(repair, "VERIFY", "continue", "模拟修复提议未采用，复查后记录剩余未知项。", plan=verify)
        verification = await self.feedback("verification")
        view = await self.tool("get_session", sid=self.sid)
        await self.request("POST", self.path + "/reviews", json=dict(
            V, request_id=identifier(), expected_session_revision=view["session_revision"], kind="finish",
            confirmed=True, finish_reason="UNRESOLVED", reason="自动化合成复核，复测缺少电气证据。",
        ))
        await self.commit(verification, "DONE", "unresolved", "模拟复测只核对外观，输入网络原因待定位。", finish="UNRESOLVED")

    async def real(self, authorization, args):
        await self.start(args.description)
        await self.import_design(authorization, args.board_revision)
        await self.tool("publish_stage", **await self.mutation(), plan=self.plan("intake", 1))
        view = await self.tool("get_session", sid=self.sid)
        await self.tool("generate_report", **V, sid=self.sid, request_id=identifier(), session_revision=view["session_revision"])

    async def timeout(self):
        await self.start("T09 合成迟交和重复提交案例。")
        await self.tool("publish_stage", **await self.mutation(), plan=self.plan("intake", 1))
        result = await self.tool("wait_for_feedback", sid=self.sid, desired_wait_sec=0.25)
        assert result["outcome"] == "timeout"
        grant = await self.feedback("intake", replay=True)
        await self.commit(grant, "INTAKE", "continue", "同一模拟事件在超时后恢复并处理。")
        view = await self.tool("get_session", sid=self.sid)
        await self.tool("generate_report", **V, sid=self.sid, request_id=identifier(), session_revision=view["session_revision"])

    async def opamp(self, directory):
        query = await self.tool("lookup_knowledge_context", **V, query="noninverting", module="opamp_noninverting",
                                tags=["opamp"], available_instruments=[], data_mode="real", topology={"feedback": "negative"})
        assert query["rules"] and query["sources"]
        result = await self.tool(
            "calculate_circuit", **V, calculator_id="noninv_gain_with_reference", data_mode="mock",
            inputs={"vin": {"value": 1500, "unit": "mV"}, "vref": {"value": 1, "unit": "V"},
                    "rf": {"value": 10, "unit": "kohm"}, "rg": {"value": 10, "unit": "kohm"}},
        )
        assert result["values"]["vout"]["value"] == 2.0 and result["applicability"] == "unknown"
        (directory / "calculation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"mock: 2 V ideal result, applicability unknown · {directory}")

    async def save(self, directory):
        report = await self.tool("get_latest_report", sid=self.sid)
        for extension, key in (("md", "markdown"), ("json", "json")):
            response = await self.request("GET", self.path + f"/artifacts/{report[key + '_artifact_id']}?content=1")
            (directory / f"report.{extension}").write_bytes(response.content)
        response = await self.request("GET", self.path + f"/reports/{report['report_id']}/share?format=json")
        (directory / "share.json").write_bytes(response.content)
        print(f"{self.mode}: report revision {report['session_revision']} · {directory}")


async def run(args):
    runtime = ROOT / ".runtime"
    runtime.mkdir(exist_ok=True)
    directory = Path(mkdtemp(prefix=f"t08-{args.mode}-", dir=runtime))
    token_file = directory / "agent-token"
    token = secrets.token_urlsafe(32)
    token_file.write_text(token, encoding="ascii")
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    dist = ROOT / "dist" if (ROOT / "release.json").is_file() else ROOT / "frontend" / "dist"
    command = [sys.executable, "-m", "boardtrace", "--port", str(port), "--database", str(directory / "state.sqlite3"),
               "--dist", str(dist)]
    authorization = None
    if args.mode == "real":
        authorization = identifier()
        source = {"kind": "user_export", "label": "授权真实 EDA 导出", "netlist": "netlist.json"}
        shutil.copyfile(args.netlist, directory / source["netlist"])
        if args.bom:
            source["bom"] = "bom" + args.bom.suffix
            shutil.copyfile(args.bom, directory / source["bom"])
        manifest = directory / "sources.json"
        manifest.write_text(json.dumps({authorization: source}), encoding="utf-8")
        command.extend(["--eda-sources", str(manifest)])
    with (directory / "service.log").open("wb") as log:
        process = subprocess.Popen(command, env={**os.environ, "BOARDTRACE_AGENT_TOKEN": token}, stdout=log, stderr=log)
        try:
            async with httpx.AsyncClient(base_url=origin, headers={**HEADERS, "Origin": origin}, trust_env=False) as browser:
                for _ in range(100):
                    try:
                        if (await browser.get("/api/v1/health")).is_success:
                            break
                    except httpx.ConnectError:
                        pass
                    if process.poll() is not None:
                        break
                    await asyncio.sleep(0.1)
                else:
                    raise RuntimeError(f"Service did not start. See {directory / 'service.log'}")
                if process.poll() is not None:
                    raise RuntimeError(f"Service exited. See {directory / 'service.log'}")
                parameters = StdioServerParameters(command=sys.executable, args=[
                    "-m", "boardtrace_mcp.server", "--port", str(port), "--token-file", str(token_file),
                ])
                async with stdio_client(parameters) as streams, ClientSession(*streams) as mcp:
                    await mcp.initialize()
                    demo = Demo(mcp, browser, "real" if args.mode == "real" else "mock")
                    if args.mode == "mock":
                        await demo.mock()
                    elif args.mode == "real":
                        await demo.real(authorization, args)
                    elif args.mode == "timeout":
                        await demo.timeout()
                    else:
                        await demo.opamp(directory)
                        return
                    await demo.save(directory)
        finally:
            process.terminate()
            process.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("mock")
    modes.add_parser("timeout", help="Recover and deduplicate synthetic feedback after a real wait timeout.")
    modes.add_parser("opamp", help="Query the knowledge base and check a synthetic ideal op-amp calculation.")
    real = modes.add_parser("real", help="Use only EDA exports you authorize the local demo to copy and read.")
    real.add_argument("--netlist", required=True, type=Path)
    real.add_argument("--bom", type=Path)
    real.add_argument("--board-revision", default="未知", help="User-confirmed physical board revision, if known.")
    real.add_argument("--description", default="授权导出设计核对。实板状态待核实。")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
