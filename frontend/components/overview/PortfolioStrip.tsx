"use client";

import { useTranslations } from "next-intl";

import { DualDate } from "@/components/pmo/DualDate";
import { useFinishChangeText } from "@/components/pmo/ScheduleUpdates";
import { isUnavailable, type PortfolioCard } from "@/lib/overview-api";

/** An index (SPI, CPI) as the API rounded it: Latin digits, left to right. */
export function Ratio({ value }: { value: string | null }) {
  const t = useTranslations("overview");
  if (value === null) return <span className="font-normal text-muted">{t("noValue")}</span>;
  return (
    <span dir="ltr" className="tabular-nums">
      {value}
    </span>
  );
}

function Figure({
  testId,
  label,
  children,
}: {
  testId: string;
  label: string;
  children: React.ReactNode;
}) {
  return (
    <span data-testid={testId} className="flex items-baseline justify-between gap-3 text-sm">
      <span className="text-muted">{label}</span>
      <span className="font-medium tabular-nums">{children}</span>
    </span>
  );
}

/**
 * One card per project: the contract role, the forecast finish and how far it moved, SPI and
 * CPI, our notices due within 14 days, theirs received after the period ended, and the links
 * waiting for review. A card selects its project's dashboard.
 */
export function PortfolioStrip({
  cards,
  selected,
  onSelect,
}: {
  cards: readonly PortfolioCard[];
  selected: string | null;
  onSelect: (projectId: string) => void;
}) {
  const t = useTranslations("overview");
  const roles = useTranslations("pmo.roles");
  const change = useFinishChangeText();
  return (
    <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      {cards.map((c) => {
        const pmo = !isUnavailable(c.forecast_finish);
        const notices = !isUnavailable(c.ours_due_14d);
        const pressed = c.project_id === selected;
        return (
          <li key={c.project_id}>
            <button
              type="button"
              data-testid="portfolio-card"
              aria-pressed={pressed}
              onClick={() => onSelect(c.project_id)}
              className={`flex h-full w-full flex-col gap-3 rounded-sm border-2 bg-surface p-4 text-start transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-steel ${
                pressed ? "border-safety" : "border-transparent hover:border-line"
              }`}
            >
              <span className="flex items-start justify-between gap-3">
                <span dir="auto" className="font-display text-lg font-medium">
                  {c.name}
                </span>
                <span className="shrink-0 rounded-sm bg-concrete px-2 py-0.5 text-xs font-medium">
                  {roles(c.contract_role)}
                </span>
              </span>
              {pmo ? (
                <>
                  <span data-testid="card-finish" className="block">
                    <span className="block text-xs text-muted">
                      {t("portfolio.forecastFinish")}
                    </span>
                    {typeof c.forecast_finish === "string" ? (
                      <>
                        <span className="block font-medium">
                          <DualDate value={c.forecast_finish} />
                        </span>
                        {!isUnavailable(c.finish_moved_days) && (
                          <span className="block text-xs text-muted">
                            {change(c.finish_moved_days)}
                          </span>
                        )}
                      </>
                    ) : (
                      <span className="block text-sm text-muted">{t("portfolio.noFinish")}</span>
                    )}
                  </span>
                  <span className="grid grid-cols-2 gap-3">
                    <Figure testId="card-spi" label={t("portfolio.spi")}>
                      {!isUnavailable(c.spi) && <Ratio value={c.spi} />}
                    </Figure>
                    <Figure testId="card-cpi" label={t("portfolio.cpi")}>
                      {!isUnavailable(c.cpi) && <Ratio value={c.cpi} />}
                    </Figure>
                  </span>
                </>
              ) : (
                <span data-testid="card-pmo-unavailable" className="block text-sm text-muted">
                  {t("notLicensed")}
                </span>
              )}
              <span className="mt-auto flex flex-col gap-1 border-t border-line pt-3">
                {notices ? (
                  <>
                    <Figure testId="card-due14" label={t("portfolio.due14")}>
                      {c.ours_due_14d as number}
                    </Figure>
                    <Figure testId="card-late" label={t("portfolio.theirsLate")}>
                      {isUnavailable(c.theirs_late) ? null : c.theirs_late}
                    </Figure>
                  </>
                ) : (
                  <span data-testid="card-notices-unavailable" className="text-sm text-muted">
                    {t("notLicensed")}
                  </span>
                )}
                {!isUnavailable(c.links_to_review) && (
                  <Figure testId="card-links" label={t("portfolio.linksToReview")}>
                    {c.links_to_review}
                  </Figure>
                )}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
