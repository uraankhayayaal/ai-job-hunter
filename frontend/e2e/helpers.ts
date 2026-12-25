import type { Page } from "@playwright/test";

export const PASSWORD = "secret-pass-123";

export function randomEmail(): string {
  return `e2e_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}@example.com`;
}

/** Register a fresh user via the UI and land on the dashboard (/lk). */
export async function register(page: Page): Promise<string> {
  const email = randomEmail();
  await page.goto("/register");
  await page.locator("#email").fill(email);
  await page.locator("#password").fill(PASSWORD);
  await page.locator("#password2").fill(PASSWORD);
  await page.getByRole("button", { name: "Зарегистрироваться" }).click();
  await page.waitForURL("**/lk");
  return email;
}
