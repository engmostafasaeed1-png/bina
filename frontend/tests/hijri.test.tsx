import { describe, expect, it } from "vitest";

import { formatDual, formatDualTimestamp, formatHijriDayMonth, toHijri } from "@/lib/hijri";

// Expected strings are the backend's own output: backend/tests/notices/test_calendar.py
// (test_format_dual_en_and_ar) and app.notices.calendar.format_dual run on the same dates.
const BACKEND_SAMPLES = [
  ["2027-03-03", "en", "3 Mar 2027 (24 Ramadan 1448)"],
  ["2027-03-03", "ar", "3 مارس 2027م (24 رمضان 1448هـ)"],
  ["2026-08-13", "en", "13 Aug 2026 (30 Safar 1448)"],
  ["2026-08-13", "ar", "13 أغسطس 2026م (30 صفر 1448هـ)"],
  ["2026-09-12", "en", "12 Sep 2026 (1 Rabiʻ al-Akhir 1448)"],
  ["2026-09-12", "ar", "12 سبتمبر 2026م (1 ربيع الآخر 1448هـ)"],
] as const;

describe("formatDual", () => {
  it.each(BACKEND_SAMPLES)(
    "formatDual matches backend samples (%s, %s)",
    (iso, locale, expected) => {
      expect(formatDual(iso, locale)).toBe(expected);
    },
  );

  it("also matches the backend for 20 Jan 2026 (1 Shaʻban 1447)", () => {
    expect(formatDual("2026-01-20", "en")).toBe("20 Jan 2026 (1 Shaʻban 1447)");
    expect(formatDual("2026-01-20", "ar")).toBe("20 يناير 2026م (1 شعبان 1447هـ)");
  });

  it("does not shift the day in any time zone (date only, no clock)", () => {
    expect(formatDual("2026-12-31", "en").startsWith("31 Dec 2026 (")).toBe(true);
    expect(formatDual("2026-01-01", "en").startsWith("1 Jan 2026 (")).toBe(true);
  });

  it("rejects a value that is not an ISO date", () => {
    expect(() => formatDual("03/03/2027", "en")).toThrow();
    expect(() => formatDual("2027-02-30", "en")).toThrow();
  });

  // ICU's Umm al-Qura data says 30 Rabiʻ al-Awwal 1451 here; the official table (backend) says 1 Rabiʻ al-Akhir.
  it("follows the official table where ICU differs (backend format_dual output)", () => {
    expect(formatDual("2029-08-11", "en")).toBe("11 Aug 2029 (1 Rabiʻ al-Akhir 1451)");
    expect(formatDual("2029-08-11", "ar")).toBe("11 أغسطس 2029م (1 ربيع الآخر 1451هـ)");
  });

  it("covers the backend's range and fails outside it, as the backend does", () => {
    expect(toHijri("1924-08-01")).toEqual({ year: 1343, month: 1, day: 1 });
    expect(formatDual("2077-11-16", "en")).toBe("16 Nov 2077 (30 Dhu al-Hijjah 1500)");
    expect(() => formatDual("1924-07-31", "en")).toThrow(RangeError);
    expect(() => formatDual("2077-11-17", "ar")).toThrow(RangeError);
  });

  it("formats a timestamp by the user's calendar day", () => {
    const local = new Date(2027, 2, 3, 23, 30).toISOString();
    expect(formatDualTimestamp(local, "en")).toBe("3 Mar 2027 (24 Ramadan 1448)");
  });
});

describe("formatHijriDayMonth", () => {
  it("is the day and month of the dual date, without the year", () => {
    expect(formatHijriDayMonth("2027-03-03", "en")).toBe("24 Ramadan");
    expect(formatHijriDayMonth("2027-03-03", "ar")).toBe("24 رمضان");
  });
});
