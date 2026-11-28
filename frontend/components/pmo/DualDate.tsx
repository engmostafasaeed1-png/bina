"use client";

import { useLocale } from "next-intl";

import { formatDual, formatDualTimestamp } from "@/lib/hijri";

/** The text of a `DualDate` (for a sentence or a chart label): a date or P6 timestamp's day. */
export function dualDateText(value: string, locale: "en" | "ar"): string {
  try {
    return formatDual(value.slice(0, 10), locale);
  } catch {
    return value;
  }
}

/**
 * A date in both calendars. Dates and P6's naive timestamps (project-local, never converted)
 * show their calendar day as written (`value.slice(0, 10)`); only a real point in time
 * (`timestamp`: created_at, finished_at) is placed in the user's zone first.
 */
export function DualDate({
  value,
  timestamp = false,
}: {
  value: string | null | undefined;
  timestamp?: boolean;
}) {
  const locale = useLocale() === "ar" ? "ar" : "en";
  if (!value) return null;
  let text: string;
  try {
    text = timestamp ? formatDualTimestamp(value, locale) : formatDual(value.slice(0, 10), locale);
  } catch {
    text = value; // outside the Hijri table, or not a date: show it as the backend sent it
  }
  return <time dateTime={value}>{text}</time>;
}
