"use client";

import { useLocale, useTranslations } from "next-intl";

import type { CriticalPath as CriticalPathData } from "@/lib/pmo-api";

import { DualDate, dualDateText } from "./DualDate";
import { cell } from "./ui";

/**
 * The latest update's critical and driving-path activities as P6 scheduled them. The statement
 * says which update and data date they come from, and that Bina does not recalculate.
 */
export function CriticalPath({ data }: { data: CriticalPathData }) {
  const t = useTranslations("pmo.schedule.critical");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const days = new Intl.NumberFormat(`${locale}-u-nu-latn`, { maximumFractionDigits: 1 });
  const columns = ["code", "name", "earlyStart", "earlyFinish", "totalFloat", "path"] as const;
  return (
    <section className="space-y-3">
      <h2 className="font-display text-lg font-medium">{t("title")}</h2>
      <p data-testid="critical-statement" className="text-sm">
        {t("statement", {
          n: data.update.number,
          date: dualDateText(data.update.data_date, locale),
        })}
      </p>
      {data.activities.length === 0 ? (
        <p className="text-muted">{t("empty")}</p>
      ) : (
        <div className="overflow-x-auto rounded-sm bg-surface">
          <table className="w-full text-start text-sm">
            <thead>
              <tr className="border-b border-line text-muted">
                {columns.map((c) => (
                  <th key={c} scope="col" className={`${cell} font-medium`}>
                    {t(`columns.${c}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.activities.map((a) => (
                <tr
                  key={a.id}
                  data-testid="critical-row"
                  className="border-b border-line last:border-b-0"
                >
                  <td className={`${cell} tabular-nums`} dir="auto">
                    {a.code}
                  </td>
                  <td className={cell} dir="auto">
                    {a.name}
                  </td>
                  <td className={cell}>
                    <DualDate value={a.early_start} />
                  </td>
                  <td className={cell}>
                    <DualDate value={a.early_finish} />
                  </td>
                  <td className={`${cell} tabular-nums`}>
                    {a.total_float_days !== null &&
                      t("floatDays", {
                        count: a.total_float_days,
                        days: days.format(a.total_float_days),
                      })}
                  </td>
                  <td className={cell}>
                    <div className="flex flex-wrap gap-1">
                      {a.driving_path && (
                        <span
                          data-testid="driving-badge"
                          className="rounded-sm bg-safety px-1.5 py-0.5 text-xs font-medium text-ink"
                        >
                          {t("driving")}
                        </span>
                      )}
                      {a.is_critical && (
                        <span className="rounded-sm border border-urgent px-1.5 py-0.5 text-xs font-medium text-urgent">
                          {t("criticalBadge")}
                        </span>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
