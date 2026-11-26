"use client";

import { useTranslations } from "next-intl";

import type { ImportReport as Report } from "@/lib/pmo-api";
import { MAX_LISTED_ROWS } from "@/lib/pmo-api";

import { usePmoText } from "./reasonText";
import { cell } from "./ui";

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

  return (
    <div className="space-y-5 rounded-sm bg-surface p-4" data-testid="import-report">
      {errorCode && (
        <Section title={t("error")}>
          <p
            data-testid="import-error"
            className="rounded-sm border-s-4 border-s-urgent p-2 text-sm"
          >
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
              <table className="text-sm">
                <thead>
                  <tr className="border-b border-line text-muted">
                    {(["field", "value", "count"] as const).map((c) => (
                      <th key={c} scope="col" className={`${cell} font-medium`}>
                        {t(`unmappedColumns.${c}`)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {report.unmapped.map((u) => (
                    <tr
                      key={`${u.field}\u0000${u.value}`}
                      className="border-b border-line last:border-b-0"
                    >
                      <td className={cell}>{say.field(u.field)}</td>
                      <td className={cell} dir="auto">
                        {u.value}
                      </td>
                      <td className={`${cell} tabular-nums`}>{u.count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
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
    </div>
  );
}
