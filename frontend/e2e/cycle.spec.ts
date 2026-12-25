import { test, expect } from "@playwright/test";
import { register } from "./helpers";

test.describe("cycle", () => {
  test("connect hh.ru → start cycle → assert 'запуск' in SSE log", async ({ page }) => {
    await register(page);

    // Connect hh.ru (R1, fake hash) via the settings page. The backend only
    // stores the resume hash (no CDP), so this is fast and browser-free.
    await page.getByRole("link", { name: "Настройки" }).click();
    await expect(page.getByRole("heading", { name: "Настройки", exact: true })).toBeVisible();
    await page.locator("#hh-R1-hash").fill("e2e-fake-hash-1234567890abcdef");
    await page.getByRole("button", { name: "Подключить" }).click();
    await expect(page.getByText("hh.ru подключён")).toBeVisible();

    // Back to the dashboard and start the cycle.
    await page.getByRole("link", { name: "Дашборд" }).click();
    await expect(page.getByRole("heading", { name: "Дашборд", exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Запустить цикл" }).click();

    // The active-job card appears and the SSE log shows the "started" step.
    // The real cycle keeps running in the background (it may hit hh.ru); we
    // only assert that the job was accepted and started, then let it go.
    // heading (не getByText): родительский .card тоже содержит текст → strict-mode.
    await expect(page.getByRole("heading", { name: "Активный цикл" })).toBeVisible();
    // Скоринг по div.job-log: кнопка в состоянии starting показывает «Запускаем…»,
    // где «запуск» — подстрока; без скоупинга ассерт ложно матчит кнопку.
    await expect(page.locator("div.job-log").getByText("запуск")).toBeVisible();
  });
});
