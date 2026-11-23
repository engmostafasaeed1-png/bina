import { defineConfig, devices } from "@playwright/test";

import { assertFakeAiBackend } from "./e2e/env";
import { STORAGE_STATE } from "./e2e/paths";

assertFakeAiBackend(); // fail fast: the specs must never reach the real Claude API

// Needs the Docker services (db, s3, keycloak) up. `uv` must be on PATH for the backend server.
// Browsers: set PLAYWRIGHT_BROWSERS_PATH if Chromium is not in the default location.
export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  use: { baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000" },
  projects: [
    { name: "setup", testMatch: /auth\.setup\.ts/ },
    {
      name: "chromium",
      testIgnore: /auth\.setup\.ts/,
      use: { ...devices["Desktop Chrome"], storageState: STORAGE_STATE },
      dependencies: ["setup"],
    },
  ],
  webServer: [
    {
      command: "uv run python -m uvicorn app.main:create_app --factory --port 8000",
      cwd: "../backend",
      url: "http://localhost:8000/health",
      env: { BINA_AI_BACKEND: "fake" },
      // CI always starts a fresh backend with the env above; locally a running one is reused.
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
    },
    {
      command: "pnpm dev",
      url: "http://localhost:3000",
      reuseExistingServer: true,
      timeout: 120_000,
    },
  ],
});
