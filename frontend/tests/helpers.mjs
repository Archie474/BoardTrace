import { expect } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { randomUUID } from "node:crypto";

export const V = { schema_version: "1.0" };
export const HEADERS = { "X-BoardTrace-Schema-Version": "1.0" };
export const uid = randomUUID;
export const fixture = async (name) => JSON.parse(await readFile(
  new URL(`../../contracts/fixtures/valid/${name}.json`, import.meta.url), "utf8",
));

export function agent(request) {
  const headers = { ...HEADERS, Authorization: "Bearer " + process.env.BOARDTRACE_UI_TEST_TOKEN };
  return async (method, path, data, status = 200) => {
    const response = await request.fetch("/api/v1" + path, { method, data, headers });
    expect(response.status(), await response.text()).toBe(status);
    return response.json();
  };
}

export async function openSession(page, session, ticket) {
  await page.goto("/");
  await page.getByLabel("会话 ID").fill(session);
  await page.getByLabel("一次性授权票据").fill(ticket);
  await page.getByRole("button", { name: "打开工作台" }).click();
  await expect(page).toHaveURL(new RegExp("/workspace/" + session));
}

export async function intake(call, page) {
  const { session } = await call("POST", "/sessions", { ...V, request_id: uid(), user_request: "Synthetic T03 intake", data_mode: "mock" }, 201);
  const path = "/sessions/" + session.session_id;
  const plan = { ...await fixture("plan-intake"), session_id: session.session_id };
  await call("POST", path + "/plans", { ...V, request_id: uid(), expected_session_revision: session.session_revision, plan }, 201);
  const { ticket } = await call("POST", path + "/browser-access", undefined, 201);
  await openSession(page, session.session_id, ticket);
  await expect(page.getByRole("heading", { name: plan.title, exact: true })).toBeVisible();
  await expect(page.getByText("已连接", { exact: true })).toBeVisible();
  return { session, path, plan };
}

export async function fillIntake(page) {
  await page.getByLabel("症状").fill("模拟无输出 · 仅软件联调");
  await page.getByRole("checkbox", { name: "multimeter" }).check();
  await page.getByRole("radio", { name: "否", exact: true }).check();
}

export function claimAction(claim) {
  return {
    ...V, request_id: uid(), event_id: claim.event_id, claim_id: claim.claim_id, owner_instance: claim.owner_instance,
    expected_lease_revision: claim.lease_revision,
  };
}

export async function claim(call, path, event) {
  return call("POST", path + "/claims", { ...V, request_id: uid(), owner_instance: uid(), event_id: event }, 201);
}

export function analysis(grant, overrides = {}) {
  const { claim, evidence } = grant;
  return {
    ...V, session_id: claim.session_id, event_id: claim.event_id, claim_id: claim.claim_id, owner_instance: claim.owner_instance,
    analysis_id: uid(), based_on_plan_version: evidence.submitted.plan_version, based_on_project_revision: evidence.submitted.project_revision,
    data_mode: "mock", outcome: "continue", candidate_updates: [], advice: "模拟分析建议 · 核对记录后继续。",
    proposed_phase: "INTAKE", next_plan: null, report_updates: [], safety_flags: [], ...overrides,
  };
}
