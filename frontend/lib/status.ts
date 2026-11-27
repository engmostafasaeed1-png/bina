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
