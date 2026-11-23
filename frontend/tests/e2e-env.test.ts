import { describe, expect, it } from "vitest";

import { assertFakeAiBackend } from "@/e2e/env";

// The e2e run must never reach the real Claude API (playwright.config.ts calls this at load).
describe("e2e fake AI backend guard", () => {
  it("refuses a non-fake backend with a clear message", () => {
    expect(() => assertFakeAiBackend({ BINA_AI_BACKEND: "claude" })).toThrow(
      /e2e needs the fake AI backend, but BINA_AI_BACKEND is "claude" in the environment/,
    );
  });

  it("accepts fake", () => {
    expect(() => assertFakeAiBackend({ BINA_AI_BACKEND: "fake" })).not.toThrow();
  });
});
