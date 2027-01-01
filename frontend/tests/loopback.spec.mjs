import { expect, test } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { agent, analysis, claim, claimAction, fillIntake, HEADERS, intake, uid, V } from "./helpers.mjs";

test("production Vue uses T02 REST and SSE for drafts, wait handoff and consultation", async ({ page, request }) => {
  const failures = [];
  page.on("pageerror", (error) => failures.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error" && message.text().includes("Content Security Policy")) failures.push(message.text());
  });
  const call = agent(request);
  const { path, plan, session } = await intake(call, page);
  await fillIntake(page);
  await page.getByRole("button", { name: "保存草稿" }).click();
  await expect(page.getByText("草稿已保存", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("症状")).toHaveValue("模拟无输出 · 仅软件联调");
  await expect(page.getByRole("radio", { name: "否", exact: true })).toBeChecked();

  const uploadResult = page.waitForResponse((response) => response.url().endsWith("/attachments") && response.status() === 201);
  await page.getByLabel("上传照片").setInputFiles({
    name: "synthetic-pin.png", mimeType: "image/png",
    buffer: Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+9hXcAAAAASUVORK5CYII=", "base64"),
  });
  const upload = await (await uploadResult).json();
  await expect(page.getByText("附件已上传并关联任务草稿。")).toBeVisible();
  await expect(page.getByRole("img", { name: "已授权的用户图片" })).toBeVisible();

  const waiting = call("POST", path + "/wait", {
    ...V, wait_id: uid(), owner_instance: uid(), desired_wait_sec: 18, host_timeout_sec: null, host_timeout_source: "unknown",
  });
  await expect(page.getByText("正在等待反馈", { exact: true })).toBeVisible();
  await expect(page.getByLabel("服务等待剩余时间")).toBeVisible();
  await page.getByRole("button", { name: "提交本阶段" }).click();
  const { outcome, grant } = await waiting;
  expect(outcome).toBe("event");
  expect(grant.evidence.submitted.event_type).toBe("intake_submission");
  expect(grant.evidence.submitted.results[0].values.first_power).toBe(false);
  expect(grant.evidence.submitted.results[0].attachment_ids).toContain(upload.artifact_id);
  await expect(page.getByText("反馈已持久保存")).toBeVisible();
  await expect(page.getByRole("button", { name: "复制恢复指令" })).toBeVisible();
  await expect(page.getByText("已领取，等待分析确认")).toBeVisible();
  await expect(page.getByText("AI 已接收，分析中")).toHaveCount(0);
  await call("POST", path + "/analysis/begin", claimAction(grant.claim));
  await expect(page.getByText("AI 已接收，分析中")).toBeVisible();
  const extra = {
    ...structuredClone(plan.tasks[0]), task_id: uid(), title: "模拟工况备注", required: false,
    input_fields: [{ field_id: "load", label: "模拟负载", type: "number", required: false }],
  };
  const replacement = {
    ...plan, stage_id: uid(), plan_version: 2, phase: "DESIGN_REVIEW", title: "模拟设计核查",
    tasks: [...plan.tasks, extra],
  };
  await call("POST", path + "/analysis/commit", analysis(grant, { proposed_phase: "DESIGN_REVIEW", next_plan: replacement }));
  await expect(page.getByRole("heading", { name: "模拟设计核查", exact: true })).toBeVisible();
  await expect(page.getByText("不变任务的旧填写", { exact: false })).toBeVisible();
  await expect(page.getByLabel("症状")).toHaveValue("模拟无输出 · 仅软件联调");
  await page.getByRole("button", { name: /模拟工况备注/ }).click();
  await page.getByLabel("模拟负载").fill("-0.25");
  await page.getByRole("button", { name: "发起咨询" }).click();
  await page.getByLabel("想咨询的问题").fill("如何复核这条模拟记录？");
  const response = page.waitForResponse((item) => item.url().endsWith("/events") && item.status() === 201);
  await page.getByRole("button", { name: "发送咨询" }).click();
  const receipt = await (await response).json();
  const consultation = await claim(call, path, receipt.event_id);
  expect(consultation.evidence.submitted.event_type).toBe("interim_consultation");
  expect(consultation.evidence.submitted.question).toBe("如何复核这条模拟记录？");
  expect(consultation.evidence.submitted.results.find((item) => item.task_id === extra.task_id).values.load).toBe(-0.25);
  await call("POST", path + "/analysis/begin", claimAction(consultation.claim));
  await call("POST", path + "/analysis/commit", analysis(consultation, { proposed_phase: "DESIGN_REVIEW", outcome: "advice_only" }));
  await expect(page.getByRole("heading", { name: "模拟设计核查", exact: true })).toBeVisible();
  await expect(page.getByText("分析结果已保存")).toBeVisible();
  await page.getByRole("button", { name: "历史记录" }).click();
  await expect(page.getByText("阶段咨询", { exact: false }).first()).toBeVisible();
  expect((await call("GET", path)).session_id).toBe(session.session_id);
  expect(failures).toEqual([]);
});

test("a lost response retries the original feedback and an authorized report downloads", async ({ page, request }) => {
  const call = agent(request);
  const { path } = await intake(call, page);
  await fillIntake(page);

  let saved;
  const eventsUrl = "**/api/v1" + path + "/events";
  const submissions = [];
  await page.route(eventsUrl, async (route) => {
    submissions.push(route.request().postDataJSON().submission_id);
    const response = await route.fetch();
    if (!saved) {
      saved = await response.json();
      await route.abort("connectionreset");
    } else {
      expect(response.status()).toBe(200);
      await route.fulfill({ response });
    }
  });
  await page.getByRole("button", { name: "提交本阶段" }).click();
  await expect(page.getByRole("button", { name: "重试原提交" })).toBeEnabled();
  await page.reload();
  await page.getByRole("button", { name: "重试原提交" }).click();
  await expect(page.getByText("反馈已持久保存")).toBeVisible();
  await expect(page.getByText("反馈已保存，待恢复")).toBeVisible();
  expect(submissions).toEqual([saved.submission_id, saved.submission_id]);
  const queued = await call("GET", path + "/pending");
  expect(queued.items.map((item) => item.event_id)).toEqual([saved.event_id]);

  const grant = await claim(call, path, saved.event_id);
  await call("POST", path + "/analysis/begin", claimAction(grant.claim));
  await page.getByLabel("复核说明").fill("合成结果不足，确认未解决结束。");
  await page.getByRole("button", { name: "确认并记录" }).click();
  await expect(page.getByText("结束确认已保存。等待 Codex 提交分析结果。")).toBeVisible();
  const commit = await call("POST", path + "/analysis/commit", analysis(grant, {
    outcome: "unresolved", proposed_phase: "DONE", finish_reason: "UNRESOLVED",
  }));
  const report = await call("POST", path + "/reports", { ...V, request_id: uid(), session_revision: commit.session_revision }, 201);
  await page.getByRole("button", { name: "报告", exact: true }).click();
  await expect(page.getByText("未解决结束", { exact: true })).toBeVisible();
  await expect(page.getByText(`报告修订 ${commit.session_revision}`, { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "预览报告" }).click();
  await expect(page.getByLabel("诊断报告预览")).toContainText("合成结果不足，确认未解决结束。");
  const shareDownload = page.waitForEvent("download");
  await page.getByRole("button", { name: "下载脱敏 JSON" }).click();
  const shareText = await readFile(await (await shareDownload).path(), "utf8");
  expect(JSON.parse(shareText)).toMatchObject({ finish_reason: "UNRESOLVED", reported_revision: commit.session_revision });
  expect(shareText).not.toContain("合成结果不足");
  expect(shareText).not.toContain(report.session_id);
  await page.getByText("使用历史报告回执", { exact: true }).click();
  await page.getByLabel("报告回执").fill(JSON.stringify(report));
  await page.getByRole("button", { name: "验证报告回执" }).click();
  const downloadJson = page.waitForEvent("download");
  await page.getByRole("button", { name: "下载 JSON" }).click();
  const json = await downloadJson;
  const content = JSON.parse(await readFile(await json.path(), "utf8"));
  expect(content.finish_reason).toBe("UNRESOLVED");
  expect(content.data_mode).toBe("mock");
  const downloadMarkdown = page.waitForEvent("download");
  await page.getByRole("button", { name: "下载 Markdown" }).click();
  const markdown = await downloadMarkdown;
  expect(await readFile(await markdown.path(), "utf8")).toContain("# BoardTrace 诊断报告");
});

test("draft conflicts require an explicit choice and safety stop preempts an active claim", async ({ page, request }) => {
  const call = agent(request);
  const { path } = await intake(call, page);
  await fillIntake(page);
  await page.getByRole("button", { name: "保存草稿" }).click();
  await expect(page.getByText("草稿已保存", { exact: true })).toBeVisible();
  await page.getByLabel("症状").fill("本机编辑");
  const browser = page.context().request;
  const response = await browser.get("/api/v1" + path + "/browser-context", { headers: HEADERS });
  const session = await response.json();
  const origin = new URL(page.url()).origin;
  const draft = await (await browser.get("/api/v1" + path + "/drafts", { headers: HEADERS })).json();
  draft.results[0].values.symptom = "其他浏览器的草稿";
  const remote = await browser.patch("/api/v1" + path + "/drafts", {
    headers: { ...HEADERS, Origin: origin, "X-BoardTrace-CSRF": session.csrf_token }, data: draft,
  });
  expect(remote.status()).toBe(200);
  await page.getByRole("button", { name: "保存草稿" }).click();
  await expect(page.getByText("草稿修订冲突", { exact: true })).toBeVisible();
  await expect(page.getByLabel("症状")).toHaveValue("本机编辑");
  await page.getByRole("button", { name: "保留本机编辑" }).click();
  const responseEvent = page.waitForResponse((event) => event.url().endsWith("/events") && event.status() === 201);
  await page.getByRole("button", { name: "提交本阶段" }).click();
  const receipt = await (await responseEvent).json();
  const grant = await claim(call, path, receipt.event_id);
  await call("POST", path + "/analysis/begin", claimAction(grant.claim));
  await expect(page.getByText("AI 已接收，分析中")).toBeVisible();
  await page.getByRole("button", { name: "安全停止", exact: true }).click();
  await page.getByLabel("停止原因").fill("合成安全停止演练。");
  await page.getByRole("button", { name: "确认安全停止" }).click();
  await expect(page.getByText("已安全停止", { exact: true })).toBeVisible();
  await expect(page.getByRole("dialog", { name: "提交安全停止" })).toBeHidden();
  const stale = await call("POST", path + "/analysis/commit", analysis(grant), 412);
  expect(stale.code).toBe("SAFETY_BLOCKED");
  await page.getByLabel("复核说明").fill("合成复核完成。");
  await expect(page.getByRole("button", { name: "确认并记录" })).toBeEnabled();
  await page.getByRole("button", { name: "确认并记录" }).click();
  await expect(page.getByText("安全复核已保存。", { exact: false })).toBeVisible();
});
