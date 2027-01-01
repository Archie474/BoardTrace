<script setup lang="ts">
import { computed, ref, shallowRef } from "vue";
import { describe, type WorkspaceApi } from "../api/workspace.ts";
import type { Field, Instrument1, StagePlan, Task, TaskResult, Values } from "../contracts/generated/boardtrace.ts";
import { emptyResult, powerText, resultText, safetyText } from "../stores/workspace-model.ts";
import FieldInput from "./FieldInput.vue";
import VisualPreview from "./VisualPreview.vue";

const props = defineProps<{
  task: Task; plan: StagePlan; api: WorkspaceApi; result?: TaskResult; numbers: Record<string, string>;
  offline: boolean; busy: boolean; statuses: Record<string, string>;
}>();
const emit = defineEmits<{ update: [result: TaskResult]; numeric: [task: string, field: string, raw: string] }>();
const result = computed(() => props.result ?? emptyResult(props.task));
const point = computed(() => props.task.test_point);
const blocked = computed(() => props.task.status === "BLOCKED");
const needsReason = computed(() => ["unknown", "unavailable", "skipped", "blocked"].includes(result.value.status));
const completed = computed(() => ["normal", "abnormal"].includes(result.value.status));
const uploadInProgress = ref(false);
const uploadMessage = ref("");
const retry = shallowRef<{ file: File; field?: Field; id: string }>();
const previewId = ref("");
const textValue = (event: Event) => (event.target as HTMLInputElement).value;
const update = (change: Partial<TaskResult>) => emit("update", { ...result.value, ...change });
const statusOptions = computed(() => Object.entries(resultText).filter(([name]) =>
  blocked.value ? !["normal", "abnormal"].includes(name) : name !== "blocked"));
const instrumentNames: Record<string, string> = {
  visual: "目检", multimeter: "万用表", bench_supply: "台式电源", oscilloscope: "示波器", logic_analyzer: "逻辑分析仪",
  function_generator: "信号发生器", thermal_probe: "温度探头", serial: "串口",
};
const riskNames = { LOW: "低", MEDIUM: "中", HIGH: "高", UNKNOWN: "未知" };
const kinds = { questionnaire: "问卷", measurement: "测量", visual_inspection: "目检", functional_check: "功能检查" };
const mappingLabels: Record<string, string> = {
  confirmed: "位号映射已确认", partial: "部分映射", ambiguous: "映射不明确", inaccessible: "无法接触", unknown: "未定位",
};

function setField(name: string, value: Values[string] | undefined) {
  const values = { ...result.value.values };
  if (value === undefined) delete values[name];
  else values[name] = value;
  const change: Partial<TaskResult> = { values };
  if (props.task.kind === "questionnaire" && result.value.status === "unanswered" && value !== undefined) change.status = "normal";
  update(change);
}

function toggleSafety(item: NonNullable<TaskResult["confirmed_safety"]>[number], event: Event) {
  const old = result.value.confirmed_safety ?? [];
  update({ confirmed_safety: (event.target as HTMLInputElement).checked ? [...old, item] : old.filter((key) => key !== item) });
}

async function upload(file: File, field?: Field, id = crypto.randomUUID() as string) {
  if (uploadInProgress.value) return;
  if (file.size > 4 * 1024 * 1024) {
    uploadMessage.value = "附件超过 4 MiB。请缩小后重新选择。";
    return;
  }
  uploadInProgress.value = true;
  uploadMessage.value = "";
  retry.value = { file, field, id };
  const project = props.plan.project_revision;
  try {
    const artifact = await props.api.upload(file, project, id);
    if (artifact.session_id !== props.api.sid || artifact.project_revision !== project || artifact.project_revision !== props.plan.project_revision
      || artifact.data_mode !== props.plan.data_mode) throw new Error("上传回执和当前工程不一致，请重新核对。");
    const values = { ...result.value.values };
    const existing = field && values[field.field_id];
    if (field) values[field.field_id] = [...new Set([...(Array.isArray(existing) ? existing : []), artifact.artifact_id])];
    update({ values, attachment_ids: [...new Set([...result.value.attachment_ids, artifact.artifact_id])] });
    if (artifact.mime.startsWith("image/")) previewId.value = artifact.artifact_id;
    retry.value = undefined;
    uploadMessage.value = "附件已上传并关联任务草稿。";
  } catch (error) {
    uploadMessage.value = describe(error);
  } finally {
    uploadInProgress.value = false;
  }
}

function choosePhoto(event: Event) {
  const input = event.target as HTMLInputElement;
  if (input.files?.[0]) void upload(input.files[0]);
  input.value = "";
}
</script>

<template>
  <article class="task-form" :aria-labelledby="'task-' + task.task_id">
    <header class="task-header">
      <div>
        <div class="meta-row">
          <span class="tag" :class="blocked ? 'tag-danger' : 'tag-active'">{{ blocked ? "阻塞" : kinds[task.kind] }}</span>
          <span class="muted">{{ task.required ? "必做任务" : "可选任务" }}</span>
        </div>
        <h3 :id="'task-' + task.task_id">{{ task.title }}</h3>
      </div>
      <div v-if="point?.refdes" class="ref-chip">{{ point.refdes }}<span v-if="point.pin"> / {{ point.pin }}</span></div>
    </header>
    <p v-if="blocked" class="notice danger" role="note">{{ task.block_reason }}</p>
    <dl v-if="task.kind !== 'questionnaire' || point" class="spec-grid">
      <div><dt>仪器及档位</dt><dd>{{ task.instrument.map((name) => instrumentNames[name] ?? name).join(" / ") || "待确认" }}</dd>
        <small v-if="task.instrument_setting">{{ task.instrument_setting }}</small></div>
      <div><dt>计划供电条件</dt><dd>{{ powerText[task.power_state] }}</dd></div>
      <div><dt>风险与能力</dt><dd>{{ riskNames[task.risk_level] ?? task.risk_level }}风险</dd>
        <small>{{ blocked ? "受安全门控" : task.capability_status === 'available' ? "计划声明可用" : "能力待核实" }}</small></div>
      <div v-if="point"><dt>网络 / 参考点</dt><dd>{{ point.net ?? "未知" }} / {{ point.reference_net ?? "未知" }}</dd></div>
    </dl>
    <div v-if="point" class="location-tip">
      <strong>{{ mappingLabels[point.mapping_status] ?? "未定位" }}</strong>
      <span>{{ [point.refdes, point.pin && '引脚 ' + point.pin, point.net].filter(Boolean).join(' · ') || "无授权定位信息" }}</span>
      <small v-if="!task.visual_refs.length || point.mapping_status !== 'confirmed'">未提供精确图像坐标。请在 EDA 中按位号、引脚或网络搜索。</small>
    </div>
    <div v-if="task.depends_on.length" class="task-context">
      <strong>依赖任务</strong>
      <ul><li v-for="id in task.depends_on" :key="id">{{ plan.tasks.find((item) => item.task_id === id)?.title }} · {{ statuses[id] ?? "待填写" }}</li></ul>
    </div>
    <div v-if="!blocked && task.instructions.length" class="task-context">
      <strong>{{ task.kind === "questionnaire" ? "填写说明" : "操作说明" }}</strong>
      <ol><li v-for="(instruction, index) in task.instructions" :key="index">{{ instruction }}</li></ol>
    </div>
    <div v-if="task.conditions.length || task.kind !== 'questionnaire'" class="task-context expectation">
      <strong>预期结果</strong>
      <p v-if="task.expected.type === 'range'">{{ task.expected.minimum }} 至 {{ task.expected.maximum }} {{ task.expected.unit }}</p>
      <p>{{ task.expected.type === 'unknown' ? "未知 · " : "" }}{{ task.expected.description }}</p>
      <small v-if="task.expected.source_ids.length">来源编号 {{ task.expected.source_ids.join(" · ") }}</small>
      <small v-for="condition in task.conditions" :key="condition">工况 · {{ condition }}</small>
      <small v-if="task.on_abnormal">异常时 · {{ task.on_abnormal }}</small>
    </div>
    <VisualPreview v-for="(visual, index) in task.visual_refs" :key="visual.artifact_id + ':' + index"
                   :api="api" :artifact-id="visual.artifact_id" :reference="visual"
                   :project="plan.project_revision" :mode="plan.data_mode" :confirmed-point="!point || point.mapping_status === 'confirmed'" />
    <fieldset class="result-editor" :disabled="busy">
      <legend>记录结果</legend>
      <div class="field">
        <label :for="'status-' + task.task_id">结果状态</label>
        <select :id="'status-' + task.task_id" :value="result.status" @change="update({ status: textValue($event) as TaskResult['status'] })">
          <option v-for="[value, label] in statusOptions" :key="value" :value="value">{{ label }}</option>
        </select>
      </div>
      <div v-if="needsReason" class="field">
        <label :for="'reason-' + task.task_id">说明原因 <small>必填</small></label>
        <textarea :id="'reason-' + task.task_id" :value="result.reason ?? ''" maxlength="8000" rows="2"
                  @input="update({ reason: textValue($event) || null })" />
      </div>
      <template v-if="!blocked">
        <div v-if="task.kind !== 'questionnaire' && task.instrument.length" class="field">
          <label :for="'instrument-' + task.task_id">实际使用仪器 <small v-if="completed">必填</small></label>
          <select :id="'instrument-' + task.task_id" :value="result.instrument ?? ''"
                  @change="update({ instrument: (textValue($event) || null) as Instrument1 })">
            <option value="">请选择</option>
            <option v-for="instrument in task.instrument" :key="instrument" :value="instrument">
              {{ instrumentNames[instrument] ?? instrument }}
            </option>
          </select>
        </div>
        <fieldset v-if="task.safety_prerequisites.length" class="field safety-checks">
          <legend>实测前置确认</legend>
          <label v-for="condition in task.safety_prerequisites" :key="condition" class="option">
            <input type="checkbox" :checked="result.confirmed_safety?.includes(condition)" @change="toggleSafety(condition, $event)">
            {{ safetyText[condition] }}
          </label>
        </fieldset>
        <FieldInput v-for="field in task.input_fields" :id="task.task_id + '-' + field.field_id" :key="field.field_id"
                    :field="field" :value="result.values[field.field_id]" :raw="numbers[task.task_id + '/' + field.field_id]"
                    :offline="offline || uploadInProgress" @update="setField(field.field_id, $event)"
                    @numeric="emit('numeric', task.task_id, field.field_id, $event)" @upload="upload($event, field)" />
        <div v-if="task.kind !== 'questionnaire'" class="field">
          <label :for="'conditions-' + task.task_id">读数说明或实际工况</label>
          <input :id="'conditions-' + task.task_id" maxlength="8000" :value="result.conditions?.description ?? ''"
                 @input="update({ conditions: { ...result.conditions, description: textValue($event) || null } })">
        </div>
      </template>
      <div class="field">
        <label :for="'photo-' + task.task_id">上传照片</label>
        <input :id="'photo-' + task.task_id" type="file" accept="image/png,image/jpeg,image/webp"
               :disabled="offline || uploadInProgress" @change="choosePhoto">
        <small v-if="result.attachment_ids.length" class="muted">已关联 {{ result.attachment_ids.length }} 个附件</small>
      </div>
      <p v-if="uploadMessage" role="status">{{ uploadMessage }}</p>
      <button v-if="retry" type="button" class="button small" :disabled="offline || uploadInProgress"
              @click="upload(retry.file, retry.field, retry.id)">重试上传</button>
    </fieldset>
    <VisualPreview v-if="previewId" :api="api" :artifact-id="previewId" :project="plan.project_revision" :mode="plan.data_mode" />
  </article>
</template>
