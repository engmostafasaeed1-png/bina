"use client";

import { useLocale, useTranslations } from "next-intl";
import { useMemo } from "react";

import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Field } from "@/components/ui/Field";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch } from "@/components/ui/ListSearch";
import { Pill } from "@/components/ui/Pill";
import type { ActivityView, CriticalPath as CriticalPathData } from "@/lib/pmo-api";
import { useListFilters, type FilterSpec } from "@/lib/useListFilters";

import { DualDate, dualDateText } from "./DualDate";

/**
 * The latest update's critical and driving-path activities as P6 scheduled them. The statement
 * says which update and data date they come from, and that Bina does not recalculate.
 */
/** The critical path's filters: a code or name search, and driving path or critical only. */
export const CRITICAL_FILTERS = {
  q: { kind: "text" },
  path: { kind: "enum", values: ["driving", "critical"] },
} as const satisfies FilterSpec;

export function filterActivities(
  activities: readonly ActivityView[],
  f: Partial<Record<keyof typeof CRITICAL_FILTERS, string>>,
): ActivityView[] {
  const q = f.q?.trim().toLocaleLowerCase();
  return activities.filter(
    (a) =>
      (!q || a.code.toLocaleLowerCase().includes(q) || a.name.toLocaleLowerCase().includes(q)) &&
      (f.path !== "driving" || a.driving_path) &&
      (f.path !== "critical" || a.is_critical),
  );
}

export function CriticalPath({ data }: { data: CriticalPathData }) {
  const t = useTranslations("pmo.schedule.critical");
  const tFilters = useTranslations("filters");
  const { filters, set, clear, active } = useListFilters(CRITICAL_FILTERS);
  const shown = useMemo(
    () => filterActivities(data.activities, filters),
    [data.activities, filters],
  );
  const locale = useLocale() === "ar" ? "ar" : "en";
  const days = new Intl.NumberFormat(`${locale}-u-nu-latn`, { maximumFractionDigits: 1 });
  const columns: Column<ActivityView>[] = [
    {
      key: "code",
      header: t("columns.code"),
      cell: (a) => <span dir="auto">{a.code}</span>,
      cellClass: "tabular-nums",
      sortValue: (a) => a.code,
    },
    {
      key: "name",
      header: t("columns.name"),
      cell: (a) => <span dir="auto">{a.name}</span>,
      sortValue: (a) => a.name,
    },
    {
      key: "earlyStart",
      header: t("columns.earlyStart"),
      cell: (a) => <DualDate value={a.early_start} />,
      sortValue: (a) => a.early_start,
    },
    {
      key: "earlyFinish",
      header: t("columns.earlyFinish"),
      cell: (a) => <DualDate value={a.early_finish} />,
      sortValue: (a) => a.early_finish,
    },
    {
      key: "totalFloat",
      header: t("columns.totalFloat"),
      cellClass: "tabular-nums",
      cell: (a) =>
        a.total_float_days !== null &&
        t("floatDays", { count: a.total_float_days, days: days.format(a.total_float_days) }),
      sortValue: (a) => a.total_float_days,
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
    <Card id="critical-path" className="scroll-mt-4 overflow-hidden">
      <div className="space-y-3 p-4">
        <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
        <p data-testid="critical-statement" className="text-sm">
          {t("statement", {
            n: data.update.number,
            date: dualDateText(data.update.data_date, locale),
          })}
        </p>
        {data.activities.length === 0 && <p className="text-muted">{t("empty")}</p>}
        {data.activities.length > 0 && (
          <FilterBar
            active={active}
            onClear={clear}
            views={{ screen: "criticalPath", keys: [...Object.keys(CRITICAL_FILTERS), "pathSort"] }}
          >
            <ListSearch
              label={t("filters.search")}
              value={filters.q ?? ""}
              onChange={(q) => set({ q: q || null })}
            />
            <Field
              as="select"
              label={t("filters.path")}
              value={filters.path ?? ""}
              onChange={(e) => set({ path: e.target.value || null })}
            >
              <option value="">{tFilters("any")}</option>
              <option value="driving">{t("driving")}</option>
              <option value="critical">{t("criticalBadge")}</option>
            </Field>
          </FilterBar>
        )}
        {active && (
          <p role="status" className="text-sm text-muted tabular-nums">
            {shown.length === 0
              ? t("filters.noMatch")
              : t("filters.shown", { shown: shown.length, total: data.activities.length })}
          </p>
        )}
      </div>
      {shown.length > 0 && (
        <DataTable
          caption={t("tableCaption")}
          columns={columns}
          rows={shown}
          sortParam="pathSort"
          rowKey={(a) => a.id}
          rowTestId="critical-row"
        />
      )}
    </Card>
  );
}
