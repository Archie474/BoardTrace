import { createApp } from "vue";
import { createRouter, createWebHistory } from "vue-router";
import App from "./App.vue";
import HomePage from "./pages/HomePage.vue";
import WorkspacePage from "./pages/WorkspacePage.vue";
import "./style.css";

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/", component: HomePage },
    { path: "/workspace/:sid", component: WorkspacePage },
    { path: "/:other(.*)", redirect: "/" },
  ],
});

createApp(App).use(router).mount("#app");
