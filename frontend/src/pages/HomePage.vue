<script setup lang="ts">
import { computed, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { describe, exchange, uuid } from "../api/workspace.ts";

const route = useRoute();
const router = useRouter();
const sid = ref(typeof route.query.session === "string" ? route.query.session : "");
const ticket = ref("");
const error = ref("");
const busy = ref(false);
const recents = computed(() => {
  try {
    const items: unknown = JSON.parse(localStorage.getItem("boardtrace.recents.1") ?? "[]");
    return Array.isArray(items) ? items.filter((item) => typeof item === "string" && uuid.test(item)) as string[] : [];
  } catch {
    return [];
  }
});

async function enter() {
  error.value = "";
  if (busy.value) return;
  const entered = sid.value.trim();
  if (entered && !uuid.test(entered)) {
    error.value = "请输入有效的会话 ID。";
    return;
  }
  if (!ticket.value.trim()) {
    if (entered) await router.push("/workspace/" + entered);
    return;
  }
  busy.value = true;
  try {
    const context = await exchange(ticket.value.trim());
    ticket.value = "";
    if (entered && entered !== context.session_id) {
      sid.value = context.session_id;
      error.value = "票据已授权另一会话。请核对会话 ID，再打开工作台。";
      return;
    }
    await router.push("/workspace/" + context.session_id);
  } catch (failure) {
    error.value = describe(failure);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <main id="main" class="home shell">
    <div class="home-intro">
      <p class="eyebrow"><span class="connection-dot" /> 本地诊断</p>
      <h1>板诊工作台</h1>
      <p>打开 Codex 创建的诊断会话。集中填写检查结果、查看证据，并跟踪分析进度。</p>
      <div class="home-diagram" aria-hidden="true">
        <div class="trace trace-one" /><div class="trace trace-two" /><div class="trace trace-three" />
        <div class="chip-art"><i /><i /><i /><i /><i /><i /><i /><i /><i /></div>
      </div>
    </div>
    <section class="surface enter-card">
      <h2>打开会话</h2>
      <form @submit.prevent="enter">
        <div class="field">
          <label for="session-id">会话 ID</label>
          <input id="session-id" v-model="sid" maxlength="36" autocomplete="off" spellcheck="false" placeholder="从 Codex 复制会话 ID">
        </div>
        <div class="field">
          <label for="session-ticket">一次性授权票据</label>
          <input id="session-ticket" v-model="ticket" type="password" maxlength="43" autocomplete="off"
                 placeholder="首次访问或授权失效时填写">
        </div>
        <p v-if="error" class="notice danger" role="alert">{{ error }}</p>
        <button class="button primary" :disabled="busy || (!sid.trim() && !ticket.trim())">打开工作台 <span aria-hidden="true">→</span></button>
      </form>
      <div v-if="recents.length" class="recent">
        <h3>最近授权</h3>
        <RouterLink v-for="id in recents" :key="id" :to="'/workspace/' + id" class="mono recent-link">{{ id }}</RouterLink>
      </div>
    </section>
  </main>
</template>
