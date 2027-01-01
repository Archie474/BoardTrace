import { expect, test } from "@playwright/test";
import { mkdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { createMock } from "./mock-server.mjs";

async function screenshot(page, name) {
  if (process.env.BOARDTRACE_SCREENSHOTS !== "1") return;
  const directory = new URL("../../docs/screenshots/", import.meta.url);
  await mkdir(directory, { recursive: true });
  await page.screenshot({ path: fileURLToPath(new URL(name + ".png", directory)), fullPage: true, animations: "disabled" });
}

test("mock workbench renders measured and blocked forms, annotated and unknown locations", async ({ page }) => {
  const mock = await createMock();
  try {
    await page.goto(mock.url);
    await expect(page.getByRole("heading", { name: "模拟电源检查", exact: true })).toBeVisible();
    await expect(page.getByText("模拟数据", { exact: true })).toBeVisible();
    await expect(page.getByLabel("方向")).toBeVisible();
    await page.getByRole("button", { name: /核对模拟电源输出/ }).click();
    await expect(page.getByRole("textbox", { name: /^输出/ })).toHaveValue("0");
    await expect(page.getByText("原始记录 · 0 V")).toBeVisible();
    await expect(page.getByLabel("已确认的测点标注")).toBeVisible();
    await page.getByRole("button", { name: "放大", exact: true }).click();
    await expect(page.getByText("125%", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "复位", exact: true }).click();
    await screenshot(page, "T03-测量工作区");

    await page.getByRole("button", { name: /复核未定位测点/ }).click();
    await expect(page.getByText("缺少经过确认的 PCB 面和坐标", { exact: false })).toBeVisible();
    await expect(page.getByRole("img", { name: "模拟板卡 · 待定位参考图" })).toBeVisible();
    await expect(page.getByText("未定位 · 请按位号", { exact: false })).toBeVisible();
    await expect(page.getByLabel("已确认的测点标注")).toHaveCount(0);
    await expect(page.getByRole("textbox", { name: /^输出/ })).toHaveCount(0);
    await page.setViewportSize({ width: 440, height: 900 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(440);
    await screenshot(page, "T03-窄屏未定位");
  } finally {
    await mock.close();
  }
});

test("mock reconnect keeps unsent raw values and accepts a late consultation", async ({ page }) => {
  const mock = await createMock();
  try {
    await page.goto(mock.url);
    await page.getByRole("button", { name: /核对模拟电源输出/ }).click();
    mock.timeout();
    await expect(page.getByText("等待已截止", { exact: true })).toBeVisible();
    mock.disconnect();
    await expect(page.getByText("连接状态未知", { exact: true })).toBeVisible();
    await page.getByRole("textbox", { name: /^输出/ }).fill("-12.00");
    await page.getByLabel("结果状态").selectOption("unavailable");
    await expect(page.getByLabel("说明原因")).toBeVisible();
    await page.reload();
    await page.getByRole("button", { name: /核对模拟电源输出/ }).click();
    await expect(page.getByRole("textbox", { name: /^输出/ })).toHaveValue("-12.00");
    await expect(page.getByLabel("结果状态")).toHaveValue("unavailable");
    await page.getByLabel("说明原因").fill("合成连接测试，当前无法测量。");
    mock.reconnect();
    await page.getByRole("button", { name: "刷新状态", exact: true }).click();
    await expect(page.getByText("已连接", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "发起咨询" }).click();
    await page.getByLabel("想咨询的问题").fill("如何补齐模拟定位资料？");
    await page.getByRole("button", { name: "发送咨询" }).click();
    await expect(page.getByText("反馈已保存，待恢复")).toBeVisible();
    expect(mock.recordings).toHaveLength(1);
    const event = mock.recordings[0].feedback;
    expect(event.event_type).toBe("interim_consultation");
    expect(event.results[0].values.reading.raw_text).toBe("-12.00");
    expect(event.results[0].values.reading.value).toBe(-12);
    await expect(page.getByRole("button", { name: "复制恢复指令" })).toBeVisible();
    await expect(page.getByText("AI 已接收，分析中")).toHaveCount(0);
  } finally {
    await mock.close();
  }
});
