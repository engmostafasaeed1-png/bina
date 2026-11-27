"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { AttentionList } from "@/components/overview/AttentionList";
import { PortfolioKpis } from "@/components/overview/PortfolioKpis";
import { ProjectsTable } from "@/components/overview/ProjectsTable";
import { WaitingList } from "@/components/overview/WaitingList";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { EmptyState } from "@/components/ui/EmptyState";
import { PageHeader } from "@/components/ui/PageHeader";
import { Segmented } from "@/components/ui/Segmented";
import { Skeleton } from "@/components/ui/Skeleton";
import { Link, useRouter } from "@/i18n/navigation";
import { getProfile } from "@/lib/auth";
import { isAuthDisabled } from "@/lib/guard";
import { formatHijriDayMonth } from "@/lib/hijri";
import { overviewApi, type PortfolioRow } from "@/lib/overview-api";
import type { TableFilter } from "@/lib/portfolio";

/** The user's first name for the greeting; null when the session gives none. */
function useFirstName(): string | null {
  const [name, setName] = useState<string | null>(null);
  useEffect(() => {
    if (isAuthDisabled()) return;
    let cancelled = false;
    try {
      getProfile()
        .then((p) => {
          const first = p?.name?.trim().split(/\s+/)[0];
          if (!cancelled && first) setName(first);
        })
        .catch(() => {}); // the greeting just has no name
    } catch {
      // no session to read
    }
    return () => {
      cancelled = true;
    };
  }, []);
  return name;
}

function localIsoDate(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** Skeleton blocks the size of the final layout, so nothing jumps when the rows arrive. */
function PortfolioSkeleton() {
  return (
    <div data-testid="portfolio-loading" aria-busy="true" className="space-y-4">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <Skeleton key={i} lines={3} className="h-[116px] rounded-2xl border border-line bg-surface p-4" />
        ))}
      </div>
      <div className="grid gap-4 lg:grid-cols-[1.35fr_1fr]">
        <Skeleton lines={5} className="h-[360px] rounded-2xl border border-line bg-surface p-5" />
        <Skeleton lines={4} className="h-[360px] rounded-2xl border border-line bg-surface p-5" />
      </div>
      <Skeleton lines={6} className="h-[320px] rounded-2xl border border-line bg-surface p-5" />
    </div>
  );
}

/**
 * The Portfolio: the home of a company with projects on the developer side. One request; the
 * project list of the shell is not asked for again.
 */
export default function PortfolioPage() {
  const t = useTranslations("portfolio");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const router = useRouter();
  const toNotice = usePmoErrorNotice();
  const firstName = useFirstName();
  const [now] = useState(() => new Date());
  const [rows, setRows] = useState<PortfolioRow[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [filter, setFilter] = useState<TableFilter>("all");

  useEffect(() => {
    let cancelled = false;
    overviewApi
      .getPortfolioTable()
      .then((list) => !cancelled && setRows(list))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [toNotice]);

  const hour = now.getHours();
  const greeting = t(
    hour < 12 ? "greeting.morning" : hour < 18 ? "greeting.afternoon" : "greeting.evening",
  );
  const title = firstName ? t("greeting.named", { greeting, name: firstName }) : greeting;

  // "Friday 27 November": the order of the parts is the app's, not the browser locale's
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat(`${locale}-u-nu-latn`, {
      weekday: "long",
      day: "numeric",
      month: "long",
    })
      .formatToParts(now)
      .map((p) => [p.type, p.value]),
  );
  const date = `${parts.weekday} ${parts.day} ${parts.month}`;
  let hijri = "";
  try {
    hijri = formatHijriDayMonth(localIsoDate(now), locale);
  } catch {
    // outside the Hijri table: show the Gregorian date alone
  }
  const sub = [date, hijri, rows ? t("projectCount", { count: rows.length }) : ""]
    .filter(Boolean)
    .join(" · ");

  return (
    <section data-testid="portfolio">
      <PageHeader
        title={title}
        sub={sub}
        actions={
          <Segmented<"portfolio" | "all">
            label={t("view.label")}
            value="portfolio"
            options={[
              { value: "portfolio", label: t("view.portfolio") },
              { value: "all", label: t("view.all") },
            ]}
            onChange={(v) => v === "all" && router.push("/projects")}
          />
        }
      />

      {error && <Notice notice={error} />}
      {!rows && !error && <PortfolioSkeleton />}
      {rows?.length === 0 && (
        <EmptyState
          title={t("empty.title")}
          body={t("empty.body")}
          action={
            <Link
              href="/projects"
              className="inline-flex min-h-11 items-center rounded-[var(--radius-ctl)] border border-line px-4 hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
            >
              {t("empty.action")}
            </Link>
          }
        />
      )}
      {rows && rows.length > 0 && (
        <div className="space-y-4">
          <PortfolioKpis rows={rows} filter={filter} onFilter={setFilter} now={now} />
          <div className="grid gap-4 lg:grid-cols-[1.35fr_1fr]">
            <WaitingList rows={rows} now={now} onShowAll={() => setFilter("attention")} />
            <AttentionList rows={rows} />
          </div>
          <ProjectsTable rows={rows} filter={filter} onFilter={setFilter} now={now} />
        </div>
      )}
    </section>
  );
}
