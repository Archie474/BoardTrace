import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { once } from "node:events";
import { mkdir, mkdtemp, open, stat, writeFile } from "node:fs/promises";
import { createServer } from "node:net";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const frontend = fileURLToPath(new URL("../", import.meta.url));
const repo = fileURLToPath(new URL("../../", import.meta.url));
const python = process.env.BOARDTRACE_UI_TEST_PYTHON
  ?? join(repo, process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python");
const dist = join(frontend, "dist");
await stat(join(dist, "index.html")).catch(() => { throw new Error("Run npm --prefix frontend run build first."); });

const runtime = join(repo, ".runtime");
await mkdir(runtime, { recursive: true });
const work = await mkdtemp(join(runtime, "t03-ui-"));
const log = await open(join(work, "service.log"), "w");
const reservation = createServer();
reservation.listen(0, "127.0.0.1");
await once(reservation, "listening");
const port = reservation.address().port;
await new Promise((resolve) => reservation.close(resolve));
const token = randomUUID() + randomUUID();
const host = `http://127.0.0.1:${port}`;
const dev = process.env.BOARDTRACE_DEV_UI === "1";

const children = [];
function child(executable, args, cwd, env, stdio = ["ignore", log.fd, log.fd]) {
  const process = spawn(executable, args, { cwd, env, stdio, windowsHide: true });
  children.push(process);
  const exit = once(process, "exit");
  exit.catch(() => {});
  return { process, exit };
}

async function ready(url, target, headers) {
  for (let attempt = 0; attempt < 125 && target.exitCode === null && target.signalCode === null; attempt++) {
    try {
      const response = await fetch(url, { headers, signal: AbortSignal.timeout(1000) });
      await response.body?.cancel();
      if (response.ok) return;
    } catch {
      // The local process has not bound its port yet.
    }
    await delay(100);
  }
  throw new Error("Local test service failed to start. See " + join(work, "service.log"));
}

const interrupt = () => { for (const proc of children) proc.kill(); };
process.once("SIGINT", interrupt);
process.once("SIGTERM", interrupt);
try {
  const service = child(python, ["-m", "boardtrace", "--port", String(port), "--database", join(work, "state.sqlite3"),
    "--dist", dist], repo, { ...process.env, BOARDTRACE_AGENT_TOKEN: token });
  await ready(host + "/api/v1/health", service.process, { "X-BoardTrace-Schema-Version": "1.0" });
  const url = dev ? "http://127.0.0.1:5173" : host;
  if (dev) {
    const vite = child(process.execPath, [join(frontend, "node_modules/vite/bin/vite.js")], frontend,
      { ...process.env, BOARDTRACE_BACKEND_PORT: String(port) });
    await ready(url, vite.process);
  }
  const nativeEnv = {};
  if (process.env.BOARDTRACE_NATIVE_SMOKE === "1") {
    const tokenFile = join(work, "agent-token");
    await writeFile(tokenFile, token, { mode: 0o600, flag: "wx" });
    Object.assign(nativeEnv, {
      BOARDTRACE_NATIVE_CWD: work,
      BOARDTRACE_NATIVE_PYTHON: python,
      BOARDTRACE_NATIVE_PORT: String(port),
      BOARDTRACE_NATIVE_TOKEN_FILE: tokenFile,
    });
  }
  const runner = child(process.execPath, [join(frontend, "node_modules/@playwright/test/cli.js"), "test", ...process.argv.slice(2)],
    frontend, { ...process.env, ...nativeEnv, BOARDTRACE_UI_TEST_URL: url, BOARDTRACE_UI_TEST_TOKEN: token,
      BOARDTRACE_UI_TEST_OUTPUT: join(work, "playwright") }, "inherit");
  const [code] = await runner.exit;
  process.exitCode = code ?? 1;
} finally {
  interrupt();
  await log.close();
}
