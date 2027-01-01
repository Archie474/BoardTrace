<script setup lang="ts">
import { computed } from "vue";
import type { Field, Measurement, Values } from "../contracts/generated/boardtrace.ts";
import { numericValue } from "../stores/workspace-model.ts";

const props = defineProps<{ field: Field; id: string; value?: Values[string]; raw?: string; offline?: boolean }>();
const emit = defineEmits<{
  update: [value: Values[string] | undefined]; numeric: [raw: string]; upload: [file: File];
}>();
const measurement = computed(() => props.value && typeof props.value === "object" && !Array.isArray(props.value)
  ? props.value as Measurement : undefined);
const shownNumber = computed(() => {
  if (props.raw !== undefined) return props.raw;
  if (measurement.value?.state === "measured") {
    const { value, raw_text } = measurement.value;
    return numericValue(raw_text) === value ? raw_text : String(value);
  }
  return typeof props.value === "number" ? String(props.value) : "";
});
const invalid = computed(() => !!shownNumber.value.trim() && numericValue(shownNumber.value) === null
  && measurement.value?.state !== "unknown");
const text = computed(() => typeof props.value === "string" ? props.value : "");
const valueOf = (event: Event) => (event.target as HTMLInputElement).value;

function editNumber(event: Event) {
  const raw = valueOf(event);
  emit("numeric", raw);
  const value = numericValue(raw);
  if (value === null) emit("update", undefined);
  else if (props.field.type === "measurement" && props.field.unit) {
    emit("update", { raw_text: raw, value, state: "measured", unit: props.field.unit });
  } else emit("update", value);
}

function toggle(option: string, event: Event) {
  const selected = Array.isArray(props.value) ? props.value : [];
  emit("update", (event.target as HTMLInputElement).checked
    ? [...selected, option] : selected.filter((item) => item !== option));
}

function selectFile(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (file) emit("upload", file);
  input.value = "";
}
</script>

<template>
  <fieldset v-if="field.type === 'multi_select' || field.type === 'checkbox'" class="field choices">
    <legend>{{ field.label }} <small v-if="field.required">必填</small></legend>
    <div v-if="field.type === 'multi_select'" class="option-row">
      <label v-for="option in field.options" :key="option" class="option">
        <input type="checkbox" :checked="Array.isArray(value) && value.includes(option)" @change="toggle(option, $event)">
        {{ option }}
      </label>
    </div>
    <div v-else class="option-row">
      <label v-for="choice in [true, false]" :key="String(choice)" class="option">
        <input type="radio" :name="id" :checked="value === choice" @change="emit('update', choice)">
        {{ choice ? "是" : "否" }}
      </label>
    </div>
    <small v-if="field.help_text" class="muted">{{ field.help_text }}</small>
  </fieldset>
  <div v-else-if="field.type === 'readonly' || field.type === 'visual_reference'" class="field">
    <strong>{{ field.label }}</strong>
    <p class="muted">{{ field.help_text ?? (field.type === 'visual_reference' ? "见该任务的定位资料。" : "此字段供阅读。") }}</p>
  </div>
  <div v-else class="field">
    <label :for="id">{{ field.label }} <small v-if="field.required">必填</small></label>
    <select v-if="field.type === 'single_select'" :id="id" :value="text"
            @change="emit('update', valueOf($event) || undefined)">
      <option value="">请选择</option>
      <option v-for="option in field.options" :key="option">{{ option }}</option>
    </select>
    <textarea v-else-if="field.type === 'textarea'" :id="id" rows="3" maxlength="8000" :value="text"
              @input="emit('update', valueOf($event) || undefined)" />
    <input v-else-if="field.type === 'text'" :id="id" type="text" maxlength="8000" :value="text"
           @input="emit('update', valueOf($event) || undefined)">
    <div v-else-if="field.type === 'number' || field.type === 'measurement'" class="number-field">
      <input :id="id" type="text" inputmode="decimal" maxlength="120" :value="shownNumber"
             :aria-invalid="invalid" :aria-describedby="invalid ? id + '-error' : undefined" @input="editNumber">
      <span v-if="field.unit" class="unit">{{ field.unit }}</span>
    </div>
    <template v-else-if="field.type === 'attachment'">
      <input :id="id" type="file" accept="image/png,image/jpeg,image/webp,application/json,text/plain,text/csv"
             :disabled="offline" @change="selectFile">
      <small v-if="Array.isArray(value)" class="muted">{{ value.length }} 个附件已上传</small>
    </template>
    <p v-else class="muted">此字段类型暂不支持输入。</p>
    <small v-if="invalid" :id="id + '-error'" class="error-text">请输入有限数值，原始文本已保留。</small>
    <small v-if="measurement?.state === 'unknown'" class="muted">已有未知读数 · {{ measurement.reason }}</small>
    <small v-if="measurement?.raw_text && measurement.raw_text !== shownNumber" class="muted">原始记录 · {{ measurement.raw_text }}</small>
    <small v-if="field.help_text" class="muted">{{ field.help_text }}</small>
  </div>
</template>
