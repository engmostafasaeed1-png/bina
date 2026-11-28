"use client";

import { useTranslations } from "next-intl";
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
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import {
  CHANGE_RECORD_OPEN,
  PAGE_SIZE,
  pmoApi,
  type ChangeRecordFilters as Filters,
  type ChangeRecordSummary,
  type ChangeRecordView,
  type CurrencyAmount,
  type Page,
} from "@/lib/pmo-api";
import { useFormKey } from "@/lib/useFormKey";
import { isDate } from "@/lib/useListFilters";
import { useQueryState, withQuery } from "@/lib/useQueryState";

const FILTER_KEYS = [
  "bp_type",
  "category",
  "status",
  "q",
  "overdue",
  "created_from",
  "created_to",
] as const;
type FilterKey = (typeof FILTER_KEYS)[number];
const KEYS = [...FILTER_KEYS, "offset", "record"] as const;
/** What the cards' figures follow: the other filters are the cards' own. */
const SUMMARY_KEYS = ["bp_type", "category", "q", "created_from", "created_to"] as const;
/** The cards' filters: a card sets its own and clears the other's. */
const CARD_KEYS = ["status", "overdue"] as const;

/**
 * The address's filters as the list takes them: a flag other than "1", a malformed date and a
 * range that ends before it starts are ignored as if absent.
 */
function cleaned(values: Partial<Record<FilterKey, string>>): string[] {
  const v = (k: FilterKey) => values[k] ?? "";
  const range = isDate(v("created_from")) && isDate(v("created_to")) && v("created_from") > v("created_to");
  const date = (k: FilterKey) => (isDate(v(k)) && !range ? v(k) : "");
  return FILTER_KEYS.map((k) =>
    k === "overdue" ? (v(k) === "1" ? "1" : "") : k.startsWith("created_") ? date(k) : v(k),
  );
}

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
  const toNotice = usePmoErrorNotice();
  const { values, set, query } = useQueryState(KEYS);
  const chosen = values.record ?? null;
  const [page, setPage] = useState<Page<ChangeRecordView> | null>(null);
  const [summary, setSummary] = useState<ChangeRecordSummary | null>(null);
  const [summaryFailed, setSummaryFailed] = useState(false);
  const [bpTypes, setBpTypes] = useState<string[]>([]);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const filterText = JSON.stringify(cleaned(values));
  // The form is drawn again from the address on Back and Forward, not after its own Apply.
  const form = useFormKey(filterText);
  const filters = useMemo<Filters>(() => {
    const list = JSON.parse(filterText) as string[];
    return Object.fromEntries(
      FILTER_KEYS.flatMap((k, i) => (list[i] ? [[k, list[i]]] : [])),
    ) as Filters;
  }, [filterText]);
  const offset = Number(values.offset ?? 0) || 0;
  const summaryFilters = useMemo<Filters>(
    () => Object.fromEntries(SUMMARY_KEYS.flatMap((k) => (filters[k] ? [[k, filters[k]]] : []))),
    [filters],
  );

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

  // The cards run beside the list and follow only the filters they do not own.
  useEffect(() => {
    let cancelled = false;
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
    pressed: isPressed(own),
    onToggle: choose(own),
  });
  // The money cards are figures only: no filter of the list gives their sums.
  const cards: SummaryCard[] = [
    toggle("open", summary?.open, "amber", { status: CHANGE_RECORD_OPEN }),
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
        <SummaryStrip cards={cards} loading={summary === null} label={t("summaryLabel")} />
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
