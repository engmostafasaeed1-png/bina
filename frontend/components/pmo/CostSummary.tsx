"use client";

import { useLocale, useTranslations } from "next-intl";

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
  return <SummaryStrip cards={cards} label={t("label")} />;
}
