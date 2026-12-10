"use client";

import { useId, useState } from "react";

import { DEMO_FLOORS, DEMO_MONTHS, demoTimeline } from "./welcomeMotion";

export type TimelineText = {
  slider: string;
  /** "Month {m} of {n}" */
  month: string;
  planned: string;
  actual: string;
  spi: string;
  cpi: string;
  slip: string;
  /** "{n} days" */
  days: string;
  onTime: string;
  floors: string;
  /** "{n} of {total}" */
  of: string;
  demo: string;
};

const fill = (s: string, vars: Record<string, string | number>) =>
  s.replace(/\{(\w+)\}/g, (_, k: string) => String(vars[k] ?? ""));

// "Drag the project through time": a slider over the months of a demo tower. The tower rises
// floor by floor (unbuilt floors stay as dashed blueprint lines) and the schedule and cost
// figures beside it follow. Figures come from welcomeMotion.demoTimeline: demo data only.
export function TimelineDemo({ t, locale }: { t: TimelineText; locale: string }) {
  const [month, setMonth] = useState(9);
  const id = useId();
  const d = demoTimeline(month);
  const nf = (n: number, dp = 0) =>
    n.toLocaleString(locale === "ar" ? "ar-SA" : "en-GB", {
      minimumFractionDigits: dp,
      maximumFractionDigits: dp,
    });
  const craneTop = 300 - Math.max(d.floors, 2) * 13 - 46;

  return (
    <div className="grid gap-8 rounded-[var(--radius-hero)] border border-line bg-surface p-5 sm:p-8 lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)] lg:items-center">
      <svg
        role="img"
        aria-label={`${fill(t.month, { m: nf(d.month), n: nf(DEMO_MONTHS) })}: ${t.floors} ${fill(t.of, { n: nf(d.floors), total: nf(DEMO_FLOORS) })}`}
        viewBox="0 0 300 310"
        className="w-tl-scene mx-auto w-full max-w-[360px] rtl:-scale-x-100"
        fill="none"
      >
        <path d="M0 302H300" className="w-tl-ground" />
        {Array.from({ length: DEMO_FLOORS }, (_, i) => {
          const y = 300 - (i + 1) * 13;
          const built = i < d.floors;
          return (
            <g key={i}>
              <rect
                x="120"
                y={y}
                width="110"
                height="12"
                rx="1"
                className={built ? "w-tl-floor" : "w-tl-plan"}
              />
              {built &&
                [130, 152, 174, 196, 214].map((x) => (
                  <rect key={x} x={x} y={y + 3} width="8" height="6" className="w-tl-window" />
                ))}
            </g>
          );
        })}
        {/* tower crane that climbs with the building */}
        <g className="w-tl-crane" style={{ transform: `translateY(${craneTop}px)` }}>
          <path d="M92 0V400M100 0V400" />
          <path d="M40 0H250M96 0V-16L40 0M96 -16L250 0" />
          <path d="M210 0V18" className="w-tl-cable" />
          <rect x="203" y="18" width="14" height="10" rx="1" className="w-tl-load" />
        </g>
      </svg>

      <div>
        <div className="flex items-baseline justify-between gap-4">
          <label htmlFor={id} className="font-display text-lg font-medium">
            {t.slider}
          </label>
          <span className="text-sm text-muted tabular-nums" aria-hidden="true">
            {fill(t.month, { m: nf(d.month), n: nf(DEMO_MONTHS) })}
          </span>
        </div>
        <input
          id={id}
          type="range"
          min={0}
          max={DEMO_MONTHS}
          step={1}
          value={month}
          onChange={(e) => setMonth(Number(e.target.value))}
          aria-valuetext={fill(t.month, { m: nf(d.month), n: nf(DEMO_MONTHS) })}
          className="w-tl-range mt-4 w-full"
        />

        <div className="mt-6 grid gap-3" aria-live="polite">
          {(
            [
              [t.planned, d.planned, "bg-[#9aa3ad]"],
              [t.actual, d.actual, "bg-[#ffb500]"],
            ] as const
          ).map(([label, v, bar]) => (
            <div key={label}>
              <div className="flex justify-between text-sm">
                <span>{label}</span>
                <span className="font-medium tabular-nums">{nf(v)}%</span>
              </div>
              <div className="mt-1.5 h-2.5 overflow-hidden rounded-full bg-surface-2">
                <div
                  className={`h-full rounded-full ${bar} transition-[width] duration-300`}
                  style={{ width: `${v}%` }}
                />
              </div>
            </div>
          ))}
          <dl className="mt-2 grid grid-cols-3 gap-3">
            {(
              [
                [t.spi, nf(d.spi, 2), d.spi < 0.95],
                [t.cpi, nf(d.cpi, 2), d.cpi < 0.97],
                [
                  t.slip,
                  d.slipDays > 0 ? fill(t.days, { n: nf(d.slipDays) }) : t.onTime,
                  d.slipDays > 14,
                ],
              ] as const
            ).map(([label, v, warn]) => (
              <div
                key={label}
                className="rounded-[var(--radius-ctl)] border border-line bg-surface-2 p-3"
              >
                <dt className="text-xs text-muted">{label}</dt>
                <dd
                  className={`mt-1 font-display text-xl font-medium tabular-nums ${warn ? "w-tl-warn" : ""}`}
                >
                  {v}
                </dd>
              </div>
            ))}
          </dl>
        </div>
        <p className="mt-4 text-xs text-muted">{t.demo}</p>
      </div>
    </div>
  );
}
