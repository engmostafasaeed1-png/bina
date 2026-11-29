"use client";

import { useLocale, useTranslations } from "next-intl";

import { BarChart, ChartCard, ChartPanel, Gauge } from "@/components/ui/Charts";
import { GroupedBars } from "@/components/ui/ChartsMore";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import type { ContractRole, CostElementsView, EarnedValue } from "@/lib/pmo-api";
import type { Tone } from "@/lib/status";

import { useCostLabel } from "./CostTable";

const compact = new Map<string, Intl.NumberFormat>();

/** A short amount for a summary card: "SAR 12.4M"; the plain number without a currency. */
export function shortMoney(amount: string, currency: string | null, locale: string): string {
  const value = Number(amount);
  if (!Number.isFinite(value)) return amount;
  const valid = !!currency && /^[A-Z]{3}$/.test(currency);
  const key = `${locale}|${valid ? currency : ""}`;
  let format = compact.get(key);
  if (!format) {
    format = new Intl.NumberFormat(`${locale}-u-nu-latn`, {
      notation: "compact",
      maximumFractionDigits: 1,
      ...(valid ? { style: "currency", currency: currency as string } : {}),
    });
    compact.set(key, format);
  }
  return format.format(value);
}

/** Under 1 is red, 1 or more green; no figure grey. */
const indexTone = (value: string | null): Tone =>
  value === null ? "grey" : Number(value) < 1 ? "red" : "green";

const jump = (id: string) =>
  document.getElementById(id)?.scrollIntoView?.({ behavior: "smooth", block: "start" });

/**
 * Cost at a glance: budget, committed and actual over the whole project (with actual as a share
 * of the budget), and the schedule and cost indexes. Each card takes you to the table or the
 * earned value behind it.
 */
export function CostSummary({
  view,
  ev,
  role,
}: {
  view: CostElementsView;
  ev: EarnedValue | null;
  role: ContractRole;
}) {
  const t = useTranslations("pmo.cost.summary");
  const tc = useTranslations("charts.titles");
  const label = useCostLabel(role);
  const locale = useLocale();
  const { budget, committed, actual } = view.totals;
  const share = Number(budget) > 0 ? Math.round((Number(actual) / Number(budget)) * 100) : null;

  const money = (
    key: "budget" | "committed" | "actual",
    value: string,
    hint: string,
    tone: Tone,
  ) => ({
    key,
    label: label(key),
    value: shortMoney(value, view.currency, locale),
    tone,
    hint,
    onToggle: () => jump("cost-elements"),
  });

  const cards: SummaryCard[] = [
    money("budget", budget, t("toElements"), "lapis"),
    money("committed", committed, t("toElements"), "lapis"),
    money(
      "actual",
      actual,
      share === null ? t("toElements") : t("ofBudget", { share }),
      share !== null && share > 100 ? "red" : "green",
    ),
  ];
  if (ev?.shown) {
    cards.push({
      key: "indexes",
      label: t("indexes"),
      value: `${ev.spi ?? "—"} / ${ev.cpi ?? "—"}`,
      tone: indexTone(ev.cpi ?? ev.spi),
      hint: t("toEarnedValue"),
      onToggle: () => jump("earned-value"),
    });
  }
  const short = (v: number) => shortMoney(String(v), view.currency, locale);
  const biggest = [...view.items]
    .map((e) => ({ e, budget: Number(e.budget) }))
    .filter((x) => Number.isFinite(x.budget) && x.budget > 0)
    .sort((a, b) => b.budget - a.budget)
    .slice(0, 6);
  return (
    <div className="space-y-3">
      <SummaryStrip cards={cards} label={t("label")} />
      <ChartPanel screen="cost">
        <BarChart
          title={tc("costTotals")}
          format={short}
          testId="chart-cost-totals"
          additive={false}
          items={(["budget", "committed", "actual"] as const).map((key) => ({
            key,
            label: label(key),
            value: Math.max(0, Number(view.totals[key]) || 0),
            tone:
              key === "actual" && share !== null && share > 100
                ? "red"
                : key === "actual"
                  ? "green"
                  : "lapis",
            onSelect: () => jump("cost-elements"),
          }))}
        />
        <BarChart
          title={tc("biggestElements")}
          format={short}
          testId="chart-biggest-elements"
          additive={false}
          items={biggest.map(({ e, budget }) => {
            const spent = Number(e.actual);
            return {
              key: e.cost_element_id,
              label: e.name ? `${e.code} · ${e.name}` : e.code,
              value: budget,
              tone: Number.isFinite(spent) && spent > budget ? "red" : "lapis",
            };
          })}
        />
        <GroupedBars
          title={tc("budgetVsActual")}
          testId="chart-budget-actual"
          format={short}
          series={[
            { key: "budget", label: label("budget"), tone: "lapis" },
            { key: "actual", label: label("actual"), tone: "green" },
          ]}
          rows={biggest.map(({ e, budget }) => ({
            key: e.cost_element_id,
            label: e.name ? `${e.code} · ${e.name}` : e.code,
            values: [budget, Math.max(0, Number(e.actual) || 0)],
          }))}
        />
        <BarChart
          title={tc("spentShare")}
          testId="chart-spent-share"
          additive={false}
          items={biggest.map(({ e, budget }) => {
            const pct = Math.round(((Number(e.actual) || 0) / budget) * 100);
            return {
              key: e.cost_element_id,
              label: e.name ? `${e.code} · ${e.name}` : e.code,
              value: Math.max(0, pct),
              text: `${pct}%`,
              tone:
                pct > 100 ? ("red" as const) : pct > 90 ? ("amber" as const) : ("green" as const),
            };
          })}
        />
        {ev?.shown && (
          <BarChart
            title={tc("earnedValue")}
            testId="chart-earned-value"
            additive={false}
            format={short}
            items={(
              [
                ["pv", "lapis"],
                ["ev", "green"],
                ["ac", "amber"],
              ] as const
            ).map(([key, tone]) => ({
              key,
              label: tc(`ev.${key}`),
              value: Math.max(0, Number(ev[key]) || 0),
              tone,
              onSelect: () => jump("earned-value"),
            }))}
          />
        )}
        {ev?.shown && (
          <ChartCard title={t("indexes")} testId="chart-indexes">
            <div className="flex flex-wrap justify-around gap-4">
              <Gauge label="SPI" value={ev.spi ?? null} />
              <Gauge label="CPI" value={ev.cpi ?? null} />
            </div>
          </ChartCard>
        )}
      </ChartPanel>
    </div>
  );
}
