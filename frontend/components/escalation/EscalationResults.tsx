"use client";

import { useLocale, useTranslations } from "next-intl";
import { useContext, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import { Notice } from "@/components/pmo/ui";
import { Button, buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ChartPanel, useMonthName } from "@/components/ui/Charts";
import { TrendChart, type Series } from "@/components/ui/ChartsMore";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { Pill } from "@/components/ui/Pill";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import { Link } from "@/i18n/navigation";
import {
  escalationApi,
  figureText,
  moneyText,
  percentText,
  useEscalationError,
  WARNING_CODES,
  type EscalationView,
  type PeriodResult,
  type WarningView,
} from "@/lib/escalation-api";
import type { Tone } from "@/lib/status";

import { PeriodsEditor } from "./PeriodsEditor";
import { escalationHref, seriesName } from "./useEscalation";

const KNOWN_WARNINGS: readonly string[] = WARNING_CODES;
const SEVERITY_TONE: Record<WarningView["severity"], Tone> = { warn: "amber", info: "lapis" };
const SERIES_TONES: readonly Tone[] = ["lapis", "green", "amber", "red", "grey"];

/** The escalation figures of a warning, written in the contract's currency and the user's digits. */
function WarningItem({
  projectId,
  warning,
  currency,
  claimsLink,
}: {
  projectId: string;
  warning: WarningView;
  currency: string;
  claimsLink: string | null;
}) {
  const t = useTranslations("escalation.results.warnings");
  const ts = useTranslations("escalation");
  const locale = useLocale();
  const monthName = useMonthName();
  const f = warning.figures;
  const known = KNOWN_WARNINGS.includes(warning.code);
  const text = known
    ? t(warning.code as (typeof WARNING_CODES)[number], {
        month: warning.month ? monthName(warning.month.slice(0, 7)) : "—",
        pn: f.pn ?? "—",
        move: percentText(f.move_pct, locale) ?? "—",
        threshold: percentText(f.threshold_pct, locale) ?? "—",
        series: f.series ?? "—",
        cumulative: moneyText(f.cumulative, currency, locale) ?? "—",
        cap: moneyText(f.cap_amount, currency, locale) ?? "—",
        used: percentText(f.used_pct, locale) ?? "—",
      })
    : t("other", { code: warning.code });
  const severity = warning.severity === "warn" ? "warn" : "info";
  return (
    <li
      data-testid="escalation-warning"
      className="flex flex-wrap items-center gap-3 rounded-[var(--radius-ctl)] border border-line p-3"
    >
      <Pill tone={SEVERITY_TONE[severity]}>{ts(`severity.${severity}`)}</Pill>
      <span className="min-w-0 flex-1" dir="auto">
        {text}
      </span>
      {warning.code === "threshold_crossed" && claimsLink && (
        <Link
          href={`/projects/${encodeURIComponent(projectId)}/${claimsLink}`}
          className={buttonClass("ghost")}
        >
          {t("startClaim")}
        </Link>
      )}
    </li>
  );
}

/**
 * The results: the warnings, the cumulative, forecast and exposure (or claimable) figures, the
 * periods with their Pn and adjustment, how the figures moved, the forecast and the CSV export,
 * then the periods to edit. Before the setup is saved it only points to Setup. A figure that
 * cannot be worked out (a missing index value) is "not available", never 0.
 */
export function EscalationResults({
  projectId,
  escalation,
  onChanged,
}: {
  projectId: string;
  escalation: EscalationView;
  onChanged: (view: EscalationView) => void;
}) {
  const t = useTranslations("escalation.results");
  const locale = useLocale();
  const lang = locale === "ar" ? "ar" : "en";
  const monthName = useMonthName();
  const toNotice = useEscalationError();
  const project = useContext(PmoProjectContext)?.project;
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<ErrorNotice | null>(null);
  const { contract, results } = escalation;

  if (!contract || !results) {
    return (
      <EmptyState
        title={t("noSetup")}
        body={t("noSetupBody")}
        action={
          <Link href={escalationHref(projectId, "setup")} className={buttonClass("brass")}>
            {t("openSetup")}
          </Link>
        }
      />
    );
  }

  const currency = contract.currency;
  const money = (v: string | null) => moneyText(v, currency, locale);
  const na = <span className="text-muted">{t("notAvailable")}</span>;
  const names = new Map(escalation.items.map((i) => [i.series_id, seriesName(i, locale)]));
  const forecast = results.forecast;

  const cards: SummaryCard[] = [
    {
      key: "cumulative",
      label: t("cumulative"),
      value: money(results.cumulative) ?? "—",
      tone: "lapis",
    },
    {
      key: "forecast",
      label: t("forecast"),
      value: money(forecast.adjustment) ?? t("notAvailable"),
      tone: "amber",
      hint: forecast.provisional ? t("forecastProvisional") : undefined,
    },
    {
      key: "exposure",
      label: t(`wording.${escalation.wording}`),
      value: money(forecast.exposure) ?? t("notAvailable"),
      tone: escalation.wording === "claimable" ? "green" : "red",
      hint: t(`wordingHint.${escalation.wording}`),
    },
    {
      key: "pn",
      label: t("latestPn"),
      value: figureText(results.latest_pn),
      tone: "grey",
    },
    {
      key: "cap",
      label: t("capUsed"),
      value: percentText(results.cap_used_pct, locale) ?? t("noCap"),
      tone: "grey",
      hint: results.cap_amount ? t("capOf", { cap: money(results.cap_amount) ?? "—" }) : undefined,
    },
  ];

  const columns: Column<PeriodResult>[] = [
    { key: "month", header: t("col.month"), cell: (p) => monthName(p.month.slice(0, 7)) },
    {
      key: "amount",
      header: t("col.amount"),
      cell: (p) => money(p.amount),
      align: "end",
      cellClass: "tabular-nums",
    },
    {
      key: "pn",
      header: t("col.pn"),
      cell: (p) => (p.pn === null ? na : <span dir="ltr">{p.pn}</span>),
      align: "end",
      cellClass: "tabular-nums",
    },
    {
      key: "adjustment",
      header: t("col.adjustment"),
      cell: (p) => (p.adjustment === null ? na : money(p.adjustment)),
      align: "end",
      cellClass: "tabular-nums",
    },
    {
      key: "cumulative",
      header: t("col.cumulative"),
      cell: (p) => money(p.cumulative),
      align: "end",
      cellClass: "tabular-nums",
    },
    {
      key: "badges",
      header: t("col.status"),
      cell: (p) => (
        <span className="flex flex-wrap gap-1">
          {p.provisional && <Pill tone="amber">{t("badges.provisional")}</Pill>}
          {p.capped && <Pill tone="lapis">{t("badges.capped")}</Pill>}
          {p.revision !== null && (
            <Pill tone="grey">
              {t("badges.revision", {
                amount: `${Number(p.revision) > 0 ? "+" : ""}${money(p.revision) ?? p.revision}`,
              })}
            </Pill>
          )}
        </span>
      ),
    },
  ];

  const ratioPoints = results.ratios[0]?.points ?? [];
  const cumulativeSeries: Series[] = [
    {
      key: "cumulative",
      label: t("cumulativeSeries"),
      tone: "lapis",
      values: results.periods.map((p) => Number(p.cumulative)),
    },
  ];
  const ratioSeries: Series[] = results.ratios.map((r, i) => ({
    key: r.series_id,
    label: names.get(r.series_id) ?? r.series_id,
    tone: SERIES_TONES[i % SERIES_TONES.length],
    values: r.points.map(([, v]) => (v === null ? null : Number(v))),
  }));

  async function exportCsv() {
    setExporting(true);
    setExportError(null);
    try {
      await escalationApi.downloadExport(
        projectId,
        lang,
        `escalation-${project?.code ?? projectId}.csv`,
      );
    } catch (err) {
      setExportError(toNotice(err));
    } finally {
      setExporting(false);
    }
  }

  return (
    <div className="space-y-6">
      <Card as="section" aria-labelledby="escalation-warnings" className="space-y-3 p-4">
        <h2 id="escalation-warnings" className="font-display text-lg font-semibold">
          {t("warningsTitle")}
        </h2>
        {escalation.warnings.length === 0 ? (
          <p className="text-muted">{t("noWarnings")}</p>
        ) : (
          <ul aria-label={t("warningsTitle")} className="space-y-2">
            {escalation.warnings.map((w, i) => (
              <WarningItem
                key={`${w.code}-${w.month ?? ""}-${i}`}
                projectId={projectId}
                warning={w}
                currency={currency}
                claimsLink={escalation.claims_link}
              />
            ))}
          </ul>
        )}
      </Card>

      <SummaryStrip cards={cards} label={t("summaryLabel")} />

      <Card as="section" aria-labelledby="escalation-periods-table" className="overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 p-4">
          <h2 id="escalation-periods-table" className="font-display text-lg font-semibold">
            {t("periodsTitle")}
          </h2>
          <Button kind="ghost" disabled={exporting} onClick={() => void exportCsv()}>
            {t("exportCsv")}
          </Button>
        </div>
        {exportError && (
          <div className="px-4 pb-3">
            <Notice notice={exportError} />
          </div>
        )}
        {results.periods.length === 0 ? (
          <EmptyState compact title={t("noPeriods")} />
        ) : (
          <DataTable
            caption={t("periodsCaption")}
            columns={columns}
            rows={results.periods}
            rowKey={(p) => p.month}
            rowTestId={(p) => `period-${p.month.slice(0, 7)}`}
          />
        )}
      </Card>

      {results.periods.length > 0 && (
        <ChartPanel screen="escalation">
          <TrendChart
            title={t("cumulativeChart")}
            testId="chart-escalation-cumulative"
            labels={results.periods.map((p) => monthName(p.month.slice(0, 7)))}
            series={cumulativeSeries}
            format={(v) => money(String(v)) ?? String(v)}
          />
          {ratioPoints.length > 1 && (
            <TrendChart
              title={t("ratioChart")}
              testId="chart-escalation-ratios"
              labels={ratioPoints.map(([m]) => monthName(m.slice(0, 7)))}
              series={ratioSeries}
              format={(v) => v.toFixed(4)}
              fitToData
            />
          )}
        </ChartPanel>
      )}

      <Card as="section" aria-labelledby="escalation-forecast" className="space-y-3 p-4">
        <h2 id="escalation-forecast" className="font-display text-lg font-semibold">
          {t("forecastTitle")}
        </h2>
        <p className="text-sm text-muted">{t("forecastIntro")}</p>
        <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Fact label={t("forecastRemaining")}>{money(forecast.remaining_value)}</Fact>
          <Fact label={t("forecastMonths")}>{forecast.months}</Fact>
          <Fact label={t("forecastMonthly")}>{money(forecast.monthly_amount)}</Fact>
          <Fact label={t("forecastPn")}>
            {forecast.pn === null ? na : <span dir="ltr">{forecast.pn}</span>}
          </Fact>
          <Fact label={t("forecastAdjustment")}>
            {forecast.adjustment === null ? na : money(forecast.adjustment)}
          </Fact>
          <Fact label={t(`wording.${escalation.wording}`)}>
            {forecast.exposure === null ? na : money(forecast.exposure)}
          </Fact>
        </dl>
        {forecast.provisional && <Pill tone="amber">{t("forecastProvisional")}</Pill>}
      </Card>

      <PeriodsEditor projectId={projectId} escalation={escalation} onSaved={onChanged} />
      <p className="text-sm text-muted">
        <Link href={escalationHref(projectId, "setup")} className="underline">
          {t("changeSetup")}
        </Link>
      </p>
    </div>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs font-medium text-muted">{label}</dt>
      <dd className="mt-0.5 tabular-nums">{children}</dd>
    </div>
  );
}
