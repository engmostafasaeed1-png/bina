"use client";

import { PortfolioCharts } from "@/components/overview/PortfolioCharts";
import { useLocale, useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import { AskPmoAgent } from "@/components/overview/AskPmoAgent";
import { AttentionList } from "@/components/overview/AttentionList";
import { PortfolioKpis } from "@/components/overview/PortfolioKpis";
import { ProjectsTable } from "@/components/overview/ProjectsTable";
import { WaitingList } from "@/components/overview/WaitingList";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { Notice } from "@/components/pmo/ui";
import { buttonClass } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { PageHeader } from "@/components/ui/PageHeader";
import { Field } from "@/components/ui/Field";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch } from "@/components/ui/ListSearch";
import { Segmented } from "@/components/ui/Segmented";
import { Skeleton } from "@/components/ui/Skeleton";
import { Link, useRouter } from "@/i18n/navigation";
import { getProfile } from "@/lib/auth";
import { CACHE_KEYS, useCached } from "@/lib/cache";
import { isAuthDisabled } from "@/lib/guard";
import { formatHijriDayMonth } from "@/lib/hijri";
import { overviewApi } from "@/lib/overview-api";
import { scopeRows, type TableFilter } from "@/lib/portfolio";
import { useListFilters } from "@/lib/useListFilters";

/** The Portfolio's filters, kept in the address (`all` is the default and never shows there). */
const PORTFOLIO_FILTERS = {
  role: { kind: "enum", values: ["contractor", "developer"] },
  attention: { kind: "enum", values: ["all", "attention", "week", "behind", "over"] },
  q: { kind: "text" },
} as const;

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
          <Skeleton
            key={i}
            lines={3}
            className="h-[152px] rounded-2xl border border-line bg-surface p-4 sm:h-[136px]"
          />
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
  const tf = useTranslations("filters");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const router = useRouter();
  const toNotice = usePmoErrorNotice();
  const firstName = useFirstName();
  const [now] = useState(() => new Date());
  const { data: rows, error: failure } = useCached(CACHE_KEYS.portfolioTable, () =>
    overviewApi.getPortfolioTable(),
  );
  const error = failure ? toNotice(failure) : null;
  const { filters, set, clear, active } = useListFilters(PORTFOLIO_FILTERS);
  const filter = (filters.attention ?? "all") as TableFilter;
  const setFilter = (next: TableFilter) => set({ attention: next === "all" ? null : next });
  const scoped = rows ? scopeRows(rows, filters) : [];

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
        guide={{ screen: "portfolio" }}
        actions={
          <>
            <AskPmoAgent projectId={null} />
            <Segmented<"portfolio" | "all">
            label={t("view.label")}
            value="portfolio"
            options={[
              { value: "portfolio", label: t("view.portfolio") },
              { value: "all", label: t("view.all") },
            ]}
            onChange={(v) => v === "all" && router.push("/projects")}
          />
          </>
        }
      />

      {error && <Notice notice={error} />}
      {!rows && !error && <PortfolioSkeleton />}
      {rows?.length === 0 && (
        <EmptyState
          title={t("empty.title")}
          body={t("empty.body")}
          action={
            <Link href="/projects" className={buttonClass("ghost")}>
              {t("empty.action")}
            </Link>
          }
        />
      )}
      {rows && rows.length > 0 && (
        <div className="space-y-4">
          <FilterBar
            active={active}
            onClear={clear}
            views={{ screen: "portfolio", keys: [...Object.keys(PORTFOLIO_FILTERS), "sort"] }}
          >
            <ListSearch
              label={t("filters.search")}
              value={filters.q ?? ""}
              onChange={(q) => set({ q: q || null })}
            />
            <Field
              as="select"
              label={t("filters.role")}
              value={filters.role ?? ""}
              onChange={(e) => set({ role: e.target.value || null })}
            >
              <option value="">{tf("any")}</option>
              <option value="contractor">{t("table.roles.contractor")}</option>
              <option value="developer">{t("table.roles.employer")}</option>
            </Field>
          </FilterBar>
          <PortfolioKpis
            rows={scoped}
            allRows={rows}
            filter={filter}
            onFilter={setFilter}
            now={now}
          />
          <PortfolioCharts rows={scoped} allRows={rows} filter={filter} onFilter={setFilter} />
          <div className="grid gap-4 lg:grid-cols-[1.35fr_1fr]">
            <WaitingList rows={scoped} now={now} onShowAll={() => setFilter("attention")} />
            <AttentionList rows={scoped} />
          </div>
          <ProjectsTable rows={scoped} filter={filter} onFilter={setFilter} now={now} />
        </div>
      )}
    </section>
  );
}
