"use client";

import { useLocale, useTranslations } from "next-intl";
import { useId, type ReactNode } from "react";

import { TONE_DOT, type Tone } from "@/lib/status";

import {
  ChartCard,
  ChartEmpty,
  FOCUS,
  TONE_STROKE,
  ViewSwitch,
  useChartNumber,
  useChartView,
  type Bucket,
} from "./Charts";

/**
 * More charts for a screen's panel: a trend over time, grouped and stacked bars, a quadrant of
 * two indexes, and the helpers that put dates and figures into buckets (weeks ahead, age, bins).
 */

const DAY = 86_400_000;

const dayStart = (d: Date) => Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate());

/** The next `weeks` weeks from today: how many of the dates fall in each (earlier ones are left out). */
export function weekBuckets(
  dates: readonly (string | null | undefined)[],
  weeks: number,
  now: Date = new Date(),
): { key: string; start: Date; count: number }[] {
  const from = dayStart(now);
  const buckets = Array.from({ length: weeks }, (_, i) => ({
    key: `w${i}`,
    start: new Date(from + i * 7 * DAY),
    count: 0,
  }));
  for (const value of dates) {
    if (!value) continue;
    const time = Date.parse(value.length === 10 ? `${value}T00:00:00Z` : value);
    if (Number.isNaN(time) || time < from) continue;
    const i = Math.floor((time - from) / (7 * DAY));
    if (i < weeks) buckets[i].count += 1;
  }
  return buckets;
}

export const AGE_BANDS = ["d7", "d30", "d90", "older"] as const;
export type AgeBand = (typeof AGE_BANDS)[number];

/** How long ago each past date was: up to 7 days, 8 to 30, 31 to 90, and older. */
export function ageBuckets(
  dates: readonly (string | null | undefined)[],
  now: Date = new Date(),
): Record<AgeBand, number> {
  const out: Record<AgeBand, number> = { d7: 0, d30: 0, d90: 0, older: 0 };
  const today = dayStart(now);
  for (const value of dates) {
    if (!value) continue;
    const time = Date.parse(value.length === 10 ? `${value}T00:00:00Z` : value);
    if (Number.isNaN(time)) continue;
    const days = Math.floor((today - time) / DAY);
    if (days < 0) continue;
    if (days <= 7) out.d7 += 1;
    else if (days <= 30) out.d30 += 1;
    else if (days <= 90) out.d90 += 1;
    else out.older += 1;
  }
  return out;
}

/**
 * How many values fall in each bin, the bins closed above: with `[0, 5]`, a value up to 0 is in
 * the first, above 0 and up to 5 in the second, above 5 in the last. Missing values are left out.
 */
export function binCounts(
  values: readonly (number | null | undefined)[],
  uppers: readonly number[],
) {
  const counts = Array.from({ length: uppers.length + 1 }, () => 0);
  for (const v of values) {
    if (v === null || v === undefined || !Number.isFinite(v)) continue;
    const i = uppers.findIndex((u) => v <= u);
    counts[i < 0 ? uppers.length : i] += 1;
  }
  return counts;
}

/**
 * Puts dates into the next weeks' columns (8 by default), each labelled with its first day
 * ("2 Dec"). A hook that returns the function, so a screen can call it after an early return.
 */
export function useWeekBucketsFn() {
  const locale = useLocale();
  const day = new Intl.DateTimeFormat(`${locale}-u-nu-latn`, {
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  });
  return (dates: readonly (string | null | undefined)[], weeks = 8, now?: Date): Bucket[] =>
    weekBuckets(dates, weeks, now).map((b) => ({
      key: b.key,
      label: day.format(b.start),
      value: b.count,
    }));
}

function Legend({
  items,
}: {
  items: readonly { key: string; label: string; tone: Tone; extra?: ReactNode }[];
}) {
  return (
    <ul className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
      {items.map((s) => (
        <li key={s.key} className="flex items-center gap-1.5">
          <span
            aria-hidden="true"
            className={`inline-block size-2.5 rounded-full ${TONE_DOT[s.tone]}`}
          />
          {s.label}
          {s.extra}
        </li>
      ))}
    </ul>
  );
}

export type Series = { key: string; label: string; tone: Tone; values: readonly (number | null)[] };

/**
 * Lines over time, one per series, with the latest figure of each beside its legend; `area`
 * shades under a single line. In Arabic the time runs from right to left. A table below gives
 * the same figures to screen readers.
 */
export function TrendChart({
  title,
  labels,
  series,
  format,
  area = false,
  fitToData = false,
  testId,
}: {
  title: string;
  labels: readonly string[];
  series: readonly Series[];
  format?: (value: number) => string;
  area?: boolean;
  /** Scale the axis to the figures instead of starting at zero (for ratios near 1). */
  fitToData?: boolean;
  testId?: string;
}) {
  const number = useChartNumber();
  const write = format ?? ((v: number) => number.format(v));
  const rtl = useLocale() === "ar";
  const t = useTranslations("charts.table");
  const values = series.flatMap((s) => s.values.filter((v): v is number => v !== null));
  const W = 600;
  const H = 180;
  const PAD = 12;
  const LEFT = 56;
  const BOTTOM = 22;
  const n = labels.length;
  const spread = Math.max(...values) - Math.min(...values);
  const margin = spread > 0 ? spread * 0.1 : 0.01;
  const low = fitToData ? Math.min(...values) - margin : Math.min(0, ...values);
  const high = fitToData ? Math.max(...values) + margin : Math.max(...values, low + 1);
  const x = (i: number) => {
    const ltr = n > 1 ? LEFT + (i * (W - LEFT - PAD)) / (n - 1) : (W + LEFT) / 2;
    return rtl ? W - ltr : ltr;
  };
  const y = (v: number) => PAD + (1 - (v - low) / (high - low)) * (H - PAD - BOTTOM);
  const step = Math.max(1, Math.ceil(n / 8));
  // The text inherits the page direction, so its start is the right edge in Arabic: anchor it at
  // the outer edge in both, and it runs inwards over the margin rather than over the plot.
  const axisX = rtl ? W - 4 : 4;
  return (
    <ChartCard title={title} testId={testId} wide>
      {values.length === 0 || n < 2 ? (
        <ChartEmpty />
      ) : (
        <>
          <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full" aria-hidden="true">
            {[high, low].map((v) => (
              <g key={v}>
                <line
                  x1={rtl ? PAD : LEFT - 4}
                  x2={rtl ? W - LEFT + 4 : W - PAD}
                  y1={y(v)}
                  y2={y(v)}
                  stroke="var(--color-line)"
                  strokeDasharray="3 4"
                />
                <text x={axisX} y={y(v) + 4} fontSize="11" fill="var(--color-muted)">
                  {write(v)}
                </text>
              </g>
            ))}
            {series.map((s) => {
              let d = "";
              let open = false;
              s.values.forEach((v, i) => {
                if (v === null) {
                  open = false;
                  return;
                }
                d += `${open ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)} `;
                open = true;
              });
              const known = s.values.flatMap((v, i) => (v === null ? [] : [i]));
              const first = known[0];
              const last = known.at(-1);
              return (
                <g key={s.key} data-testid="trend-series">
                  {area && series.length === 1 && first !== undefined && last !== undefined && (
                    <path
                      d={`${d} L${x(last).toFixed(1)} ${y(low)} L${x(first).toFixed(1)} ${y(low)} Z`}
                      fill={TONE_STROKE[s.tone]}
                      opacity="0.12"
                    />
                  )}
                  <path d={d.trim()} fill="none" stroke={TONE_STROKE[s.tone]} strokeWidth="2.5" />
                  {s.values.map((v, i) =>
                    v === null ? null : (
                      <circle key={i} cx={x(i)} cy={y(v)} r="3.5" fill={TONE_STROKE[s.tone]}>
                        <title>{`${labels[i]} · ${s.label}: ${write(v)}`}</title>
                      </circle>
                    ),
                  )}
                </g>
              );
            })}
            {labels.map((label, i) =>
              (i % step === 0 && n - 1 - i >= step) || i === n - 1 ? (
                <text
                  key={i}
                  x={x(i)}
                  y={H - 6}
                  textAnchor={i === n - 1 ? "end" : "middle"}
                  fontSize="11"
                  fill="var(--color-muted)"
                >
                  {label}
                </text>
              ) : null,
            )}
          </svg>
          <Legend
            items={series.map((s) => {
              const latest = [...s.values].reverse().find((v) => v !== null);
              return {
                key: s.key,
                label: s.label,
                tone: s.tone,
                extra:
                  latest === undefined || latest === null ? null : (
                    <span className="font-medium tabular-nums text-text">{write(latest)}</span>
                  ),
              };
            })}
          />
          <table className="sr-only">
            <caption>{title}</caption>
            <thead>
              <tr>
                <th scope="col">{t("item")}</th>
                {series.map((s) => (
                  <th key={s.key} scope="col">
                    {s.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {labels.map((label, i) => (
                <tr key={i}>
                  <th scope="row">{label}</th>
                  {series.map((s) => (
                    <td key={s.key}>{s.values[i] === null ? "—" : write(s.values[i] as number)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </ChartCard>
  );
}

export type GroupRow = { key: string; label: string; values: readonly number[] };

/** For each row, one thin bar per series side by side (budget beside actual, say). */
export function GroupedBars({
  title,
  series,
  rows,
  format,
  testId,
}: {
  title: string;
  series: readonly { key: string; label: string; tone: Tone }[];
  rows: readonly GroupRow[];
  format?: (value: number) => string;
  testId?: string;
}) {
  const number = useChartNumber();
  const write = format ?? ((v: number) => number.format(v));
  const max = Math.max(0, ...rows.flatMap((r) => r.values));
  return (
    <ChartCard title={title} testId={testId}>
      {max === 0 ? (
        <ChartEmpty />
      ) : (
        <>
          <ul className="space-y-3">
            {rows.map((r) => (
              <li key={r.key} data-testid="group-row">
                <div className="truncate text-sm">{r.label}</div>
                {series.map((s, i) => (
                  <div key={s.key} className="mt-1 flex items-center gap-2">
                    <span className="block h-2 flex-1 overflow-hidden rounded-full bg-surface-2">
                      <span
                        aria-hidden="true"
                        className={`block h-full rounded-full ${TONE_DOT[s.tone]}`}
                        style={{ width: `${max > 0 ? ((r.values[i] ?? 0) / max) * 100 : 0}%` }}
                      />
                    </span>
                    <span className="w-24 text-end text-xs tabular-nums">
                      <span className="sr-only">{s.label}: </span>
                      {write(r.values[i] ?? 0)}
                    </span>
                  </div>
                ))}
              </li>
            ))}
          </ul>
          <Legend items={series} />
        </>
      )}
    </ChartCard>
  );
}

export type StackSeries = {
  key: string;
  label: string;
  tone: Tone;
  onSelect?: () => void;
  pressed?: boolean;
};

/**
 * One bar per row split into its series, the longest row the largest; it can show each row's
 * parts as shares of 100%, or as a table. A series with `onSelect` is a filter in the legend.
 */
export function StackedBars({
  title,
  series,
  rows,
  testId,
}: {
  title: string;
  series: readonly StackSeries[];
  rows: readonly GroupRow[];
  testId?: string;
}) {
  const number = useChartNumber();
  const t = useTranslations("charts.table");
  const views = ["bars", "share", "table"] as const;
  const [view, setView] = useChartView(testId ?? title, views, "bars");
  const totals = rows.map((r) => r.values.reduce((a, b) => a + Math.max(0, b), 0));
  const max = Math.max(0, ...totals);
  return (
    <ChartCard
      title={title}
      testId={testId}
      actions={max === 0 ? null : <ViewSwitch views={views} view={view} onChange={setView} />}
    >
      {max === 0 ? (
        <ChartEmpty />
      ) : view === "table" ? (
        <table className="w-full text-sm" data-testid="chart-table">
          <thead>
            <tr className="text-xs text-muted">
              <th scope="col" className="pb-1 text-start font-medium">
                {t("item")}
              </th>
              {series.map((s) => (
                <th key={s.key} scope="col" className="pb-1 text-end font-medium">
                  {s.label}
                </th>
              ))}
              <th scope="col" className="pb-1 text-end font-medium">
                {t("total")}
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, ri) => (
              <tr key={r.key} className="border-t border-line">
                <th scope="row" className="py-1 text-start font-normal">
                  {r.label}
                </th>
                {series.map((s, i) => (
                  <td key={s.key} className="py-1 text-end tabular-nums">
                    {number.format(r.values[i] ?? 0)}
                  </td>
                ))}
                <td className="py-1 text-end font-medium tabular-nums">
                  {number.format(totals[ri])}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <>
          <ul className="space-y-2">
            {rows.map((r, ri) => {
              const whole = view === "share" ? totals[ri] : max;
              return (
                <li key={r.key} data-testid="stack-row">
                  <div className="flex items-baseline justify-between gap-3 text-sm">
                    <span className="truncate">{r.label}</span>
                    <span className="font-medium tabular-nums">{number.format(totals[ri])}</span>
                  </div>
                  <div className="mt-1 flex h-2.5 overflow-hidden rounded-full bg-surface-2">
                    {series.map((s, i) => {
                      const v = Math.max(0, r.values[i] ?? 0);
                      if (v === 0 || whole === 0) return null;
                      return (
                        <span
                          key={s.key}
                          className={`block h-full ${TONE_DOT[s.tone]}`}
                          style={{ width: `${(v / whole) * 100}%` }}
                          title={`${s.label}: ${number.format(v)}`}
                        />
                      );
                    })}
                  </div>
                </li>
              );
            })}
          </ul>
          <ul className="mt-3 flex flex-wrap gap-1 text-xs">
            {series.map((s) => {
              const body = (
                <>
                  <span
                    aria-hidden="true"
                    className={`inline-block size-2.5 rounded-full ${TONE_DOT[s.tone]}`}
                  />
                  {s.label}
                </>
              );
              const cls = "flex items-center gap-1.5 rounded-ctl px-1.5 py-0.5";
              return (
                <li key={s.key}>
                  {s.onSelect ? (
                    <button
                      type="button"
                      onClick={s.onSelect}
                      aria-pressed={s.pressed === undefined ? undefined : s.pressed}
                      className={`${cls} text-muted hover:bg-surface-2 hover:text-text ${FOCUS} ${
                        s.pressed ? "bg-tint-lapis text-lapis ring-1 ring-lapis" : ""
                      }`}
                    >
                      {body}
                    </button>
                  ) : (
                    <span className={`${cls} text-muted`}>{body}</span>
                  )}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </ChartCard>
  );
}

export type QuadrantPoint = {
  key: string;
  label: string;
  x: number;
  y: number;
  onSelect?: () => void;
};

const QUADRANTS = ["both", "xOnly", "yOnly", "neither"] as const;
type QuadrantKey = (typeof QUADRANTS)[number];

/** Which quarter a point falls in, `mid` dividing each axis: under it is behind. */
export function quadrantOf(p: { x: number; y: number }, mid = 1): QuadrantKey {
  const xBehind = p.x < mid;
  const yBehind = p.y < mid;
  return xBehind && yBehind ? "both" : xBehind ? "xOnly" : yBehind ? "yOnly" : "neither";
}

const QUADRANT_TONE: Record<QuadrantKey, Tone> = {
  both: "red",
  xOnly: "amber",
  yOnly: "amber",
  neither: "green",
};

/**
 * Two indexes against each other (SPI across, CPI up), a dot per item, the axes crossing at
 * `mid`; dots are coloured by their quarter, and the legend counts each quarter. Values out of
 * `low`..`high` sit on the edge. A table gives the same figures to screen readers.
 */
export function Quadrant({
  title,
  xLabel,
  yLabel,
  points,
  words,
  mid = 1,
  low = 0.5,
  high = 1.5,
  testId,
}: {
  title: string;
  xLabel: string;
  yLabel: string;
  points: readonly QuadrantPoint[];
  /** The words of the four quarters. */
  words: Record<QuadrantKey, string>;
  mid?: number;
  low?: number;
  high?: number;
  testId?: string;
}) {
  const rtl = useLocale() === "ar";
  const t = useTranslations("charts.table");
  const clipId = useId();
  const W = 320;
  const H = 240;
  const P = 28;
  const clamp = (v: number) => Math.min(high, Math.max(low, v));
  const fx = (v: number) => {
    const ltr = P + ((clamp(v) - low) / (high - low)) * (W - 2 * P);
    return rtl ? W - ltr : ltr;
  };
  const fy = (v: number) => H - P - ((clamp(v) - low) / (high - low)) * (H - 2 * P);
  const counts = { both: 0, xOnly: 0, yOnly: 0, neither: 0 };
  for (const p of points) counts[quadrantOf(p, mid)] += 1;
  return (
    <ChartCard title={title} testId={testId}>
      {points.length === 0 ? (
        <ChartEmpty />
      ) : (
        <>
          <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full" aria-hidden="true">
            <clipPath id={clipId}>
              <rect x={P} y={P} width={W - 2 * P} height={H - 2 * P} />
            </clipPath>
            <rect
              x={Math.min(fx(low), fx(mid))}
              y={fy(mid)}
              width={Math.abs(fx(mid) - fx(low))}
              height={fy(low) - fy(mid)}
              fill="var(--color-coral)"
              opacity="0.08"
            />
            <rect
              x={P}
              y={P}
              width={W - 2 * P}
              height={H - 2 * P}
              fill="none"
              stroke="var(--color-line)"
            />
            <line
              x1={fx(mid)}
              x2={fx(mid)}
              y1={P}
              y2={H - P}
              stroke="var(--color-muted)"
              strokeDasharray="4 4"
            />
            <line
              x1={P}
              x2={W - P}
              y1={fy(mid)}
              y2={fy(mid)}
              stroke="var(--color-muted)"
              strokeDasharray="4 4"
            />
            <text x={W / 2} y={H - 6} textAnchor="middle" fontSize="11" fill="var(--color-muted)">
              {xLabel}
            </text>
            <text
              x={12}
              y={H / 2}
              textAnchor="middle"
              fontSize="11"
              fill="var(--color-muted)"
              transform={`rotate(-90 12 ${H / 2})`}
            >
              {yLabel}
            </text>
            <g clipPath={`url(#${clipId})`}>
              {points.map((p) => (
                <circle
                  key={p.key}
                  data-testid="quadrant-point"
                  cx={fx(p.x)}
                  cy={fy(p.y)}
                  r="5"
                  fill={TONE_STROKE[QUADRANT_TONE[quadrantOf(p, mid)]]}
                  fillOpacity="0.8"
                  stroke="var(--color-surface)"
                  onClick={p.onSelect}
                  className={p.onSelect ? "cursor-pointer" : undefined}
                >
                  <title>{`${p.label} · ${xLabel} ${p.x.toFixed(2)} · ${yLabel} ${p.y.toFixed(2)}`}</title>
                </circle>
              ))}
            </g>
          </svg>
          <Legend
            items={QUADRANTS.map((q) => ({
              key: q,
              label: words[q],
              tone: QUADRANT_TONE[q],
              extra: <span className="font-medium tabular-nums text-text">{counts[q]}</span>,
            }))}
          />
          <table className="sr-only">
            <caption>{title}</caption>
            <thead>
              <tr>
                <th scope="col">{t("item")}</th>
                <th scope="col">{xLabel}</th>
                <th scope="col">{yLabel}</th>
              </tr>
            </thead>
            <tbody>
              {points.map((p) => (
                <tr key={p.key}>
                  <th scope="row">{p.label}</th>
                  <td>{p.x.toFixed(2)}</td>
                  <td>{p.y.toFixed(2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </ChartCard>
  );
}
