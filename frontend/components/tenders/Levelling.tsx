"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Money } from "@/components/pmo/Money";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { BarChart } from "@/components/ui/Charts";
import { GroupedBars, StackedBars } from "@/components/ui/ChartsMore";
import { TABLE_CLASS, TD_CLASS, TFOOT_ROW_CLASS, TH_CLASS } from "@/components/ui/DataTable";
import { SkeletonCards } from "@/components/ui/Skeleton";
import type { Tone } from "@/lib/status";
import {
  tendersApi,
  useTenderError,
  worstFlag,
  type BidColumn,
  type Flag,
  type LevellingItem,
  type LevellingView,
  type Severity,
  type TenderView,
} from "@/lib/tenders-api";

import { BenchmarkSource, SeverityPill, useNumber } from "./parts";

/** A cell's tone from its worst flag: high red, medium amber, low a subtle tint. */
export const FLAG_CELL: Record<Severity, string> = {
  high: "bg-tint-red text-on-red",
  medium: "bg-tint-amber text-on-amber",
  low: "bg-tint-grey",
};

const SECTION_TONES: readonly Tone[] = ["lapis", "green", "amber", "grey", "red"];

/** The flags that still count on a whole bid or a cell (a dismissed finding does not). */
const counted = (flags: readonly Flag[] | undefined) =>
  (flags ?? []).filter((f) => f.status !== "dismissed");

/**
 * The levelling table: one row per BOQ item, one rate column per bid (a cell takes the tone of
 * its worst flag, and its tooltip gives the figures), the bidders' median and the benchmark
 * with its source. Below it the stated and corrected totals and the findings on a whole bid,
 * then the charts. Every figure comes from the API (`app/tenders/rules.py`); an editor runs
 * the rules again with "Run rules".
 */
export function LevellingTab({ tender, canEdit }: { tender: TenderView; canEdit: boolean }) {
  const t = useTranslations("tenders.levelling");
  const toNotice = useTenderError();
  const [view, setView] = useState<LevellingView | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [running, setRunning] = useState(false);

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .getLevelling(tender.id)
      .then((v) => !cancelled && setView(v))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [tender.id, toNotice]);

  const run = async () => {
    setRunning(true);
    setError(null);
    try {
      setView(await tendersApi.runLevelling(tender.id));
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-4">
      <Card as="section" className="space-y-4 p-5" aria-labelledby="levelling-heading">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-prose space-y-1">
            <h2 id="levelling-heading" className="font-display text-lg font-semibold">
              {t("heading")}
            </h2>
            <p className="text-sm text-muted">{t("intro")}</p>
          </div>
          {canEdit && (
            <Button
              kind="brass"
              onClick={run}
              disabled={running || view === null || view.bids.length === 0}
            >
              {running ? t("running") : t("run")}
            </Button>
          )}
        </div>
        {error && <Notice notice={error} />}
        {view === null && !error && (
          <>
            <p role="status" className="sr-only">
              {t("loading")}
            </p>
            <SkeletonCards />
          </>
        )}
        {view !== null && view.bids.length === 0 && (
          <p className="text-sm text-muted">{t("noBids")}</p>
        )}
        {view !== null && view.bids.length > 0 && (
          <>
            <p className="text-sm text-muted" role="status">
              {t("open", { n: String(view.open_findings) })}
            </p>
            <LevellingTable view={view} />
          </>
        )}
      </Card>
      {view !== null && view.bids.length > 0 && <LevellingCharts view={view} />}
    </div>
  );
}

function LevellingTable({ view }: { view: LevellingView }) {
  const t = useTranslations("tenders.levelling");
  const tKinds = useTranslations("tenders.kinds");
  return (
    <div className="overflow-x-auto">
      <table className={TABLE_CLASS} data-testid="levelling-table">
        <caption className="sr-only">{t("caption")}</caption>
        <thead>
          <tr>
            <th scope="col" className={TH_CLASS}>
              {t("columns.item")}
            </th>
            <th scope="col" className={TH_CLASS}>
              {t("columns.description")}
            </th>
            <th scope="col" className={`${TH_CLASS} text-end`}>
              {t("columns.quantity")}
            </th>
            {view.bids.map((b) => (
              <th key={b.bid_id} scope="col" className={`${TH_CLASS} text-end`}>
                <span dir="auto">{b.name}</span>
              </th>
            ))}
            <th scope="col" className={`${TH_CLASS} text-end`}>
              {t("columns.median")}
            </th>
            <th scope="col" className={TH_CLASS}>
              {t("columns.benchmark")}
            </th>
          </tr>
        </thead>
        <tbody>
          {view.items.map((item) => (
            <ItemRow key={item.id} item={item} bids={view.bids} />
          ))}
        </tbody>
        <tfoot>
          <tr className={TFOOT_ROW_CLASS}>
            <th scope="row" colSpan={3} className={`${TD_CLASS} text-start`}>
              {t("stated")}
            </th>
            {view.bids.map((b) => (
              <td key={b.bid_id} className={`${TD_CLASS} text-end`} data-testid="total-stated">
                <Money amount={view.totals[b.bid_id]?.stated} currency={view.currency} />
              </td>
            ))}
            <td className={TD_CLASS} colSpan={2} />
          </tr>
          <tr className={TFOOT_ROW_CLASS}>
            <th scope="row" colSpan={3} className={`${TD_CLASS} text-start`}>
              {t("corrected")}
            </th>
            {view.bids.map((b) => (
              <td key={b.bid_id} className={`${TD_CLASS} text-end`} data-testid="total-corrected">
                <Money amount={view.totals[b.bid_id]?.corrected} currency={view.currency} />
              </td>
            ))}
            <td className={TD_CLASS} colSpan={2} />
          </tr>
          <tr>
            <th scope="row" colSpan={3} className={`${TD_CLASS} text-start font-normal`}>
              {t("bidFlags")}
            </th>
            {view.bids.map((b) => (
              <td key={b.bid_id} className={`${TD_CLASS} text-end`}>
                <span className="flex flex-wrap justify-end gap-1">
                  {counted(view.bid_flags[b.bid_id]).map((f) => (
                    <span key={f.finding_id} className="inline-flex items-center gap-1 text-xs">
                      <SeverityPill severity={f.severity} />
                      {tKinds(f.kind)}
                    </span>
                  ))}
                </span>
              </td>
            ))}
            <td className={TD_CLASS} colSpan={2} />
          </tr>
        </tfoot>
      </table>
    </div>
  );
}

function ItemRow({ item, bids }: { item: LevellingItem; bids: BidColumn[] }) {
  const t = useTranslations("tenders.levelling");
  const tKinds = useTranslations("tenders.kinds");
  const tSeverity = useTranslations("tenders.severity");
  const number = useNumber();
  const source = item.benchmark?.source ?? null;
  return (
    <tr data-testid="levelling-row">
      <td className={TD_CLASS}>{item.ref ?? number(item.seq)}</td>
      <td className={TD_CLASS}>
        <span dir="auto">{item.description}</span>
        {item.section && (
          <span dir="auto" className="block text-xs text-muted">
            {item.section}
          </span>
        )}
      </td>
      <td className={`${TD_CLASS} text-end tabular-nums`}>
        {number(item.quantity)} {item.unit ? <span dir="auto">{item.unit}</span> : null}
      </td>
      {bids.map((b) => {
        const cell = item.rates[b.bid_id];
        const flags = counted(item.flags[b.bid_id]);
        const worst = worstFlag(flags, source);
        const tip = [
          `${t("tip.rate")}: ${cell?.rate != null ? number(cell.rate) : (cell?.note ?? t("tip.none"))}`,
          cell?.amount != null ? `${t("tip.amount")}: ${number(cell.amount)}` : null,
          cell?.corrected_amount != null
            ? `${t("tip.corrected")}: ${number(cell.corrected_amount)}`
            : null,
          item.median != null ? `${t("tip.median")}: ${number(item.median)}` : null,
          item.benchmark ? `${t("tip.benchmark")}: ${number(item.benchmark.rate)}` : null,
          ...flags.map((f) => `${tKinds(f.kind)} (${tSeverity(f.severity)})`),
        ]
          .filter(Boolean)
          .join("\n");
        return (
          <td
            key={b.bid_id}
            className={`${TD_CLASS} text-end tabular-nums ${worst ? FLAG_CELL[worst] : ""}`}
            title={tip}
            data-testid="rate-cell"
            data-flag={worst ?? undefined}
          >
            {cell?.rate != null ? (
              number(cell.rate)
            ) : cell?.note ? (
              <span dir="auto" className="text-xs">
                {cell.note}
              </span>
            ) : (
              <span aria-label={t("tip.none")}>—</span>
            )}
          </td>
        );
      })}
      <td className={`${TD_CLASS} text-end tabular-nums`}>{number(item.median)}</td>
      {/* The benchmark is never coloured: it is the reference, not a finding. */}
      <td className={TD_CLASS} data-testid="benchmark-cell">
        {item.benchmark ? (
          <span className="flex flex-col">
            <span className="tabular-nums">{number(item.benchmark.rate)}</span>
            <BenchmarkSource source={item.benchmark.source} asOf={item.benchmark.as_of} />
          </span>
        ) : (
          <span className="text-muted">{t("noBenchmark")}</span>
        )}
      </td>
    </tr>
  );
}

function LevellingCharts({ view }: { view: LevellingView }) {
  const t = useTranslations("tenders.levelling.charts");
  const number = useNumber();
  const tSections = useTranslations("tenders.levelling");
  const totals = view.bids.map((b) => ({
    key: b.bid_id,
    label: b.name,
    values: [
      Number(view.totals[b.bid_id]?.stated ?? 0),
      Number(view.totals[b.bid_id]?.corrected ?? 0),
    ],
  }));
  const sections = view.sections.map((s, i) => ({
    key: `${s.first_seq}`,
    label: s.section ?? tSections("noSection"),
    tone: SECTION_TONES[i % SECTION_TONES.length],
  }));
  const bySection = view.bids.map((b) => ({
    key: b.bid_id,
    label: b.name,
    values: view.sections.map((s) => Number(s.totals[b.bid_id] ?? 0)),
  }));
  const findings = view.bids.map((b) => ({
    key: b.bid_id,
    label: b.name,
    tone: "amber" as Tone,
    value:
      counted(view.bid_flags[b.bid_id]).length +
      view.items.reduce((n, i) => n + counted(i.flags[b.bid_id]).length, 0),
  }));
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <GroupedBars
        title={t("totals")}
        testId="chart-totals"
        series={[
          { key: "stated", label: t("stated"), tone: "grey" },
          { key: "corrected", label: t("corrected"), tone: "lapis" },
        ]}
        rows={totals}
        format={(v) => number(v)}
      />
      <StackedBars
        title={t("sections")}
        testId="chart-sections"
        series={sections}
        rows={bySection}
      />
      <BarChart title={t("findings")} testId="chart-findings" items={findings} />
      {view.sections.length > 0 && <SectionIndexTable view={view} />}
    </div>
  );
}

/** Each bid's section total over the section's median (1 is the median). */
function SectionIndexTable({ view }: { view: LevellingView }) {
  const t = useTranslations("tenders.levelling");
  const number = useNumber();
  return (
    <Card className="overflow-x-auto p-4 lg:col-span-3">
      <table className={TABLE_CLASS}>
        <caption className="pb-2 text-start font-semibold">{t("sectionIndex")}</caption>
        <thead>
          <tr>
            <th scope="col" className={TH_CLASS}>
              {t("columns.section")}
            </th>
            {view.bids.map((b) => (
              <th key={b.bid_id} scope="col" className={`${TH_CLASS} text-end`}>
                <span dir="auto">{b.name}</span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {view.sections.map((s) => (
            <tr key={s.first_seq}>
              <th scope="row" className={`${TD_CLASS} text-start font-normal`}>
                <span dir="auto">{s.section ?? t("noSection")}</span>
              </th>
              {view.bids.map((b) => (
                <td key={b.bid_id} className={`${TD_CLASS} text-end tabular-nums`}>
                  {number(s.index[b.bid_id])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}
