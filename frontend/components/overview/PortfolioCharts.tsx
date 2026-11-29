"use client";

import { useTranslations } from "next-intl";

import { BarChart, ChartPanel, RingChart, type ChartItem } from "@/components/ui/Charts";
import { Quadrant, StackedBars } from "@/components/ui/ChartsMore";
import { useRouter } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import type { PortfolioRow } from "@/lib/overview-api";
import {
  cpiOf,
  daysLateOf,
  scheduleStatus,
  shownColumns,
  spiOf,
  waitingParts,
  type TableFilter,
} from "@/lib/portfolio";
import { indexTone, type Tone } from "@/lib/status";

const MOST = 8;

const indexColour = (value: number): Tone => {
  const tone = indexTone(String(value));
  return tone === "neutral" ? "green" : tone;
};

/** The projects with an index, the weakest first, at most eight. */
export function weakestFirst(
  rows: readonly PortfolioRow[],
  index: (r: PortfolioRow) => number | null,
): { row: PortfolioRow; value: number }[] {
  return rows
    .flatMap((row) => {
      const value = index(row);
      return value === null ? [] : [{ row, value }];
    })
    .sort((a, b) => a.value - b.value)
    .slice(0, MOST);
}

/** The schedule's health of the projects: late, behind plan, on time, and without figures. */
export function scheduleHealth(rows: readonly PortfolioRow[]) {
  const counts = { late: 0, behind: 0, onTime: 0, none: 0 };
  for (const r of rows) {
    const s = scheduleStatus(r);
    if (s.wordsKey === "late") counts.late += 1;
    else if (s.wordsKey === "behindPlan" || s.wordsKey === "slightlyBehind") counts.behind += 1;
    else if (s.wordsKey === "onTime") counts.onTime += 1;
    else counts.none += 1;
  }
  return counts;
}

/** The Portfolio's charts, under its cards; "Late" filters the table like its card. */
export function PortfolioCharts({
  rows,
  allRows,
  filter,
  onFilter,
}: {
  rows: readonly PortfolioRow[];
  allRows: readonly PortfolioRow[];
  filter: TableFilter;
  onFilter: (filter: TableFilter) => void;
}) {
  const t = useTranslations("charts.titles");
  const tk = useTranslations("portfolio.kpi");
  const router = useRouter();
  const cols = shownColumns(allRows);
  const health = scheduleHealth(rows);
  const waiting = { deadlines: 0, mail: 0, changes: 0 };
  for (const r of rows) for (const p of waitingParts(r.waiting)) waiting[p.kind] += p.count;

  const asBars = (index: (r: PortfolioRow) => number | null): ChartItem[] =>
    weakestFirst(rows, index).map(({ row, value }) => ({
      key: row.project_id,
      label: row.name,
      value,
      tone: indexColour(value),
    }));

  return (
    <ChartPanel screen="portfolio">
      {cols.schedule && (
        <RingChart
          title={t("scheduleHealth")}
          centre={tk("projects")}
          testId="chart-schedule-health"
          items={[
            {
              key: "late",
              label: t("late"),
              value: health.late,
              tone: "red",
              pressed: filter === "behind",
              onSelect: () => onFilter(filter === "behind" ? "all" : "behind"),
            },
            { key: "behind", label: t("behindPlan"), value: health.behind, tone: "amber" },
            { key: "onTime", label: t("onTime"), value: health.onTime, tone: "green" },
            { key: "none", label: t("noFigures"), value: health.none, tone: "grey" },
          ]}
        />
      )}
      {cols.schedule && (
        <BarChart
          title={t("spiByProject")}
          items={asBars(spiOf)}
          format={(v) => v.toFixed(2)}
          additive={false}
        />
      )}
      {cols.cost && (
        <BarChart
          title={t("cpiByProject")}
          items={asBars(cpiOf)}
          format={(v) => v.toFixed(2)}
          additive={false}
        />
      )}
      {cols.schedule && cols.cost && (
        <Quadrant
          title={t("quadrant")}
          testId="chart-quadrant"
          xLabel="SPI"
          yLabel="CPI"
          words={{
            both: t("quadrantBoth"),
            xOnly: t("quadrantLate"),
            yOnly: t("quadrantOver"),
            neither: t("quadrantFine"),
          }}
          points={rows.flatMap((r) => {
            const x = spiOf(r);
            const y = cpiOf(r);
            return x === null || y === null
              ? []
              : [
                  {
                    key: r.project_id,
                    label: r.name,
                    x,
                    y,
                    onSelect: () => router.push(projectHref(r.project_id, "overview")),
                  },
                ];
          })}
        />
      )}
      {cols.schedule && (
        <BarChart
          title={t("daysLate")}
          testId="chart-days-late"
          additive={false}
          items={rows
            .flatMap((r) => {
              const days = daysLateOf(r);
              return days !== null && days > 0 ? [{ r, days }] : [];
            })
            .sort((a, b) => b.days - a.days)
            .slice(0, MOST)
            .map(({ r, days }) => ({
              key: r.project_id,
              label: r.name,
              value: days,
              text: t("days", { days }),
              tone: "red" as const,
            }))}
        />
      )}
      <StackedBars
        title={t("waitingByProject")}
        testId="chart-waiting-projects"
        series={[
          { key: "deadlines", label: t("deadlines"), tone: "amber" },
          { key: "mail", label: t("mail"), tone: "lapis" },
          { key: "changes", label: t("changes"), tone: "green" },
        ]}
        rows={rows
          .map((r) => ({
            key: r.project_id,
            label: r.name,
            values: [r.waiting.deadlines, r.waiting.mail, r.waiting.change_records],
          }))
          .filter((r) => r.values.some((v) => v > 0))
          .sort((a, b) => b.values.reduce((x, y) => x + y) - a.values.reduce((x, y) => x + y))
          .slice(0, MOST)}
      />
      <BarChart
        title={t("waitingOnYou")}
        items={[
          { key: "deadlines", label: t("deadlines"), value: waiting.deadlines, tone: "amber" },
          { key: "mail", label: t("mail"), value: waiting.mail, tone: "lapis" },
          { key: "changes", label: t("changes"), value: waiting.changes, tone: "lapis" },
        ]}
      />
    </ChartPanel>
  );
}
