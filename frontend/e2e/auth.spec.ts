import { test, expect } from "@playwright/test";
import { register } from "./helpers";

test.describe("auth", () => {
  test("register → dashboard → navigate all pages → logout", async ({ page }) => {
    const email = await register(page);

    // Dashboard loaded, user email shown in the sidebar.
    await expect(page.getByRole("heading", { name: "Дашборд", exact: true })).toBeVisible();
    await expect(page.getByText(email)).toBeVisible();

    // All nav links present.
    for (const label of ["Вакансии", "Отклики", "Резюме", "Настройки"]) {
      await expect(page.getByRole("link", { name: label })).toBeVisible();
    }

    // Navigate to each section and assert its heading (exact: не матчить h2-подзаголовки).
    await page.getByRole("link", { name: "Вакансии" }).click();
    await expect(page.getByRole("heading", { name: "Вакансии", exact: true })).toBeVisible();

    await page.getByRole("link", { name: "Отклики" }).click();
    await expect(page.getByRole("heading", { name: "Отклики", exact: true })).toBeVisible();

    await page.getByRole("link", { name: "Резюме" }).click();
    await expect(page.getByRole("heading", { name: "Резюме", exact: true })).toBeVisible();

    await page.getByRole("link", { name: "Настройки" }).click();
    await expect(page.getByRole("heading", { name: "Настройки", exact: true })).toBeVisible();

    // Logout returns to the login page.
    await page.getByRole("button", { name: "Выйти" }).click();
    await page.waitForURL("**/login");
  });
});
