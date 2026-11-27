import { describe, expect, it } from "vitest";

import { indexTone, scheduleStatus } from "@/lib/status";

describe("indexTone", () => {
  it("maps performance indices to tones", () => {
    expect(indexTone("0.94")).toBe("red");
    expect(indexTone("0.95")).toBe("amber");
    expect(indexTone("0.99")).toBe("amber");
    expect(indexTone("1.00")).toBe("neutral");
    expect(indexTone(null)).toBe("neutral");
    expect(indexTone("")).toBe("neutral");
    expect(indexTone("  ")).toBe("neutral");
  });
});

describe("scheduleStatus", () => {
  it.each([
    // [spi, daysLate, hasSchedule, expected]
    // lateness known and positive: red, the days, whatever the index
    ["1.02", 12, true, { tone: "red", wordsKey: "late", days: 12 }],
    ["0.80", 3, true, { tone: "red", wordsKey: "late", days: 3 }],
    [null, 12, true, { tone: "red", wordsKey: "late", days: 12 }],
    [null, 1, false, { tone: "red", wordsKey: "late", days: 1 }],
    // a red index never reads on time
    ["0.80", 0, true, { tone: "red", wordsKey: "behindPlan" }],
    ["0.80", -5, true, { tone: "red", wordsKey: "behindPlan" }],
    ["0.80", null, true, { tone: "red", wordsKey: "behindPlan" }],
    ["0.94", 0, true, { tone: "red", wordsKey: "behindPlan" }],
    // 0.95 to 0.99 is amber
    ["0.95", 0, true, { tone: "amber", wordsKey: "slightlyBehind" }],
    ["0.99", -3, true, { tone: "amber", wordsKey: "slightlyBehind" }],
    ["0.97", null, true, { tone: "amber", wordsKey: "slightlyBehind" }],
    // green only from 1.00 with a known lateness of 0 or less
    ["1.00", 0, true, { tone: "green", wordsKey: "onTime" }],
    ["1.02", 0, true, { tone: "green", wordsKey: "onTime" }],
    ["1.02", -4, true, { tone: "green", wordsKey: "onTime" }],
    ["1.00", null, true, { tone: null, wordsKey: null }],
    ["1.02", null, true, { tone: null, wordsKey: null }],
    // no index: green when the lateness is known and not positive
    [null, 0, true, { tone: "green", wordsKey: "onTime" }],
    [null, -2, true, { tone: "green", wordsKey: "onTime" }],
    // no index, no lateness: whether a schedule was imported
    [null, null, true, { tone: null, wordsKey: "noEarnedValue" }],
    [null, null, false, { tone: null, wordsKey: "noSchedule" }],
  ] as const)("spi %s, days late %s, schedule %s", (spi, daysLate, hasSchedule, expected) => {
    expect(scheduleStatus({ spi, daysLate, hasSchedule })).toEqual(expected);
  });

  it("treats an empty or junk index as none", () => {
    expect(scheduleStatus({ spi: "", daysLate: null, hasSchedule: false })).toEqual({
      tone: null,
      wordsKey: "noSchedule",
    });
    expect(scheduleStatus({ spi: "x", daysLate: null, hasSchedule: true })).toEqual({
      tone: null,
      wordsKey: "noEarnedValue",
    });
  });
});
