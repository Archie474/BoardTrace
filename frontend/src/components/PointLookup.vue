<script setup lang="ts">
import { computed, onScopeDispose, ref, watch } from "vue";
import { describe, type WorkspaceApi } from "../api/workspace.ts";
import type { LocationResult, ProjectBinding, SessionView } from "../contracts/generated/boardtrace.ts";
import VisualPreview from "./VisualPreview.vue";

const props = defineProps<{ api: WorkspaceApi; project: ProjectBinding; mode: SessionView["data_mode"] }>();
const refdes = ref("");
const pin = ref("");
const net = ref("");
const result = ref<LocationResult>();
const chosen = ref(0);
const busy = ref(false);
const failure = ref("");
let active: AbortController | undefined;
const code = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$/;
const location = computed(() => result.value?.locations[chosen.value]);
const visual = computed(() => {
  const point = location.value;
  if (point?.mapping_status === "confirmed" && point.artifact_id) {
    const exact = result.value?.visuals.find((ref) => ref.artifact_id === point.artifact_id
      && ref.mapping_status === "confirmed" && ref.overlay?.side === point.side
      && ref.overlay.layer === point.layer && ref.overlay.coordinate_frame === point.coordinate_frame
      && ref.overlay.point[0] === point.x && ref.overlay.point[1] === point.y);
    if (exact) return exact;
  }
  return result.value?.visuals.find((ref) => ref.mapping_status !== "confirmed" && !ref.overlay);
});

watch(() => props.project.snapshot_id, () => {
  active?.abort();
  result.value = undefined;
  failure.value = "";
  busy.value = false;
});
onScopeDispose(() => active?.abort());

async function lookup() {
  active?.abort();
  busy.value = false;
  result.value = undefined;
  failure.value = "";
  const selectors = Object.fromEntries(Object.entries({
    refdes: refdes.value.trim(), pin_number: pin.value.trim(), net_id: net.value.trim(),
  }).filter(([, value]) => value));
  if (!Object.keys(selectors).length || Object.values(selectors).some((value) => !code.test(value))) {
    failure.value = "请输入有效的位号、脚号或网络 ID。";
    return;
  }
  const abort = new AbortController();
  active = abort;
  const { snapshot_id, project_revision } = props.project;
  if (!snapshot_id) return;
  busy.value = true;
  try {
    const response = await props.api.locations(snapshot_id, selectors, abort.signal);
    if (response.snapshot_id !== snapshot_id || response.project_revision !== project_revision
      || response.data_mode !== props.mode) throw new Error("定位结果与当前工程快照不一致，请刷新后重试。");
    if (!abort.signal.aborted) {
      result.value = response;
      chosen.value = 0;
    }
  } catch (error) {
    if (!abort.signal.aborted) failure.value = describe(error);
  } finally {
    if (!abort.signal.aborted) busy.value = false;
  }
}
</script>

<template>
  <section class="surface point-lookup">
    <h2>测点定位</h2>
    <p class="muted">{{ project.name }} · {{ project.project_revision }}</p>
    <form class="point-search" @submit.prevent="lookup">
      <label>器件位号 <input v-model="refdes" maxlength="96" placeholder="U1"></label>
      <label>引脚号 <input v-model="pin" maxlength="96" placeholder="1"></label>
      <label>网络 ID <input v-model="net" maxlength="96" placeholder="GND"></label>
      <button class="button primary" :disabled="busy">查询</button>
    </form>
    <p v-if="failure" role="alert">{{ failure }}</p>
    <p v-else-if="busy" role="status">正在查询当前快照…</p>
    <template v-else-if="result">
      <p v-if="!result.locations.length">没有匹配的引脚记录。请核对位号、脚号或网络 ID。</p>
      <label v-if="result.locations.length > 1">匹配的引脚
        <select v-model="chosen">
          <option v-for="(item, i) in result.locations" :key="i" :value="i">
            {{ item.refdes }}.{{ item.pin_number }} · {{ item.mapping_status === "confirmed" ? "已定位" : "未定位" }}
          </option>
        </select>
      </label>
      <p v-if="location" role="status">
        {{ location.refdes }}.{{ location.pin_number }} ·
        <template v-if="location.mapping_status === 'confirmed'">
          {{ location.side === 'top' ? '顶面' : location.side === 'bottom' ? '底面' : '内层' }}
          {{ location.layer }} · ({{ location.x }}, {{ location.y }}) {{ location.unit }} · 焊盘 {{ location.pad_id }}
        </template>
        <template v-else>未定位，请按位号、引脚或网络在 EDA 中查找。</template>
      </p>
      <VisualPreview v-if="visual" :api="api" :artifact-id="visual.artifact_id" :reference="visual"
                     :project="project.project_revision" :mode="mode" :confirmed-point="location?.mapping_status === 'confirmed'" />
      <details v-if="result.warnings.length">
        <summary>来源与定位说明</summary>
        <ul><li v-for="(warning, i) in result.warnings" :key="i">{{ warning }}</li></ul>
      </details>
    </template>
  </section>
</template>
