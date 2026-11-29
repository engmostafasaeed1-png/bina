"use client";

import { useLocale } from "next-intl";
import type { ReactNode } from "react";

import type { Tone } from "@/lib/status";

import { BarChart, ChartPanel, RingChart, cardsAsItems } from "./Charts";
import { KpiCard } from "./KpiCard";
import { SkeletonCards } from "./Skeleton";

export type SummaryCard = {
  key: string;
  label: string;
  value: ReactNode;
  tone: Tone;
  hint?: string;
  pressed?: boolean;
  onToggle?: () => void;
  href?: string;
};

/** A row of figure cards above a list; a card with `onToggle` is a filter button. */
export function SummaryStrip({
  cards,
  loading,
  label,
  charts,
}: {
  cards: SummaryCard[];
  loading?: boolean;
  label: string;
  /**
   * Draws the cards as a chart under them too (a ring of their shares, or bars), with the
   * same filters, followed by the screen's own charts in `extra`.
   */
  charts?: {
    screen: string;
    title: string;
    kind?: "ring" | "bars";
    /** Cards left out of the chart (a total, say). */
    exclude?: readonly string[];
    /** The words under the total in a ring's middle. */
    centre?: string;
    /** The cards overlap (open, and overdue among them): bars and a table only. */
    additive?: boolean;
    extra?: ReactNode;
  };
}) {
  const locale = useLocale();
  const number = new Intl.NumberFormat(`${locale}-u-nu-latn`);
  return (
    <>
      <section aria-label={label}>
        {loading ? (
          <SkeletonCards count={cards.length || 4} />
        ) : (
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {cards.map((c) => (
              <KpiCard
                key={c.key}
                label={c.label}
                value={typeof c.value === "number" ? number.format(c.value) : c.value}
                dot={c.tone}
                hint={c.hint}
                href={c.href}
                onClick={c.onToggle}
                pressed={c.pressed}
              />
            ))}
          </div>
        )}
      </section>
      {!loading && charts && (
        <div className="mt-3">
          <ChartPanel screen={charts.screen}>
            {(charts.kind ?? "ring") === "ring" ? (
              <RingChart
                title={charts.title}
                centre={charts.centre}
                additive={charts.additive}
                items={cardsAsItems(cards.filter((c) => !charts.exclude?.includes(c.key)))}
              />
            ) : (
              <BarChart
                title={charts.title}
                additive={charts.additive}
                items={cardsAsItems(cards.filter((c) => !charts.exclude?.includes(c.key)))}
              />
            )}
            {charts.extra}
          </ChartPanel>
        </div>
      )}
    </>
  );
}
