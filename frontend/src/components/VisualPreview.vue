<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { describe, type WorkspaceApi } from "../api/workspace.ts";
import type { Artifact, StagePlan, VisualReference } from "../contracts/generated/boardtrace.ts";

const props = defineProps<{
  api: WorkspaceApi; artifactId: string; reference?: VisualReference;
  project: StagePlan["project_revision"]; mode: StagePlan["data_mode"]; confirmedPoint?: boolean;
}>();
const metadata = ref<Artifact>();
const url = ref("");
const fault = ref("");
const box = ref<HTMLElement>();
const width = ref(0);
const height = ref(0);
const zoom = ref(1);
let drag: { pointer: number; x: number; y: number; left: number; top: number } | undefined;

watch(() => [props.artifactId, props.project, props.mode] as const, async ([id, project, mode], _old, cleanup) => {
  const abort = new AbortController();
  cleanup(() => abort.abort());
  url.value = "";
  fault.value = "";
  metadata.value = undefined;
  width.value = 0;
  zoom.value = 1;
  try {
    const artifact = await props.api.artifact(id, abort.signal);
    if (artifact.artifact_id !== id || artifact.session_id !== props.api.sid || artifact.data_mode !== mode
      || artifact.project_revision !== project
      || !["image/png", "image/jpeg", "image/webp"].includes(artifact.mime)) {
      throw new Error("没有与当前工程和资料来源匹配的授权图片。");
    }
    const bytes = await props.api.bytes(id, artifact.mime, artifact.size_bytes, abort.signal);
    const image = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(new Error("图片无法读取。"));
      reader.readAsDataURL(bytes);
    });
    if (abort.signal.aborted) return;
    url.value = image;
    metadata.value = artifact;
  } catch (error) {
    if (!abort.signal.aborted) fault.value = describe(error);
  }
}, { immediate: true });

const marker = computed(() => {
  const reference = props.reference;
  const details = reference?.overlay;
  if (!details || reference.mapping_status !== "confirmed" || props.confirmedPoint === false || !metadata.value
    || reference.project_revision !== props.project || width.value <= 0 || height.value <= 0) return null;
  const transform: unknown[] = details.transform;
  const point: unknown[] = details.point;
  if (!vector(transform, 6) || !vector(point, 2)) return null;
  const [a, b, c, d, e, f] = transform;
  const [x, y] = point;
  const px = a * x + c * y + e;
  const py = b * x + d * y + f;
  if (!Number.isFinite(px) || !Number.isFinite(py) || px < 0 || px >= width.value || py < 0 || py >= height.value
    || !Number.isFinite(a * d - b * c) || a * d === b * c) return null;
  return { left: `${px / width.value * 100}%`, top: `${py / height.value * 100}%` };
});

function vector(value: unknown[], length: number): value is number[] {
  return value.length === length && value.every((item) => typeof item === "number" && Number.isFinite(item));
}

function imageLoaded(event: Event) {
  const image = event.target as HTMLImageElement;
  width.value = image.naturalWidth;
  height.value = image.naturalHeight;
}

function startPan(event: PointerEvent) {
  if (!box.value || event.pointerType !== "mouse" || event.button !== 0) return;
  drag = { pointer: event.pointerId, x: event.clientX, y: event.clientY, left: box.value.scrollLeft, top: box.value.scrollTop };
  box.value.setPointerCapture(event.pointerId);
}

function pan(event: PointerEvent) {
  if (box.value && drag?.pointer === event.pointerId) {
    box.value.scrollLeft = drag.left - (event.clientX - drag.x);
    box.value.scrollTop = drag.top - (event.clientY - drag.y);
  }
}

function reset() {
  zoom.value = 1;
  box.value?.scrollTo(0, 0);
}
</script>

<template>
  <figure class="visual-preview">
    <figcaption>{{ reference?.label ?? "用户附件预览" }}</figcaption>
    <p v-if="fault" class="muted">{{ fault }} 可按位号、引脚或网络搜索。</p>
    <p v-else-if="!url" class="muted">正在读取授权图片…</p>
    <template v-else>
      <div ref="box" class="image-box" tabindex="0" aria-label="图片预览，可用方向键滚动"
           @pointerdown="startPan" @pointermove="pan" @pointerup="drag = undefined" @pointercancel="drag = undefined">
        <div class="image-plane" :style="{ width: width ? Math.round(Math.min(640, width) * zoom) + 'px' : '100%' }">
          <img :src="url" :alt="reference?.label ?? '已授权的用户图片'" draggable="false"
               @load="imageLoaded" @error="fault = '图片解码失败。'">
          <span v-if="marker" class="point-marker" :style="marker" aria-label="已确认的测点标注" />
        </div>
      </div>
      <div class="image-tools">
        <div class="button-row compact">
          <button type="button" class="button small" :disabled="zoom <= .5" @click="zoom -= .25">缩小</button>
          <button type="button" class="button small" :disabled="zoom >= 4" @click="zoom += .25">放大</button>
          <button type="button" class="button small" @click="reset">复位</button>
        </div>
        <small>{{ Math.round(zoom * 100) }}%</small>
      </div>
      <small class="muted">
        {{ metadata?.data_mode === "mock" ? "模拟图片" : "真实会话图片" }} ·
        {{ metadata?.source === "user_upload" ? "用户上传" : metadata?.source === "eda_capture" ? "EDA 截取" : "样例资源" }}
      </small>
      <small v-if="marker && reference?.overlay" class="muted">
        {{ reference.overlay.coordinate_frame }} · {{ reference.overlay.side }} · {{ reference.overlay.layer ?? "未提供层" }}
      </small>
      <small v-else class="muted">未定位 · 请按位号、引脚或网络搜索，图片未标注精确坐标。</small>
    </template>
  </figure>
</template>
