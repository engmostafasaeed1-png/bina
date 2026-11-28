/** The look of a notice: a tinted card with a coloured edge, per tone. */
export const NOTICE = {
  error:
    "rounded-[var(--radius-ctl)] border border-s-4 border-line border-s-coral bg-tint-red p-3 text-sm text-on-red",
  info: "rounded-[var(--radius-ctl)] border border-s-4 border-line border-s-lapis bg-tint-lapis p-3 text-sm text-on-lapis",
  warn: "rounded-[var(--radius-ctl)] border border-s-4 border-line border-s-amber bg-tint-amber p-3 text-sm text-on-amber",
  ok: "rounded-[var(--radius-ctl)] border border-s-4 border-line border-s-green bg-tint-green p-3 text-sm text-on-green",
} as const;
