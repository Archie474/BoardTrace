import { computed, onScopeDispose, ref, shallowRef } from "vue";
import { ApiError, describe, version, WorkspaceApi } from "../api/workspace.ts";
import { validate } from "../contracts/browser.ts";
import { feedbackMatchesPlan } from "../contracts/semantics.ts";
import type {
  Draft, FeedbackEvent, HistoryPage, Receipt, SessionView, StagePlan, TaskResult, UserReviewRequest,
} from "../contracts/generated/boardtrace.ts";
import { completeEventType, emptyDraft, matchesPlan, numericValue, unchangedTasks } from "./workspace-model.ts";

type Editor = { draft: Draft; numbers: Record<string, string>; dirty: boolean };
type Archive = { title: string; editor: Editor };
type Cache = {
  view?: SessionView; plan?: StagePlan; editor?: Editor; archives: Archive[];
  receipt?: Receipt; ordinary?: FeedbackEvent; stop?: FeedbackEvent; question: string;
};

const cacheKey = (sid: string) => `boardtrace.workspace.1.${sid}`;
const key = (task: string, field: string) => `${task}/${field}`;
const reasonStatuses = ["unknown", "unavailable", "skipped", "blocked"];

function readCache(sid: string): Cache {
  const fallback: Cache = { archives: [], question: "" };
  try {
    const input: unknown = JSON.parse(localStorage.getItem(cacheKey(sid)) ?? "null");
    if (!input || typeof input !== "object") return fallback;
    const value = input as Partial<Cache>;
    function validEditor(editor?: Editor): editor is Editor {
      if (!editor?.draft || !Array.isArray(editor.draft.results) || !editor.numbers
        || editor.draft.session_id !== sid || typeof editor.dirty !== "boolean"
        || !Object.values(editor.numbers).every((item) => typeof item === "string")) return false;
      const results = editor.draft.results.map((item) => item && reasonStatuses.includes(item.status)
        && (item.reason === null || item.reason === undefined || (typeof item.reason === "string" && !item.reason.trim()))
        ? { ...item, reason: "Local edit awaiting reason" } : item);
      return validate("Draft", { ...editor.draft, results });
    }
    return {
      view: validate("SessionView", value.view) && value.view.session_id === sid ? value.view : undefined,
      plan: validate("StagePlan", value.plan) && value.plan.session_id === sid ? value.plan : undefined,
      editor: validEditor(value.editor) ? value.editor : undefined,
      archives: Array.isArray(value.archives) ? value.archives.filter((item) => item && validEditor(item.editor)) : [],
      receipt: validate("Receipt", value.receipt) && value.receipt.session_id === sid ? value.receipt : undefined,
      ordinary: validate("FeedbackEvent", value.ordinary) && value.ordinary.session_id === sid
        && value.ordinary.event_type !== "safety_stop" ? value.ordinary : undefined,
      stop: validate("FeedbackEvent", value.stop) && value.stop.session_id === sid
        && value.stop.event_type === "safety_stop" ? value.stop : undefined,
      question: typeof value.question === "string" ? value.question : "",
    };
  } catch {
    return fallback;
  }
}

export function useWorkspace(sid: string) {
  const api = new WorkspaceApi(sid);
  const cache = readCache(sid);
  const view = shallowRef(cache.view);
  const plan = shallowRef(cache.plan);
  const editor = ref(cache.editor);
  const archives = ref(cache.archives);
  const receipt = shallowRef(cache.receipt);
  const ordinary = shallowRef(cache.ordinary);
  const stop = shallowRef(cache.stop);
  const question = ref(cache.question);
  const conflict = shallowRef<Draft>();
  const history = shallowRef<HistoryPage>();
  const online = ref(false);
  const following = ref(false);
  const authorized = ref(false);
  const needsTicket = ref(false);
  const loading = ref(true);
  const saving = ref(false);
  const saveFailed = ref(false);
  const submitting = ref(false);
  const stopping = ref(false);
  const issue = ref("");
  const storageIssue = ref("");
  const planChange = ref("");
  const serverClock = ref({ base: 0, received: performance.now() });
  const abort = new AbortController();
  const canShow = computed(() => authorized.value || (!needsTicket.value && !!view.value && !online.value && !loading.value));
  const canSubmit = computed(() => online.value && !!plan.value && !conflict.value && !!view.value
    && !view.value.pending_event_id && view.value.run_state === "AWAITING_USER"
    && view.value.session_revision >= (receipt.value?.session_revision ?? 0));
  let source: EventSource | undefined;
  let disposed = false;
  let refreshAgain = false;
  let refreshFlight: Promise<void> | undefined;
  let editVersion = 0;

  function persist() {
    try {
      localStorage.setItem(cacheKey(sid), JSON.stringify({
        view: view.value, plan: plan.value, editor: editor.value, archives: archives.value, receipt: receipt.value,
        ordinary: ordinary.value, stop: stop.value, question: question.value,
      } satisfies Cache));
      storageIssue.value = "";
    } catch {
      storageIssue.value = "当前浏览器无法写入本机暂存。请保留此页面，并在连接恢复后保存。";
    }
  }

  function archive(title: string, old: Editor) {
    archives.value.unshift({ title, editor: JSON.parse(JSON.stringify(old)) as Editor });
  }

  function applyPlan(next?: StagePlan, remote?: Draft) {
    const previous = plan.value;
    const current = editor.value;
    if (!next || !remote) {
      if (current?.draft.results.length || current?.dirty) archive(previous?.title ?? "历史计划", current);
      plan.value = undefined;
      editor.value = undefined;
      conflict.value = undefined;
      return;
    }
    if (current && matchesPlan(current.draft, next)) {
      if (current.dirty && !saving.value) {
        conflict.value = current.draft.draft_revision === remote.draft_revision ? undefined : remote;
      } else if (!saving.value) {
        editor.value = { draft: remote, numbers: {}, dirty: false };
        conflict.value = undefined;
      }
    } else {
      const keep = previous && current ? unchangedTasks(previous, next) : new Set<string>();
      if (current && (current.draft.results.length || current.dirty)) archive(previous?.title ?? "历史计划", current);
      const remembered = current?.draft.results.filter((item) => keep.has(item.task_id)) ?? [];
      const numbers = Object.fromEntries(Object.entries(current?.numbers ?? {}).filter(([id]) => keep.has(id.split("/")[0])));
      editor.value = { draft: remote, numbers: {}, dirty: false };
      if (remembered.length || Object.keys(numbers).length) {
        const localBase = emptyDraft(next);
        const local = { draft: { ...localBase, results: remembered }, numbers, dirty: true };
        editor.value = local;
        conflict.value = remote.draft_revision > 0 ? remote : undefined;
        planChange.value = "计划已更新。不变任务的旧填写已带入本机草稿，请复核后保存。其他结果保留在历史中。";
      } else {
        conflict.value = undefined;
        if (previous) planChange.value = "计划已更新，旧计划的填写保留在历史中。";
      }
    }
    plan.value = next;
  }

  async function pull() {
    if (!authorized.value) {
      await api.authorize(abort.signal);
      if (disposed) return;
      authorized.value = true;
      needsTicket.value = false;
    }
    for (let attempt = 0; attempt < 3 && !disposed; attempt++) {
      const fresh = await api.view(abort.signal);
      if (fresh.session_id !== sid) throw new Error("服务返回了不匹配的会话。");
      const received = performance.now();
      let next: StagePlan | undefined;
      let draft: Draft | undefined;
      let records: HistoryPage;
      try {
        [next, draft, records] = await Promise.all([
          fresh.plan_version === null ? undefined : api.plan(abort.signal),
          fresh.plan_version === null ? undefined : api.draft(abort.signal),
          api.history(undefined, abort.signal),
        ]);
      } catch (error) {
        if (error instanceof ApiError && error.status === 404 && fresh.plan_version !== null) continue;
        throw error;
      }
      if ((next && (!draft || !matchesPlan(draft, next) || next.session_id !== sid || next.phase !== fresh.phase
        || next.data_mode !== fresh.data_mode || next.stage_id !== fresh.stage_id || next.plan_version !== fresh.plan_version
        || next.project_revision !== (fresh.project?.project_revision ?? null)))
        || records.session_revision !== fresh.session_revision) continue;
      if (disposed) return;
      view.value = fresh;
      history.value = records;
      online.value = true;
      serverClock.value = { base: Date.parse(fresh.wait.server_now), received };
      applyPlan(next, draft);
      persist();
      attachStream();
      return;
    }
    throw new Error("会话正在更新，请刷新服务器状态。");
  }

  function refresh(): Promise<void> {
    if (disposed) return Promise.resolve();
    refreshAgain = true;
    if (refreshFlight) return refreshFlight;
    refreshFlight = (async () => {
      do {
        refreshAgain = false;
        try {
          await pull();
        } catch (error) {
          if (disposed) return;
          online.value = false;
          if (error instanceof ApiError && [401, 403, 404].includes(error.status)) {
            authorized.value = false;
            needsTicket.value = true;
            source?.close();
            source = undefined;
            following.value = false;
          }
          issue.value = describe(error);
        } finally {
          loading.value = false;
        }
      } while (refreshAgain && !disposed);
    })().finally(() => { refreshFlight = undefined; });
    return refreshFlight;
  }

  function attachStream() {
    if (source && source.readyState !== EventSource.CLOSED) return;
    source?.close();
    source = api.stream((connected) => {
      if (disposed) return;
      following.value = connected;
      if (connected) void refresh();
      else if (source?.readyState === EventSource.CLOSED) void refresh();
    }, (notice, force) => {
      if (force || notice.session_revision > (view.value?.session_revision ?? -1)) void refresh();
    });
  }

  function reconnect() {
    issue.value = "";
    void refresh();
  }

  function visibility() {
    if (document.visibilityState === "visible") reconnect();
  }

  window.addEventListener("online", reconnect);
  document.addEventListener("visibilitychange", visibility);
  onScopeDispose(() => {
    disposed = true;
    abort.abort();
    source?.close();
    window.removeEventListener("online", reconnect);
    document.removeEventListener("visibilitychange", visibility);
  });

  function update(result: TaskResult) {
    if (!editor.value) return;
    const draft = editor.value.draft;
    const index = draft.results.findIndex((item) => item.task_id === result.task_id);
    if (index < 0) draft.results.push(result);
    else draft.results[index] = result;
    editVersion++;
    saveFailed.value = false;
    editor.value.dirty = true;
    persist();
  }

  function setNumber(task: string, field: string, value: string) {
    if (editor.value) editor.value.numbers[key(task, field)] = value;
  }

  function draftError() {
    const current = editor.value;
    if (!current) return "当前没有可保存的草稿。";
    if (Object.values(current.numbers).some((raw) => raw.trim() && numericValue(raw) === null)) {
      return "请修正无法识别的数值。本机已保留原始输入。";
    }
    for (const item of current.draft.results) {
      if (reasonStatuses.includes(item.status) && !item.reason?.trim()) {
        return "请为未知、无法测量、跳过或阻塞的任务填写原因。";
      }
    }
    return validate("Draft", current.draft) ? "" : "草稿的数据格式有误，请检查内容。";
  }

  async function save(silent = false): Promise<Draft | undefined> {
    const current = editor.value;
    if (!current || saving.value || conflict.value) return;
    if (!silent) issue.value = "";
    saveFailed.value = false;
    const problem = draftError();
    if (problem || !online.value) {
      issue.value = problem || "连接中断，草稿保留在本机。";
      saveFailed.value = true;
      return;
    }
    if (!current.dirty) return current.draft;
    const revision = editVersion;
    saving.value = true;
    try {
      const response = await api.save(current.draft);
      if (!plan.value || !matchesPlan(response, plan.value) || editor.value !== current) {
        throw new Error("保存期间计划已更新，请重新确认草稿。");
      }
      if (editVersion === revision) {
        editor.value = { draft: response, numbers: current.numbers, dirty: false };
      } else {
        current.draft.draft_revision = response.draft_revision;
      }
      persist();
      return response;
    } catch (error) {
      issue.value = describe(error);
      saveFailed.value = true;
    } finally {
      saving.value = false;
    }
    if (online.value && !conflict.value) await refresh();
  }

  function resolveConflict(keepLocal: boolean) {
    if (!editor.value || !conflict.value) return;
    if (keepLocal) {
      archive("服务器草稿副本", { draft: conflict.value, numbers: {}, dirty: false });
      editor.value.draft.draft_revision = conflict.value.draft_revision;
      editor.value.dirty = true;
    } else {
      archive("本机冲突草稿", editor.value);
      editor.value = { draft: conflict.value, numbers: {}, dirty: false };
    }
    conflict.value = undefined;
    saveFailed.value = false;
    issue.value = "";
    persist();
  }

  function feedback(kind: FeedbackEvent["event_type"], draft: Draft, prompt: string): FeedbackEvent {
    const { session_id, stage_id, plan_version, project_revision, data_mode, draft_revision } = draft;
    return {
      schema_version: version, session_id, stage_id, plan_version, project_revision, draft_revision, data_mode,
      submission_id: crypto.randomUUID(), event_type: kind,
      question: kind === "interim_consultation" ? prompt.trim() : null,
      notes: draft.notes, results: draft.results.filter((item) => kind === "interim_consultation"
        || item.status !== "unanswered"),
    };
  }

  async function deliver(body: FeedbackEvent, urgent: boolean) {
    const pending = urgent ? stop : ordinary;
    pending.value = body;
    persist();
    try {
      const result = await api.submit(body);
      if (result.session_id !== sid || result.submission_id !== body.submission_id || result.data_mode !== body.data_mode) {
        throw new Error("服务返回了不匹配的回执。本机保留该提交供核对。");
      }
      receipt.value = result;
      pending.value = undefined;
      if (body.event_type === "interim_consultation") question.value = "";
      persist();
      void refresh();
      return result;
    } catch (error) {
      issue.value = describe(error);
      if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
        pending.value = undefined;
        persist();
        await refresh();
      }
    }
  }

  async function submit(interim: boolean) {
    if (submitting.value || stopping.value || saving.value) return;
    submitting.value = true;
    issue.value = "";
    try {
      if (ordinary.value) {
        await deliver(ordinary.value, false);
        return;
      }
      if (!canSubmit.value || !editor.value || !plan.value) return;
      const next = plan.value;
      const candidate = feedback(interim ? "interim_consultation" : completeEventType(next), editor.value.draft, question.value);
      const problem = draftError();
      if (problem || !validate("FeedbackEvent", candidate) || !feedbackMatchesPlan(next, candidate)) {
        issue.value = problem || (interim && !question.value.trim()
          ? "请输入想咨询的问题。"
          : "请核对必做任务、必填字段、仪器与安全确认，再提交反馈。");
        return;
      }
      const saved = await save(true);
      if (!saved || !plan.value || !matchesPlan(saved, plan.value) || !canSubmit.value) return;
      await deliver({ ...candidate, draft_revision: saved.draft_revision }, false);
    } finally {
      submitting.value = false;
    }
  }

  async function safetyStop(reason: string) {
    if (stopping.value || !view.value) return;
    if (!stop.value && !reason.trim()) {
      issue.value = "请填写安全停止原因。";
      return;
    }
    stopping.value = true;
    issue.value = "";
    try {
      const result = await deliver(stop.value ?? {
        schema_version: version, session_id: sid, data_mode: view.value.data_mode,
        submission_id: crypto.randomUUID(), event_type: "safety_stop", notes: reason.trim(),
        stage_id: null, plan_version: null, draft_revision: null, project_revision: null, results: [],
      }, true);
      return !!result;
    } finally {
      stopping.value = false;
    }
  }

  async function review(fields: Pick<UserReviewRequest, "kind" | "reason" | "finish_reason">) {
    if (!view.value) return;
    const result = await api.review({
      ...fields, schema_version: version, request_id: crypto.randomUUID(), confirmed: true,
      expected_session_revision: view.value.session_revision,
    });
    if (result.session_id !== sid || result.kind !== fields.kind) throw new Error("复核回执不匹配。");
    return result;
  }

  async function moreHistory() {
    const existing = history.value;
    if (!existing?.next_cursor) return;
    try {
      const next = await api.history(existing.next_cursor, abort.signal);
      if (history.value !== existing) return;
      history.value = { ...next, items: [...existing.items, ...next.items] };
    } catch (error) {
      issue.value = describe(error);
    }
  }

  void refresh();
  return {
    api, view, plan, editor, archives, receipt, ordinary, stop, question, conflict, history, online, following,
    loading, needsTicket, canShow, canSubmit, saving, saveFailed, submitting, stopping, issue, storageIssue,
    planChange, serverClock, persist, reconnect, resolveConflict, update, setNumber, save, submit, safetyStop, review, moreHistory,
  };
}
