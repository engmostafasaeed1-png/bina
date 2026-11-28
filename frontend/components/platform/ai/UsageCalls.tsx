"use client";

import { useTranslations } from "next-intl";

import { CompanyName, TotalsFooter, figureColumns } from "@/components/platform/ai/UsageTable";
import { useUsageFormat } from "@/components/platform/ai/usageFormat";
import { Pager } from "@/components/pmo/ui";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Pill } from "@/components/ui/Pill";
import {
  USAGE_OUTCOMES,
  USAGE_PAGE_SIZE,
  type UsageCall,
  type UsageCalls as Calls,
  type UsageOutcome,
  type UsageTotals,
} from "@/lib/platform-api";
import type { Tone } from "@/lib/status";

const TONE: Record<UsageOutcome, Tone> = {
  answered: "green",
  refused: "amber",
  error: "red",
  not_verified: "amber",
};

/** A call's outcome in words (the colour only repeats them); an unknown one as recorded. */
function Outcome({ outcome }: { outcome: string }) {
  const t = useTranslations("platform.ai.usage.outcomes");
  const known = (USAGE_OUTCOMES as readonly string[]).includes(outcome);
  return (
    <Pill tone={known ? TONE[outcome as UsageOutcome] : "grey"}>
      {known ? t(outcome as UsageOutcome) : outcome}
    </Pill>
  );
}

/**
 * One row per recorded call, newest first as the API sends them, a page of 50 at a time; the
 * footer is the month's totals from the API (all pages, the same filters).
 */
export function UsageCalls({
  calls,
  totals,
  offset,
  caption,
  onPage,
}: {
  calls: Calls;
  totals: UsageTotals;
  offset: number;
  caption: string;
  onPage: (offset: number) => void;
}) {
  const t = useTranslations("platform.ai.usage");
  const f = useUsageFormat();
  const columns: Column<UsageCall>[] = [
    {
      key: "at",
      header: t("columns.at"),
      cellClass: "whitespace-nowrap tabular-nums",
      cell: (c) => <time dateTime={c.at}>{f.at(c.at)}</time>,
    },
    {
      key: "company",
      header: t("columns.company"),
      cell: (c) => <CompanyName name={c.tenant_name} id={c.tenant_id} />,
    },
    { key: "job", header: t("columns.job"), cell: (c) => f.job(c.job) },
    {
      key: "task",
      header: t("columns.task"),
      cell: (c) => (
        <span dir="ltr" className="font-mono text-xs">
          {c.task}
        </span>
      ),
    },
    {
      key: "provider",
      header: t("columns.providerName"),
      cell: (c) => <span dir="auto">{c.provider}</span>,
    },
    {
      key: "model",
      header: t("columns.model"),
      cell: (c) => (
        <span dir="ltr" className="font-mono text-xs">
          {c.model}
        </span>
      ),
    },
    ...figureColumns<UsageCall>(t, f, {}),
    { key: "outcome", header: t("columns.outcome"), cell: (c) => <Outcome outcome={c.outcome} /> },
  ];
  return (
    <div className="space-y-3">
      <DataTable
        caption={caption}
        columns={columns}
        rows={calls.items}
        rowKey={(c) => `${c.at}|${c.tenant_id}|${c.task}|${calls.items.indexOf(c)}`}
        rowTestId="usage-call"
        footer={
          <TotalsFooter
            label={t("totalAllPages")}
            labelSpan={6}
            cells={[
              f.count(totals.input_tokens),
              f.count(totals.output_tokens),
              f.usd(totals.usd_estimate),
              null,
            ]}
          />
        }
      />
      <Pager total={calls.total} offset={offset} pageSize={USAGE_PAGE_SIZE} onChange={onPage} />
    </div>
  );
}
