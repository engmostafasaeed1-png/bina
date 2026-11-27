"use client";

import { useTranslations } from "next-intl";

import type { ScheduleUpdate } from "@/lib/pmo-api";

import { DualDate } from "./DualDate";
import { cell } from "./ui";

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
  const columns = [
    "number",
    "dataDate",
    "finishDate",
    "finishChange",
    "baseline",
    "activities",
    "critical",
  ] as const;
  return (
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
          {byDataDate(updates).map((u) => (
            <tr
              key={u.id}
              data-testid="update-row"
              className="border-b border-line last:border-b-0"
            >
              <td className={`${cell} tabular-nums`}>{u.number}</td>
              <td className={cell}>
                <DualDate value={u.data_date} />
              </td>
              <td className={cell}>
                <DualDate value={u.finish_date} />
              </td>
              <td className={cell} data-testid="finish-change">
                {change(u.finish_change_days)}
              </td>
              <td className={cell}>
                <div className="flex flex-wrap items-center gap-2">
                  {u.is_baseline && (
                    <span
                      data-testid="baseline-badge"
                      className="rounded-sm border border-lapis px-1.5 py-0.5 text-xs font-medium text-lapis"
                    >
                      {t("baselineBadge")}
                    </span>
                  )}
                  {onBaseline && (
                    <button
                      type="button"
                      disabled={saving === u.id}
                      onClick={() => onBaseline(u, !u.is_baseline)}
                      className="text-xs underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-lapis disabled:opacity-50"
                    >
                      {saving === u.id
                        ? t("saving")
                        : u.is_baseline
                          ? t("clearBaseline")
                          : t("makeBaseline")}
                    </button>
                  )}
                </div>
              </td>
              <td className={`${cell} tabular-nums`}>{u.activity_count}</td>
              <td className={`${cell} tabular-nums`}>{u.critical_count}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
