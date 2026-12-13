import { describe, expect, it } from "vitest";

import { daysBetween, localDay } from "@/lib/days";
import { filterQuery, listQuery } from "@/lib/pmo-api";
import { matchesSearch } from "@/lib/search";
import { filtersText } from "@/lib/useListFilters";
import { cardChange, cardsMatch } from "@/lib/useSummary";

describe("localDay", () => {
  it("is the browser's calendar day, padded", () => {
    expect(localDay(new Date(2026, 0, 5, 23, 59))).toBe("2026-01-05");
    expect(localDay(new Date(2026, 10, 27, 0, 0))).toBe("2026-11-27");
  });
});

describe("daysBetween", () => {
  it("counts whole days between two dates, reading only the day", () => {
    expect(daysBetween("2026-11-27", "2026-11-27")).toBe(0);
    expect(daysBetween("2026-11-27", "2026-12-27")).toBe(30);
    expect(daysBetween("2026-11-27", "2026-11-26")).toBe(-1);
    expect(daysBetween("2026-03-28T23:00:00", "2026-03-30T01:00:00Z")).toBe(2);
  });

  it("is NaN for a date it cannot read", () => {
    expect(daysBetween("soon", "2026-11-27")).toBeNaN();
  });
});

describe("matchesSearch", () => {
  it("keeps all on an empty search and skips missing words", () => {
    expect(matchesSearch("  ", "x")).toBe(true);
    expect(matchesSearch("ab", null, undefined, "xAbx")).toBe(true);
    expect(matchesSearch("ab", null)).toBe(false);
  });
});

describe("filterQuery", () => {
  it("trims the filters and leaves blank ones out", () => {
    expect(filterQuery({ q: "  tower ", category: "", from: undefined })).toBe("?q=tower");
    expect(filterQuery({})).toBe("");
  });

  it("is what listQuery starts from", () => {
    expect(listQuery({ q: " a " }, 50, 25)).toBe("q=a&limit=25&offset=50");
  });
});

describe("filtersText", () => {
  it("lists the keys' values in order, empty for a missing one", () => {
    expect(filtersText(["a", "b", "c"], { c: "3", a: "1" })).toBe('["1","","3"]');
  });
});

describe("card filters", () => {
  const keys = ["status", "due"] as const;

  it("a card matches only when the card filters are exactly its own", () => {
    expect(cardsMatch(keys, { status: "awaiting", q: "x" }, { status: "awaiting" })).toBe(true);
    expect(cardsMatch(keys, { status: "awaiting", due: "7d" }, { status: "awaiting" })).toBe(
      false,
    );
  });

  it("a click clears every card filter, then sets its own unless it was pressed", () => {
    expect(cardChange(keys, { due: "7d" }, false)).toEqual({ status: null, due: "7d" });
    expect(cardChange(keys, { due: "7d" }, true)).toEqual({ status: null, due: null });
  });
});
