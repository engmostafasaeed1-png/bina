"use client";

import { useLocale, useTranslations } from "next-intl";
import { useId } from "react";

import type { TrendPoint } from "@/lib/pmo-api";

import { DualDate, dualDateText } from "./DualDate";
import { cell } from "./ui";

const MIN_W = 720;
const H = 260;
const SIDE = 80; // room for half a label at the first and last points
/** Room between neighbouring points: wider than the longest date label, so labels never meet. */
export const POINT_STEP = 150;
const TOP = 46; // room for the labels above the highest point
const BOTTOM = 34; // room for the update numbers
const DAY = 86_400_000;

/** A date's day (`YYYY-MM-DD` of a date or a P6 timestamp) as a number of days. */
const dayOf = (value: string) => Date.parse(`${value.slice(0, 10)}T00:00:00Z`) / DAY;

/** "3 Mar 2027" and "(24 Ramadan 1448)": the two calendars of a dual date on two lines. */
function twoLines(value: string, locale: "en" | "ar"): [string, string] {
  const text = dualDateText(value, locale);
  const cut = text.indexOf(" (");
  return cut < 0 ? [text, ""] : [text.slice(0, cut), text.slice(cut + 1)];
}

/**
 * The finish date of each update as a line, oldest update first, with the baseline's finish
 * as a dashed line. Every point carries its date in both calendars, and a table below gives
 * the same values to screen readers. In Arabic the updates run from right to left.
 * `hideTitle` keeps the caption for screen readers only (a dashboard tile carries its own).
 */
export function FinishTrend({
  points,
  hideTitle = false,
}: {
  points: readonly TrendPoint[];
  hideTitle?: boolean;
}) {
  const t = useTranslations("pmo.schedule.trend");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const titleId = useId();
  const rtl = locale === "ar";
  const baseline = points.find((p) => p.baseline_finish_date)?.baseline_finish_date ?? null;

  const days = [
    ...points.flatMap((p) => (p.finish_date ? [dayOf(p.finish_date)] : [])),
    ...(baseline ? [dayOf(baseline)] : []),
  ];
  const low = days.length ? Math.min(...days) : 0;
  const high = days.length ? Math.max(...days) : 1;
  const span = high > low ? high - low : 2;
  const bottom = high > low ? low : low - 1;
  // The chart grows with the updates, and the box around it scrolls sideways.
  const W = Math.max(MIN_W, 2 * SIDE + (points.length - 1) * POINT_STEP);
  const x = (i: number) => {
    const ltr = points.length > 1 ? SIDE + (i * (W - 2 * SIDE)) / (points.length - 1) : W / 2;
    return rtl ? W - ltr : ltr;
  };
  // Later finish dates sit higher.
  const y = (value: string) => TOP + (1 - (dayOf(value) - bottom) / span) * (H - TOP - BOTTOM);

  let path = "";
  let open = false;
  points.forEach((p, i) => {
    if (!p.finish_date) {
      open = false;
      return;
    }
    path += `${open ? "L" : "M"}${x(i).toFixed(1)} ${y(p.finish_date).toFixed(1)} `;
    open = true;
  });

  return (
    <figure className="space-y-2" dir={rtl ? "rtl" : "ltr"} data-testid="finish-trend">
      <figcaption className={hideTitle ? "sr-only" : "font-display text-lg font-medium"}>
        {t("title")}
      </figcaption>
      {baseline ? (
        // The legend sits outside the chart, so it never runs under a point's label.
        <p data-testid="baseline-legend" className="flex items-center gap-2 text-sm text-muted">
          <svg width="28" height="8" aria-hidden="true">
            <line x1="0" x2="28" y1="4" y2="4" stroke="var(--color-muted)" strokeDasharray="6 4" />
          </svg>
          {t("baselineFinish")}: {dualDateText(baseline, locale)}
        </p>
      ) : (
        <p className="text-sm text-muted">{t("noBaseline")}</p>
      )}
      <div className="overflow-x-auto rounded-sm bg-surface">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          width={W}
          height={H}
          role="img"
          aria-labelledby={titleId}
          className="max-w-none text-lapis"
          data-direction={rtl ? "rtl" : "ltr"}
        >
          <title id={titleId}>{t("chartLabel")}</title>
          {baseline && (
            <line
              data-testid="baseline-line"
              x1={SIDE / 2}
              x2={W - SIDE / 2}
              y1={y(baseline)}
              y2={y(baseline)}
              stroke="var(--color-muted)"
              strokeDasharray="6 4"
            />
          )}
          <path d={path.trim()} fill="none" stroke="currentColor" strokeWidth="2" />
          {points.map((p, i) => {
            if (!p.finish_date) return null;
            const [gregorian, hijri] = twoLines(p.finish_date, locale);
            const py = y(p.finish_date);
            return (
              <g key={p.number} data-testid="trend-point" data-x={x(i).toFixed(1)}>
                <circle cx={x(i)} cy={py} r="4" fill="currentColor" />
                <text
                  x={x(i)}
                  y={py - 22}
                  textAnchor="middle"
                  fontSize="11"
                  fill="var(--color-text)"
                >
                  <tspan x={x(i)}>{gregorian}</tspan>
                  <tspan x={x(i)} dy="13" fill="var(--color-muted)">
                    {hijri}
                  </tspan>
                </text>
              </g>
            );
          })}
          {points.map((p, i) => (
            <text
              key={p.number}
              x={x(i)}
              y={H - 10}
              textAnchor="middle"
              fontSize="11"
              fill="var(--color-muted)"
            >
              {p.number}
            </text>
          ))}
        </svg>
      </div>
      <table className="sr-only">
        <caption>{t("tableCaption")}</caption>
        <thead>
          <tr>
            {(["update", "dataDate", "finishDate", "baselineFinish"] as const).map((c) => (
              <th key={c} scope="col" className={cell}>
                {t(`columns.${c}`)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {points.map((p) => (
            <tr key={p.number}>
              <th scope="row" className={cell}>
                {p.number}
              </th>
              <td className={cell}>
                <DualDate value={p.data_date} />
              </td>
              <td className={cell}>
                <DualDate value={p.finish_date} />
              </td>
              <td className={cell}>
                <DualDate value={p.baseline_finish_date} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}
