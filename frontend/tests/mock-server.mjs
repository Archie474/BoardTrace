import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { basename } from "node:path";
import { pathToFileURL } from "node:url";
import { crc32, deflateSync } from "node:zlib";

const root = new URL("../dist/", import.meta.url);
const fromFixture = async (name) => JSON.parse(await readFile(
  new URL(`../../contracts/fixtures/valid/${name}.json`, import.meta.url), "utf8",
));
const version = { schema_version: "1.0" };
const iso = () => new Date().toISOString();

function chunk(type, bytes) {
  const name = Buffer.from(type);
  const out = Buffer.alloc(12 + bytes.length);
  out.writeUInt32BE(bytes.length);
  name.copy(out, 4);
  bytes.copy(out, 8);
  out.writeUInt32BE(crc32(Buffer.concat([name, bytes])), 8 + bytes.length);
  return out;
}

function syntheticBoard() {
  const width = 380;
  const height = 185;
  const stride = width * 3 + 1;
  const pixels = Buffer.alloc(height * stride);
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width);
  header.writeUInt32BE(height, 4);
  header[8] = 8;
  header[9] = 2;
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      let rgb = x < 18 || y < 17 || x > 361 || y > 168 ? [28, 44, 62] : [35, 100, 84];
      if (x > 28 && x < 352 && y > 24 && y < 160 && (x % 24 === 0 && y % 24 === 0)) rgb = [80, 132, 112];
      if ((x > 45 && x < 326 && (Math.abs(y - 50) < 3 || Math.abs(y - 134) < 3))
        || ((Math.abs(x - 93) < 3 || Math.abs(x - 283) < 3) && y >= 50 && y <= 135)) rgb = [121, 166, 107];
      if (x > 117 && x < 248 && y > 66 && y < 121) rgb = [30, 46, 52];
      if ((x > 112 && x < 253) && (y > 55 && y < 66 || y > 121 && y < 132) && x % 19 < 10) rgb = [218, 183, 98];
      for (const [cx, cy] of [[50, 50], [327, 50], [50, 135], [327, 135], [281, 92], [93, 92]]) {
        if ((x - cx) ** 2 + (y - cy) ** 2 < 8 ** 2) rgb = [223, 184, 88];
        if ((x - cx) ** 2 + (y - cy) ** 2 < 3 ** 2) rgb = [41, 56, 62];
      }
      pixels.set(rgb, y * stride + 1 + x * 3);
    }
  }
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk("IHDR", header), chunk("IDAT", deflateSync(pixels)), chunk("IEND", Buffer.alloc(0))]);
}

export async function createMock() {
  const plan = await fromFixture("plan-power");
  const workflow = await fromFixture("feedback-workflow");
  plan.title = "模拟电源检查";
  plan.summary = "核对输入装配、输出读数与测点资料。此会话使用合成板卡样例。";
  const reading = plan.tasks[1];
  reading.visual_refs[0].label = "模拟板卡 · 顶层局部";
  reading.visual_refs[0].overlay.transform = [1, 0, 0, 1, 8, 8];
  reading.visual_refs[0].overlay.point = [273, 84];
  plan.tasks.push({
    ...structuredClone(reading), task_id: "00000000-0000-4000-8000-000000000025", title: "复核未定位测点",
    status: "BLOCKED", block_reason: "缺少经过确认的 PCB 面和坐标，任务等待合成资料补充。", required: false,
    test_point: { ...reading.test_point, mapping_status: "unknown", refdes: "TP2", net: "VDD_FB" },
    visual_refs: [{ ...reading.visual_refs[0], mapping_status: "unknown", label: "模拟板卡 · 待定位参考图", overlay: null }],
  });
  const sid = plan.session_id;
  const prefix = "/api/v1/sessions/" + sid;
  const state = {
    ...workflow.session, pending_event_id: null, analysis_status: "NONE", run_state: "AWAITING_USER",
    wait: { ...version, state: "WAIT_INACTIVE", server_now: iso(), timeout_source: "unknown" },
    manual_resume_required: "no", resume_hint: null,
  };
  const image = syntheticBoard();
  const artifact = {
    ...version, artifact_id: reading.visual_refs[0].artifact_id, session_id: sid, data_mode: "mock", source: "mock",
    mime: "image/png", size_bytes: image.length, sha256: "sha256:" + createHash("sha256").update(image).digest("hex"),
    created_at: iso(), display_name: "synthetic-board.png", project_revision: plan.project_revision,
  };
  let draft = {
    ...version, session_id: sid, plan_version: plan.plan_version, stage_id: plan.stage_id,
    data_mode: "mock", project_revision: plan.project_revision, draft_revision: 1,
    results: structuredClone(workflow.events.consultation.results),
  };
  let network = true;
  let nextId = 1;
  const listeners = new Set();
  const recordings = [];
  const receipts = new Map();

  function frame(type = "snapshot_changed") {
    const data = { ...version, session_id: sid, session_revision: state.session_revision };
    return `id: ${nextId}\nevent: ${type}\ndata: ${JSON.stringify(data)}\n\n`;
  }
  function notice(type) {
    state.session_revision++;
    nextId++;
    for (const stream of listeners) stream.write(frame(type));
  }
  function respond(response, status, data) {
    response.writeHead(status, { "Content-Type": "application/json", "Cache-Control": "no-store" });
    response.end(JSON.stringify(data));
  }
  const error = (response, status, code, message) => respond(response, status,
    { ...version, code, message, retryable: false, details: [], current_revision: state.session_revision });
  async function body(request) {
    const parts = [];
    for await (const part of request) parts.push(part);
    return JSON.parse(Buffer.concat(parts).toString("utf8"));
  }

  const serve = createServer(async (request, response) => {
    try {
      const url = new URL(request.url, "http://127.0.0.1");
      if (!url.pathname.startsWith("/api/v1/")) {
        const asset = url.pathname.startsWith("/assets/");
        const file = asset ? "assets/" + basename(url.pathname) : "index.html";
        const bytes = await readFile(new URL(file, root));
        response.writeHead(200, {
          "Content-Type": asset ? (file.endsWith(".css") ? "text/css" : "text/javascript") : "text/html; charset=utf-8",
          "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'",
        });
        response.end(bytes);
        return;
      }
      if (!network) return error(response, 503, "SERVICE_UNAVAILABLE", "模拟 REST/SSE 连接中断。");
      if (!url.pathname.startsWith(prefix)) return error(response, 404, "NOT_FOUND", "模拟会话不可用。");
      const path = url.pathname.slice(prefix.length);
      if (path === "/stream") {
        response.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" });
        response.write(frame());
        listeners.add(response);
        response.on("close", () => listeners.delete(response));
        return;
      }
      if (path === "/browser-context") return respond(response, 200,
        { ...version, session_id: sid, csrf_token: "m".repeat(43), expires_at: "2099-01-01T00:00:00Z" });
      if (path === "") return respond(response, 200, { ...state, wait: { ...state.wait, server_now: iso() } });
      if (path === "/plans/current") return respond(response, 200, plan);
      if (path === "/history") return respond(response, 200, {
        ...version, items: [plan, ...recordings], next_cursor: null, session_revision: state.session_revision,
      });
      if (path === "/drafts") {
        if (request.method === "GET") return respond(response, 200, draft);
        const item = await body(request);
        if (item.draft_revision !== draft.draft_revision) return error(response, 409, "STALE_DRAFT", "模拟修订冲突。");
        draft = { ...item, draft_revision: item.draft_revision + 1 };
        return respond(response, 200, draft);
      }
      if (path === "/events" && request.method === "POST") {
        const event = await body(request);
        const previous = receipts.get(event.submission_id);
        if (previous) return respond(response, 200, previous);
        if (event.event_type !== "safety_stop" && event.plan_version !== plan.plan_version) {
          return error(response, 409, "STALE_PLAN", "模拟计划修订冲突。");
        }
        const receipt = {
          ...workflow.receipt, session_revision: state.session_revision + 1, submission_id: event.submission_id,
          saved_at: iso(),
        };
        Object.assign(state, { pending_event_id: receipt.event_id, run_state: "FEEDBACK_QUEUED", analysis_status: "NOT_STARTED",
          manual_resume_required: "yes", resume_hint: receipt.resume_hint });
        receipts.set(event.submission_id, receipt);
        recordings.push({ ...workflow.stored, feedback: event, created_at: iso() });
        notice();
        return respond(response, 201, receipt);
      }
      if (path === "/artifacts/" + artifact.artifact_id) {
        if (!url.searchParams.has("content")) return respond(response, 200, artifact);
        response.writeHead(200, { "Content-Type": artifact.mime });
        response.end(image);
        return;
      }
      error(response, 404, "NOT_FOUND", "模拟路由未提供。");
    } catch {
      if (!response.headersSent) error(response, 500, "INTERNAL_ERROR", "模拟服务请求失败。");
      else response.end();
    }
  });

  await new Promise((resolve, reject) => {
    serve.once("error", reject);
    serve.listen(0, "127.0.0.1", resolve);
  });
  const address = serve.address();
  return {
    url: `http://127.0.0.1:${address.port}/workspace/${sid}`,
    recordings,
    timeout() {
      const deadline = Date.now() - 1000;
      state.wait = { ...workflow.expired_wait, started_at: new Date(deadline - 4000).toISOString(),
        deadline_at: new Date(deadline).toISOString(), effective_wait_sec: 4 };
      notice();
    },
    disconnect() {
      network = false;
      for (const response of listeners) response.end();
    },
    reconnect() { network = true; },
    close() {
      for (const response of listeners) response.end();
      serve.closeAllConnections();
      return new Promise((resolve) => serve.close(resolve));
    },
  };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const mock = await createMock();
  console.log("Synthetic BoardTrace workbench", mock.url);
}
