"use client";

import { Coins, TriangleAlert } from "lucide-react";
import { useTranslations } from "next-intl";

import { Card } from "@/components/ui/Card";
import { NavLink } from "@/components/ui/NavLink";
import type { PortfolioRow } from "@/lib/overview-api";
import { attentionItems, cpiOf, daysLateOf, indexText, spiOf } from "@/lib/portfolio";

/** Projects behind schedule (red) or over budget (amber), the worst first. */
export function AttentionList({ rows }: { rows: readonly PortfolioRow[] }) {
  const t = useTranslations("portfolio.attention");
  const items = attentionItems(rows);

  return (
    <Card className="p-5">
      <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
      {items.length === 0 ? (
        <p className="py-4 text-muted">{t("empty")}</p>
      ) : (
        <ul className="mt-3 flex flex-col gap-2">
          {items.map(({ kind, row }) => {
            const id = encodeURIComponent(row.project_id);
            const behind = kind === "behind";
            const detail: (string | false)[] = behind
              ? [
                  spiOf(row) !== null && t("spi", { value: indexText(row.spi) }),
                  typeof row.theirs_received === "number" &&
                    row.theirs_received > 0 &&
                    t("notices", { count: row.theirs_received }),
                ]
              : [cpiOf(row) !== null && t("cpi", { value: indexText(row.cpi) })];
            const line = detail.filter(Boolean).join(" · ");
            return (
              <li key={`${kind}-${row.project_id}`}>
                <NavLink
                  href={`/projects/${id}/${behind ? "schedule" : "cost"}`}
                  data-testid={`attention-${kind}`}
                  className={`flex min-h-11 items-start gap-3 rounded-xl p-3 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis ${
                    behind ? "bg-tint-red" : "bg-tint-amber"
                  }`}
                >
                  <span
                    aria-hidden="true"
                    className={`mt-0.5 flex-none ${behind ? "text-on-red" : "text-on-amber"}`}
                  >
                    {behind ? <TriangleAlert size={18} /> : <Coins size={18} />}
                  </span>
                  <span className="min-w-0">
                    <span dir="auto">
                      {t.rich(kind, {
                        name: row.name,
                        days: daysLateOf(row) ?? 0,
                        b: (chunks) => <b className="font-semibold">{chunks}</b>,
                      })}
                    </span>
                    {line && <span className="block text-muted">{line}</span>}
                  </span>
                </NavLink>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}
