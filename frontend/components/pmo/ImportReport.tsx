"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import type { ImportReport as Report } from "@/lib/pmo-api";
import { MAX_LISTED_ROWS } from "@/lib/pmo-api";
import { Card } from "@/components/ui/Card";
import { NOTICE } from "@/components/ui/notice";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Field } from "@/components/ui/Field";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch } from "@/components/ui/ListSearch";

import { usePmoText } from "./reasonText";

/** The unmapped values get a search and a field filter from this many on. */
const FILTER_FROM = 5;

const COUNTS = ["imported", "updated", "unchanged", "skipped", "unmapped"] as const;

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="font-medium">{title}</h3>
      {children}
    </section>
  );
}

/**
 * What an import did: the counts, the skipped rows grouped by reason (in words, with their row
 * numbers), the values no mapping covers, warnings, flagged lines and source-specific counts.
 * A failed import says why first.
 */
export function ImportReport({
  report,
  errorCode,
}: {
  report: Report | null;
  errorCode: string | null;
}) {
  const t = useTranslations("pmo.report");
  const say = usePmoText();
  const p6Codes = report?.error_detail?.codes;
  const tFilters = useTranslations("filters");
  const [field, setField] = useState("");
  const [find, setFind] = useState("");
  const unmapped = report?.unmapped ?? [];
  const fields = [...new Set(unmapped.map((u) => u.field))];
  const needle = find.trim().toLocaleLowerCase();
  const shownUnmapped = unmapped.filter(
    (u) =>
      (!field || u.field === field) && (!needle || u.value.toLocaleLowerCase().includes(needle)),
  );
  const unmappedColumns: Column<Report["unmapped"][number]>[] = [
    {
      key: "field",
      header: t("unmappedColumns.field"),
      cell: (u) => say.field(u.field),
      sortValue: (u) => say.field(u.field),
    },
    {
      key: "value",
      header: t("unmappedColumns.value"),
      cell: (u) => <span dir="auto">{u.value}</span>,
      sortValue: (u) => u.value,
    },
    {
      key: "count",
      header: t("unmappedColumns.count"),
      cell: (u) => u.count,
      cellClass: "tabular-nums",
      sortValue: (u) => u.count,
    },
  ];

  return (
    <Card className="space-y-5 p-4" data-testid="import-report">
      {errorCode && (
        <Section title={t("error")}>
          <p data-testid="import-error" className={NOTICE.error}>
            {say.code(errorCode)}
          </p>
          {errorCode === "choose_p6_project" && Array.isArray(p6Codes) && (
            <p dir="auto" className="text-sm">
              {t("p6Codes", { codes: say.list(p6Codes as string[]) })}
            </p>
          )}
        </Section>
      )}
      {report && (
        <>
          <dl className="flex flex-wrap gap-6" data-testid="report-counts">
            {COUNTS.map((c) => (
              <div key={c}>
                <dt className="text-xs text-muted">{t(`counts.${c}`)}</dt>
                <dd className="text-xl font-medium tabular-nums">{report.counts[c]}</dd>
              </div>
            ))}
          </dl>

          {Object.keys(report.skipped_by_reason).length > 0 && (
            <Section title={t("skipped")}>
              <ul className="space-y-2 text-sm" data-testid="skipped-reasons">
                {Object.entries(report.skipped_by_reason).map(([code, count]) => {
                  const rows = report.skipped_rows
                    .filter((r) => r.code === code && r.row !== null)
                    .map((r) => r.row);
                  return (
                    <li key={code} data-testid={`skipped-${code}`}>
                      <span className="font-medium tabular-nums">{count}</span> — {say.code(code)}
                      {rows.length > 0 && (
                        <span className="block text-xs text-muted tabular-nums">
                          {t("rows", { rows: say.list(rows) })}
                        </span>
                      )}
                    </li>
                  );
                })}
              </ul>
              {report.skipped_rows.length >= MAX_LISTED_ROWS && (
                <p className="text-xs text-muted">{t("moreRows")}</p>
              )}
            </Section>
          )}

          {report.unmapped.length > 0 && (
            <Section title={t("unmapped")}>
              {report.unmapped.length > FILTER_FROM && (
                <FilterBar
                  active={field !== "" || needle !== ""}
                  onClear={() => {
                    setField("");
                    setFind("");
                  }}
                >
                  <ListSearch label={t("unmappedFind")} value={find} onChange={setFind} />
                  {fields.length > 1 && (
                    <Field
                      as="select"
                      label={t("unmappedColumns.field")}
                      value={field}
                      onChange={(e) => setField(e.target.value)}
                    >
                      <option value="">{tFilters("any")}</option>
                      {fields.map((f) => (
                        <option key={f} value={f}>
                          {say.field(f)}
                        </option>
                      ))}
                    </Field>
                  )}
                </FilterBar>
              )}
              <div className="overflow-hidden rounded-[var(--radius-ctl)] border border-line">
                <DataTable
                  caption={t("unmappedCaption")}
                  columns={unmappedColumns}
                  rows={shownUnmapped}
                  rowKey={(u) => `${u.field}\u0000${u.value}`}
                />
              </div>
            </Section>
          )}

          {report.warnings.length > 0 && (
            <Section title={t("warnings")}>
              <ul className="list-disc space-y-1 ps-5 text-sm">
                {report.warnings.map((w) => {
                  const columns = report.warning_details?.[w] ?? [];
                  return (
                    <li key={w} data-testid={`warning-${w}`}>
                      {say.code(w)}
                      {columns.length > 0 && (
                        <span dir="auto" className="block text-xs text-muted">
                          {t("warningColumns", { columns: say.list(columns) })}
                        </span>
                      )}
                    </li>
                  );
                })}
              </ul>
            </Section>
          )}

          {Object.keys(report.flags).length > 0 && (
            <Section title={t("flags")}>
              <ul className="space-y-1 text-sm">
                {Object.entries(report.flags).map(([code, n]) => (
                  <li key={code}>
                    <span className="font-medium tabular-nums">{n}</span> — {say.flag(code)}
                  </li>
                ))}
              </ul>
            </Section>
          )}

          {Object.keys(report.extra).length > 0 && (
            <Section title={t("extra")}>
              <ul className="space-y-1 text-sm">
                {Object.entries(report.extra).map(([name, n]) => (
                  <li key={name}>
                    {say.extra(name)}: <span className="font-medium tabular-nums">{n}</span>
                  </li>
                ))}
              </ul>
            </Section>
          )}
        </>
      )}
    </Card>
  );
}
