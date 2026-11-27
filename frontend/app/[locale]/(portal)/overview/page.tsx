"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { PortfolioStrip } from "@/components/overview/PortfolioStrip";
import { ProjectDashboard } from "@/components/overview/ProjectDashboard";
import { dualDateText } from "@/components/pmo/DualDate";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { ComingSoon } from "@/components/shell/ComingSoon";
import { Link } from "@/i18n/navigation";
import { overviewApi, type PortfolioCard, type ProjectOverview } from "@/lib/overview-api";

/**
 * The Overview: admins see the portfolio strip, then the dashboard of the project selected in
 * it (to start with, the first one with a forecast finish, so the opening dashboard has a schedule
 * to show). Everyone else keeps the "Coming soon" placeholder, and the admin-only API is never
 * called for them.
 */
export default function OverviewPage() {
  const { data: ent, error } = useEntitlements();
  if (!ent && !error) return null; // nothing to decide on before the first answer
  if (!ent?.is_admin) return <ComingSoon />;
  return <AdminOverview />;
}

/** The project the Overview opens on: the first card with a forecast finish date, else the first. */
function firstWithSchedule(list: PortfolioCard[]): string | null {
  const scheduled = list.find((c) => typeof c.forecast_finish === "string");
  return (scheduled ?? list[0])?.project_id ?? null;
}

function AdminOverview() {
  const t = useTranslations("overview");
  const tp = useTranslations("pmo.projects");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = usePmoErrorNotice();
  const [cards, setCards] = useState<PortfolioCard[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [view, setView] = useState<ProjectOverview | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [viewError, setViewError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    overviewApi
      .getPortfolio()
      .then((list) => {
        if (cancelled) return;
        setCards(list);
        setSelected((current) => current ?? firstWithSchedule(list));
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [toNotice]);

  useEffect(() => {
    if (!selected) return;
    let cancelled = false;
    setViewError(null);
    overviewApi
      .getProjectOverview(selected)
      .then((v) => !cancelled && setView(v))
      .catch((err) => !cancelled && setViewError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [selected, toNotice]);

  const shown = view && view.project_id === selected ? view : null;
  return (
    <section data-testid="overview" dir={locale === "ar" ? "rtl" : "ltr"} className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-3xl">
          <h1 className="font-display text-2xl font-medium">{t("title")}</h1>
          <p className="mt-1 text-muted">{t("intro")}</p>
        </div>
        {shown && (
          <p
            data-testid="overview-as-of"
            className="rounded-sm bg-surface px-3 py-1.5 text-sm font-medium"
          >
            {t("asOf", { date: dualDateText(shown.as_of, locale) })}
          </p>
        )}
      </header>

      {error && <Notice notice={error} />}
      {cards === null && !error && <p className="text-muted">{t("loading")}</p>}
      {cards?.length === 0 && (
        <div className="space-y-3 rounded-sm bg-surface p-6">
          <p className="text-muted">{t("empty")}</p>
          <Link
            href="/projects"
            className="inline-block rounded-sm border border-line px-3 py-1.5 text-sm hover:border-ink focus-visible:outline-2 focus-visible:outline-steel"
          >
            {tp("create")}
          </Link>
        </div>
      )}

      {cards && cards.length > 0 && (
        <section aria-labelledby="overview-portfolio" className="space-y-3">
          <h2 id="overview-portfolio" className="font-display text-lg font-medium">
            {t("portfolio.title")}
          </h2>
          <PortfolioStrip cards={cards} selected={selected} onSelect={setSelected} />
        </section>
      )}

      {selected && (
        <section aria-labelledby="overview-dashboard" className="space-y-3">
          {viewError && <Notice notice={viewError} />}
          {!shown && !viewError && <p className="text-muted">{t("loading")}</p>}
          {shown && (
            <>
              <h2 id="overview-dashboard" dir="auto" className="font-display text-lg font-medium">
                {t("dashboard", { name: shown.name })}
              </h2>
              <ProjectDashboard view={shown} />
            </>
          )}
        </section>
      )}
    </section>
  );
}
