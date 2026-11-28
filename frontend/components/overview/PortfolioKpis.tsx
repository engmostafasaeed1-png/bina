"use client";

import { useTranslations } from "next-intl";

import { KpiCard } from "@/components/ui/KpiCard";
import type { PortfolioRow } from "@/lib/overview-api";
import {
  deadlinesThisWeek,
  filterRows,
  kpiFigures,
  shownColumns,
  waitingSummary,
  type TableFilter,
} from "@/lib/portfolio";

const DOT = " · ";

/**
 * The portfolio's four figures (three for a viewer, or without a schedule). Projects, Behind
 * schedule, Over budget and Deadlines this week are filter buttons for the table; Waiting on you is not.
 */
export function PortfolioKpis({
  rows,
  allRows = rows,
  filter,
  onFilter,
  now,
}: {
  /** The rows the figures count (after the role and search filters). */
  rows: readonly PortfolioRow[];
  /** Every row: which cards exist follows these, so a narrow scope never removes a card. */
  allRows?: readonly PortfolioRow[];
  filter: TableFilter;
  onFilter: (filter: TableFilter) => void;
  now: Date;
}) {
  const t = useTranslations("portfolio");
  const k = kpiFigures(rows);
  const cols = shownColumns(allRows);
  const summary = waitingSummary(rows, now);

  const roles = [
    k.developer > 0 ? t("hint.asDeveloper", { count: k.developer }) : null,
    k.contractor > 0 ? t("hint.asContractor", { count: k.contractor }) : null,
  ].filter((x): x is string => x !== null);

  const waitingHint =
    summary.kind === "overdue"
      ? t("hint.overdue", { count: summary.count })
      : summary.kind === "next"
        ? t("hint.nextDue", { days: summary.days })
        : t("hint.nothing");

  /** Up to two project names, then "+N more"; "None" when there are no rows. */
  const names = (list: readonly PortfolioRow[]): string => {
    if (list.length === 0) return t("hint.none");
    const two = list
      .slice(0, 2)
      .map((r) => r.name)
      .join(DOT);
    return list.length > 2 ? `${two}${DOT}${t("hint.more", { count: list.length - 2 })}` : two;
  };

  const toggle = (next: TableFilter) => onFilter(filter === next ? "all" : next);
  const week = filterRows(rows, "week").length;
  const count = 3 + (cols.schedule ? 1 : 0) + (cols.cost ? 1 : 0);
  const wide = count === 5 ? "lg:grid-cols-5" : count === 4 ? "lg:grid-cols-4" : "lg:grid-cols-3";

  return (
    <div role="group" aria-label={t("kpi.label")} className={`grid grid-cols-2 gap-3 ${wide}`}>
      <KpiCard
        label={t("kpi.projects")}
        value={k.projects}
        dot="lapis"
        hint={roles.join(DOT)}
        onClick={() => onFilter("all")}
        pressed={filter === "all"}
      />
      {cols.schedule && (
        <KpiCard
          label={t("kpi.behind")}
          value={k.behind.length}
          dot="red"
          hint={names(k.behind)}
          onClick={() => toggle("behind")}
          pressed={filter === "behind"}
        />
      )}
      {cols.cost && (
        <KpiCard
          label={t("kpi.over")}
          value={k.over.length}
          dot="amber"
          hint={names(k.over)}
          onClick={() => toggle("over")}
          pressed={filter === "over"}
        />
      )}
      <KpiCard label={t("kpi.waiting")} value={k.waiting} dot="amber" hint={waitingHint} />
      <KpiCard
        label={t("kpi.week")}
        value={deadlinesThisWeek(rows)}
        dot="amber"
        hint={t("hint.weekProjects", { count: week })}
        onClick={() => toggle("week")}
        pressed={filter === "week"}
      />
    </div>
  );
}
