"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import { dualDateText } from "@/components/pmo/DualDate";
import { ChartPanel, useMonthName } from "@/components/ui/Charts";
import { TrendChart } from "@/components/ui/ChartsMore";
import { buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { Pill } from "@/components/ui/Pill";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import { Link } from "@/i18n/navigation";
import {
  escrowApi,
  pctText,
  sarText,
  WARNING_CODES,
  type CertificateView,
  type DrawSummary,
  type EscrowView,
  type MoneyView,
  type NodeView,
  type WarningSeverity,
  type WarningView,
} from "@/lib/escrow-api";
import type { Tone } from "@/lib/status";

import { DRAW_STATUS_TONE, drawHref, escrowHref, plainNumber } from "./shared";

export const SEVERITY_TONE: Record<WarningSeverity, Tone> = {
  info: "lapis",
  warn: "amber",
  alert: "red",
};

const KNOWN_WARNINGS: readonly string[] = WARNING_CODES;
const OPEN_DRAW: readonly string[] = ["draft", "submitted", "approved"];

/** Where a warning is fixed, and the words of its link; null when there is no one place. */
export function warningLink(
  projectId: string,
  w: WarningView,
): { href: string; label: "prepareDraw" | "addCertificate" | "openDraw" } | null {
  switch (w.code) {
    case "draw_ready":
      return {
        href: escrowHref(
          projectId,
          "draws",
          w.stage_id ? `&new=${encodeURIComponent(w.stage_id)}` : "",
        ),
        label: "prepareDraw",
      };
    case "certificate_needed":
      return { href: escrowHref(projectId, "setup", "", "#certificates"), label: "addCertificate" };
    case "certificate_missing":
    case "draw_waiting":
      return w.draw_id ? { href: drawHref(projectId, w.draw_id), label: "openDraw" } : null;
    default:
      return null;
  }
}

/** The latest certificate for the whole project (no WBS node): latest issue date, then entry. */
export function latestWholeCertificate(certs: readonly CertificateView[]): CertificateView | null {
  return (
    certs
      .filter((c) => c.wbs_code === null)
      .sort(
        (a, b) =>
          b.issued_on.localeCompare(a.issued_on) || b.created_at.localeCompare(a.created_at),
      )[0] ?? null
  );
}

/** One warning: its severity, its sentence and the link to where it is fixed. */
export function WarningItem({
  projectId,
  warning,
  escrow,
}: {
  projectId: string;
  warning: WarningView;
  escrow: EscrowView;
}) {
  const t = useTranslations("escrow");
  const locale = useLocale();
  const f = warning.figures;
  const pct = (v: string | undefined) => pctText(v, locale) ?? "—";
  const stage = escrow.stages.find((s) => s.id === warning.stage_id)?.name ?? t("warnings.aStage");
  const text = KNOWN_WARNINGS.includes(warning.code)
    ? t(`warnings.${warning.code as (typeof WARNING_CODES)[number]}`, {
        stage,
        certified: pct(f.certified_pct),
        expected: pct(f.expected_pct),
        threshold: pct(f.threshold_pct),
        days: f.days ?? "—",
        waiting_days: f.waiting_days ?? "—",
        collected: pct(f.collected_share_pct),
        points: plainNumber(f.points) || "—",
        difference: sarText(f.difference, locale) ?? "—",
        tolerance: sarText(f.tolerance, locale) ?? "—",
      })
    : t("warnings.other", { code: warning.code });
  const link = warningLink(projectId, warning);
  const severity = (["info", "warn", "alert"] as const).includes(warning.severity)
    ? warning.severity
    : "info";
  return (
    <li
      data-testid="escrow-warning"
      className="flex flex-wrap items-center gap-3 rounded-[var(--radius-ctl)] border border-line p-3"
    >
      <Pill tone={SEVERITY_TONE[severity]}>{t(`severity.${severity}`)}</Pill>
      <span className="min-w-0 flex-1" dir="auto">
        {text}
      </span>
      {link && (
        <Link href={link.href} className={buttonClass("ghost")}>
          {t(`warnings.${link.label}`)}
        </Link>
      )}
    </li>
  );
}

/** The balance, collected, released and sold value of the account, and the progress chart. */
function MoneyPanel({ projectId, money }: { projectId: string; money: MoneyView | null }) {
  const t = useTranslations("escrow.overview.money");
  const locale = useLocale();
  const lang = locale === "ar" ? "ar" : "en";
  const monthName = useMonthName();
  if (!money) {
    return (
      <p className="text-sm text-muted">
        {t("none")}{" "}
        <Link href={escrowHref(projectId, "units")} className="underline">
          {t("openUnits")}
        </Link>
      </p>
    );
  }
  const sar = (v: string) => sarText(v, locale) ?? v;
  const cards: SummaryCard[] = [
    {
      key: "balance",
      label: t("balance"),
      value: sar(money.expected_balance),
      tone: "lapis",
      hint:
        money.bank_balance !== null && money.bank_balance_on
          ? t("bankHint", {
              amount: sar(money.bank_balance),
              date: dualDateText(money.bank_balance_on, lang),
            })
          : t("noBank"),
    },
    {
      key: "collected",
      label: t("collected"),
      value: sar(money.collected),
      tone: "green",
      hint:
        money.collected_share_pct === null
          ? undefined
          : t("collectedHint", { pct: pctText(money.collected_share_pct, locale) ?? "—" }),
    },
    { key: "released", label: t("released"), value: sar(money.released), tone: "amber" },
    { key: "sold", label: t("sold"), value: sar(money.sold_value), tone: "grey" },
  ];
  const num = (v: string | null) => (v === null || v === "" ? null : Number(v));
  return (
    <div className="space-y-4">
      <SummaryStrip cards={cards} label={t("label")} />
      <ChartPanel screen="escrow">
        <TrendChart
          title={t("chartTitle")}
          testId="chart-escrow-progress"
          labels={money.monthly.map((m) => monthName(m.month))}
          format={(v) => pctText(String(v), locale) ?? String(v)}
          series={[
            {
              key: "collected",
              label: t("collectedSeries"),
              tone: "lapis",
              values: money.monthly.map((m) => num(m.collected_share_pct)),
            },
            {
              key: "certified",
              label: t("certifiedSeries"),
              tone: "green",
              values: money.monthly.map((m) => num(m.certified_pct)),
            },
          ]}
        />
      </ChartPanel>
    </div>
  );
}

/**
 * The escrow at a glance: certified progress (the only figure that decides a stage), expected
 * progress with where it comes from (never shown as 0% when it is not available), the next stage
 * and its threshold, the open draw; then the warnings, each with a link to where it is fixed,
 * and expected progress by WBS node.
 */
export function EscrowOverview({ projectId, escrow }: { projectId: string; escrow: EscrowView }) {
  const t = useTranslations("escrow");
  const tc = useTranslations("escrow.overview");
  const locale = useLocale();
  const lang = locale === "ar" ? "ar" : "en";
  const [draws, setDraws] = useState<DrawSummary[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    if (!escrow.account) return;
    escrowApi
      .listDraws(projectId)
      .then((list) => !cancelled && setDraws(list))
      .catch(() => !cancelled && setDraws([])); // the cards say "None"; the Draws tab shows the error
    return () => {
      cancelled = true;
    };
  }, [projectId, escrow.account]);

  if (!escrow.account) {
    return (
      <EmptyState
        title={tc("noAccount")}
        body={tc("noAccountBody")}
        action={
          <Link href={escrowHref(projectId, "setup")} className={buttonClass("brass")}>
            {tc("openSetup")}
          </Link>
        }
      />
    );
  }

  const cert = latestWholeCertificate(escrow.certificates);
  const expected = escrow.expected;
  const expectedSource =
    expected.source === "schedule"
      ? tc("fromSchedule", {
          date: expected.data_date ? dualDateText(expected.data_date, lang) : "—",
        })
      : expected.source === "manual"
        ? tc("byHand")
        : tc("noSchedule");
  const live = new Set((draws ?? []).filter((d) => d.status !== "rejected").map((d) => d.stage_id));
  const next = escrow.stages.find((s) => !live.has(s.id)) ?? null;
  const open =
    (draws ?? [])
      .filter((d) => OPEN_DRAW.includes(d.status))
      .sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null;

  const cards: SummaryCard[] = [
    {
      key: "certified",
      label: tc("certified"),
      value: pctText(cert?.certified_pct, locale) ?? tc("notAvailable"),
      tone: "green",
      hint: cert
        ? tc("certifiedOn", { date: dualDateText(cert.issued_on, lang) })
        : tc("noCertificate"),
    },
    {
      key: "expected",
      label: tc("expected"),
      value: pctText(expected.total.expected_pct, locale) ?? tc("notAvailable"),
      tone: "lapis",
      hint: expectedSource,
    },
    {
      key: "next",
      label: tc("nextStage"),
      value: next ? next.name : escrow.stages.length === 0 ? tc("noStages") : tc("allDrawn"),
      tone: "amber",
      hint: next
        ? tc("nextStageHint", { threshold: pctText(next.threshold_pct, locale) ?? "—" })
        : undefined,
    },
    {
      key: "open",
      label: tc("openDraw"),
      value: open ? t(`draws.statuses.${open.status}`) : tc("noOpenDraw"),
      tone: open ? DRAW_STATUS_TONE[open.status] : "grey",
      hint: open ? tc("openDrawHint", { stage: open.stage_name }) : undefined,
      href: open ? drawHref(projectId, open.id) : undefined,
    },
  ];

  const nodeColumns: Column<NodeView>[] = [
    {
      key: "node",
      header: tc("node"),
      cell: (n) => (
        <span>
          {n.wbs_code && (
            <span className="tabular-nums" dir="ltr">
              {n.wbs_code}
            </span>
          )}
          {n.name && n.name !== n.wbs_code && (
            <>
              <span aria-hidden="true"> · </span>
              <bdi>{n.name}</bdi>
            </>
          )}
        </span>
      ),
    },
    {
      key: "expected",
      header: tc("expected"),
      cell: (n) =>
        pctText(n.expected_pct, locale) ?? <span className="text-muted">{tc("notAvailable")}</span>,
      cellClass: "tabular-nums",
    },
    {
      key: "activities",
      header: tc("activities"),
      cell: (n) => (expected.source === "schedule" ? n.activities : "—"),
      cellClass: "tabular-nums",
    },
  ];

  return (
    <div className="space-y-6">
      <SummaryStrip cards={cards} label={tc("summaryLabel")} />
      <p className="text-sm text-muted">{tc("expectedNote")}</p>
      <MoneyPanel projectId={projectId} money={escrow.money} />

      <Card as="section" aria-labelledby="escrow-warnings" className="space-y-3 p-4">
        <h2 id="escrow-warnings" className="font-display text-lg font-semibold">
          {tc("warningsTitle")}
        </h2>
        {escrow.warnings.length === 0 ? (
          <p className="text-muted">{tc("noWarnings")}</p>
        ) : (
          <ul aria-label={tc("warningsTitle")} className="space-y-2">
            {escrow.warnings.map((w, i) => (
              <WarningItem
                key={`${w.code}-${w.stage_id ?? ""}-${w.draw_id ?? ""}-${i}`}
                projectId={projectId}
                warning={w}
                escrow={escrow}
              />
            ))}
          </ul>
        )}
      </Card>

      {expected.nodes.length > 0 && (
        <Card as="section" aria-labelledby="escrow-nodes" className="overflow-hidden">
          <div className="space-y-1 p-4">
            <h2 id="escrow-nodes" className="font-display text-lg font-semibold">
              {tc("nodesTitle")}
            </h2>
            {expected.missing_codes.length > 0 && (
              <p className="text-sm text-muted">
                {tc("missingCodes", { codes: expected.missing_codes.join(", ") })}
              </p>
            )}
            {expected.ambiguous_codes.length > 0 && (
              <p className="text-sm text-muted">
                {tc("ambiguousCodes", { codes: expected.ambiguous_codes.join(", ") })}
              </p>
            )}
          </div>
          <DataTable
            caption={tc("nodesCaption")}
            columns={nodeColumns}
            rows={expected.nodes}
            rowKey={(n) => n.wbs_code ?? n.name}
          />
        </Card>
      )}
    </div>
  );
}
