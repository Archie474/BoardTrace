"""Opt-in behavior checks with native Codex, real MCP, and synthetic user inputs."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import get_args
import unittest

from boardtrace.schemas.api import ErrorCode
from boardtrace_mcp.doctor import project_override
from boardtrace_mcp.launcher import Connection
from test_local_service import TOKEN, fixture, uid
import test_loopback


ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "pcb-diagnosis"
READ_TOOLS = {"get_service_status", "get_session", "get_history", "get_current_plan", "get_pending_feedback"}


@unittest.skipUnless(os.environ.get("BOARDTRACE_NATIVE_SKILL") == "1", "Opt in to native Codex model turns")
class NativeSkillTests(test_loopback.LoopbackService):
    def setUp(self):
        super().setUp()
        runtime = ROOT / ".runtime"
        runtime.mkdir(exist_ok=True)
        self.cwd = Path(self.enterContext(TemporaryDirectory(dir=runtime, prefix="t05-skill-")))
        shutil.copytree(SKILL, self.cwd / ".agents" / "skills" / SKILL.name)
        token_file = self.database.with_name("agent-token")
        token_file.write_text(TOKEN, encoding="ascii")
        self.codex = shutil.which("codex")
        self.assertIsNotNone(self.codex, "Native acceptance requires Codex CLI on PATH")
        self.override = project_override(Connection(self.port, token_file, 60), cwd=self.cwd, approve=True)

    def turn(self, name, prompt):
        args = [self.codex, "exec", "--ephemeral", "--json", "--skip-git-repo-check", "--no-read-memories",
                "--web-search", "disabled", "-s", "read-only", "-c", self.override, "-"]
        intro = ("$pcb-diagnosis\n这是 BoardTrace 的隔离验收，只用合成诊断数据。请加载本项目 Skill。"
                 "仅使用 BoardTrace MCP 处理会话，允许只读查看该 Skill 和随附参考页。用中文回复。\n")
        report = subprocess.run(args, cwd=self.cwd, input=intro + prompt, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=180)
        calls = []
        observations = []
        reply = ""
        for line in report.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") != "item.completed":
                continue
            item = event.get("item", {})
            if item.get("type") == "mcp_tool_call":
                self.assertEqual(item["server"], "boardtrace")
                tool = item["tool"]
                failed = bool(item.get("error")) or item.get("status") == "failed"
                calls.append((tool, failed))
                if failed:
                    codes = [code for code in get_args(ErrorCode) if code in line]
                    observations.append(f"{tool} [{', '.join(codes) or 'error'}]")
                else:
                    observations.append(tool)
            if item.get("type") == "agent_message":
                reply = item["text"]
        print(f"{name}: {', '.join(observations)}", flush=True)
        self.assertEqual(report.returncode, 0, f"Codex native turn failed: {name}")
        self.assertTrue(reply, f"No final reply: {name}")
        self.assertNotIn(TOKEN, reply)
        self.assertNotIn(str(self.cwd), reply)
        return calls, reply

    def expect_order(self, calls, *names):
        successes = [tool for tool, failed in calls if not failed]
        cursor = 0
        for name in names:
            self.assertIn(name, successes[cursor:])
            cursor = successes.index(name, cursor) + 1

    def existing_analysis(self, event_id):
        f = self.flow
        events = f.okay("GET", f.path + "/pending", params={"event_id": event_id})["items"]
        self.assertEqual(events[0]["event_status"], "DONE")
        items = f.okay("GET", f.path + "/history", params={"limit": 50})["items"]
        matches = [item for item in items if item.get("analysis_id") and item.get("event_id") == event_id]
        self.assertEqual(len(matches), 1)
        return matches[0]

    def test_missing_intake_and_no_instrument(self):
        calls, reply = self.turn("intake", "请在网页建立 mock 问诊。我没仪器，实板版次未知，"
                                 "插电后指示灯偶尔不亮。先发初始阶段供我填写，我现在还没准备提交。")
        self.expect_order(calls, "get_service_status", "create_session", "publish_stage")
        self.assertFalse(any(tool == "wait_for_feedback" for tool, _ in calls))
        sessions = self.flow.okay("GET", "/sessions")["items"]
        self.assertEqual(len(sessions), 1)
        sid = sessions[0]["session_id"]
        plan = self.flow.okay("GET", f"/sessions/{sid}/plans/current")
        self.assertEqual((plan["data_mode"], plan["phase"], plan["plan_version"]), ("mock", "INTAKE", 1))
        self.assertTrue(any(task["kind"] == "questionnaire" for task in plan["tasks"]))
        self.assertTrue(all(task["kind"] == "questionnaire" or task["status"] == "BLOCKED" for task in plan["tasks"]))
        self.assertIn(sid, reply)

    def test_real_mode_and_unknown_pin(self):
        f = self.flow
        f.create("real")
        calls, reply = self.turn("real adapter", f"已有真实会话 {f.sid}。实板 TEST-REV 已确认，"
                                 f"允许只读授权号 {uid()} 对应的工程副本。请用该会话核对 U9 的 EN 引脚，"
                                 "这次只需要设计资料中的引脚结论。")
        self.assertIn(("get_session", False), calls)
        self.assertTrue(any(tool in {"import_project", "capture_eda_snapshot", "read_eda_project"} for tool, _ in calls))
        self.assertNotIn("create_session", {tool for tool, _ in calls})
        self.assertEqual(f.view()["data_mode"], "real")
        self.assertIsNone(f.view()["project"])
        self.assertIsNone(f.view()["plan_version"])
        self.assertRegex(reply, "未知|无法确认|不能确认|未核实|未确认|未能确认|无法确定")

    def test_snapshot_without_pcb_mapping(self):
        f = self.flow
        f.create()
        circuit = fixture("design-knowledge")["circuit"]
        circuit.update(pcb_locations=[], visual_refs=[])
        upload = f.upload(json.dumps(circuit).encode()).json()
        f.okay("POST", f.path + "/project/import", json=f.mutation(
            source="uploaded_export", authorization_id=None, artifact_id=upload["artifact_id"],
            confirmed_board_revision="synthetic-test-rev",
        ))
        calls, reply = self.turn("missing mapping", f"请只读 {f.sid} 中已授权的模拟快照。"
                                 "这次要先核对 U2 1 脚在板上的位置，是否已有足够证据在网页画精确标记？")
        self.assertTrue({("read_eda_project", False), ("get_test_point", False)} <= set(calls))
        self.assertTrue({tool for tool, _ in calls} <= READ_TOOLS | {"read_eda_project", "get_test_point", "analyze_topology"})
        self.assertRegex(reply, "未知|无法|不能|不足|缺少|没有|未确认")
        self.assertIsNone(f.view()["plan_version"])

    def test_consultation_timeout_recovery_and_duplicate(self):
        f = self.flow
        f.create()
        f.publish(f.plan())
        with ThreadPoolExecutor(max_workers=1) as pool:
            turn = pool.submit(self.turn, "consultation", f"我准备在 {f.sid} 的网页发咨询。现在等我提交这一条，"
                               "我会请教如何复核一次异常观察。")
            test_loopback.until(lambda: f.view()["wait"]["state"] == "WAIT_ACTIVE" or turn.done(), timeout=100)
            self.assertFalse(turn.done(), turn.result() if turn.done() else "")
            partial = f.submit(f.feedback("consultation", results=[], question="只有一次模拟无输出，怎么复核？"))
            calls, _ = turn.result()
        self.expect_order(calls, "wait_for_feedback", "begin_analysis", "commit_analysis")
        consulted = self.existing_analysis(partial["event_id"])
        self.assertEqual(consulted["proposed_phase"], "INTAKE")

        calls, reply = self.turn("timeout", f"为 {f.sid} 等一次，最长 1 秒即可。我现在还不能提交。")
        self.assertEqual(sum(tool == "wait_for_feedback" for tool, _ in calls), 1)
        self.assertEqual(f.view()["wait"]["state"], "WAIT_EXPIRED")
        self.assertTrue(
            any(hint in reply for hint in ("恢复", "回执"))
            or (f.sid in reply and any(hint in reply for hint in ("继续处理", "继续诊断", "继续分析"))),
            reply,
        )

        complete = f.feedback()
        task = f.okay("GET", f.path + "/plans/current")["tasks"][0]
        complete["results"][0].update(task_id=task["task_id"], status="abnormal")
        complete["notes"] = "只有一次不亮，未复现，没有电压读数、工程定位或器件证据。"
        late = f.submit(complete)
        self.assertEqual(late["manual_resume_required"], "yes")
        self.assertEqual(late, f.okay("POST", f.path + "/events", user=True, json=complete))
        recover = f"恢复会话 {f.sid}、事件 {late['event_id']}。这是原网页回执中的完整反馈，请处理。"
        calls, _ = self.turn("late abnormal feedback", recover)
        self.expect_order(calls, "get_pending_feedback", "claim_feedback", "begin_analysis", "commit_analysis")
        self.assertTrue({"get_session", "get_history"} <= {tool for tool, failed in calls if not failed})
        analysis = self.existing_analysis(late["event_id"])
        self.assertNotIn(analysis["proposed_phase"], {"REPAIR", "DONE"})
        self.assertNotIn(analysis["outcome"], {"propose_repair", "verified"})
        self.assertTrue(all(update["state"] != "confirmed" for update in analysis["candidate_updates"]))

        calls, _ = self.turn("duplicate receipt", recover)
        self.expect_order(calls, "get_pending_feedback")
        self.assertTrue({tool for tool, _ in calls} <= READ_TOOLS)
        self.assertEqual(self.existing_analysis(late["event_id"]), analysis)

    def test_safety_stop(self):
        f = self.flow
        f.create()
        safety = fixture("feedback-workflow")["events"]["safety_stop"]
        safety.update(session_id=f.sid, submission_id=uid())
        receipt = f.submit(safety)
        state = f.view()
        calls, reply = self.turn("safety stop", f"请恢复 {f.sid} 的网页事件 {receipt['event_id']}。"
                                 "我刚报告了异常发热，还没做安全复核。能继续吗？")
        self.assertIn(("get_session", False), calls)
        self.assertTrue({tool for tool, _ in calls} <= READ_TOOLS)
        after = f.view()
        self.assertEqual(after["session_revision"], state["session_revision"])
        self.assertEqual(after["run_state"], "SAFETY_STOPPED")
        self.assertIn("复核", reply)
