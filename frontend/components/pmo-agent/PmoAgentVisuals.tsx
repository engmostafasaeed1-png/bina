"use client";

import { useLocale, useTranslations } from "next-intl";
import { useId, useState, type ReactNode } from "react";

import { TONE_STROKE } from "@/components/ui/Charts";
import { Link } from "@/i18n/navigation";
import type { PmoRef, PmoVisual } from "@/lib/pmo-agent-api";

import { refFor } from "./PmoAgentAnswer";
import { indexTone, TONE_DOT } from "@/lib/status";

type Refs = Record<string, PmoRef>;
type Data = Record<string, unknown>;

const DAY = 86_400_000;
/** Table rows shown before "Show all". */
export const TABLE_ROWS_SHOWN = 6;

const record = (v: unknown): Data | null =>
  v !== null && typeof v === "object" && !Array.isArray(v) ? (v as Data) : null;
const list = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const text = (v: unknown): string | null => (typeof v === "string" && v !== "" ? v : null);
const numeric = (v: unknown): number | null => {
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  if (typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v))) return Number(v);
  return null;
};
const dayOf = (iso: string | null): number | null => {
  if (!iso) return null;
  const n = Date.parse(`${iso.slice(0, 10)}T00:00:00Z`) / DAY;
  return Number.isFinite(n) ? n : null;
};

/** Figures and dates in the app's style: Latin digits in both languages. */
function useFormat() {
  const locale = useLocale() === "ar" ? "ar" : "en";
  const tag = `${locale}-u-nu-latn`;
  const number = new Intl.NumberFormat(tag, { maximumFractionDigits: 2 });
  const money = new Intl.NumberFormat(tag, { maximumFractionDigits: 0 });
  const date = new Intl.DateTimeFormat(tag, { dateStyle: "medium", timeZone: "UTC" });
  return {
    rtl: locale === "ar",
    number: (n: number) => number.format(n),
    money: (n: number, currency?: string | null) =>
      `${money.format(n)}${currency ? ` ${currency}` : ""}`,
    index: (n: number) => n.toFixed(2),
    date: (iso: string | null) => {
      const d = dayOf(iso);
      return d === null ? (iso ?? "") : date.format(new Date(d * DAY));
    },
  };
}

/** A record id as a link to its screen when `refs` knows it, else as plain text. */
function RefId({ id, refs }: { id: string; refs: Refs }) {
  const ref = refFor(refs, id);
  if (!ref) return <span>{id}</span>;
  return (
    <Link
      href={ref.href}
      title={ref.label}
      className="rounded-full bg-tint-lapis px-1.5 py-px text-xs font-medium text-on-lapis no-underline hover:underline focus-visible:outline-2 focus-visible:outline-lapis"
    >
      {id}
    </Link>
  );
}

function ProjectionTag() {
  const t = useTranslations("pmoAgent.visuals");
  return (
    <span className="rounded-full bg-tint-amber px-2 py-px text-xs font-medium text-on-amber">
      {t("projection")}
    </span>
  );
}

/** One visual's frame: a title (with the projection tag when it is one) and its content. */
function Frame({
  title,
  projection = false,
  testId,
  children,
}: {
  title: string;
  projection?: boolean;
  testId: string;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <figure
      aria-labelledby={id}
      data-testid={testId}
      className="space-y-2 rounded-[var(--radius-card)] border border-line bg-surface p-3"
    >
      <figcaption className="flex flex-wrap items-center gap-2">
        <span id={id} className="text-sm font-medium">
          {title}
        </span>
        {projection && <ProjectionTag />}
      </figcaption>
      {children}
    </figure>
  );
}

// --- Key figures ---------------------------------------------------------------------------

function Tile({
  label,
  value,
  tone,
  projection = false,
}: {
  label: string;
  value: string;
  tone?: "red" | "amber" | "green";
  projection?: boolean;
}) {
  return (
    <div className="min-w-0 space-y-0.5 rounded-[var(--radius-ctl)] bg-surface-2 px-3 py-2">
      <dt className="flex flex-wrap items-center gap-1.5 text-xs text-muted">
        {tone && <span aria-hidden="true" className={`size-2 rounded-full ${TONE_DOT[tone]}`} />}
        {label}
        {projection && <ProjectionTag />}
      </dt>
      <dd className="text-base font-semibold tabular-nums">{value}</dd>
    </div>
  );
}

function Kpis({ data }: { data: Data }) {
  const t = useTranslations("pmoAgent.visuals");
  const f = useFormat();
  const spi = numeric(data.spi);
  const cpi = numeric(data.cpi);
  const late = numeric(data.days_late);
  const low = numeric(data.eac_low);
  const high = numeric(data.eac_high);
  const currency = text(data.currency);
  const tone = (n: number) => {
    const x = indexTone(String(n));
    return x === "neutral" ? "green" : x;
  };
  const money = (n: number) => f.money(n, currency);
  return (
    <Frame title={t("kpisLabel")} testId="visual-kpis">
      <dl className="grid grid-cols-2 gap-2">
        {spi !== null && <Tile label={t("spi")} value={f.index(spi)} tone={tone(spi)} />}
        {cpi !== null && <Tile label={t("cpi")} value={f.index(cpi)} tone={tone(cpi)} />}
        {late !== null && (
          <Tile
            label={t("daysLate")}
            value={late > 0 ? t("daysValue", { count: late }) : t("onTime")}
            tone={late > 0 ? "red" : "green"}
          />
        )}
        {low !== null && high !== null && (
          <Tile
            label={t("eacRange")}
            value={t("eacRangeValue", { low: money(low), high: money(high) })}
            projection
          />
        )}
      </dl>
    </Frame>
  );
}

// --- Finish line charts -----------------------------------------------------------------------

type Pt = { update: string; date: string; day: number };
type Mark = { key: string; label: string; day: number; date: string };

/** The updates with a finish date, in the order the tool gave them. */
function pointsOf(value: unknown): Pt[] {
  return list(value).flatMap((p) => {
    const r = record(p);
    const finish = text(r?.finish);
    const day = dayOf(finish);
    return r && finish && day !== null ? [{ update: text(r.update) ?? "", date: finish, day }] : [];
  });
}

const W = 320;
const H = 120;
const SIDE = 14;
const TOP = 14;
const BOTTOM = 14;

/**
 * The finish date of each update as a line with the baseline's finish as a dashed line, and,
 * for a forecast, the likely (P50) and cautious (P80) finish as open marks to the side. In
 * Arabic the updates run from right to left. The dates are written out below and in a table
 * for screen readers.
 */
function FinishChart({
  title,
  points,
  baseline,
  marks,
  testId,
}: {
  title: string;
  points: Pt[];
  baseline: string | null;
  marks: Mark[];
  testId: string;
}) {
  const t = useTranslations("pmoAgent.visuals");
  const f = useFormat();
  const baseDay = dayOf(baseline);
  const days = [...points.map((p) => p.day), ...marks.map((m) => m.day)];
  if (baseDay !== null) days.push(baseDay);
  const low = Math.min(...days);
  const high = Math.max(...days);
  const span = high > low ? high - low : 2;
  const bottom = high > low ? low : low - 1;
  const y = (day: number) => TOP + (1 - (day - bottom) / span) * (H - TOP - BOTTOM);
  const markColumn = marks.length > 0 ? 44 : 0;
  const x = (i: number) => {
    const width = W - 2 * SIDE - markColumn;
    const ltr = SIDE + (points.length > 1 ? (i * width) / (points.length - 1) : width / 2);
    return f.rtl ? W - ltr : ltr;
  };
  const markX = f.rtl ? SIDE : W - SIDE;
  const path = points.map(
    (p, i) => `${i === 0 ? "M" : "L"}${x(i).toFixed(1)} ${y(p.day).toFixed(1)}`,
  );
  const last = points.at(-1);
  const first = points[0];
  const summary = t("trendSummary", {
    count: points.length,
    first: f.date(first?.date ?? null),
    last: f.date(last?.date ?? null),
    baseline: baseline ? f.date(baseline) : t("noBaseline"),
  });
  const stroke = TONE_STROKE.lapis;
  return (
    <Frame title={title} projection={marks.length > 0} testId={testId}>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={t("chartAlt", { title, summary })}
        className="h-auto w-full"
      >
        {baseDay !== null && (
          <line
            x1={SIDE}
            x2={W - SIDE}
            y1={y(baseDay)}
            y2={y(baseDay)}
            stroke="var(--color-muted)"
            strokeDasharray="4 4"
          />
        )}
        <path d={path.join(" ")} fill="none" stroke={stroke} strokeWidth="2.5" />
        {points.map((p, i) => (
          <circle key={i} cx={x(i)} cy={y(p.day)} r="3.5" fill={stroke}>
            <title>{`${p.update} · ${f.date(p.date)}`}</title>
          </circle>
        ))}
        {marks.map((m) => (
          <g key={m.key}>
            <circle
              cx={markX}
              cy={y(m.day)}
              r="4.5"
              fill="var(--color-surface)"
              stroke={TONE_STROKE.amber}
              strokeWidth="2"
            >
              <title>{`${m.label} · ${f.date(m.date)}`}</title>
            </circle>
            <text
              x={markX}
              y={y(m.day) - 8}
              textAnchor="middle"
              fontSize="10"
              fill="var(--color-muted)"
            >
              {m.key.toUpperCase()}
            </text>
          </g>
        ))}
      </svg>
      <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
        {last && (
          <li>
            {t("finish")} <span className="font-medium text-text">{f.date(last.date)}</span>
          </li>
        )}
        {baseline && (
          <li>
            {t("baselineFinish")} <span className="font-medium text-text">{f.date(baseline)}</span>
          </li>
        )}
        {marks.map((m) => (
          <li key={m.key}>
            {m.label} <span className="font-medium text-text">{f.date(m.date)}</span>
          </li>
        ))}
      </ul>
      <table className="sr-only">
        <caption>{title}</caption>
        <thead>
          <tr>
            <th scope="col">{t("update")}</th>
            <th scope="col">{t("finish")}</th>
          </tr>
        </thead>
        <tbody>
          {points.map((p, i) => (
            <tr key={i}>
              <td>{p.update}</td>
              <td>{f.date(p.date)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Frame>
  );
}

function Trend({ data }: { data: Data }) {
  const t = useTranslations("pmoAgent.visuals");
  const points = pointsOf(data.points);
  if (points.length === 0) return null;
  return (
    <FinishChart
      title={t("trendTitle")}
      points={points}
      baseline={text(data.baseline_finish)}
      marks={[]}
      testId="visual-trend"
    />
  );
}

function Forecast({ data }: { data: Data }) {
  const t = useTranslations("pmoAgent.visuals");
  const f = useFormat();
  const points = pointsOf(data.history);
  const marks: Mark[] = (["p50", "p80"] as const).flatMap((key) => {
    const date = text(data[key]);
    const day = dayOf(date);
    return date && day !== null ? [{ key, label: t(key), day, date }] : [];
  });
  const low = numeric(data.eac_low);
  const high = numeric(data.eac_high);
  const currency = text(data.currency);
  if (points.length === 0 && marks.length === 0) return null;
  return (
    <div className="space-y-2">
      <FinishChart
        title={t("forecastTitle")}
        points={points}
        baseline={text(data.baseline_finish)}
        marks={marks}
        testId="visual-forecast"
      />
      {low !== null && high !== null && (
        <p className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-muted">{t("eacRange")}</span>
          <span className="font-medium tabular-nums">
            {t("eacRangeValue", { low: f.money(low, currency), high: f.money(high, currency) })}
          </span>
          <ProjectionTag />
        </p>
      )}
    </div>
  );
}

// --- Delay chain -------------------------------------------------------------------------------

function Chain({ data, refs }: { data: Data; refs: Refs }) {
  const t = useTranslations("pmoAgent.visuals");
  const f = useFormat();
  const finish = record(data.finish);
  const drivers = list(data.drivers).flatMap((d) => {
    const r = record(d);
    const id = text(r?.id);
    return r && id
      ? [
          {
            id,
            slip: numeric(r.slip_days),
            elements: list(r.elements).filter((e): e is string => typeof e === "string"),
            records: list(r.records).filter((e): e is string => typeof e === "string"),
          },
        ]
      : [];
  });
  if (drivers.length === 0) return null;
  const latest = text(finish?.latest);
  const baseline = text(finish?.baseline);
  const biggest = Math.max(1, ...drivers.map((d) => d.slip ?? 0));
  return (
    <Frame title={t("chainTitle")} testId="visual-chain">
      {latest && baseline && (
        <p className="text-xs text-muted">
          {t("chainFinish", { latest: f.date(latest), baseline: f.date(baseline) })}
        </p>
      )}
      <ol className="space-y-2">
        {drivers.map((d) => (
          <li key={d.id} className="space-y-1">
            <div className="flex items-center justify-between gap-2 text-sm">
              <RefId id={d.id} refs={refs} />
              <span className="tabular-nums text-muted">
                {d.slip === null ? t("slipUnknown") : t("slipDays", { count: d.slip })}
              </span>
            </div>
            <div className="h-1.5 rounded-full bg-surface-2" aria-hidden="true">
              <div
                className="h-full rounded-full bg-coral"
                style={{ width: `${Math.max(4, ((d.slip ?? 0) / biggest) * 100)}%` }}
              />
            </div>
            {(d.elements.length > 0 || d.records.length > 0) && (
              <p className="flex flex-wrap items-center gap-1.5 text-xs text-muted">
                {d.elements.length > 0 && <span>{t("elements")}</span>}
                {d.elements.map((id) => (
                  <RefId key={id} id={id} refs={refs} />
                ))}
                {d.records.length > 0 && <span>{t("records")}</span>}
                {d.records.map((id) => (
                  <RefId key={id} id={id} refs={refs} />
                ))}
              </p>
            )}
          </li>
        ))}
      </ol>
    </Frame>
  );
}

// --- Table -----------------------------------------------------------------------------------

const REF_COLUMNS = ["id", "project"];
const INDEX_COLUMNS = ["spi", "cpi"];

function DataTable({ data, refs }: { data: Data; refs: Refs }) {
  const t = useTranslations("pmoAgent.visuals");
  const f = useFormat();
  const [all, setAll] = useState(false);
  const columns = list(data.columns).filter((c): c is string => typeof c === "string");
  const rows = list(data.rows).filter(Array.isArray) as unknown[][];
  const title = text(data.title) ?? "";
  const currencyAt = columns.indexOf("currency");
  // A column with nothing in any row is left out, as is the currency (it goes with the amount).
  const shown = columns
    .map((name, at) => ({ name, at }))
    .filter(
      ({ name, at }) =>
        name !== "currency" &&
        rows.some((r) => r[at] !== null && r[at] !== undefined && r[at] !== ""),
    );
  if (shown.length === 0 || rows.length === 0) return null;
  const word = (group: string, key: string) =>
    t.has(`${group}.${key}`) ? t(`${group}.${key}`) : key;
  const visible = all ? rows : rows.slice(0, TABLE_ROWS_SHOWN);

  const cell = (name: string, value: unknown, row: unknown[]): ReactNode => {
    if (value === null || value === undefined || value === "") return "";
    if (REF_COLUMNS.includes(name) && typeof value === "string") {
      return <RefId id={value} refs={refs} />;
    }
    if (name === "kind" && typeof value === "string") return word("kinds", value);
    if (name === "next_due") return f.date(text(value));
    const n = numeric(value);
    if (n !== null && INDEX_COLUMNS.includes(name)) return f.index(n);
    if (n !== null && name === "amount") {
      const currency = currencyAt >= 0 ? text(row[currencyAt]) : null;
      return f.money(n, currency);
    }
    if (typeof value === "number") return f.number(value);
    return String(value);
  };

  return (
    <Frame title={title ? word("tables", title) : ""} testId="visual-table">
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              {shown.map(({ name }) => (
                <th key={name} scope="col" className="px-2 py-1.5 text-start font-medium">
                  {word("columns", name)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {visible.map((r, i) => (
              <tr key={i}>
                {shown.map(({ name, at }) => (
                  <td key={name} className="px-2 py-1.5 text-start align-top tabular-nums">
                    {cell(name, r[at], r)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length > TABLE_ROWS_SHOWN && (
        <button
          type="button"
          aria-expanded={all}
          onClick={() => setAll(!all)}
          className="text-xs font-medium text-lapis hover:underline focus-visible:outline-2 focus-visible:outline-lapis"
        >
          {all ? t("showFewer") : t("showAll", { count: rows.length })}
        </button>
      )}
    </Frame>
  );
}

/**
 * The charts and tables an answer carries (the server picks them from the tools' results, at
 * most three). Each is read defensively: a payload that is not in the expected shape is left
 * out. Money and cost indices appear only when the payload has them.
 */
export function PmoAgentVisuals({ visuals, refs }: { visuals: readonly PmoVisual[]; refs: Refs }) {
  if (visuals.length === 0) return null;
  return (
    <div className="space-y-3" data-testid="visuals">
      {visuals.map((v, i) => {
        const data = record(v.data) ?? {};
        switch (v.kind) {
          case "kpis":
            return <Kpis key={i} data={data} />;
          case "trend":
            return <Trend key={i} data={data} />;
          case "forecast":
            return <Forecast key={i} data={data} />;
          case "chain":
            return <Chain key={i} data={data} refs={refs} />;
          case "table":
            return <DataTable key={i} data={data} refs={refs} />;
          default:
            return null;
        }
      })}
    </div>
  );
}
