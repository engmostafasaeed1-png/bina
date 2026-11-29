"use client";

import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { useUsageFormat, type UsageFormat } from "@/components/platform/ai/usageFormat";
import {
  DataTable,
  TD_CLASS,
  TFOOT_ROW_CLASS,
  type Column,
  type SortValue,
} from "@/components/ui/DataTable";
import type { UsageGroup, UsageRow, UsageTotals } from "@/lib/platform-api";

const NUM = "tabular-nums";

/** What each figure column of the grouped table sorts by. */
const USAGE_SORT: Record<string, (r: UsageRow) => SortValue> = {
  calls: (r) => r.calls,
  in: (r) => r.input_tokens,
  out: (r) => r.output_tokens,
  total: (r) => r.total_tokens,
  usd: (r) => Number(r.usd_estimate),
};

/** The figure columns shared by the grouped table and the calls table. */
export function figureColumns<
  Row extends Pick<UsageTotals, "input_tokens" | "output_tokens" | "usd_estimate">,
>(
  t: (key: string) => string,
  f: UsageFormat,
  { calls, total }: { calls?: (row: Row) => number; total?: (row: Row) => number },
): Column<Row>[] {
  const cols: Column<Row>[] = [];
  if (calls) {
    cols.push({
      key: "calls",
      header: t("columns.calls"),
      align: "end",
      cellClass: NUM,
      cell: (r) => f.count(calls(r)),
    });
  }
  cols.push(
    {
      key: "in",
      header: t("columns.tokensIn"),
      align: "end",
      cellClass: NUM,
      cell: (r) => f.count(r.input_tokens),
    },
    {
      key: "out",
      header: t("columns.tokensOut"),
      align: "end",
      cellClass: NUM,
      cell: (r) => f.count(r.output_tokens),
    },
  );
  if (total) {
    cols.push({
      key: "total",
      header: t("columns.tokensTotal"),
      align: "end",
      cellClass: NUM,
      cell: (r) => f.count(total(r)),
    });
  }
  cols.push({
    key: "usd",
    header: t("columns.cost"),
    align: "end",
    cellClass: NUM,
    cell: (r) => f.usd(r.usd_estimate),
  });
  return cols;
}

/**
 * The totals row: the API's `totals`, as given (never summed here). `cells` are the figure
 * cells after the label, which spans `labelSpan` columns.
 */
export function TotalsFooter({
  label,
  labelSpan,
  cells,
}: {
  label: string;
  labelSpan: number;
  cells: ReactNode[];
}) {
  return (
    <tr className={TFOOT_ROW_CLASS}>
      <th scope="row" colSpan={labelSpan} className={`${TD_CLASS} text-start`}>
        {label}
      </th>
      {cells.map((c, i) => (
        <td key={i} className={`${TD_CLASS} text-end ${NUM}`}>
          {c}
        </td>
      ))}
    </tr>
  );
}

/** A company's name, or its id when it no longer exists (with "Company removed"). */
export function CompanyName({ name, id }: { name: string | null; id: string }) {
  const t = useTranslations("platform.ai.usage");
  if (name && name !== id) return <span dir="auto">{name}</span>;
  return (
    <span className="flex flex-col">
      <span dir="ltr" className="font-mono text-xs">
        {id}
      </span>
      <span className="text-xs text-muted">{t("companyRemoved")}</span>
    </span>
  );
}

/** One month's calls grouped by day, company, job or provider and model, with the totals. */
export function UsageTable({
  group,
  rows,
  totals,
  caption,
}: {
  group: UsageGroup;
  rows: UsageRow[];
  totals: UsageTotals;
  caption: string;
}) {
  const t = useTranslations("platform.ai.usage");
  const f = useUsageFormat();
  const label = (r: UsageRow): ReactNode => {
    if (group === "day") return <time dateTime={r.key}>{f.day(r.key)}</time>;
    if (group === "company") return <CompanyName name={r.label} id={r.key} />;
    if (group === "job") return f.job(r.key);
    return <span dir="auto">{r.label}</span>;
  };
  const columns: Column<UsageRow>[] = [
    {
      key: "label",
      header: t(`columns.${group}`),
      cell: label,
      // Days sort by date; the rest by the name shown.
      sortValue: (r) => (group === "day" ? r.key : group === "job" ? f.job(r.key) : r.label),
    },
    ...figureColumns<UsageRow>(t, f, { calls: (r) => r.calls, total: (r) => r.total_tokens }).map(
      (c) => ({ ...c, sortValue: USAGE_SORT[c.key] }),
    ),
  ];
  return (
    <DataTable
      caption={caption}
      columns={columns}
      rows={rows}
      rowKey={(r) => r.key}
      rowTestId="usage-row"
      footer={
        <TotalsFooter
          label={t("total")}
          labelSpan={1}
          cells={[
            f.count(totals.calls),
            f.count(totals.input_tokens),
            f.count(totals.output_tokens),
            f.count(totals.total_tokens),
            f.usd(totals.usd_estimate),
          ]}
        />
      }
    />
  );
}
