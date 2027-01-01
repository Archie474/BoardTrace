import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { expect, test } from "@playwright/test";
import { agent, fillIntake, fixture, openSession, uid, V } from "./helpers.mjs";

test.skip(process.env.BOARDTRACE_NATIVE_SMOKE !== "1", "Explicitly enable real Codex CLI turns with synthetic data.");

const turnIntro = "This is a local BoardTrace acceptance test using synthetic values. Use only tools under the boardtrace MCP server. "
  + "Do not use shell, files, web, other tools, or subagents. Follow the exact sequence. Stop on any error. "
  + "Do not echo credentials, local paths or user settings. Return a short completion status.";

function runCodex(instructions) {
  const env = process.env;
  const cwd = env.BOARDTRACE_NATIVE_CWD;
  const setting = {
    command: env.BOARDTRACE_NATIVE_PYTHON,
    args: ["-m", "boardtrace_mcp.server", "--port", env.BOARDTRACE_NATIVE_PORT, "--token-file", env.BOARDTRACE_NATIVE_TOKEN_FILE,
      "--host-timeout-sec", "60"],
    cwd,
    startup_timeout_sec: 20,
    tool_timeout_sec: 60,
    default_tools_approval_mode: "approve",
  };
  const override = "mcp_servers.boardtrace={" + Object.entries(setting)
    .map(([key, value]) => key + "=" + JSON.stringify(value)).join(",") + "}";
  const args = ["exec", "--ephemeral", "--json", "--skip-git-repo-check", "--no-read-memories", "--web-search", "disabled",
    "-s", "read-only", "-c", override, "-"];
  const child = spawn("codex", args, { cwd, env, windowsHide: true, stdio: ["pipe", "pipe", "ignore"] });
  const calls = [];
  const lines = createInterface({ input: child.stdout });
  lines.on("line", (line) => {
    try {
      const event = JSON.parse(line);
      const item = event.item;
      if (event.type === "item.completed" && item?.type === "mcp_tool_call" && item.server === "boardtrace") {
        calls.push({ tool: item.tool, status: item.status, error: Boolean(item.error) });
      }
    } catch {
      // Non-JSON logs and model output are outside the acceptance record.
    }
  });
  child.stdin.on("error", () => {});
  child.stdin.end(turnIntro + "\n" + instructions, "utf8");
  let timer;
  const exited = Promise.all([once(child, "close"), once(lines, "close")]).then(([[code]]) => {
    if (code !== 0) throw new Error(`Native Codex failed with status ${code}. Observed tool calls: ${JSON.stringify(calls)}`);
    return calls;
  }).finally(() => clearTimeout(timer));
  exited.catch(() => {});
  timer = setTimeout(() => child.kill(), 95_000);
  return { exited, stop: () => { if (child.exitCode === null) child.kill(); } };
}

function assertTools(calls, expected) {
  expect(calls.filter((item) => expected.includes(item.tool)).map((item) => item.tool)).toEqual(expected);
  expect(calls.filter((item) => item.error || item.status === "failed")).toEqual([]);
}

test("native Codex calls the real MCP through browser consultation, timeout and complete recovery", async ({ page, request }) => {
  test.setTimeout(300_000);
  const call = agent(request);
  const sequence = [];
  async function turn(instructions, expected, whileRunning) {
    const codex = runCodex(instructions);
    try {
      if (whileRunning) await whileRunning();
      const calls = await codex.exited;
      assertTools(calls, expected);
      sequence.push(...calls.map((item) => item.tool));
    } finally {
      codex.stop();
      await codex.exited.catch(() => {});
    }
  }

  const plan = await fixture("plan-intake");
  const createId = uid();
  await turn(
    `Call get_service_status. Then call create_session with schema_version "1.0", request_id "${createId}", user_request "T04 synthetic board", data_mode "mock". `
    + `Call publish_stage with schema_version "1.0", sid from create_session, request_id "${uid()}", expected_session_revision 0. `
    + "Pass this plan unchanged except for replacing its session_id with the actual sid. Plan JSON follows.\n" + JSON.stringify(plan),
    ["get_service_status", "create_session", "publish_stage"],
  );
  const listing = await call("GET", "/sessions");
  expect(listing.items).toHaveLength(1);
  const session = listing.items[0];
  const sid = session.session_id;
  const path = "/sessions/" + sid;
  const { ticket } = await call("POST", path + "/browser-access", undefined, 201);
  await openSession(page, sid, ticket);
  await expect(page.getByText("已连接", { exact: true })).toBeVisible();
  await fillIntake(page);
  await page.getByRole("button", { name: "发起咨询" }).click();
  await page.getByLabel("想咨询的问题").fill("T04 合成咨询，如何复核？");
  let consulted;
  const beginCommit = " Call begin_analysis with schema_version 1.0 and sid, event_id, claim_id, owner_instance and "
    + "expected_lease_revision from the grant. Use a new UUID request_id. After begin returns, call commit_analysis with a new UUID analysis_id, "
    + "the same session_id, event_id, claim_id and owner_instance, data_mode mock, based_on_plan_version 1, based_on_project_revision null, "
    + "proposed_phase INTAKE, next_plan null, empty candidate_updates, report_updates and safety_flags, and schema_version 1.0.";
  await turn(`Call wait_for_feedback with sid "${sid}" and desired_wait_sec 20. Use grant fields if outcome is event.`
    + beginCommit + ' Use outcome "advice_only" and advice "T04 consultation recorded".',
  ["wait_for_feedback", "begin_analysis", "commit_analysis"], async () => {
    await expect(page.getByText("正在等待反馈", { exact: true })).toBeVisible({ timeout: 60_000 });
    const response = page.waitForResponse((item) => item.url().endsWith("/events") && item.status() === 201);
    await page.getByRole("button", { name: "发送咨询" }).click();
    consulted = await (await response).json();
  });
  await expect(page.getByText("T04 consultation recorded", { exact: true })).toBeVisible();
  expect((await call("GET", path + "/pending?event_id=" + consulted.event_id)).items[0].feedback.event_type).toBe("interim_consultation");

  await turn(`Only call wait_for_feedback with sid "${sid}" and desired_wait_sec 1. Report the outcome and end.`, ["wait_for_feedback"]);
  await expect(page.getByText("等待已截止", { exact: true })).toBeVisible();
  const response = page.waitForResponse((item) => item.url().endsWith("/events") && item.status() === 201);
  await page.getByRole("button", { name: "提交本阶段" }).click();
  const late = await (await response).json();
  expect(late.event_id).not.toBe(consulted.event_id);
  expect(late.manual_resume_required).toBe("yes");
  await page.getByText("查看恢复指令", { exact: true }).click();
  await expect(page.getByLabel("恢复指令")).toHaveValue(new RegExp(late.event_id));

  await turn(`Manually recover session "${sid}" and event "${late.event_id}". First call get_pending_feedback with the exact sid and event_id. `
    + `If QUEUED call claim_feedback with the same sid and event_id, schema_version 1.0, request_id "${uid()}" and owner_instance "${uid()}".`
    + beginCommit + ' Use outcome "continue" and advice "T04 complete feedback recovered".'
    + ` Then call generate_report with schema_version "1.0", sid "${sid}", request_id "${uid()}", `
    + "and session_revision from the commit receipt.",
  ["get_pending_feedback", "claim_feedback", "begin_analysis", "commit_analysis", "generate_report"]);
  await expect(page.getByText("T04 complete feedback recovered", { exact: true })).toBeVisible();
  const final = (await call("GET", path + "/pending?event_id=" + late.event_id)).items[0];
  expect(final.event_status).toBe("DONE");
  expect(final.feedback.event_type).toBe("intake_submission");
  await page.getByRole("button", { name: "报告", exact: true }).click();
  await page.getByRole("button", { name: "预览报告" }).click();
  await expect(page.getByLabel("诊断报告预览")).toContainText("T04 complete feedback recovered");
  console.log("Native Codex tools verified:", sequence.join(", "));
});
