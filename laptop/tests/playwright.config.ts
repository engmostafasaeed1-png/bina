import { defineConfig, devices } from "@playwright/test";

// The laptop smoke test: runs against the live laptop stack (https://<address>), not a dev
// server. Run it with laptop/tests/run-smoke.ps1 (see laptop/SMOKE.md).
// ignoreHTTPSErrors is for this smoke config only: Caddy signs the stack's certificate with its
// own internal CA, which this headless browser has not been told to trust.
export default defineConfig({
  testDir: ".",
  testMatch: /laptop-smoke\.spec\.ts/,
  workers: 1,
  timeout: 90_000,
  expect: { timeout: 20_000 },
  reporter: [["list"]],
  use: {
    baseURL: `https://${process.env.SMOKE_ADDRESS ?? "localhost"}`,
    ignoreHTTPSErrors: true,
    ...devices["Desktop Chrome"],
  },
});
