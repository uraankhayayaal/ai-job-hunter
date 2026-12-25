import { defineConfig } from "@playwright/test";

// E2E-порты: выделенные, чтобы не конфликтовать с dev-стеком (8001/3001).
const backendPort = process.env.E2E_BACKEND_PORT ?? "8010";
const frontendPort = process.env.E2E_FRONTEND_PORT ?? "3010";

// process.env — { [k: string]: string | undefined }; webServer.env ждёт string.
const baseEnv = Object.fromEntries(
  Object.entries(process.env).filter(([, v]) => v !== undefined),
) as Record<string, string>;

export default defineConfig({
  testDir: "./e2e",
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 2 : 0,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: `http://localhost:${frontendPort}`,
    trace: "on-first-retry",
    video: "off",
  },
  webServer: [
    {
      command: "bash e2e/start_backend.sh",
      url: `http://localhost:${backendPort}/healthz`,
      reuseExistingServer: !process.env.CI,
      timeout: 180_000,
      env: { ...baseEnv },
    },
    {
      command: "bash e2e/start_frontend.sh",
      url: `http://localhost:${frontendPort}/healthz`,
      reuseExistingServer: !process.env.CI,
      timeout: 300_000,
      env: {
        ...baseEnv,
        E2E_BACKEND_PORT: backendPort,
        E2E_FRONTEND_PORT: frontendPort,
      },
    },
  ],
});
