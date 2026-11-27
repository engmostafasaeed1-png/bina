export type Tone = "red" | "amber" | "green" | "lapis" | "grey";

/** Performance index (CPI/SPI): below 0.95 is red, 0.95 to 0.99 amber, otherwise neutral. */
export function indexTone(value: string | null): "red" | "amber" | "neutral" {
  if (value === null || value.trim() === "") return "neutral";
  const n = Number(value);
  if (!Number.isFinite(n)) return "neutral";
  if (n < 0.95) return "red";
  if (n < 1) return "amber";
  return "neutral";
}

export const TONE_DOT: Record<Tone, string> = {
  red: "bg-coral",
  amber: "bg-amber",
  green: "bg-green",
  lapis: "bg-lapis",
  grey: "bg-muted",
};

export type ScheduleStatus = {
  tone: "red" | "amber" | "green" | null;
  wordsKey:
    "late" | "behindPlan" | "slightlyBehind" | "onTime" | "noEarnedValue" | "noSchedule" | null;
  days?: number;
};

/**
 * The one schedule status of a project, for the Portfolio's Schedule cell and the project
 * Overview's hero pill and Schedule tile alike. Red when days late are known and positive or
 * the index is below 0.95; amber for an index from 0.95 to 0.99; green ("on time") only when
 * the index is 1.00 or above (or there is none) and the lateness is known and not positive.
 * With no index and no lateness, it says whether a schedule was imported at all.
 */
export function scheduleStatus({
  spi,
  daysLate,
  hasSchedule,
}: {
  spi: string | null;
  daysLate: number | null;
  hasSchedule: boolean;
}): ScheduleStatus {
  const index = indexTone(spi);
  const hasIndex = spi !== null && spi.trim() !== "" && Number.isFinite(Number(spi));
  if (daysLate !== null && daysLate > 0) return { tone: "red", wordsKey: "late", days: daysLate };
  if (index === "red") return { tone: "red", wordsKey: "behindPlan" };
  if (index === "amber") return { tone: "amber", wordsKey: "slightlyBehind" };
  if (daysLate !== null) return { tone: "green", wordsKey: "onTime" };
  if (!hasIndex) return { tone: null, wordsKey: hasSchedule ? "noEarnedValue" : "noSchedule" };
  return { tone: null, wordsKey: null };
}
