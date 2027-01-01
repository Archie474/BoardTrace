<script setup lang="ts">
import { onScopeDispose, ref, watch } from "vue";
import { ApiError, describe, type WorkspaceApi } from "../api/workspace.ts";
import type { ReportResult, SessionView } from "../contracts/generated/boardtrace.ts";
import { validate } from "../contracts/browser.ts";

const props = defineProps<{ view: SessionView; api: WorkspaceApi }>();
const report = ref<ReportResult>();
const receipt = ref("");
const preview = ref("");
const message = ref("");
const loading = ref(false);
const busy = ref(false);
let request: AbortController | undefined;

function select(value: unknown) {
  if (!validate("ReportResult", value) || value.session_id !== props.view.session_id
    || value.data_mode !== props.view.data_mode || value.session_revision > props.view.session_revision) {
    throw new Error("报告回执与当前会话或修订不匹配。");
  }
  report.value = value;
  preview.value = "";
}

async function refresh() {
  request?.abort();
  const active = new AbortController();
  request = active;
  loading.value = true;
  message.value = "";
  try {
    const latest = await props.api.latestReport(active.signal);
    if (!active.signal.aborted && latest.report_id !== report.value?.report_id) select(latest);
  } catch (error) {
    if (!active.signal.aborted && !(error instanceof ApiError && error.status === 404)) message.value = describe(error);
  } finally {
    if (!active.signal.aborted) loading.value = false;
  }
}

function acceptReceipt() {
  message.value = "";
  try {
    select(JSON.parse(receipt.value));
  } catch (error) {
    message.value = error instanceof SyntaxError ? "请输入完整的 ReportResult JSON 回执。" : describe(error);
  }
}

async function fullReport(selected: ReportResult, format: "markdown" | "json", forPreview: boolean) {
  const id = format === "json" ? selected.json_artifact_id : selected.markdown_artifact_id;
  const mime = format === "json" ? "application/json" : "text/markdown";
  const meta = await props.api.artifact(id);
  if (meta.artifact_id !== id || meta.session_id !== selected.session_id || meta.data_mode !== selected.data_mode
    || meta.source !== "report" || meta.mime !== mime) throw new Error("报告附件与授权元数据不一致。");
  if (forPreview && meta.size_bytes > 512 * 1024) throw new Error("报告超过预览大小，可下载查看完整内容。");
  return props.api.bytes(id, mime, meta.size_bytes);
}

async function openReport(format: "markdown" | "json", action: "download" | "preview" | "share") {
  if (busy.value || !report.value) return;
  const selected = report.value;
  busy.value = true;
  message.value = "";
  try {
    const data = action === "share" ? await props.api.shareReport(selected.report_id, format)
      : await fullReport(selected, format, action === "preview");
    if (action === "preview") {
      const content = await data.text();
      if (selected.report_id === report.value?.report_id) preview.value = content;
    } else {
      const url = URL.createObjectURL(data);
      const link = document.createElement("a");
      link.href = url;
      link.download = `boardtrace-${action === "share" ? "share" : "report"}.${format === "json" ? "json" : "md"}`;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
  } catch (error) {
    message.value = describe(error);
  } finally {
    busy.value = false;
  }
}

watch(() => props.view.session_revision, refresh, { immediate: true });
onScopeDispose(() => request?.abort());
</script>

<template>
  <section class="surface history-panel">
    <div class="section-head">
      <h2>会话报告</h2>
      <span class="tag" :class="view.data_mode === 'mock' ? 'tag-warning' : 'tag-active'">
        {{ view.data_mode === "mock" ? "模拟资料" : "真实会话" }}
      </span>
    </div>
    <div class="report-status">
      <span class="muted">服务记录的结束状态</span>
      <strong>{{ view.finish_reason === "RESOLVED" ? "服务已确认解决" : view.finish_reason === "UNRESOLVED"
        ? "未解决结束" : view.finish_reason === "USER_STOPPED" ? "用户结束" : "会话进行中" }}</strong>
    </div>
    <button type="button" class="button" :disabled="loading" @click="refresh">刷新已保存报告</button>
    <p v-if="!report && !loading">暂无已保存的报告。可在 Codex 生成当前修订的报告。</p>
    <div v-if="report" class="report-actions">
      <span>报告修订 {{ report.session_revision }}</span>
      <div class="button-row">
        <button type="button" class="button" :disabled="busy" @click="openReport('markdown', 'preview')">预览报告</button>
        <button type="button" class="button" :disabled="busy" @click="openReport('markdown', 'download')">下载 Markdown</button>
        <button type="button" class="button" :disabled="busy" @click="openReport('json', 'download')">下载 JSON</button>
      </div>
      <pre v-if="preview" class="prewrap report-preview" aria-label="诊断报告预览">{{ preview }}</pre>
      <p class="muted">分享摘要仅包含模式、阶段、结束状态和分类计数。</p>
      <div class="button-row">
        <button type="button" class="button" :disabled="busy" @click="openReport('markdown', 'share')">下载脱敏 Markdown</button>
        <button type="button" class="button" :disabled="busy" @click="openReport('json', 'share')">下载脱敏 JSON</button>
      </div>
    </div>
    <details class="history-item">
      <summary>使用历史报告回执</summary>
      <label for="report-receipt">报告回执</label>
      <textarea id="report-receipt" v-model="receipt" rows="4" maxlength="4000" placeholder="粘贴 ReportResult JSON" />
      <button type="button" class="button primary" :disabled="!receipt.trim()" @click="acceptReceipt">验证报告回执</button>
    </details>
    <p v-if="message" role="status">{{ message }}</p>
  </section>
</template>
