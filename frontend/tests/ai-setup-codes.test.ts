import { describe, expect, it } from "vitest";

import { QUESTION_ERROR_CODES } from "@/lib/api";
import { DRAFT_FAILURE_CODES, LETTER_FAILURE_CODES } from "@/lib/notices-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

// The backend fails closed with these codes when a company may not use the AI (no key, AI
// switched off, or the month's spend limit reached). Every screen that shows AI errors must
// say them in both languages, not fall back to "unavailable, try again".
const SETUP_CODES = ["no_ai_key", "ai_off", "spend_cap_reached"] as const;

// The new AI reasons (Plan 08): the router's set-up codes, quote-and-verify's refusal and a
// scanned document that only Claude can read. Every company screen that shows AI failures says
// them in words, in both languages.
const NEW_CODES = [
  "answer_not_verified",
  "scanned_needs_claude",
  "provider_not_passed",
  "provider_off",
] as const;
// Link suggestions need no accuracy pass and send no document: only the router's two codes.
const LINK_CODES = ["provider_off", "provider_not_passed"] as const;
const NEW_MAPS = [
  ["ask.notices", NEW_CODES, QUESTION_ERROR_CODES, en.ask.notices, ar.ask.notices],
  ["letters.failed", NEW_CODES, LETTER_FAILURE_CODES, en.letters.failed, ar.letters.failed],
  ["draft.failed", NEW_CODES, DRAFT_FAILURE_CODES, en.draft.failed, ar.draft.failed],
  ["pmo.codes", LINK_CODES, LINK_CODES, en.pmo.codes, ar.pmo.codes],
] as const;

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

  it.each(NEW_MAPS)("%s says the new AI reasons in EN and AR", (_, codes, known, enMap, arMap) => {
    for (const code of codes) {
      expect(known as readonly string[]).toContain(code);
      const said = (enMap as Record<string, string>)[code];
      expect(said).toBeTruthy();
      expect((arMap as Record<string, string>)[code]).toMatch(/[؀-ۿ]/);
      // a company user cannot act on the console's own words
      expect(said).not.toMatch(/accuracy|console|routing|provider/i);
    }
  });

  it("says what the spec says", () => {
    expect(en.ask.notices.no_ai_key).toBe("AI is not set up for this company.");
    expect(en.ask.notices.ai_off).toBe("AI is switched off for this company.");
    expect(en.ask.notices.spend_cap_reached).toBe("This month's AI spend limit is reached.");
    expect(en.ask.notices.answer_not_verified).toMatch(
      /^The answer could not be verified against the document/,
    );
    expect(en.ask.notices.scanned_needs_claude).toMatch(/^This document is scanned and needs Claude/);
  });
});
