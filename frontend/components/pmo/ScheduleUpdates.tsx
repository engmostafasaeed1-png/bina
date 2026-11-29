"use client";

import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Pill } from "@/components/ui/Pill";
import type { ScheduleUpdate } from "@/lib/pmo-api";

import { DualDate } from "./DualDate";

/** "3 days later", "2 days earlier", "No change", or "Not compared" for the first update. */
export function useFinishChangeText(): (days: number | null) => string {
  const t = useTranslations("pmo.schedule");
  return (days) =>
    days === null
      ? t("notCompared")
      : days > 0
        ? t("later", { count: days })
        : days < 0
          ? t("earlier", { count: -days })
          : t("noChange");
}

/** The updates oldest first by data date (the API sends them so; the order is kept here too). */
export function byDataDate(updates: readonly ScheduleUpdate[]): ScheduleUpdate[] {
  return [...updates].sort((a, b) => a.data_date.localeCompare(b.data_date));
}

/**
 * The project's P6 updates: number, data date, finish date, how far the finish moved against
 * the update before, the baseline badge and the activity counts. `onBaseline` (users who may
 * upload) adds the control that makes an update the baseline or clears it.
 */
export function ScheduleUpdates({
  updates,
  onBaseline,
  saving,
}: {
  updates: readonly ScheduleUpdate[];
  onBaseline?: (update: ScheduleUpdate, isBaseline: boolean) => void;
  /** The update whose baseline flag is being saved. */
  saving?: string | null;
}) {
  const t = useTranslations("pmo.schedule");
  const change = useFinishChangeText();
  const columns: Column<ScheduleUpdate>[] = [
    {
      key: "number",
      header: t("columns.number"),
      cell: (u) => u.number,
      cellClass: "tabular-nums",
      sortValue: (u) => u.number,
    },
    {
      key: "dataDate",
      header: t("columns.dataDate"),
      cell: (u) => <DualDate value={u.data_date} />,
      sortValue: (u) => u.data_date,
    },
    {
      key: "finishDate",
      header: t("columns.finishDate"),
      cell: (u) => <DualDate value={u.finish_date} />,
      sortValue: (u) => u.finish_date,
    },
    {
      key: "finishChange",
      header: t("columns.finishChange"),
      cell: (u) => <span data-testid="finish-change">{change(u.finish_change_days)}</span>,
      sortValue: (u) => u.finish_change_days,
    },
    {
      key: "baseline",
      header: t("columns.baseline"),
      cell: (u) => (
        <div className="flex flex-wrap items-center gap-2">
          {u.is_baseline && (
            <Pill tone="lapis" data-testid="baseline-badge">
              {t("baselineBadge")}
            </Pill>
          )}
          {onBaseline && (
            <Button
              kind="ghost"
              disabled={saving === u.id}
              onClick={() => onBaseline(u, !u.is_baseline)}
            >
              {saving === u.id
                ? t("saving")
                : u.is_baseline
                  ? t("clearBaseline")
                  : t("makeBaseline")}
            </Button>
          )}
        </div>
      ),
    },
    {
      key: "activities",
      header: t("columns.activities"),
      cell: (u) => u.activity_count,
      cellClass: "tabular-nums",
      sortValue: (u) => u.activity_count,
    },
    {
      key: "critical",
      header: t("columns.critical"),
      cell: (u) => u.critical_count,
      cellClass: "tabular-nums",
      sortValue: (u) => u.critical_count,
    },
  ];
  return (
    <DataTable
      caption={t("tableCaption")}
      columns={columns}
      rows={byDataDate(updates)}
      rowKey={(u) => u.id}
      rowTestId="update-row"
    />
  );
}
