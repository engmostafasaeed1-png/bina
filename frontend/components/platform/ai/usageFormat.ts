"use client";

import { useLocale, useTranslations } from "next-intl";
import { useMemo } from "react";

import { AI_JOBS, type AiJob } from "@/lib/platform-api";

/** Places a cost is shown with. */
const COST_PLACES = 4;

/**
 * A decimal string rounded half-up to `places`, in plain digits ("12.345678" → "12.3457"),
 * by string and integer arithmetic only: a cost is never turned into a float.
 */
export function roundDecimal(value: string, places = COST_PLACES): string | null {
  const m = /^(-?)(\d+)(?:\.(\d*))?$/.exec(value.trim());
  if (!m) return null;
  const [, sign, whole, fraction = ""] = m;
  const padded = (fraction + "0".repeat(places + 1)).slice(0, places + 1);
  let scaled = BigInt(whole + padded.slice(0, places));
  if (Number(padded[places]) >= 5) scaled += BigInt(1);
  const digits = scaled.toString().padStart(places + 1, "0");
  const out = `${digits.slice(0, -places)}.${digits.slice(-places)}`;
  return sign && /[1-9]/.test(out) ? `-${out}` : out;
}

/** The current calendar month in UTC, `YYYY-MM`. */
export function currentMonth(now = new Date()): string {
  return `${now.getUTCFullYear()}-${String(now.getUTCMonth() + 1).padStart(2, "0")}`;
}

/** `YYYY-MM-DD` or `YYYY-MM` as a UTC date (for formatting only). */
function utcDate(text: string): Date | null {
  const m = /^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(text);
  if (!m) return null;
  return new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, m[3] ? Number(m[3]) : 1));
}

/**
 * The Token use screen's formats, in the page's locale with Latin digits (as the rest of the
 * console): counts grouped with the locale's separators, costs to four places, UTC dates.
 */
export function useUsageFormat() {
  const locale = useLocale() === "ar" ? "ar" : "en";
  const tJobs = useTranslations("platform.ai.jobs");
  return useMemo(() => {
    const tag = `${locale}-u-nu-latn`;
    const counts = new Intl.NumberFormat(tag);
    const decimalMark = counts.formatToParts(1.5).find((p) => p.type === "decimal")?.value ?? ".";
    const dayFormat = new Intl.DateTimeFormat(tag, { dateStyle: "medium", timeZone: "UTC" });
    const monthFormat = new Intl.DateTimeFormat(tag, {
      month: "long",
      year: "numeric",
      timeZone: "UTC",
    });
    const monthNameFormat = new Intl.DateTimeFormat(tag, { month: "long", timeZone: "UTC" });
    const atFormat = new Intl.DateTimeFormat(tag, {
      dateStyle: "medium",
      timeStyle: "short",
      timeZone: "UTC",
    });
    return {
      count: (n: number) => counts.format(n),
      /** A decimal-string cost to four places; the whole part grouped as a BigInt. */
      usd: (value: string) => {
        const rounded = roundDecimal(value);
        if (rounded === null) return value;
        const negative = rounded.startsWith("-");
        const [whole, fraction] = (negative ? rounded.slice(1) : rounded).split(".");
        return `${negative ? "-" : ""}${counts.format(BigInt(whole))}${decimalMark}${fraction}`;
      },
      day: (key: string) => {
        const d = utcDate(key);
        return d ? dayFormat.format(d) : key;
      },
      month: (key: string) => {
        const d = utcDate(key);
        return d ? monthFormat.format(d) : key;
      },
      monthName: (number: number) =>
        monthNameFormat.format(new Date(Date.UTC(2000, number - 1, 1))),
      at: (iso: string) => {
        const d = new Date(iso);
        return Number.isNaN(d.getTime()) ? iso : atFormat.format(d);
      },
      year: (y: number) => String(y),
      job: (job: string) =>
        (AI_JOBS as readonly string[]).includes(job) ? tJobs(job as AiJob) : job,
    };
  }, [locale, tJobs]);
}

export type UsageFormat = ReturnType<typeof useUsageFormat>;
