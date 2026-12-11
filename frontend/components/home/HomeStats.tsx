"use client";

import { ChevronRight } from "lucide-react";
import { useTranslations } from "next-intl";

import { scheduleHealth } from "@/components/overview/PortfolioCharts";
import { RingChart } from "@/components/ui/Charts";
import { KpiCard } from "@/components/ui/KpiCard";
import { Skeleton } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import { CACHE_KEYS, useCached } from "@/lib/cache";
import { overviewApi } from "@/lib/overview-api";
import { kpiFigures, shownColumns } from "@/lib/portfolio";

/**
 * The portfolio at a glance on Home: the Portfolio's own figures (projects, behind schedule,
 * over budget, waiting) and its schedule health, from the same cached table, so the numbers
 * always agree with the Portfolio. Each figure opens the Portfolio filtered to it. Nothing
 * shows while the table fails or holds no project.
 */
export function HomeStats() {
  const t = useTranslations("home.stats");
  const tk = useTranslations("portfolio.kpi");
  const tc = useTranslations("charts.titles");
  const { data: rows, error } = useCached(CACHE_KEYS.portfolioTable, () =>
    overviewApi.getPortfolioTable(),
  );

  if (error) return null;
  if (!rows) {
    return (
      <div
        data-testid="home-stats-loading"
        aria-busy="true"
        className="grid grid-cols-2 gap-3 lg:grid-cols-4"
      >
        {[0, 1, 2, 3].map((i) => (
          <Skeleton
            key={i}
            lines={2}
            className="h-[120px] rounded-2xl border border-line bg-surface p-4"
          />
        ))}
      </div>
    );
  }
  if (rows.length === 0) return null;

  const k = kpiFigures(rows);
  const cols = shownColumns(rows);
  const health = scheduleHealth(rows);

  return (
    <section aria-labelledby="home-stats-title" data-testid="home-stats" className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <h2 id="home-stats-title" className="font-display text-lg font-semibold">
          {t("title")}
        </h2>
        <Link
          href="/portfolio"
          className="inline-flex min-h-11 items-center gap-1 text-sm font-medium text-lapis hover:underline focus-visible:outline-2 focus-visible:outline-lapis"
        >
          {t("open")}
          <ChevronRight size={16} aria-hidden="true" className="rtl:rotate-180" />
        </Link>
      </div>
      <div
        className={`grid items-start gap-3 ${cols.schedule ? "xl:grid-cols-[minmax(0,1fr)_22rem]" : ""}`}
      >
        <div
          role="group"
          aria-label={tk("label")}
          className="grid grid-cols-2 gap-3 lg:grid-cols-4"
        >
          <KpiCard
            label={tk("projects")}
            value={k.projects}
            dot="lapis"
            hint={t("projectsHint")}
            href="/portfolio"
          />
          <KpiCard
            label={tk("behind")}
            value={cols.schedule ? k.behind.length : "—"}
            dot="red"
            hint={cols.schedule ? t("behindHint") : t("noSchedule")}
            href="/portfolio?attention=behind"
          />
          <KpiCard
            label={tk("over")}
            value={cols.cost ? k.over.length : "—"}
            dot="amber"
            hint={cols.cost ? t("overHint") : t("noCost")}
            href="/portfolio?attention=over"
          />
          <KpiCard
            label={tk("waiting")}
            value={k.waiting}
            dot="amber"
            hint={t("waitingHint")}
            href="/portfolio"
          />
        </div>
        {cols.schedule && (
          <RingChart
            title={tc("scheduleHealth")}
            centre={tk("projects")}
            testId="home-schedule-health"
            id="home-schedule-health"
            items={[
              { key: "late", label: tc("late"), value: health.late, tone: "red" },
              { key: "behind", label: tc("behindPlan"), value: health.behind, tone: "amber" },
              { key: "onTime", label: tc("onTime"), value: health.onTime, tone: "green" },
              { key: "none", label: tc("noFigures"), value: health.none, tone: "grey" },
            ]}
          />
        )}
      </div>
    </section>
  );
}
