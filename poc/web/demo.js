"use strict";

const form = document.querySelector("#feedback");
const state = document.querySelector("#state");
const clock = document.querySelector("#clock");
const instructions = document.querySelector("#instructions");
const published = document.querySelector("#published");
const receipt = document.querySelector("#receipt");
const events = document.querySelector("#events");
const labels = {
  WAIT_ACTIVE: "等待网页反馈",
  TIMED_OUT: "服务等待已超时",
  CANCELLED: "等待已取消",
  EVENT_AVAILABLE: "服务已找到排队事件",
  QUEUED: "已入队，等待分析回执",
  ANALYZING: "已收到开始分析回执",
  COMMITTED: "已收到完成回执",
};
const kinds = {
  interim_consultation: "阶段咨询",
  stage_submission: "阶段结果",
};
let snapshot;
let receivedAt;
let renderedEvents;

async function api(path, options) {
  const response = await fetch(path, { ...options, signal: AbortSignal.timeout(4000) });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

function tick() {
  if (!snapshot) {
    clock.textContent = "当前无可用计时。";
    return;
  }
  const now = snapshot.server_now + (performance.now() - receivedAt) / 1000;
  if (snapshot.wait?.status === "WAIT_ACTIVE") {
    const remaining = Math.max(0, Math.ceil(snapshot.wait.deadline - now));
    clock.textContent = `服务端等待约剩 ${remaining} 秒。等待结束以服务状态为准。`;
  } else if (snapshot.demo) {
    clock.textContent = `演示已用时 ${Math.max(0, Math.floor(now - snapshot.demo.published_at))} 秒。`;
  } else {
    clock.textContent = "当前无活动等待。";
  }
}

function renderEvents(items) {
  const signature = JSON.stringify(items);
  if (signature === renderedEvents) return;
  renderedEvents = signature;
  if (!items.length) {
    const empty = document.createElement("p");
    empty.textContent = "暂无事件。";
    events.replaceChildren(empty);
    return;
  }
  const cards = [...items].reverse().map((event) => {
    const card = document.createElement("article");
    const heading = document.createElement("strong");
    heading.textContent = `${kinds[event.kind]} · ${event.status} · ${labels[event.status]}`;
    const identifier = document.createElement("p");
    identifier.textContent = `事件 ID ${event.event_id}`;
    const details = document.createElement("p");
    details.textContent = `${event.value} · ${event.question}`;
    const next = document.createElement("p");
    if (event.status === "QUEUED") {
      next.textContent = event.recovery_instruction;
    } else if (event.status === "ANALYZING") {
      next.textContent = "当前事件无需另开分析。租约过期且没有完成回执时，可在 Codex 恢复。";
    } else {
      next.textContent = `当前事件已完成，无需回 Codex。${event.summary ?? ""}`;
    }
    card.append(heading, identifier, details, next);
    return card;
  });
  events.replaceChildren(...cards);
}

async function refresh() {
  try {
    snapshot = await api("/demo/events");
    receivedAt = performance.now();
    const status = snapshot.wait?.status;
    state.textContent = status ? `${status} · ${labels[status]}` : "当前无等待请求";
    instructions.textContent = status === "WAIT_ACTIVE"
      ? "可以提交反馈。收到分析回执前，若 Codex 已结束等待，请回 Codex 调用 demo_pending。"
      : "可以继续提交。排队事件若没有开始分析回执，请回 Codex 调用 demo_pending。";
    published.hidden = !snapshot.demo;
    published.textContent = snapshot.demo?.title ?? "";
    renderEvents(snapshot.events);
  } catch {
    snapshot = undefined;
    state.textContent = "连接中断，当前状态未知。";
    instructions.textContent = "恢复连接后先检查事件回执；如未收到分析回执，请回 Codex 查询。";
  }
  tick();
  setTimeout(refresh, 650);
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const data = new FormData(form);
  const buttons = [...form.querySelectorAll("button")];
  buttons.forEach((button) => { button.disabled = true; });
  receipt.textContent = "正在提交…";
  try {
    const saved = await api("/demo/event", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        kind: event.submitter?.value ?? "stage_submission",
        value: Number(data.get("value")),
        question: String(data.get("question")).trim(),
      }),
    });
    receipt.textContent = `已入队 · ${saved.event_id}`;
    form.reset();
  } catch {
    receipt.textContent = "没有收到保存回执。请先检查事件列表，再决定是否重试。";
  } finally {
    buttons.forEach((button) => { button.disabled = false; });
  }
});

refresh();
setInterval(tick, 250);
