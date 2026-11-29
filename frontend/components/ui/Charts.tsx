"use client";

import { BarChart3, ChevronDown } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useEffect, useId, useState, type ReactNode } from "react";

import { TONE_DOT, type Tone } from "@/lib/status";

/**
 * A screen's charts: bars, a ring and columns per month, drawn by hand so they follow the
 * app's colours and its direction in Arabic. Every figure is also written out as text, and a
 * bar or a ring's part with `onSelect` is a filter button, like the cards above the list.
 */

export type ChartItem = {
  key: string;
  label: string;
  value: number;
  tone: Tone;
  /** The figure as written, when it is not the value itself ("+14 days"). */
  text?: string;
  /** Makes the bar (or the ring's part) a filter button; `pressed` says whether it is on. */
  onSelect?: () => void;
  pressed?: boolean;
};

export const TONE_STROKE: Record<Tone, string> = {
  red: "var(--color-coral)",
  amber: "var(--color-amber)",
  green: "var(--color-green)",
  lapis: "var(--color-lapis)",
  grey: "var(--color-muted)",
};

/** How many rows fall in each group, in the order the groups are first met. */
export function countBy<T>(rows: readonly T[], group: (row: T) => string | null | undefined) {
  const counts = new Map<string, number>();
  for (const row of rows) {
    const k = group(row);
    if (k === null || k === undefined || k === "") continue;
    counts.set(k, (counts.get(k) ?? 0) + 1);
  }
  return counts;
}

/** `YYYY-MM` of a date's month, in UTC (dates come as ISO text). */
const monthKey = (d: Date) =>
  `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;

/**
 * The last `months` months up to `now`, oldest first, with how many of the dates fall in
 * each; dates outside them (or not dates) are left out.
 */
export function monthBuckets(
  dates: readonly (string | null | undefined)[],
  months: number,
  now: Date = new Date(),
): { key: string; count: number }[] {
  const buckets: { key: string; count: number }[] = [];
  for (let i = months - 1; i >= 0; i--) {
    const d = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - i, 1));
    buckets.push({ key: monthKey(d), count: 0 });
  }
  const at = new Map(buckets.map((b) => [b.key, b]));
  for (const value of dates) {
    if (!value) continue;
    const time = Date.parse(value);
    if (Number.isNaN(time)) continue;
    const bucket = at.get(monthKey(new Date(time)));
    if (bucket) bucket.count += 1;
  }
  return buckets;
}

function useNumber() {
  const locale = useLocale();
  return new Intl.NumberFormat(`${locale}-u-nu-latn`);
}

const FOCUS = "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis";

/** One chart's frame: a title and the chart below it. */
export function ChartCard({
  title,
  children,
  testId,
}: {
  title: string;
  children: ReactNode;
  testId?: string;
}) {
  const id = useId();
  return (
    <figure
      aria-labelledby={id}
      data-testid={testId}
      className="min-w-0 rounded-[var(--radius-card)] border border-line bg-surface p-4"
    >
      <figcaption id={id} className="mb-3 text-sm font-medium text-text">
        {title}
      </figcaption>
      {children}
    </figure>
  );
}

function Empty() {
  const t = useTranslations("charts");
  return <p className="py-6 text-center text-sm text-muted">{t("empty")}</p>;
}

/** Bars side by side, longest the largest; each with its words and figure. */
export function BarChart({
  title,
  items,
  format,
  testId,
}: {
  title: string;
  items: readonly ChartItem[];
  /** How a figure is written (default: a whole number). */
  format?: (value: number) => string;
  testId?: string;
}) {
  const number = useNumber();
  const write = format ?? ((v: number) => number.format(v));
  const max = Math.max(0, ...items.map((i) => i.value));
  return (
    <ChartCard title={title} testId={testId}>
      {items.length === 0 || max === 0 ? (
        <Empty />
      ) : (
        <ul className="space-y-2">
          {items.map((item) => {
            const share = max > 0 ? Math.max(2, (item.value / max) * 100) : 0;
            const body = (
              <>
                <span className="flex items-baseline justify-between gap-3 text-sm">
                  <span className="truncate">{item.label}</span>
                  <span className="font-medium tabular-nums">{item.text ?? write(item.value)}</span>
                </span>
                <span className="mt-1 block h-2 overflow-hidden rounded-full bg-surface-2">
                  <span
                    aria-hidden="true"
                    className={`block h-full rounded-full ${TONE_DOT[item.tone]} ${
                      item.value === 0 ? "opacity-0" : ""
                    }`}
                    style={{ width: `${share}%` }}
                  />
                </span>
              </>
            );
            return (
              <li key={item.key} data-testid="chart-bar">
                {item.onSelect ? (
                  <button
                    type="button"
                    onClick={item.onSelect}
                    aria-pressed={item.pressed === undefined ? undefined : item.pressed}
                    className={`block w-full rounded-ctl px-2 py-1 text-start hover:bg-surface-2 ${FOCUS} ${
                      item.pressed ? "bg-tint-lapis ring-1 ring-lapis" : ""
                    }`}
                  >
                    {body}
                  </button>
                ) : (
                  <div className="px-2 py-1">{body}</div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </ChartCard>
  );
}

/** A ring split into the groups' shares, with the total in its middle and a legend beside. */
export function RingChart({
  title,
  items,
  centre,
  testId,
}: {
  title: string;
  items: readonly ChartItem[];
  /** The words under the total in the ring's middle. */
  centre?: string;
  testId?: string;
}) {
  const number = useNumber();
  const total = items.reduce((sum, i) => sum + Math.max(0, i.value), 0);
  // A circle of radius 15.915 is 100 long, so a part's length is its share in percent.
  const R = 15.915;
  let offset = 0;
  return (
    <ChartCard title={title} testId={testId}>
      {total === 0 ? (
        <Empty />
      ) : (
        <div className="flex flex-wrap items-center gap-4">
          <div className="relative size-28 flex-none">
            <svg viewBox="0 0 42 42" className="size-28 -rotate-90" aria-hidden="true">
              <circle
                cx="21"
                cy="21"
                r={R}
                fill="none"
                stroke="var(--color-surface-2)"
                strokeWidth="6"
              />
              {items.map((item) => {
                const share = (Math.max(0, item.value) / total) * 100;
                const part = (
                  <circle
                    key={item.key}
                    data-testid="ring-part"
                    cx="21"
                    cy="21"
                    r={R}
                    fill="none"
                    stroke={TONE_STROKE[item.tone]}
                    strokeWidth={item.pressed ? 8 : 6}
                    strokeDasharray={`${share} ${100 - share}`}
                    strokeDashoffset={-offset}
                    onClick={item.onSelect}
                    className={item.onSelect ? "cursor-pointer" : undefined}
                  />
                );
                offset += share;
                return part;
              })}
            </svg>
            <div className="absolute inset-0 grid place-content-center text-center">
              <span className="font-display text-xl font-semibold tabular-nums">
                {number.format(total)}
              </span>
              {centre ? <span className="text-[11px] text-muted">{centre}</span> : null}
            </div>
          </div>
          <ul className="min-w-0 flex-1 space-y-1">
            {items.map((item) => {
              const share = Math.round((Math.max(0, item.value) / total) * 100);
              const body = (
                <>
                  <span
                    aria-hidden="true"
                    className={`inline-block size-2.5 flex-none rounded-full ${TONE_DOT[item.tone]}`}
                  />
                  <span className="min-w-0 flex-1 truncate">{item.label}</span>
                  <span className="tabular-nums font-medium">
                    {item.text ?? number.format(item.value)}
                  </span>
                  <span className="w-10 text-end tabular-nums text-muted">{share}%</span>
                </>
              );
              const row = "flex w-full items-center gap-2 rounded-ctl px-2 py-1 text-sm";
              return (
                <li key={item.key}>
                  {item.onSelect ? (
                    <button
                      type="button"
                      onClick={item.onSelect}
                      aria-pressed={item.pressed === undefined ? undefined : item.pressed}
                      className={`${row} text-start hover:bg-surface-2 ${FOCUS} ${
                        item.pressed ? "bg-tint-lapis ring-1 ring-lapis" : ""
                      }`}
                    >
                      {body}
                    </button>
                  ) : (
                    <div className={row}>{body}</div>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </ChartCard>
  );
}

/** A column for each of the last months, its height the count of dates in that month. */
export function MonthColumns({
  title,
  dates,
  months = 6,
  tone = "lapis",
  now,
  testId,
}: {
  title: string;
  dates: readonly (string | null | undefined)[];
  months?: number;
  tone?: Tone;
  now?: Date;
  testId?: string;
}) {
  const locale = useLocale();
  const number = useNumber();
  const buckets = monthBuckets(dates, months, now);
  const max = Math.max(0, ...buckets.map((b) => b.count));
  const name = new Intl.DateTimeFormat(`${locale}-u-nu-latn`, {
    month: "short",
    year: "2-digit",
    timeZone: "UTC",
  });
  return (
    <ChartCard title={title} testId={testId}>
      {max === 0 ? (
        <Empty />
      ) : (
        <ol className="flex h-36 items-end gap-2">
          {buckets.map((b) => (
            <li
              key={b.key}
              data-testid="month-column"
              className="flex h-full min-w-0 flex-1 flex-col items-center justify-end gap-1"
            >
              <span className="text-xs font-medium tabular-nums">{number.format(b.count)}</span>
              <span
                aria-hidden="true"
                className={`block w-full max-w-10 rounded-t-md ${TONE_DOT[tone]} ${
                  b.count === 0 ? "opacity-20" : ""
                }`}
                style={{ height: `${b.count === 0 ? 3 : Math.max(6, (b.count / max) * 100)}%` }}
              />
              <span className="truncate text-[11px] text-muted">
                {name.format(new Date(`${b.key}-01T00:00:00Z`))}
              </span>
            </li>
          ))}
        </ol>
      )}
    </ChartCard>
  );
}

/** An index (SPI, CPI) on a half ring from 0.5 to 1.5, red below 0.95, amber to 1.00. */
export function Gauge({ label, value }: { label: string; value: string | null }) {
  const n = value === null || value.trim() === "" ? NaN : Number(value);
  const known = Number.isFinite(n);
  const tone: Tone = !known ? "grey" : n < 0.95 ? "red" : n < 1 ? "amber" : "green";
  const share = known ? Math.min(1, Math.max(0, n - 0.5)) : 0;
  // A half circle of radius 40 is 125.66 long.
  const LEN = Math.PI * 40;
  return (
    <div className="flex flex-col items-center" data-testid="gauge">
      <svg viewBox="0 0 100 56" className="h-20 w-36" aria-hidden="true">
        <path
          d="M10 50 A40 40 0 0 1 90 50"
          fill="none"
          stroke="var(--color-surface-2)"
          strokeWidth="10"
          strokeLinecap="round"
        />
        {known && (
          <path
            d="M10 50 A40 40 0 0 1 90 50"
            fill="none"
            stroke={TONE_STROKE[tone]}
            strokeWidth="10"
            strokeLinecap="round"
            strokeDasharray={`${share * LEN} ${LEN}`}
          />
        )}
      </svg>
      <span className="-mt-6 font-display text-xl font-semibold tabular-nums">
        {known ? n.toFixed(2) : "–"}
      </span>
      <span className="text-xs text-muted">{label}</span>
    </div>
  );
}

const HIDDEN_KEY = "manara.charts.hidden";

/** The screens whose charts are folded; `"all"` folds every screen's (the tests start so). */
function loadHidden(): string[] | "all" {
  try {
    const raw = window.localStorage.getItem(HIDDEN_KEY);
    if (raw === "all") return "all";
    const list: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(list) ? list.filter((v): v is string => typeof v === "string") : [];
  } catch {
    return [];
  }
}

function isHidden(screen: string): boolean {
  if (typeof window === "undefined") return false;
  const list = loadHidden();
  return list === "all" || list.includes(screen);
}

/**
 * The charts of a screen under the cards, in a grid; they can be folded away, and the screen
 * remembers that in this browser (`manara.charts.hidden`).
 */
export function ChartPanel({ screen, children }: { screen: string; children: ReactNode }) {
  const t = useTranslations("charts");
  // The panel shows only after the page has loaded its figures, so it reads the choice at once.
  const [hidden, setHidden] = useState(() => isHidden(screen));
  const id = useId();
  useEffect(() => setHidden(isHidden(screen)), [screen]);

  const toggle = () => {
    const next = !hidden;
    setHidden(next);
    try {
      const list = loadHidden();
      const rest = list === "all" ? [] : list.filter((s) => s !== screen);
      window.localStorage.setItem(HIDDEN_KEY, JSON.stringify(next ? [...rest, screen] : rest));
    } catch {
      // A blocked storage keeps the choice for this visit only.
    }
  };

  return (
    <section aria-label={t("label")} data-testid="chart-panel" className="space-y-3">
      <button
        type="button"
        aria-expanded={!hidden}
        aria-controls={id}
        onClick={toggle}
        className={`inline-flex min-h-9 items-center gap-2 rounded-ctl px-2 text-sm font-medium text-muted hover:text-text ${FOCUS}`}
      >
        <BarChart3 size={16} aria-hidden="true" />
        {hidden ? t("show") : t("hide")}
        <ChevronDown
          size={14}
          aria-hidden="true"
          className={`transition-transform motion-reduce:transition-none ${hidden ? "" : "rotate-180"}`}
        />
      </button>
      <div id={id} hidden={hidden} className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {hidden ? null : children}
      </div>
    </section>
  );
}

/** The cards of a summary strip as bars (the same filters), leaving out the ones without a count. */
export function cardsAsItems(
  cards: readonly {
    key: string;
    label: string;
    value: ReactNode;
    tone: Tone;
    pressed?: boolean;
    onToggle?: () => void;
  }[],
): ChartItem[] {
  return cards.flatMap((c) =>
    typeof c.value === "number"
      ? [
          {
            key: c.key,
            label: c.label,
            value: c.value,
            tone: c.tone,
            pressed: c.pressed,
            onSelect: c.onToggle,
          },
        ]
      : [],
  );
}
