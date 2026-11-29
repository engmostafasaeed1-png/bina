"use client";

import { BarChart3, ChevronDown, Percent, PieChart, Table2 } from "lucide-react";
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

export function useChartNumber() {
  const locale = useLocale();
  return new Intl.NumberFormat(`${locale}-u-nu-latn`);
}

export const FOCUS =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis";

/** One chart's frame: a title, the chart's own controls beside it, and the chart below. */
export function ChartCard({
  title,
  children,
  testId,
  actions,
  wide = false,
}: {
  title: string;
  children: ReactNode;
  testId?: string;
  actions?: ReactNode;
  /** Spans two columns of the panel's grid (a trend, a quadrant). */
  wide?: boolean;
}) {
  const id = useId();
  return (
    <figure
      aria-labelledby={id}
      data-testid={testId}
      className={`min-w-0 rounded-[var(--radius-card)] border border-line bg-surface p-4 ${
        wide ? "md:col-span-2" : ""
      }`}
    >
      <div className="mb-3 flex items-start justify-between gap-2">
        <figcaption id={id} className="text-sm font-medium text-text">
          {title}
        </figcaption>
        {actions}
      </div>
      {children}
    </figure>
  );
}

export function ChartEmpty() {
  const t = useTranslations("charts");
  return <p className="py-6 text-center text-sm text-muted">{t("empty")}</p>;
}

/** The ways a chart of groups can be drawn. */
export type ChartView = "bars" | "ring" | "share" | "table";

const VIEWS_KEY = "manara.charts.views";

function loadViews(): Record<string, ChartView> {
  try {
    const raw = window.localStorage.getItem(VIEWS_KEY);
    const map: unknown = raw ? JSON.parse(raw) : {};
    return map && typeof map === "object" && !Array.isArray(map)
      ? (map as Record<string, ChartView>)
      : {};
  } catch {
    return {};
  }
}

/** A chart's chosen view, kept in this browser by the chart's id (`manara.charts.views`). */
export function useChartView(id: string, allowed: readonly ChartView[], start: ChartView) {
  const [view, setView] = useState<ChartView>(() => {
    if (typeof window === "undefined") return start;
    const saved = loadViews()[id];
    return saved && allowed.includes(saved) ? saved : start;
  });
  const choose = (next: ChartView) => {
    setView(next);
    try {
      window.localStorage.setItem(VIEWS_KEY, JSON.stringify({ ...loadViews(), [id]: next }));
    } catch {
      // A blocked storage keeps the choice for this visit only.
    }
  };
  return [view, choose] as const;
}

const VIEW_ICON: Record<ChartView, typeof BarChart3> = {
  bars: BarChart3,
  ring: PieChart,
  share: Percent,
  table: Table2,
};

/** Small buttons that switch a chart between its views; the one on is pressed. */
export function ViewSwitch({
  views,
  view,
  onChange,
}: {
  views: readonly ChartView[];
  view: ChartView;
  onChange: (view: ChartView) => void;
}) {
  const t = useTranslations("charts.views");
  if (views.length < 2) return null;
  return (
    <div role="group" aria-label={t("label")} className="flex flex-none gap-0.5">
      {views.map((v) => {
        const Icon = VIEW_ICON[v];
        return (
          <button
            key={v}
            type="button"
            aria-pressed={view === v}
            aria-label={t(v)}
            title={t(v)}
            onClick={() => onChange(v)}
            className={`grid size-7 place-items-center rounded-ctl ${FOCUS} ${
              view === v
                ? "bg-tint-lapis text-lapis"
                : "text-muted hover:bg-surface-2 hover:text-text"
            }`}
          >
            <Icon size={14} aria-hidden="true" />
          </button>
        );
      })}
    </div>
  );
}

function ItemButton({
  item,
  className,
  children,
}: {
  item: ChartItem;
  className: string;
  children: ReactNode;
}) {
  if (!item.onSelect) return <div className={className}>{children}</div>;
  return (
    <button
      type="button"
      onClick={item.onSelect}
      aria-pressed={item.pressed === undefined ? undefined : item.pressed}
      className={`${className} w-full text-start hover:bg-surface-2 ${FOCUS} ${
        item.pressed ? "bg-tint-lapis ring-1 ring-lapis" : ""
      }`}
    >
      {children}
    </button>
  );
}

const sharesOf = (items: readonly ChartItem[]) => {
  const total = items.reduce((sum, i) => sum + Math.max(0, i.value), 0);
  return {
    total,
    share: (v: number) => (total > 0 ? Math.round((Math.max(0, v) / total) * 100) : 0),
  };
};

function Bars({
  items,
  write,
  asShare,
}: {
  items: readonly ChartItem[];
  write: (item: ChartItem) => string;
  asShare: boolean;
}) {
  const { share } = sharesOf(items);
  const max = asShare ? 100 : Math.max(0, ...items.map((i) => i.value));
  return (
    <ul className="space-y-2">
      {items.map((item) => {
        const value = asShare ? share(item.value) : item.value;
        const width = max > 0 ? Math.max(2, (value / max) * 100) : 0;
        return (
          <li key={item.key} data-testid="chart-bar">
            <ItemButton item={item} className="block rounded-ctl px-2 py-1">
              <span className="flex items-baseline justify-between gap-3 text-sm">
                <span className="truncate">{item.label}</span>
                <span className="font-medium tabular-nums">
                  {asShare ? `${value}%` : write(item)}
                </span>
              </span>
              <span className="mt-1 block h-2 overflow-hidden rounded-full bg-surface-2">
                <span
                  aria-hidden="true"
                  className={`block h-full rounded-full ${TONE_DOT[item.tone]} ${
                    item.value === 0 ? "opacity-0" : ""
                  }`}
                  style={{ width: `${width}%` }}
                />
              </span>
            </ItemButton>
          </li>
        );
      })}
    </ul>
  );
}

function Ring({
  items,
  centre,
  write,
}: {
  items: readonly ChartItem[];
  centre?: string;
  write: (item: ChartItem) => string;
}) {
  const number = useChartNumber();
  const { total, share } = sharesOf(items);
  // A circle of radius 15.915 is 100 long, so a part's length is its share in percent.
  const R = 15.915;
  let offset = 0;
  return (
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
            const part = (Math.max(0, item.value) / total) * 100;
            const circle = (
              <circle
                key={item.key}
                data-testid="ring-part"
                cx="21"
                cy="21"
                r={R}
                fill="none"
                stroke={TONE_STROKE[item.tone]}
                strokeWidth={item.pressed ? 8 : 6}
                strokeDasharray={`${part} ${100 - part}`}
                strokeDashoffset={-offset}
                onClick={item.onSelect}
                className={item.onSelect ? "cursor-pointer" : undefined}
              />
            );
            offset += part;
            return circle;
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
        {items.map((item) => (
          <li key={item.key}>
            <ItemButton
              item={item}
              className="flex items-center gap-2 rounded-ctl px-2 py-1 text-sm"
            >
              <span
                aria-hidden="true"
                className={`inline-block size-2.5 flex-none rounded-full ${TONE_DOT[item.tone]}`}
              />
              <span className="min-w-0 flex-1 truncate">{item.label}</span>
              <span className="font-medium tabular-nums">{write(item)}</span>
              <span className="w-10 text-end tabular-nums text-muted">{share(item.value)}%</span>
            </ItemButton>
          </li>
        ))}
      </ul>
    </div>
  );
}

function ItemsTable({
  items,
  write,
  additive,
}: {
  items: readonly ChartItem[];
  write: (item: ChartItem) => string;
  additive: boolean;
}) {
  const t = useTranslations("charts.table");
  const { share } = sharesOf(items);
  return (
    <table className="w-full text-sm" data-testid="chart-table">
      <thead>
        <tr className="text-xs text-muted">
          <th scope="col" className="pb-1 text-start font-medium">
            {t("item")}
          </th>
          <th scope="col" className="pb-1 text-end font-medium">
            {t("value")}
          </th>
          {additive && (
            <th scope="col" className="pb-1 text-end font-medium">
              {t("share")}
            </th>
          )}
        </tr>
      </thead>
      <tbody>
        {items.map((item) => (
          <tr key={item.key} className="border-t border-line">
            <th scope="row" className="py-1 text-start font-normal">
              {item.onSelect ? (
                <button
                  type="button"
                  onClick={item.onSelect}
                  aria-pressed={item.pressed === undefined ? undefined : item.pressed}
                  className={`rounded-ctl text-start underline-offset-2 hover:underline ${FOCUS} ${
                    item.pressed ? "font-medium text-lapis" : ""
                  }`}
                >
                  {item.label}
                </button>
              ) : (
                item.label
              )}
            </th>
            <td className="py-1 text-end tabular-nums">{write(item)}</td>
            {additive && (
              <td className="py-1 text-end tabular-nums text-muted">{share(item.value)}%</td>
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

type ItemsProps = {
  title: string;
  items: readonly ChartItem[];
  /** How a figure is written (default: a whole number). */
  format?: (value: number) => string;
  /** The words under the total in a ring's middle. */
  centre?: string;
  testId?: string;
  /**
   * The items are parts of one whole (counts), so a ring and shares make sense. Without it
   * (an index per project, money of different kinds) the chart offers bars and a table only.
   */
  additive?: boolean;
  /** Keeps the chosen view under this id (default: the test id, else the title). */
  id?: string;
};

function ItemsChart({ start, ...p }: ItemsProps & { start: ChartView }) {
  const number = useChartNumber();
  const additive = p.additive ?? true;
  const views: ChartView[] = additive ? ["bars", "ring", "share", "table"] : ["bars", "table"];
  const [view, setView] = useChartView(
    p.id ?? p.testId ?? p.title,
    views,
    additive ? start : "bars",
  );
  const write = (item: ChartItem) =>
    item.text ?? (p.format ?? ((v: number) => number.format(v)))(item.value);
  const empty =
    p.items.length === 0 ||
    (additive ? sharesOf(p.items).total === 0 : Math.max(0, ...p.items.map((i) => i.value)) === 0);
  return (
    <ChartCard
      title={p.title}
      testId={p.testId}
      actions={empty ? null : <ViewSwitch views={views} view={view} onChange={setView} />}
    >
      {empty ? (
        <ChartEmpty />
      ) : view === "ring" ? (
        <Ring items={p.items} centre={p.centre} write={write} />
      ) : view === "table" ? (
        <ItemsTable items={p.items} write={write} additive={additive} />
      ) : (
        <Bars items={p.items} write={write} asShare={view === "share"} />
      )}
    </ChartCard>
  );
}

/** Groups as bars, longest the largest; it can be switched to a ring, shares or a table. */
export function BarChart(props: ItemsProps) {
  return <ItemsChart {...props} start="bars" />;
}

/** Groups as a ring with the total in its middle; it can be switched to bars, shares or a table. */
export function RingChart(props: ItemsProps) {
  return <ItemsChart {...props} start="ring" />;
}

export type Bucket = { key: string; label: string; value: number };

/** Columns side by side, one per bucket (a month, a week), each with its figure above it. */
export function Columns({
  title,
  buckets,
  tone = "lapis",
  testId,
}: {
  title: string;
  buckets: readonly Bucket[];
  tone?: Tone;
  testId?: string;
}) {
  const number = useChartNumber();
  const max = Math.max(0, ...buckets.map((b) => b.value));
  return (
    <ChartCard title={title} testId={testId}>
      {max === 0 ? (
        <ChartEmpty />
      ) : (
        <ol className="flex h-36 items-end gap-2">
          {buckets.map((b) => (
            <li
              key={b.key}
              data-testid="month-column"
              className="flex h-full min-w-0 flex-1 flex-col items-center justify-end gap-1"
            >
              <span className="text-xs font-medium tabular-nums">{number.format(b.value)}</span>
              <span
                aria-hidden="true"
                className={`block w-full max-w-10 rounded-t-md ${TONE_DOT[tone]} ${
                  b.value === 0 ? "opacity-20" : ""
                }`}
                style={{ height: `${b.value === 0 ? 3 : Math.max(6, (b.value / max) * 100)}%` }}
              />
              <span className="truncate text-[11px] text-muted">{b.label}</span>
            </li>
          ))}
        </ol>
      )}
    </ChartCard>
  );
}

export function useMonthName() {
  const locale = useLocale();
  const name = new Intl.DateTimeFormat(`${locale}-u-nu-latn`, {
    month: "short",
    year: "2-digit",
    timeZone: "UTC",
  });
  return (key: string) => name.format(new Date(`${key}-01T00:00:00Z`));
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
  const month = useMonthName();
  const buckets = monthBuckets(dates, months, now).map((b) => ({
    key: b.key,
    label: month(b.key),
    value: b.count,
  }));
  return <Columns title={title} buckets={buckets} tone={tone} testId={testId} />;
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
