<script setup lang="ts">
import { computed, onScopeDispose, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { describe, timeText, uuid } from "../api/workspace.ts";
import type { UserReviewRequest } from "../contracts/generated/boardtrace.ts";
import { useWorkspace } from "../stores/workspace.ts";
import { phaseText, recoveryText, resultText, waitDisplay } from "../stores/workspace-model.ts";
import TaskForm from "../components/TaskForm.vue";
import HistoryPanel from "../components/HistoryPanel.vue";
import ReportPanel from "../components/ReportPanel.vue";
import PointLookup from "../components/PointLookup.vue";

const route = useRoute();
const sid = String(route.params.sid);
const valid = uuid.test(sid);
const {
  api, view, plan, editor, archives, receipt, ordinary, stop, question, conflict, history, online,
  following, loading, needsTicket, canShow, canSubmit, saving, saveFailed, submitting, stopping, issue, storageIssue, planChange,
  serverClock, persist, reconnect, resolveConflict, update, setNumber, save, submit, safetyStop, review, moreHistory,
} = useWorkspace(valid ? sid : "00000000-0000-0000-0000-000000000000");
const tab = ref<"work" | "history" | "reports" | "points">("work");
const taskId = ref("");
const ask = ref(false);
const copyStatus = ref("");
const safetyDialog = ref<HTMLDialogElement>();
const reason = ref("");
const reviewKind = ref<"safety" | "finish">("safety");
const reviewReason = ref("");
const finishReason = ref<NonNullable<UserReviewRequest["finish_reason"]>>("UNRESOLVED");
const reviewBusy = ref(false);
const reviewMessage = ref("");
const reviewId = ref("");
const clockTick = ref(performance.now());
const timer = window.setInterval(() => { clockTick.value = performance.now(); }, 500);
onScopeDispose(() => window.clearInterval(timer));

const phases = Object.entries(phaseText);
const status = computed(() => view.value ? waitDisplay(
  view.value, online.value && following.value,
  serverClock.value.base + Math.max(0, clockTick.value - serverClock.value.received), receipt.value,
) : undefined);
const recoveryEvent = computed(() => receipt.value && receipt.value.session_revision > (view.value?.session_revision ?? 0)
  ? receipt.value.event_id : view.value?.pending_event_id ?? receipt.value?.event_id);
const recovery = computed(() => recoveryEvent.value ? recoveryText(sid, recoveryEvent.value) : "");
const currentTask = computed(() => plan.value?.tasks.find((task) => task.task_id === taskId.value) ?? plan.value?.tasks[0]);
const results = computed(() => Object.fromEntries(editor.value?.draft.results.map((item) => [item.task_id, item]) ?? []));
const labels = computed(() => Object.fromEntries((plan.value?.tasks ?? []).map((task) => [
  task.task_id, task.status === "BLOCKED" ? "阻塞" : resultText[results.value[task.task_id]?.status ?? "unanswered"],
])));
const taskProgress = computed(() => {
  const required = plan.value?.tasks.filter((task) => task.required) ?? [];
  const done = required.filter((task) => {
    const item = results.value[task.task_id];
    return item && (["normal", "abnormal"].includes(item.status) || (!!item.reason?.trim() && item.status !== "unanswered"));
  }).length;
  return { total: required.length, done };
});
const recentKey = "boardtrace.recents.1";
const sources: Record<string, string> = {
  installer_verified: "安装配置已验证", project_verified: "项目配置已验证", measured: "宿主实测",
  conservative: "保守预算", unknown: "未知",
};
const candidateStates: Record<string, string> = {
  suspected: "待核查", supported: "有支持证据", weakened: "支持减弱", excluded: "已排除", confirmed: "服务已确认", unresolved: "未解决",
};

watch(() => view.value?.session_id, (id) => {
  if (!valid || id !== sid || !online.value) return;
  try {
    const items: unknown = JSON.parse(localStorage.getItem(recentKey) ?? "[]");
    const old = Array.isArray(items) ? items.filter((item) => typeof item === "string" && uuid.test(item)) : [];
    localStorage.setItem(recentKey, JSON.stringify([sid, ...old.filter((item) => item !== sid)].slice(0, 8)));
  } catch {
    // Workspace access remains available without browser storage.
  }
}, { immediate: true });

watch(() => status.value?.remaining, (remaining, previous) => {
  if (remaining === 0 && previous !== 0) reconnect();
});

watch(() => view.value?.run_state, (state) => {
  if (state === "SAFETY_STOPPED" || state === "ANALYZING") {
    reviewKind.value = state === "ANALYZING" ? "finish" : "safety";
    reviewId.value = "";
    reviewMessage.value = "";
  }
}, { immediate: true });

function chooseTask(id: string) {
  taskId.value = id;
}

async function copy(text: string) {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    copyStatus.value = "已复制。";
  } catch {
    copyStatus.value = "请展开并手动复制指令。";
  }
}

async function confirmStop() {
  if (await safetyStop(reason.value)) {
    reason.value = "";
    safetyDialog.value?.close();
  }
}

async function confirmReview() {
  if (!reviewReason.value.trim() || reviewBusy.value) return;
  reviewBusy.value = true;
  reviewMessage.value = "";
  try {
    const result = await review({
      kind: reviewKind.value,
      reason: reviewReason.value.trim(),
      finish_reason: reviewKind.value === "finish" ? finishReason.value : null,
    });
    if (!result) return;
    reviewId.value = result.review_id;
    reviewReason.value = "";
    reviewMessage.value = reviewKind.value === "safety"
      ? "安全复核已保存。请将复核编号提供给 Codex，由服务核验后恢复。"
      : "结束确认已保存。等待 Codex 提交分析结果。";
  } catch (error) {
    reviewMessage.value = describe(error);
    reconnect();
  } finally {
    reviewBusy.value = false;
  }
}
</script>

<template>
  <main id="main" class="shell workspace">
    <section v-if="!valid || !canShow || !view" class="surface access-state">
      <p class="eyebrow">会话访问</p>
      <h1>{{ !valid ? "会话 ID 无效" : needsTicket ? "需要工作台授权" : loading ? "正在连接本地服务" : "暂时无法打开会话" }}</h1>
      <p v-if="issue && valid" role="status" class="muted">{{ issue }}</p>
      <div class="button-row">
        <RouterLink v-if="needsTicket || !valid" class="button primary" :to="{ path: '/', query: valid ? { session: sid } : {} }">填写授权票据</RouterLink>
        <button v-if="valid" type="button" class="button" @click="reconnect">重新连接</button>
      </div>
    </section>
    <template v-else>
      <div class="workspace-top">
        <div>
          <div class="breadcrumb"><RouterLink to="/">诊断会话</RouterLink><span aria-hidden="true">/</span>{{ phaseText[view.phase] }}</div>
          <h1>{{ plan?.title ?? phaseText[view.phase] }}</h1>
          <p v-if="plan?.summary">{{ plan.summary }}</p>
        </div>
        <div class="workspace-tools">
          <span class="tag" :class="view.data_mode === 'mock' ? 'tag-warning' : 'tag-active'">
            <span class="status-dot" /> {{ view.data_mode === "mock" ? "模拟数据" : "真实会话" }}
          </span>
          <button class="button danger-button" type="button" :disabled="view.run_state === 'FINISHED'"
                  @click="safetyDialog?.showModal()">安全停止</button>
        </div>
      </div>
      <nav class="tab-row" aria-label="会话内容">
        <button type="button" :aria-current="tab === 'work' ? 'page' : undefined" @click="tab = 'work'">诊断工作区</button>
        <button v-if="view.project?.snapshot_id" type="button" :aria-current="tab === 'points' ? 'page' : undefined"
                @click="tab = 'points'">测点定位</button>
        <button type="button" :aria-current="tab === 'history' ? 'page' : undefined" @click="tab = 'history'">历史记录</button>
        <button type="button" :aria-current="tab === 'reports' ? 'page' : undefined" @click="tab = 'reports'">报告</button>
      </nav>
      <div v-if="storageIssue" class="notice warning" role="alert">{{ storageIssue }}</div>
      <div v-if="issue" class="notice warning action-notice" role="alert">
        <span>{{ issue }}</span><button type="button" class="button small" @click="reconnect">刷新服务器状态</button>
      </div>
      <div class="work-grid">
        <aside class="side-rail" aria-label="会话状态">
          <section class="surface rail-card status-card" aria-labelledby="wait-title">
            <div class="rail-title">
              <h2 id="wait-title">接收状态</h2>
              <span class="connection" :class="{ linked: online && following }"><span class="status-dot" />{{ online && following ? "已连接" : "待连接" }}</span>
            </div>
            <div v-if="status" class="signal" :class="'signal-' + status.level">
              <strong role="status">{{ status.label }}</strong>
              <div v-if="status.remaining !== null" class="countdown" aria-label="服务等待剩余时间">
                {{ status.remaining }}<small> 秒</small>
              </div>
              <p>{{ status.hint }}</p>
            </div>
            <dl v-if="online && following && view.wait.wait_id" class="rail-data">
              <div><dt>服务时间</dt><dd>{{ timeText(view.wait.server_now) }}</dd></div>
              <div><dt>开始</dt><dd>{{ timeText(view.wait.started_at) }}</dd></div>
              <div><dt>截止</dt><dd>{{ timeText(view.wait.deadline_at) }}</dd></div>
              <div><dt>预算</dt><dd>{{ view.wait.effective_wait_sec }} 秒 · {{ sources[view.wait.timeout_source] }}</dd></div>
            </dl>
            <p v-if="view.begin_ack_at" class="muted mini">分析确认于 {{ timeText(view.begin_ack_at) }}</p>
            <p v-if="view.run_state === 'PAUSED'" class="notice warning">会话已暂停。草稿仍可保存。</p>
            <button type="button" class="text-button" @click="reconnect">刷新状态</button>
          </section>
          <section class="surface rail-card">
            <h2>工程与阶段</h2>
            <p class="project-name">{{ view.project?.name ?? "尚未关联工程" }}</p>
            <p v-if="view.project" class="revision" :title="view.project.project_revision">{{ view.project.project_revision.slice(0, 19) }}…</p>
            <p class="muted mini">会话修订 {{ view.session_revision }}<span v-if="view.plan_version"> · 计划 {{ view.plan_version }}</span></p>
            <ol class="phase-list" aria-label="服务当前阶段">
              <li v-for="[phase, label] in phases" :key="phase" :class="{ current: view.phase === phase }"
                  :aria-current="view.phase === phase ? 'step' : undefined"><span class="phase-dot" />{{ label }}</li>
            </ol>
          </section>
          <section class="surface rail-card">
            <h2>候选故障</h2>
            <p v-if="!view.candidate_summary.length" class="muted mini">暂无候选记录。</p>
            <ul v-else class="candidate-list">
              <li v-for="candidate in view.candidate_summary" :key="candidate.candidate_id">
                <strong>{{ candidate.label }}</strong>
                <small>{{ candidateStates[candidate.state] ?? candidate.state }} · {{ candidate.evidence_ids.length }} 项证据</small>
              </li>
            </ul>
          </section>
        </aside>
        <div class="main-stack">
          <section v-if="recovery" class="surface receipt-card">
            <div class="receipt-icon" aria-hidden="true">✓</div>
            <div>
              <h2>{{ receipt?.event_id === recoveryEvent ? "反馈已持久保存" : "服务已有待处理反馈" }}</h2>
              <p class="mono">{{ recoveryEvent }}</p>
              <details><summary>查看恢复指令</summary><textarea readonly aria-label="恢复指令" :value="recovery" rows="3" /></details>
            </div>
            <button class="button small" type="button" @click="copy(recovery)">复制恢复指令</button>
            <small v-if="copyStatus" role="status">{{ copyStatus }}</small>
          </section>
          <section v-if="view.latest_advice" class="surface advice-card">
            <h2>最新分析建议</h2>
            <p class="prewrap">{{ view.latest_advice }}</p>
          </section>
          <PointLookup v-if="tab === 'points' && view.project?.snapshot_id" :api="api" :project="view.project" :mode="view.data_mode" />
          <ReportPanel v-else-if="tab === 'reports'" :view="view" :api="api" />
          <HistoryPanel v-else-if="tab === 'history'" :page="history" :view="view"
                        :api="api" :archives="archives" @more="moreHistory" />
          <template v-else>
            <section v-if="plan && editor" class="surface task-card">
              <div class="section-head">
                <div><h2>检查任务</h2><p class="muted">已记录 {{ taskProgress.done }} / {{ taskProgress.total }} 项必做任务</p></div>
                <span class="tag" :class="editor.dirty ? 'tag-warning' : 'tag-neutral'" role="status">
                  {{ saving ? "保存中" : conflict ? "草稿冲突" : saveFailed ? "保存失败 · 本机保留"
                    : editor.dirty ? "本机编辑" : editor.draft.draft_revision ? "草稿已保存" : "尚无草稿" }}
                </span>
              </div>
              <p v-if="planChange" class="notice info">{{ planChange }}</p>
              <div v-if="conflict" class="notice warning">
                <strong>草稿修订冲突</strong>
                <p>本机基于修订 {{ editor.draft.draft_revision }}，服务器已到修订 {{ conflict.draft_revision }}。选择后，另一份将存入本机历史。</p>
                <details><summary>查看服务器填写</summary><pre>{{ JSON.stringify(conflict.results, null, 2) }}</pre></details>
                <div class="button-row">
                  <button type="button" class="button small" @click="resolveConflict(false)">采用服务器草稿</button>
                  <button type="button" class="button small" @click="resolveConflict(true)">保留本机编辑</button>
                </div>
              </div>
              <div class="task-nav" aria-label="选择检查任务">
                <button v-for="task in plan.tasks" :key="task.task_id" type="button"
                        :aria-current="currentTask?.task_id === task.task_id ? 'true' : undefined" @click="chooseTask(task.task_id)">
                  <span class="task-dot" :class="{ blocked: task.status === 'BLOCKED', answered: !!results[task.task_id]?.status && results[task.task_id].status !== 'unanswered' }" />
                  <span>{{ task.title }}</span><small>{{ labels[task.task_id] }}</small>
                </button>
              </div>
              <TaskForm v-if="currentTask" :key="plan.plan_version + ':' + currentTask.task_id" :task="currentTask" :plan="plan" :api="api"
                        :result="results[currentTask.task_id]" :numbers="editor.numbers" :statuses="labels" :offline="!online"
                        :busy="submitting || saving" @update="update" @numeric="setNumber" />
              <footer class="task-footer">
                <div v-if="ask && plan.submit_policy.allow_interim" class="field">
                  <label for="consultation">想咨询的问题 <small>必填</small></label>
                  <textarea id="consultation" v-model="question" rows="2" maxlength="8000" @input="persist" />
                </div>
                <p v-if="!online" class="muted">断线时仍可填写。本机保留输入，重连后请先核对修订。</p>
                <p v-else-if="view.pending_event_id" class="muted">反馈处理期间可以保存草稿。普通提交等待当前事件结束。</p>
                <div class="button-row">
                  <button type="button" class="button" :disabled="!online || !editor.dirty || saving || submitting || !!conflict"
                          @click="save()">保存草稿</button>
                  <button v-if="plan.submit_policy.allow_interim && !ask" type="button" class="button"
                          :disabled="!canSubmit || !!ordinary || submitting || saving" @click="ask = true">发起咨询</button>
                  <button v-if="plan.submit_policy.allow_interim && ask" type="button" class="button"
                          :disabled="!canSubmit || !!ordinary || submitting || saving || !question.trim()" @click="submit(true)">发送咨询</button>
                  <button type="button" class="button primary" :disabled="!canSubmit || !!ordinary || submitting || saving"
                          @click="submit(false)">提交本阶段 <span aria-hidden="true">→</span></button>
                </div>
              </footer>
            </section>
            <section v-else class="surface empty-state">
              <h2>{{ view.run_state === "SAFETY_STOPPED" ? "检查已停止" : view.run_state === "FINISHED" ? "会话已结束" : "等待检查计划" }}</h2>
              <p>{{ view.run_state === "SAFETY_STOPPED" ? "请先核对安全原因，再由用户提交复核。"
                : view.run_state === "FINISHED" ? "可查看历史记录和报告。" : "计划由 Codex 发布。发布后工作台将自动更新。" }}</p>
            </section>
            <section v-if="ordinary" class="notice warning action-notice">
              <span>仍待核对上一次提交的回执。重试会沿用原提交编号。</span>
              <button type="button" class="button small" :disabled="!online || submitting" @click="submit(false)">重试原提交</button>
            </section>
            <section v-if="!stopping && (view.run_state === 'SAFETY_STOPPED' || view.run_state === 'ANALYZING')" class="surface review-card">
              <h2>用户复核</h2>
              <p class="muted">确认内容由服务记录，并与当前安全事件或分析关联。</p>
              <form @submit.prevent="confirmReview">
                <label class="field"><span>复核类型</span>
                  <select v-model="reviewKind">
                    <option value="safety" :disabled="view.run_state !== 'SAFETY_STOPPED'">安全复核</option>
                    <option value="finish" :disabled="view.run_state !== 'ANALYZING'">结束确认</option>
                  </select>
                </label>
                <label v-if="reviewKind === 'finish'" class="field"><span>结束原因</span>
                  <select v-model="finishReason">
                    <option value="UNRESOLVED">未解决</option><option value="USER_STOPPED">用户结束</option><option value="RESOLVED">提交复测确认</option>
                  </select>
                </label>
                <label class="field"><span>复核说明</span><textarea v-model="reviewReason" maxlength="8000" rows="2" /></label>
                <button class="button" :disabled="!online || reviewBusy || !reviewReason.trim()
                  || (reviewKind === 'safety' ? view.run_state !== 'SAFETY_STOPPED' : view.run_state !== 'ANALYZING')">确认并记录</button>
              </form>
              <p v-if="reviewMessage" role="status">{{ reviewMessage }}</p>
              <p v-if="reviewId" class="mono">{{ reviewId }}</p>
            </section>
          </template>
        </div>
      </div>
      <dialog ref="safetyDialog" class="safety-dialog" aria-labelledby="safety-title">
        <form @submit.prevent="confirmStop">
          <h2 id="safety-title">提交安全停止</h2>
          <p>服务保存后会停止当前检查并锁定旧分析。</p>
          <label class="field"><span>停止原因</span>
            <textarea v-model="reason" rows="3" maxlength="8000" :disabled="!!stop" autofocus />
          </label>
          <p v-if="stop" class="muted">等待确认上一次安全停止回执。重试沿用原编号。</p>
          <p v-if="issue" class="error-text" role="status">{{ issue }}</p>
          <div class="button-row">
            <button type="button" class="button" @click="safetyDialog?.close()">返回</button>
            <button class="button danger-button" :disabled="stopping || (!reason.trim() && !stop)">
              {{ stop ? "重试安全停止" : "确认安全停止" }}
            </button>
          </div>
        </form>
      </dialog>
    </template>
  </main>
</template>
