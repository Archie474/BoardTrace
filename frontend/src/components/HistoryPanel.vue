<script setup lang="ts">
import { ref } from "vue";
import { describe, timeText, type WorkspaceApi } from "../api/workspace.ts";
import type { Artifact, Draft, HistoryPage, SessionView } from "../contracts/generated/boardtrace.ts";
import { recoveryText, resultText } from "../stores/workspace-model.ts";

const props = defineProps<{
  page?: HistoryPage; view: SessionView; api: WorkspaceApi;
  archives: { title: string; editor: { draft: Draft; numbers: Record<string, string> } }[];
}>();
defineEmits<{ more: [] }>();
const message = ref("");
const busy = ref(false);
const manual = ref("");
const eventLabel: Record<string, string> = {
  intake_submission: "问询反馈", interim_consultation: "阶段咨询", stage_submission: "阶段提交",
  repair_feedback: "维修反馈", verification_feedback: "复测反馈", safety_stop: "安全停止",
};

async function download(artifactId: string, mime: string, name: string) {
  if (busy.value) return;
  busy.value = true;
  message.value = "";
  try {
    const artifact = await props.api.artifact(artifactId);
    if (artifact.session_id !== props.view.session_id || artifact.data_mode !== props.view.data_mode
      || artifact.artifact_id !== artifactId || artifact.mime !== mime) {
      throw new Error("资源与当前会话的授权记录不匹配。");
    }
    const data = await props.api.bytes(artifactId, mime, artifact.size_bytes);
    const url = URL.createObjectURL(data);
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    message.value = describe(error);
  } finally {
    busy.value = false;
  }
}

const formats: Record<string, string> = {
  "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "text/plain": "txt", "text/csv": "csv",
  "text/markdown": "md", "application/json": "json", "application/pdf": "pdf", "application/zip": "zip",
};
function attachment(item: Artifact) {
  void download(item.artifact_id, item.mime, `boardtrace-${item.artifact_id}.${formats[item.mime] ?? "bin"}`);
}

async function copy(event: string) {
  manual.value = recoveryText(props.view.session_id, event);
  try {
    await navigator.clipboard.writeText(manual.value);
    message.value = "恢复指令已复制。";
  } catch {
    message.value = "请手动复制下方恢复指令。";
  }
}
</script>

<template>
  <section class="surface history-panel">
    <div class="section-head">
      <div>
        <h2>诊断历史</h2>
        <p class="muted">查看已保存的计划、反馈、证据及分析。</p>
      </div>
      <span class="tag" :class="view.data_mode === 'mock' ? 'tag-warning' : 'tag-active'">
        {{ view.data_mode === "mock" ? "模拟资料" : "真实会话" }}
      </span>
    </div>
    <h3 v-if="archives.length">本机保留的填写</h3>
    <details v-for="(entry, index) in archives" :key="index" class="history-item">
      <summary>{{ entry.title }} · 计划 {{ entry.editor.draft.plan_version }} · {{ entry.editor.draft.results.length }} 项</summary>
      <p class="muted">历史填写保留原计划绑定。</p>
      <pre>{{ JSON.stringify(entry.editor.draft.results, null, 2) }}</pre>
      <template v-if="Object.keys(entry.editor.numbers).length">
        <p class="muted">本机原始数值输入</p>
        <pre>{{ JSON.stringify(entry.editor.numbers, null, 2) }}</pre>
      </template>
    </details>
    <p v-if="!page?.items.length" class="empty-state">当前暂无已提交的历史记录。</p>
    <details v-for="(item, index) in page?.items" :key="index" class="history-item">
      <template v-if="'analysis_id' in item">
        <summary>分析建议 · {{ item.outcome }}</summary>
        <p class="prewrap">{{ item.advice }}</p>
        <p v-if="item.report_updates.length">{{ item.report_updates.join(" · ") }}</p>
        <small class="muted">关联反馈 {{ item.event_id }}</small>
      </template>
      <template v-else-if="'submitted' in item">
        <summary>证据快照 · {{ eventLabel[item.submitted.event_type] }} · {{ timeText(item.frozen_at) }}</summary>
        <p>{{ item.submitted.results.length }} 项任务结果 · {{ item.submitted.data_mode === "mock" ? "模拟" : "真实" }}</p>
        <p v-for="result in item.submitted.results" :key="result.task_id">{{ resultText[result.status] }} {{ result.reason ?? "" }}</p>
        <pre>{{ JSON.stringify(item.submitted.results, null, 2) }}</pre>
      </template>
      <template v-else-if="'feedback' in item">
        <summary>{{ eventLabel[item.feedback.event_type] }} · {{ timeText(item.created_at) }}</summary>
        <p class="prewrap">{{ item.feedback.question ?? item.feedback.notes }}</p>
        <p class="mono">{{ item.event_id }}</p>
        <button type="button" class="button small" @click="copy(item.event_id)">复制恢复指令</button>
      </template>
      <template v-else-if="'tasks' in item">
        <summary>计划 {{ item.plan_version }} · {{ item.title }}</summary>
        <p class="prewrap">{{ item.summary }}</p>
        <ul><li v-for="task in item.tasks" :key="task.task_id">{{ task.title }}</li></ul>
      </template>
      <template v-else>
        <summary>附件 · {{ item.display_name ?? item.mime }} · {{ timeText(item.created_at) }}</summary>
        <p>{{ item.size_bytes }} 字节 · {{ item.source }}</p>
        <button type="button" class="button small" :disabled="busy" @click="attachment(item)">下载附件</button>
      </template>
    </details>
    <button v-if="page?.next_cursor" type="button" class="button small" @click="$emit('more')">加载更早记录</button>
    <p v-if="message" role="status">{{ message }}</p>
    <textarea v-if="manual" readonly aria-label="事件恢复指令" :value="manual" rows="2" />
  </section>
</template>
