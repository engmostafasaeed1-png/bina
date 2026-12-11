"use client";

import { useLocale, useTranslations } from "next-intl";
import { Suspense, use, useEffect, useMemo, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ChangeRecordDetail } from "@/components/pmo/ChangeRecordDetail";
import { ChangeRecordFilters, ChangeRecordList } from "@/components/pmo/ChangeRecordList";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { Notice, Pager } from "@/components/pmo/ui";
import { Money } from "@/components/pmo/Money";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { MasterDetail } from "@/components/ui/MasterDetail";
import { SkeletonCards } from "@/components/ui/Skeleton";
import { BarChart } from "@/components/ui/Charts";
import { shortMoney } from "@/components/pmo/CostSummary";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import {
  BP_CATEGORIES,
  PAGE_SIZE,
  pmoApi,
  type ChangeRecordFilters as Filters,
  type ChangeRecordSummary,
  type ChangeRecordView,
  type CurrencyAmount,
  type Page,
} from "@/lib/pmo-api";
import { useFormKey } from "@/lib/useFormKey";
import { cleanFilters, type FilterSpec } from "@/lib/useListFilters";
import { useQueryState, withQuery } from "@/lib/useQueryState";

/** What the address may carry for each filter; any other value is ignored as if absent. */
const SPEC = {
  bp_type: { kind: "text" },
  category: { kind: "enum", values: BP_CATEGORIES },
  status: { kind: "text" },
  q: { kind: "text" },
  open: { kind: "flag" },
  overdue: { kind: "flag" },
  created_from: { kind: "date" },
  created_to: { kind: "date" },
} as const satisfies FilterSpec;
const FILTER_KEYS = Object.keys(SPEC) as (keyof typeof SPEC)[];
const KEYS = [...FILTER_KEYS, "offset", "record"] as const;
/** What the cards' figures follow: the other filters are the cards' own. */
const SUMMARY_KEYS = ["bp_type", "category", "q", "created_from", "created_to"] as const;
/** The cards' filters: a card sets its own and clears the other's. */
const CARD_KEYS = ["open", "overdue"] as const;

/** The money of one card: an amount per currency, or a plain 0 when there is none. */
function Amounts({ list }: { list: CurrencyAmount[] }) {
  if (list.length === 0) return <>0</>;
  return (
    <span className="flex flex-col text-2xl">
      {list.map((a) => (
        <Money key={a.currency ?? ""} amount={a.amount} currency={a.currency} />
      ))}
    </span>
  );
}

/**
 * The project's Unifier change records, filtered and a page at a time, newest first, beside the
 * chosen record's fields (`?record=<id>`; the first record's on wide screens when none is chosen).
 * The filters, the search and the page live in the query too, so a shared link shows what the
 * sender saw. The boundary lets the page render statically without the query.
 */
export default function PmoChangeRecordsPage({ params }: { params: Promise<{ id: string }> }) {
  const { id: projectId } = use(params);
  return (
    <section className="space-y-3">
      <ToolHeader tool="change-records" />
      <Suspense fallback={<SkeletonCards />}>
        <ChangeRecords projectId={projectId} />
      </Suspense>
    </section>
  );
}

function ChangeRecords({ projectId }: { projectId: string }) {
  const t = useTranslations("pmo.changes");
  const tSummary = useTranslations("summary.changes");
  const tc = useTranslations("charts.titles");
  const locale = useLocale();
  const toNotice = usePmoErrorNotice();
  const { values, set, query } = useQueryState(KEYS);
  const chosen = values.record ?? null;
  const [page, setPage] = useState<Page<ChangeRecordView> | null>(null);
  const [summary, setSummary] = useState<ChangeRecordSummary | null>(null);
  const [summaryFailed, setSummaryFailed] = useState(false);
  const [bpTypes, setBpTypes] = useState<string[]>([]);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const clean = cleanFilters(SPEC, values, ["created_from", "created_to"]);
  const filterText = JSON.stringify(FILTER_KEYS.map((k) => clean[k] ?? ""));
  // The form is drawn again from the address on Back and Forward, not after its own Apply.
  const form = useFormKey(filterText);
  const filters = useMemo<Filters>(() => {
    const list = JSON.parse(filterText) as string[];
    return Object.fromEntries(
      FILTER_KEYS.flatMap((k, i) => (list[i] ? [[k, list[i]]] : [])),
    ) as Filters;
  }, [filterText]);
  const offset = Number(values.offset ?? 0) || 0;
  // Kept while only a card's own filter changes: the cards then keep their figures.
  const summaryText = JSON.stringify(SUMMARY_KEYS.map((k) => filters[k] ?? ""));
  const summaryFilters = useMemo<Filters>(() => {
    const list = JSON.parse(summaryText) as string[];
    return Object.fromEntries(
      SUMMARY_KEYS.flatMap((k, i) => (list[i] ? [[k, list[i]]] : [])),
    ) as Filters;
  }, [summaryText]);

  useEffect(() => {
    let cancelled = false;
    pmoApi
      .listChangeRecords(projectId, filters, offset)
      .then((p) => {
        if (cancelled) return;
        setPage(p);
        setError(null);
        setBpTypes((seen) => [...new Set([...seen, ...p.items.map((r) => r.bp_type)])].sort());
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [projectId, filters, offset, toNotice]);

  // The cards run beside the list and follow only the filters they do not own. A new filter
  // shows them loading (and not buttons), never the previous filter's figures.
  useEffect(() => {
    let cancelled = false;
    setSummary(null);
    pmoApi
      .getChangeRecordSummary(projectId, summaryFilters)
      .then((s) => {
        if (cancelled) return;
        setSummary(s);
        setSummaryFailed(false);
      })
      .catch(() => !cancelled && setSummaryFailed(true));
    return () => {
      cancelled = true;
    };
  }, [projectId, summaryFilters]);

  const isPressed = (own: Record<string, string>) =>
    CARD_KEYS.every((k) => (filters[k] ?? "") === (own[k] ?? ""));
  // A card sets exactly its own filter and clears the other card's, so the list shows its figure.
  const choose = (own: Record<string, string>) => () =>
    set({
      ...Object.fromEntries(CARD_KEYS.map((k) => [k, null])),
      ...(isPressed(own) ? {} : own),
      offset: null,
      record: null,
    });
  const toggle = (
    key: string,
    value: number | undefined,
    tone: SummaryCard["tone"],
    own: Record<string, string>,
  ): SummaryCard => ({
    key,
    label: tSummary(key),
    value: value ?? 0,
    tone,
    ...(summary === null ? {} : { pressed: isPressed(own), onToggle: choose(own) }),
  });
  // The money cards are figures only: no filter of the list gives their sums.
  const cards: SummaryCard[] = [
    toggle("open", summary?.open, "amber", { open: "1" }),
    toggle("overdue", summary?.overdue, "red", { overdue: "1" }),
    {
      key: "claimed",
      label: tSummary("claimed"),
      value: <Amounts list={summary?.claimed ?? []} />,
      tone: "lapis",
    },
    {
      key: "approved",
      label: tSummary("approved"),
      value: <Amounts list={summary?.approved ?? []} />,
      tone: "green",
    },
  ];

  const listHref = projectHref(projectId, "change-records");
  // The list's own query, without the chosen record: the way back, and what cards build on.
  const listQuery = withQuery(query, { record: null });
  // The chosen record, or (none chosen) the page's first one. A chosen record that is not on
  // this page is said, never replaced by another one.
  const selected = chosen
    ? (page?.items.find((r) => r.id === chosen) ?? null)
    : (page?.items[0] ?? null);
  const hasItems = page !== null && page.items.length > 0;

  return (
    <>
      {/* The list's filters: with a record chosen, narrow screens show the record alone. */}
      <div className={chosen && hasItems ? "hidden lg:block" : ""}>
        {/* Keyed by the address's filters: Back and Forward re-read them into the form. */}
        <ChangeRecordFilters
          key={form.key}
          bpTypes={bpTypes}
          initial={filters}
          onApply={(f) => {
            form.markApplied(JSON.stringify(FILTER_KEYS.map((k) => f[k] || "")));
            set({
              ...Object.fromEntries(FILTER_KEYS.map((k) => [k, f[k] ?? null])),
              offset: null,
              record: null,
            });
          }}
        />
      </div>
      {!summaryFailed && (
        <SummaryStrip
          cards={cards}
          loading={summary === null}
          label={t("summaryLabel")}
          charts={{
            screen: "change-records",
            title: tc("changesOpen"),
            additive: false,
            kind: "bars",
            extra: (
              <BarChart
                title={tc("changesValue")}
                testId="chart-change-value"
                additive={false}
                items={(["claimed", "approved"] as const).flatMap((kind) =>
                  (summary?.[kind] ?? []).map((a) => ({
                    key: `${kind}-${a.currency ?? ""}`,
                    label: a.currency ? `${tSummary(kind)} · ${a.currency}` : tSummary(kind),
                    value: Math.max(0, Number(a.amount) || 0),
                    text: shortMoney(a.amount, a.currency, locale),
                    tone: kind === "approved" ? ("green" as const) : ("lapis" as const),
                  })),
                )}
              />
            ),
          }}
        />
      )}
      {error && <Notice notice={error} />}
      {page === null && !error && (
        <>
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <SkeletonCards />
        </>
      )}
      {page && !hasItems && <EmptyState title={t("empty")} />}
      {hasItems && (
        <MasterDetail
          listLabel={t("title")}
          narrow={chosen ? "detail" : "list"}
          back={
            <Link
              href={`${listHref}${listQuery}`}
              className="text-sm underline-offset-2 hover:underline"
            >
              {t("backToList")}
            </Link>
          }
          list={
            <>
              <ChangeRecordList
                records={page.items}
                selectedId={selected?.id ?? null}
                selectedWide={!chosen}
                hrefFor={(id) => `${listHref}${withQuery(listQuery, { record: id })}`}
              />
              <Pager
                total={page.total}
                offset={offset}
                pageSize={PAGE_SIZE}
                onChange={(o) => set({ offset: o ? String(o) : null, record: null })}
              />
            </>
          }
          detail={
            selected ? (
              <ChangeRecordDetail record={selected} />
            ) : (
              <div data-testid="record-not-on-page">
                <Card className="space-y-2 p-5">
                  <p role="status">{t("notOnPage")}</p>
                  <Link
                    href={`${listHref}${listQuery}`}
                    className="inline-flex min-h-11 items-center text-sm text-on-lapis underline underline-offset-2"
                  >
                    {t("backToList")}
                  </Link>
                </Card>
              </div>
            )
          }
        />
      )}
    </>
  );
}
