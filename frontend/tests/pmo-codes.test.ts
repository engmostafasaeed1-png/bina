import { describe, expect, it } from "vitest";

import codes from "@/lib/pmo-codes.json";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

// lib/pmo-codes.json is the list of every code in backend app/pmo/reasons.py (and the report's
// flag codes); the backend test test_frontend_code_list_matches_reasons keeps it in step. Here,
// every one of those codes must have EN and AR text.
const text = (messages: typeof en, group: "codes" | "flags", code: string): unknown =>
  (messages.pmo[group] as Record<string, string>)[code];

describe("PMO codes in words", () => {
  const groups = Object.entries(codes) as [string, string[]][];

  it("the code list is not empty and has no duplicates", () => {
    const all = groups.filter(([g]) => g !== "flags").flatMap(([, list]) => list);
    expect(all.length).toBeGreaterThan(60);
    expect(new Set(all).size).toBe(all.length);
  });

  it.each(groups)("every %s code has EN and AR text", (group, list) => {
    const where = group === "flags" ? "flags" : "codes";
    const missing = list.flatMap((code) =>
      (
        [
          ["en", en],
          ["ar", ar],
        ] as const
      )
        .filter(([, m]) => {
          const said = text(m, where, code);
          return typeof said !== "string" || said.trim() === "";
        })
        .map(([lang]) => `${lang}:${code}`),
    );
    expect(missing).toEqual([]);
  });

  it("names no code that the backend does not have", () => {
    const known = new Set(groups.filter(([g]) => g !== "flags").flatMap(([, list]) => list));
    expect(Object.keys(en.pmo.codes).filter((c) => !known.has(c))).toEqual([]);
    expect(Object.keys(ar.pmo.codes).sort()).toEqual(Object.keys(en.pmo.codes).sort());
  });

  it("the Arabic text is Arabic", () => {
    for (const said of Object.values(ar.pmo.codes)) expect(said).toMatch(/[؀-ۿ]/);
  });
});
