"use client";

import { useLocale, useTranslations } from "next-intl";
import { useMemo } from "react";

import { BarChart, ChartPanel, Columns, RingChart } from "@/components/ui/Charts";
import { TrendChart, binCounts, useWeekBucketsFn } from "@/components/ui/ChartsMore";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import type { CriticalPath, ScheduleUpdate } from "@/lib/pmo-api";
import type { Tone } from "@/lib/status";
import { useQueryState } from "@/lib/useQueryState";

import { dualDateText } from "./DualDate";
import { byDataDate, useFinishChangeText } from "./ScheduleUpdates";

const KEYS = ["path"] as const;

/** Whole days from `from` to `to` (dates `YYYY-MM-DD…`); null when either is missing. */
export function daysBetween(from: string | null, to: string | null): number | null {
  if (!from || !to) return null;
  const ms = Date.parse(to.slice(0, 10)) - Date.parse(from.slice(0, 10));
  return Number.isNaN(ms) ? null : Math.round(ms / 86_400_000);
}

/** Later is red, earlier green, no change or unknown grey. */
const slipTone = (days: number | null): Tone =>
  days === null || days === 0 ? "grey" : days > 0 ? "red" : "green";

/**
 * The schedule at a glance: the latest finish, how it moved since the update before and against
 * the baseline, and the critical and driving activities, which filter the critical path below.
 */
export function ScheduleSummary({
  updates,
  critical,
}: {
  updates: readonly ScheduleUpdate[];
  critical: CriticalPath | null;
}) {
  const t = useTranslations("pmo.schedule.summary");
  const change = useFinishChangeText();
  const tc = useTranslations("charts.titles");
  const weekBucketsOf = useWeekBucketsFn();
  const locale = useLocale() === "ar" ? "ar" : "en";
  const { values, set } = useQueryState(KEYS);
  const path = values.path;

  const ordered = useMemo(() => byDataDate(updates), [updates]);
  const latest = ordered.at(-1);
  if (!latest) return null;
  const baseline = ordered.find((u) => u.is_baseline) ?? null;
  const vsBaseline = baseline ? daysBetween(baseline.finish_date, latest.finish_date) : null;
  const driving = critical?.activities.filter((a) => a.driving_path).length ?? null;

  const drill = (to: "critical" | "driving") => {
    set({ path: path === to ? null : to });
    document.getElementById("critical-path")?.scrollIntoView?.({ behavior: "smooth" });
  };

  const cards: SummaryCard[] = [
    {
      key: "finish",
      label: t("finish"),
      value: latest.finish_date ? dualDateText(latest.finish_date, locale) : t("none"),
      tone: "lapis",
      hint: t("ofUpdate", { n: latest.number }),
    },
    {
      key: "moved",
      label: t("moved"),
      value: change(latest.finish_change_days),
      tone: slipTone(latest.finish_change_days),
      hint: t("sinceLast"),
    },
    {
      key: "baseline",
      label: t("baseline"),
      value: baseline ? change(vsBaseline) : t("noBaseline"),
      tone: slipTone(vsBaseline),
      hint: baseline ? t("ofUpdate", { n: baseline.number }) : t("setBaseline"),
    },
    {
      key: "critical",
      label: t("critical"),
      value: latest.critical_count,
      tone: latest.critical_count > 0 ? "red" : "grey",
      hint: t("ofActivities", { n: latest.activity_count }),
      ...(critical ? { onToggle: () => drill("critical"), pressed: path === "critical" } : {}),
    },
  ];
  if (driving !== null) {
    cards.push({
      key: "driving",
      label: t("driving"),
      value: driving,
      tone: "amber",
      hint: t("drill"),
      onToggle: () => drill("driving"),
      pressed: path === "driving",
    });
  }
  const critCount = latest.critical_count;
  const weeks = critical ? weekBucketsOf(critical.activities.map((a) => a.early_finish)) : [];
  const recent = ordered.filter((u) => u.finish_change_days !== null).slice(-8);
  return (
    <div className="space-y-3">
      <SummaryStrip cards={cards} label={t("label")} />
      <ChartPanel screen="schedule">
        <RingChart
          title={tc("activitiesByPath")}
          centre={tc("activities")}
          testId="chart-activities"
          items={[
            ...(driving !== null
              ? [
                  {
                    key: "driving",
                    label: t("driving"),
                    value: driving,
                    tone: "amber" as const,
                    pressed: path === "driving",
                    onSelect: () => drill("driving"),
                  },
                ]
              : []),
            {
              key: "critical",
              label: driving !== null ? tc("criticalOther") : t("critical"),
              value: Math.max(0, critCount - (driving ?? 0)),
              tone: "red",
              ...(critical
                ? { onSelect: () => drill("critical"), pressed: path === "critical" }
                : {}),
            },
            {
              key: "other",
              label: tc("notCritical"),
              value: Math.max(0, latest.activity_count - critCount),
              tone: "grey",
            },
          ]}
        />
        <BarChart
          title={tc("finishMoves")}
          testId="chart-finish-moves"
          additive={false}
          items={recent.map((u) => {
            const days = u.finish_change_days ?? 0;
            return {
              key: u.id,
              label: t("ofUpdate", { n: u.number }),
              value: Math.abs(days),
              text: change(days),
              tone: slipTone(days),
            };
          })}
        />
        {ordered.length > 1 && (
          <TrendChart
            title={tc("activitiesTrend")}
            testId="chart-activities-trend"
            labels={ordered.map((u) => t("ofUpdate", { n: u.number }))}
            series={[
              {
                key: "activities",
                label: tc("allActivities"),
                tone: "lapis",
                values: ordered.map((u) => u.activity_count),
              },
              {
                key: "critical",
                label: t("critical"),
                tone: "red",
                values: ordered.map((u) => u.critical_count),
              },
            ]}
          />
        )}
        {critical && critical.activities.length > 0 && (
          <BarChart
            title={tc("floatBands")}
            testId="chart-float"
            items={binCounts(
              critical.activities.map((a) => a.total_float_days),
              [0, 5, 20],
            ).map((value, i) => ({
              key: `f${i}`,
              label: tc(`float.${["none", "low", "some", "much"][i]}`),
              value,
              tone: (["red", "amber", "lapis", "green"] as const)[i],
            }))}
          />
        )}
        {critical && critical.activities.length > 0 && (
          <Columns
            title={tc("criticalFinishing")}
            testId="chart-critical-weeks"
            tone="red"
            buckets={weeks}
          />
        )}
      </ChartPanel>
    </div>
  );
}
