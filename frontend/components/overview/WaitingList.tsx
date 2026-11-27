"use client";

import { ChevronRight } from "lucide-react";
import { useTranslations } from "next-intl";

import { Avatar } from "@/components/ui/Avatar";
import { Card } from "@/components/ui/Card";
import { NavLink } from "@/components/ui/NavLink";
import type { PortfolioRow } from "@/lib/overview-api";
import { daysUntil, dayTone, waitingLines, waitingParts } from "@/lib/portfolio";
import type { Tone } from "@/lib/status";

const MAX_LINES = 6;

const BADGE: Record<Tone, string> = {
  red: "bg-tint-red text-on-red",
  amber: "bg-tint-amber text-on-amber",
  green: "bg-tint-green text-on-green",
  lapis: "bg-tint-lapis text-on-lapis",
  grey: "bg-tint-grey text-on-grey",
};

/** Where the line goes: deadlines first, then letters, then change records. */
function waitingHref(r: PortfolioRow): string {
  const id = encodeURIComponent(r.project_id);
  if (r.waiting.deadlines > 0) return `/projects/${id}/deadlines`;
  if (r.waiting.mail > 0) return `/projects/${id}/correspondence`;
  return `/projects/${id}/change-records`;
}

/** One line per project with something waiting, the nearest deadline first. */
export function WaitingList({
  rows,
  now,
  onShowAll,
}: {
  rows: readonly PortfolioRow[];
  now: Date;
  onShowAll: () => void;
}) {
  const t = useTranslations("portfolio.waiting");
  const all = waitingLines(rows);
  const lines = all.slice(0, MAX_LINES);

  return (
    <Card className="p-5">
      <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
      <p className="mb-2 mt-0.5 text-muted">{t("sub")}</p>
      {lines.length === 0 ? (
        <p className="py-4 text-muted">{t("empty")}</p>
      ) : (
        <ul>
          {lines.map((r) => {
            const due = r.waiting.next_due;
            const days = due ? daysUntil(due, now) : null;
            const when =
              days === null
                ? null
                : days < 0
                  ? t("overdueBy", { days: -days })
                  : days === 0
                    ? t("dueToday")
                    : t("dueIn", { days });
            const parts = waitingParts(r.waiting).map((p) =>
              t(`parts.${p.kind}`, { count: p.count }),
            );
            const detail = [...parts, ...(when ? [when] : [])].join(" · ");
            return (
              <li key={r.project_id} className="border-t border-line first:border-t-0">
                <NavLink
                  href={waitingHref(r)}
                  data-testid="waiting-line"
                  className="group flex min-h-11 items-center gap-3 py-3 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
                >
                  <span
                    data-testid="waiting-badge"
                    aria-hidden="true"
                    dir="ltr"
                    className={`flex size-11 flex-none items-center justify-center rounded-full text-xs font-semibold tabular-nums ${BADGE[dayTone(days)]}`}
                  >
                    {days === null ? t("noDate") : t("badge", { days: Math.abs(days) })}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-2 font-medium group-hover:text-lapis">
                      <span aria-hidden="true" className="flex-none">
                        <Avatar name={r.name} size={22} />
                      </span>
                      <span dir="auto" className="truncate">
                        {r.name}
                      </span>
                    </span>
                    <span className="block text-muted">{detail}</span>
                  </span>
                  <ChevronRight
                    aria-hidden="true"
                    size={16}
                    className="flex-none text-muted rtl:rotate-180"
                  />
                </NavLink>
              </li>
            );
          })}
        </ul>
      )}
      {all.length > MAX_LINES && (
        <button
          type="button"
          onClick={onShowAll}
          className="mt-2 inline-flex min-h-11 cursor-pointer items-center text-on-lapis underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
        >
          {t("showAll")}
        </button>
      )}
    </Card>
  );
}
