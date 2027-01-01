import { defineConfig } from "@playwright/test";

const baseURL = process.env.BOARDTRACE_UI_TEST_URL;

export default defineConfig({
  testDir: "tests",
  timeout: 40_000,
  workers: 1,
  reporter: "list",
  outputDir: process.env.BOARDTRACE_UI_TEST_OUTPUT ?? "../.runtime/t03-playwright",
  use: {
    baseURL,
    channel: process.env.BOARDTRACE_BROWSER_CHANNEL ?? (process.platform === "win32" ? "msedge" : "chromium"),
    viewport: { width: 1440, height: 1100 },
    trace: "retain-on-failure",
  },
});
