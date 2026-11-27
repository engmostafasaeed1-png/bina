"use client";

import { useTranslations } from "next-intl";
import { useId } from "react";

import { isTheirs, type ChecklistGap } from "@/lib/notices-api";

/** Checklist items the register did not find: a deleted or renumbered clause gets a human look. */
export function ChecklistGaps({ gaps }: { gaps: ChecklistGap[] }) {
  const t = useTranslations("register");
  const headingId = useId();
  if (gaps.length === 0) return null;
  return (
    <section
      aria-labelledby={headingId}
      className="rounded-[var(--radius-card)] border border-s-4 border-line border-s-amber bg-surface p-4"
    >
      <h2 id={headingId} className="font-display text-lg font-semibold">
        {t("gaps.title")}
      </h2>
      <ul className="mt-2 space-y-2">
        {gaps.map((g) => (
          <li key={g.key} className="text-sm">
            <p>
              <span className="font-medium tabular-nums">{g.clause_ref}</span>{" "}
              <span dir="auto">{g.title}</span>
            </p>
            <p className="text-muted">
              {t("gaps.notFound")}
              {g.typical_period && (
                <>
                  {" "}
                  <span dir="auto">{t("gaps.typical", { period: g.typical_period })}</span>
                </>
              )}
            </p>
            <p data-testid="gap-owed-by" className="text-muted">
              {t("gaps.owedBy", {
                side: t(isTheirs(g) ? "owedBy.other_side" : "owedBy.us"),
              })}
            </p>
            {g.note && (
              <p dir="auto" className="text-muted">
                {g.note}
              </p>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
