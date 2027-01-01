<template>
  <a class="skip-link" href="#main">跳到页面内容</a>
  <header class="topbar">
    <div class="shell topbar-inner">
      <RouterLink to="/" class="brand"><span class="brand-mark" aria-hidden="true"><i /><i /><i /></span>BoardTrace</RouterLink>
      <span class="topbar-label">板诊工作台</span>
      <RouterLink to="/" class="topbar-home">打开会话 <span aria-hidden="true">↗</span></RouterLink>
    </div>
  </header>
  <RouterView v-slot="{ Component, route }">
    <component :is="Component" :key="route.path" />
  </RouterView>
</template>
