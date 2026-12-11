import { defineConfig, devices } from "@playwright/test";

import { assertFakeAiBackend } from "./e2e/env";
import { STORAGE_STATE } from "./e2e/paths";

assertFakeAiBackend(); // fail fast: the specs must never reach the real Claude API

// Needs the Docker services (db, s3, keycloak) up. `uv` must be on PATH for the backend server.
// Browsers: set PLAYWRIGHT_BROWSERS_PATH if Chromium is not in the default location.
// The backend's address. Locally another port can be used when 8000 is taken (E2E_API_PORT=8001
// reuses a backend already running there; the portal must point at it through BINA_API_URL).
const API_PORT = process.env.E2E_API_PORT ?? "8000";

export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  use: { baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000" },
  projects: [
    { name: "setup", testMatch: /auth\.setup\.ts/ },
    // Uploads tenant A's licence and seats ali and pat, as ali (licence.setup.ts). The portal's
    // menus and home page follow the licence, so every spec below needs it on a fresh database.
    {
      name: "licence-setup",
      testMatch: /licence\.setup\.ts/,
      use: { storageState: STORAGE_STATE },
      dependencies: ["setup"],
    },
    {
      name: "chromium",
      testIgnore: /(auth|licence)\.setup\.ts/,
      use: { ...devices["Desktop Chrome"], storageState: STORAGE_STATE },
      dependencies: ["licence-setup"],
    },
  ],
  webServer: [
    {
      command: `uv run python -m uvicorn app.main:create_app --factory --port ${API_PORT}`,
      cwd: "../backend",
      url: `http://localhost:${API_PORT}/health`,
      env: { BINA_AI_BACKEND: "fake" },
      // CI always starts a fresh backend with the env above; locally a running one is reused.
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
    },
    {
      // CI builds the frontend first and runs the production server, so the speed budgets
      // (e2e/speed.spec.ts) measure the app, not `next dev`'s on-demand compiling. Locally the
      // dev server is used, and a running one is reused.
      command: process.env.CI ? "pnpm start" : "pnpm dev",
      url: "http://localhost:3000",
      reuseExistingServer: true,
      timeout: 120_000,
    },
  ],
});
