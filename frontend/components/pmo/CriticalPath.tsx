"use client";

import { useLocale, useTranslations } from "next-intl";

import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Pill } from "@/components/ui/Pill";
import type { ActivityView, CriticalPath as CriticalPathData } from "@/lib/pmo-api";

import { DualDate, dualDateText } from "./DualDate";

/**
 * The latest update's critical and driving-path activities as P6 scheduled them. The statement
 * says which update and data date they come from, and that Bina does not recalculate.
 */
export function CriticalPath({ data }: { data: CriticalPathData }) {
  const t = useTranslations("pmo.schedule.critical");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const days = new Intl.NumberFormat(`${locale}-u-nu-latn`, { maximumFractionDigits: 1 });
  const columns: Column<ActivityView>[] = [
    {
      key: "code",
      header: t("columns.code"),
      cell: (a) => <span dir="auto">{a.code}</span>,
      cellClass: "tabular-nums",
    },
    { key: "name", header: t("columns.name"), cell: (a) => <span dir="auto">{a.name}</span> },
    {
      key: "earlyStart",
      header: t("columns.earlyStart"),
      cell: (a) => <DualDate value={a.early_start} />,
    },
    {
      key: "earlyFinish",
      header: t("columns.earlyFinish"),
      cell: (a) => <DualDate value={a.early_finish} />,
    },
    {
      key: "totalFloat",
      header: t("columns.totalFloat"),
      cellClass: "tabular-nums",
      cell: (a) =>
        a.total_float_days !== null &&
        t("floatDays", { count: a.total_float_days, days: days.format(a.total_float_days) }),
    },
    {
      key: "path",
      header: t("columns.path"),
      cell: (a) => (
        <div className="flex flex-wrap gap-1">
          {a.driving_path && (
            <Pill tone="lapis" data-testid="driving-badge">
              {t("driving")}
            </Pill>
          )}
          {a.is_critical && <Pill tone="red">{t("criticalBadge")}</Pill>}
        </div>
      ),
    },
  ];
  return (
    <Card className="overflow-hidden">
      <div className="space-y-3 p-4">
        <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
        <p data-testid="critical-statement" className="text-sm">
          {t("statement", {
            n: data.update.number,
            date: dualDateText(data.update.data_date, locale),
          })}
        </p>
        {data.activities.length === 0 && <p className="text-muted">{t("empty")}</p>}
      </div>
      {data.activities.length > 0 && (
        <DataTable
          caption={t("tableCaption")}
          columns={columns}
          rows={data.activities}
          rowKey={(a) => a.id}
          rowTestId="critical-row"
        />
      )}
    </Card>
  );
}
