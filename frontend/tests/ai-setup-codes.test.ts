import { describe, expect, it } from "vitest";

import { QUESTION_ERROR_CODES } from "@/lib/api";
import { DRAFT_FAILURE_CODES, LETTER_FAILURE_CODES } from "@/lib/notices-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

// The backend fails closed with these codes when a company may not use the AI (no key, AI
// switched off, or the month's spend limit reached). Every screen that shows AI errors must
// say them in both languages, not fall back to "unavailable, try again".
const SETUP_CODES = ["no_ai_key", "ai_off", "spend_cap_reached"] as const;

const MAPS = [
  ["ask.notices", QUESTION_ERROR_CODES, en.ask.notices, ar.ask.notices],
  ["letters.failed", LETTER_FAILURE_CODES, en.letters.failed, ar.letters.failed],
  ["draft.failed", DRAFT_FAILURE_CODES, en.draft.failed, ar.draft.failed],
  ["pmo.codes", SETUP_CODES, en.pmo.codes, ar.pmo.codes],
] as const;

describe("AI set-up codes", () => {
  it.each(MAPS)("%s knows every code in EN and AR", (_, known, enMap, arMap) => {
    for (const code of SETUP_CODES) {
      expect(known as readonly string[]).toContain(code);
      expect((enMap as Record<string, string>)[code]).toBeTruthy();
      expect((arMap as Record<string, string>)[code]).toMatch(/[؀-ۿ]/);
    }
  });

  it("says what the spec says", () => {
    expect(en.ask.notices.no_ai_key).toBe("AI is not set up for this company.");
    expect(en.ask.notices.ai_off).toBe("AI is switched off for this company.");
    expect(en.ask.notices.spend_cap_reached).toBe("This month's AI spend limit is reached.");
  });
});
