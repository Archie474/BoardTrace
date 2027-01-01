import { validate, type ContractName } from "../contracts/browser.ts";
import type {
  BoardTraceContracts, BrowserExchange, Draft, FeedbackEvent, SnapshotChanged, UserReviewRequest,
} from "../contracts/generated/boardtrace.ts";

export const version = "1.0";
export const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const versionHeader = "X-BoardTrace-Schema-Version";

const errors: Record<string, string> = {
  STALE_DRAFT: "服务器草稿已有新修订，请确认如何合并。",
  STALE_PLAN: "计划已更新，请复核新计划和保留的填写内容。",
  STALE_SESSION: "会话状态已更新，请重新确认后操作。",
  STALE_PROJECT: "工程修订已更新，请确认当前工程。",
  FEEDBACK_IN_PROGRESS: "此会话已有待处理反馈，请查看接收状态。",
  SAFETY_BLOCKED: "会话处于安全锁定状态，须由用户复核。",
  PAYLOAD_TOO_LARGE: "附件或请求超过服务限制。",
  UNSUPPORTED_MEDIA_TYPE: "附件类型不可用。请选用 PNG、JPEG、WebP、JSON、文本或 CSV。",
  UNAUTHENTICATED: "工作台授权已过期，或票据已使用。请获取新的授权票据。",
  FORBIDDEN: "当前浏览器授权无法执行此操作。请刷新或重新授权。",
};

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string) {
    super(errors[code] ?? message);
  }
}

export function describe(error: unknown): string {
  return error instanceof ApiError || error instanceof Error ? error.message : "操作未完成，请重试。";
}

async function request<K extends ContractName>(
  path: string, name: K, { method = "GET", payload, csrf, signal }: {
    method?: "GET" | "POST" | "PATCH";
    payload?: BrowserExchange | Draft | FeedbackEvent | UserReviewRequest | FormData;
    csrf?: string;
    signal?: AbortSignal;
  } = {},
): Promise<BoardTraceContracts[K]> {
  const headers = new Headers({ [versionHeader]: version });
  if (csrf) headers.set("X-BoardTrace-CSRF", csrf);
  const form = payload instanceof FormData;
  if (payload && !form) headers.set("Content-Type", "application/json");
  const response = await fetch(`/api/v1${path}`, {
    method, headers, credentials: "same-origin", redirect: "error", cache: "no-store", signal,
    body: form ? payload : payload ? JSON.stringify(payload) : undefined,
  }).catch(() => { throw new ApiError(0, "OFFLINE", "连接中断。请确认本地服务已启动。"); });
  const value: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    if (validate("Error", value)) throw new ApiError(response.status, value.code, value.message);
    throw new ApiError(response.status, "HTTP_ERROR", `服务请求失败（HTTP ${response.status}）。`);
  }
  if (!validate(name, value)) throw new ApiError(502, "CONTRACT", `服务返回的 ${name} 数据未通过契约检查。`);
  return value;
}

export function exchange(ticket: string) {
  const payload: BrowserExchange = { schema_version: version, ticket };
  return request("/browser/exchange", "BrowserContext", { method: "POST", payload });
}

export function workspacePath(sid: string): string {
  if (!uuid.test(sid)) throw new Error("请输入有效的会话 ID。");
  return `/sessions/${sid}`;
}

export function timeText(value?: string | null) {
  return value ? new Intl.DateTimeFormat("zh-CN", { dateStyle: "short", timeStyle: "medium" }).format(new Date(value)) : "—";
}

export function artifactLink(sid: string, id: string): string {
  if (!uuid.test(id)) throw new Error("附件标识无效。");
  return `/api/v1${workspacePath(sid)}/artifacts/${id}?content=1`;
}

export class WorkspaceApi {
  readonly path: string;
  #csrf?: string;

  constructor(readonly sid: string) {
    this.path = workspacePath(sid);
  }

  async authorize(signal?: AbortSignal) {
    const result = await request(this.path + "/browser-context", "BrowserContext", { signal });
    if (result.session_id !== this.sid) throw new Error("浏览器授权属于另一会话。");
    this.#csrf = result.csrf_token;
  }

  view(signal?: AbortSignal) {
    return request(this.path, "SessionView", { signal });
  }

  plan(signal?: AbortSignal) {
    return request(this.path + "/plans/current", "StagePlan", { signal });
  }

  draft(signal?: AbortSignal) {
    return request(this.path + "/drafts", "Draft", { signal });
  }

  history(cursor?: string, signal?: AbortSignal) {
    const query = cursor ? `&cursor=${encodeURIComponent(cursor)}` : "";
    return request(this.path + "/history?limit=50" + query, "HistoryPage", { signal });
  }

  locations(snapshotId: string, selectors: Record<string, string>, signal?: AbortSignal) {
    if (!uuid.test(snapshotId)) throw new Error("缺少有效的工程快照。");
    const query = new URLSearchParams({ snapshot_id: snapshotId, ...selectors });
    return request(this.path + "/eda/locations?" + query, "LocationResult", { signal });
  }

  save(payload: Draft) {
    return request(this.path + "/drafts", "Draft", { method: "PATCH", csrf: this.#csrf, payload });
  }

  submit(payload: FeedbackEvent) {
    return request(this.path + "/events", "Receipt", { method: "POST", csrf: this.#csrf, payload });
  }

  review(payload: UserReviewRequest) {
    return request(this.path + "/reviews", "UserReview", { method: "POST", csrf: this.#csrf, payload });
  }

  upload(file: File, project: Draft["project_revision"], requestId: string) {
    const form = new FormData();
    form.append("file", file);
    form.append("meta", JSON.stringify({ schema_version: version, project_revision: project, request_id: requestId }));
    return request(this.path + "/attachments", "Artifact", { method: "POST", csrf: this.#csrf, payload: form });
  }

  artifact(id: string, signal?: AbortSignal) {
    if (!uuid.test(id)) throw new Error("附件标识无效。");
    return request(this.path + "/artifacts/" + id, "Artifact", { signal });
  }

  latestReport(signal?: AbortSignal) {
    return request(this.path + "/reports/latest", "ReportResult", { signal });
  }

  async shareReport(id: string, format: "markdown" | "json") {
    if (!uuid.test(id)) throw new Error("报告标识无效。");
    const response = await fetch(`/api/v1${this.path}/reports/${id}/share?format=${format}`, {
      headers: { [versionHeader]: version }, credentials: "same-origin", redirect: "error", cache: "no-store",
    });
    const mime = format === "json" ? "application/json" : "text/markdown";
    if (!response.ok || response.headers.get("content-type")?.split(";")[0] !== mime) {
      throw new Error("脱敏摘要不可用，请核对报告授权。");
    }
    return response.blob();
  }

  async bytes(id: string, mime: string, size: number, signal?: AbortSignal) {
    const response = await fetch(artifactLink(this.sid, id), {
      headers: { [versionHeader]: version }, credentials: "same-origin", redirect: "error", signal,
    });
    if (!response.ok || response.headers.get("content-type")?.split(";")[0] !== mime) {
      throw new Error("资源不可用，或内容类型与授权元数据不一致。");
    }
    const data = await response.blob();
    if (data.size !== size) throw new Error("资源大小与授权元数据不一致。");
    return data;
  }

  stream(onState: (online: boolean) => void, onNotice: (notice: SnapshotChanged, force: boolean) => void) {
    const source = new EventSource(`/api/v1${this.path}/stream?schema_version=${version}`);
    source.onopen = () => onState(true);
    source.onerror = () => onState(false);
    for (const type of ["snapshot_changed", "resync_required"]) {
      source.addEventListener(type, (event) => {
        try {
          const value: unknown = JSON.parse(event.data);
          if (validate("SnapshotChanged", value) && value.session_id === this.sid) {
            onNotice(value, type === "resync_required");
            return;
          }
        } catch {
          // The next subscription or manual refresh will fetch the authoritative snapshot.
        }
        onState(false);
      });
    }
    return source;
  }
}
