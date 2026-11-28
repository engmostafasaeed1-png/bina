"use client";

import { useLocale } from "next-intl";
import type { ReactNode } from "react";

import type { Tone } from "@/lib/status";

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
}: {
  cards: SummaryCard[];
  loading?: boolean;
  label: string;
}) {
  const locale = useLocale();
  const number = new Intl.NumberFormat(`${locale}-u-nu-latn`);
  return (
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
  );
}
