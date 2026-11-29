"use client";

import { useTranslations } from "next-intl";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useAiCodes } from "@/components/platform/ai/aiCodes";
import { UsageCalls } from "@/components/platform/ai/UsageCalls";
import {
  UsageFilters,
  type CompanyChoice,
  type UsageFilterValues,
} from "@/components/platform/ai/UsageFilters";
import { UsageTable } from "@/components/platform/ai/UsageTable";
import { currentMonth, useUsageFormat } from "@/components/platform/ai/usageFormat";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { BarChart, ChartPanel, RingChart } from "@/components/ui/Charts";
import { TrendChart } from "@/components/ui/ChartsMore";
import { KpiCard } from "@/components/ui/KpiCard";
import { Segmented } from "@/components/ui/Segmented";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  AI_JOBS,
  USAGE_MAX_YEAR,
  USAGE_MIN_YEAR,
  USAGE_PAGE_SIZE,
  platformApi,
  type Usage,
  type UsageCalls as Calls,
  type UsageFilter,
  type UsageGroup,
} from "@/lib/platform-api";
import { useQueryState } from "@/lib/useQueryState";

const VIEWS = ["day", "company", "job", "provider", "calls"] as const;
type View = (typeof VIEWS)[number];

/** The address keys of this screen: the view, the filters and the calls page. */
const KEYS = ["view", "month", "company", "job", "provider", "page"] as const;

const MONTH = /^(\d{4})-(0[1-9]|1[0-2])$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const PAGE = /^[1-9]\d{0,6}$/;
/** The API's longest provider filter. */
const PROVIDER_MAX = 200;

/** A month the API accepts, or null. */
function validMonth(value: string | undefined): string | null {
  const m = value ? MONTH.exec(value) : null;
  if (!m) return null;
  const year = Number(m[1]);
  return year >= USAGE_MIN_YEAR && year <= USAGE_MAX_YEAR ? value! : null;
}

type Loaded = { key: string; usage: Usage; calls: Calls | null };

/**
 * The Token use tab of the AI console: one UTC month of AI calls, filtered by company, job and
 * provider, with the month's totals, grouped by day, company, job or provider and model, or
 * as the calls themselves. The filters, the view and the calls page live in the address; a
 * value the API would refuse is ignored. Every total comes from the API, never summed here.
 */
export default function PlatformAiUsagePage() {
  const t = useTranslations("platform.ai.usage");
  const f = useUsageFormat();
  const { failure } = useAiCodes();
  const { values, set } = useQueryState(KEYS);

  const view: View = (VIEWS as readonly string[]).includes(values.view ?? "")
    ? (values.view as View)
    : "day";
  const month = validMonth(values.month) ?? currentMonth();
  const company = values.company && UUID.test(values.company) ? values.company : "";
  const job = values.job && (AI_JOBS as readonly string[]).includes(values.job) ? values.job : "";
  const provider = values.provider && values.provider.length <= PROVIDER_MAX ? values.provider : "";
  const page = values.page && PAGE.test(values.page) ? Number(values.page) : 1;
  const offset = view === "calls" ? (page - 1) * USAGE_PAGE_SIZE : 0;

  const filter = useMemo<UsageFilter>(() => {
    const out: UsageFilter = { month };
    if (company) out.tenant_id = company;
    if (job) out.job = job;
    if (provider) out.provider = provider;
    return out;
  }, [month, company, job, provider]);
  const key = JSON.stringify([filter, view, offset]);

  // Filter choices: the companies and providers configured, plus any seen in the usage (a
  // removed company or a deleted provider still has history).
  const [known, setKnown] = useState<{ companies: CompanyChoice[]; providers: string[] }>({
    companies: [],
    providers: [],
  });
  const [seen, setSeen] = useState<{ companies: Map<string, string>; providers: Set<string> }>(
    () => ({ companies: new Map(), providers: new Set() }),
  );
  const [optionsError, setOptionsError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([platformApi.getRouting(), platformApi.listProviders()])
      .then(([routing, providers]) => {
        if (cancelled) return;
        setKnown({
          companies: routing.companies.map((c) => ({ id: c.tenant_id, label: c.name })),
          providers: providers.map((p) => p.name),
        });
      })
      .catch((err) => !cancelled && setOptionsError(failure(err)));
    return () => {
      cancelled = true;
    };
  }, [failure]);

  const learn = useCallback((usage: Usage, group: UsageGroup, calls: Calls | null) => {
    setSeen((current) => {
      const companies = new Map(current.companies);
      const providers = new Set(current.providers);
      for (const r of usage.rows) {
        if (group === "company") companies.set(r.key, r.label);
        if (group === "provider") {
          const cut = r.key.lastIndexOf("|");
          providers.add(cut >= 0 ? r.key.slice(0, cut) : r.key);
        }
      }
      for (const c of calls?.items ?? []) {
        companies.set(c.tenant_id, c.tenant_name ?? c.tenant_id);
        providers.add(c.provider);
      }
      return { companies, providers };
    });
  }, []);

  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState<{ key: string; notice: ErrorNotice } | null>(null);

  useEffect(() => {
    let cancelled = false;
    const group: UsageGroup = view === "calls" ? "day" : view;
    Promise.all([
      platformApi.getUsage(filter, group),
      view === "calls"
        ? platformApi.getUsageCalls(filter, USAGE_PAGE_SIZE, offset)
        : Promise.resolve(null),
    ])
      .then(([usage, calls]) => {
        if (cancelled) return;
        setLoaded({ key, usage, calls });
        setError(null);
        learn(usage, group, calls);
      })
      .catch((err) => !cancelled && setError({ key, notice: failure(err) }));
    return () => {
      cancelled = true;
    };
    // `key` is the text of `filter`, `view` and `offset`
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, failure, learn]);

  const companies = useMemo(() => {
    const byId = new Map<string, string>();
    for (const c of known.companies) byId.set(c.id, c.label);
    for (const [id, label] of seen.companies) if (!byId.has(id)) byId.set(id, label);
    if (company && !byId.has(company)) byId.set(company, company);
    return [...byId]
      .map(([id, label]) => ({ id, label }))
      .sort((a, b) => a.label.localeCompare(b.label));
  }, [known.companies, seen.companies, company]);

  const providers = useMemo(() => {
    const names = new Set([...known.providers, ...seen.providers]);
    if (provider) names.add(provider);
    return [...names].sort((a, b) => a.localeCompare(b));
  }, [known.providers, seen.providers, provider]);

  const changeFilters = (changes: Partial<UsageFilterValues>) => set({ ...changes, page: null });
  const changeView = (next: View) => set({ view: next === "day" ? null : next, page: null });
  const changePage = (nextOffset: number) =>
    set({ page: nextOffset > 0 ? String(nextOffset / USAGE_PAGE_SIZE + 1) : null });

  const monthText = f.month(month);
  const current = loaded?.key === key ? loaded : null;
  const failed = error?.key === key ? error.notice : null;

  // A calls page past the end (an old link, or calls that left the filter): once the total is
  // known, go to the last page and put that page in the address.
  const total = current?.calls?.total;
  useEffect(() => {
    if (view !== "calls" || total === undefined) return;
    const last = Math.max(1, Math.ceil(total / USAGE_PAGE_SIZE));
    if (page > last) set({ page: last > 1 ? String(last) : null });
  }, [view, total, page, set]);
  // Until then, the page past the end is not shown ("4901–120 of 120").
  const pastEnd = view === "calls" && total !== undefined && total > 0 && offset >= total;

  return (
    <div className="space-y-6">
      <p className="text-sm text-muted">{t("intro")}</p>
      {optionsError && <Notice notice={optionsError} />}
      <UsageFilters
        values={{ month, company, job, provider }}
        companies={companies}
        providers={providers}
        currentYear={new Date().getUTCFullYear()}
        onChange={changeFilters}
      />
      <Segmented<View>
        label={t("viewLabel")}
        value={view}
        options={VIEWS.map((v) => ({ value: v, label: t(`views.${v}`) }))}
        onChange={changeView}
      />
      {failed ? (
        <Notice notice={failed} />
      ) : !current || pastEnd ? (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={6} />
        </Card>
      ) : (
        <Result
          loaded={current}
          view={view}
          offset={offset}
          monthText={monthText}
          onPage={changePage}
        />
      )}
    </div>
  );
}

function Result({
  loaded: { usage, calls },
  view,
  offset,
  monthText,
  onPage,
}: {
  loaded: Loaded;
  view: View;
  offset: number;
  monthText: string;
  onPage: (offset: number) => void;
}) {
  const t = useTranslations("platform.ai.usage");
  const f = useUsageFormat();
  const tc = useTranslations("charts.titles");
  const totals = usage.totals;
  const days = [...usage.rows].sort((a, b) => a.key.localeCompare(b.key));
  if (totals.calls === 0) {
    return <EmptyState title={t("emptyTitle", { month: monthText })} body={t("emptyBody")} />;
  }
  return (
    <div className="space-y-6">
      <section
        aria-label={t("kpi.label", { month: monthText })}
        className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4"
      >
        <KpiCard
          label={t("kpi.calls")}
          value={f.count(totals.calls)}
          dot="lapis"
          hint={t("kpi.callsHint", { month: monthText })}
        />
        <KpiCard label={t("kpi.tokensIn")} value={f.count(totals.input_tokens)} dot="grey" />
        <KpiCard label={t("kpi.tokensOut")} value={f.count(totals.output_tokens)} dot="grey" />
        <KpiCard
          label={t("kpi.cost")}
          value={f.usd(totals.usd_estimate)}
          dot="amber"
          hint={t("kpi.costHint")}
        />
      </section>
      <ChartPanel screen="ai-usage">
        {view === "day" && usage.rows.length > 1 && (
          <TrendChart
            title={tc("callsPerDay")}
            testId="chart-calls-day"
            area
            labels={days.map((r) => r.label.slice(8, 10))}
            series={[
              {
                key: "calls",
                label: t("kpi.calls"),
                tone: "lapis",
                values: days.map((r) => r.calls),
              },
            ]}
          />
        )}
        {view === "day" && usage.rows.length > 1 && (
          <TrendChart
            title={tc("costPerDay")}
            testId="chart-cost-day"
            area
            format={(v) => f.usd(v.toFixed(4))}
            labels={days.map((r) => r.label.slice(8, 10))}
            series={[
              {
                key: "cost",
                label: t("kpi.cost"),
                tone: "amber",
                values: days.map((r) => Number(r.usd_estimate) || 0),
              },
            ]}
          />
        )}
        {view !== "day" && usage.rows.length > 0 && (
          <BarChart
            title={tc("tokensByGroup")}
            testId="chart-tokens-group"
            items={[...usage.rows]
              .sort((a, b) => b.total_tokens - a.total_tokens)
              .slice(0, 10)
              .map((r) => ({
                key: r.key,
                label: r.label,
                value: r.total_tokens,
                text: f.count(r.total_tokens),
                tone: "green" as const,
              }))}
          />
        )}
        <RingChart
          title={tc("tokensSplit")}
          testId="chart-tokens"
          items={[
            {
              key: "in",
              label: t("kpi.tokensIn"),
              value: totals.input_tokens,
              tone: "lapis",
              text: f.count(totals.input_tokens),
            },
            {
              key: "out",
              label: t("kpi.tokensOut"),
              value: totals.output_tokens,
              tone: "green",
              text: f.count(totals.output_tokens),
            },
          ]}
        />
        {usage.rows.length > 0 && (
          <BarChart
            title={tc("callsByGroup")}
            testId="chart-calls-by-group"
            items={[...usage.rows]
              .sort((a, b) => b.calls - a.calls)
              .slice(0, 10)
              .map((r) => ({ key: r.key, label: r.label, value: r.calls, tone: "lapis" as const }))}
          />
        )}
        {usage.rows.length > 0 && (
          <BarChart
            title={tc("costByGroup")}
            items={[...usage.rows]
              .map((r) => ({ r, usd: Number(r.usd_estimate) || 0 }))
              .sort((a, b) => b.usd - a.usd)
              .slice(0, 10)
              .map(({ r, usd }) => ({
                key: r.key,
                label: r.label,
                value: usd,
                text: f.usd(r.usd_estimate),
                tone: "amber" as const,
              }))}
          />
        )}
      </ChartPanel>
      <Card className="p-2">
        {view === "calls" && calls ? (
          <UsageCalls
            calls={calls}
            totals={totals}
            offset={offset}
            caption={t("callsCaption", { month: monthText })}
            onPage={onPage}
          />
        ) : (
          <UsageTable
            group={view === "calls" ? "day" : view}
            rows={usage.rows}
            totals={totals}
            caption={t("caption", { view: t(`views.${view}`), month: monthText })}
          />
        )}
      </Card>
    </div>
  );
}
