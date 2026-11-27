"use client";

import { useTranslations } from "next-intl";
import { Suspense, use, useEffect, useMemo, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ChangeRecordDetail } from "@/components/pmo/ChangeRecordDetail";
import { ChangeRecordFilters, ChangeRecordList } from "@/components/pmo/ChangeRecordList";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { Notice, Pager } from "@/components/pmo/ui";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { MasterDetail } from "@/components/ui/MasterDetail";
import { SkeletonCards } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import {
  PAGE_SIZE,
  pmoApi,
  type ChangeRecordFilters as Filters,
  type ChangeRecordView,
  type Page,
} from "@/lib/pmo-api";
import { useFormKey } from "@/lib/useFormKey";
import { useQueryState, withQuery } from "@/lib/useQueryState";

const FILTER_KEYS = ["bp_type", "category", "status", "q"] as const;
const KEYS = [...FILTER_KEYS, "offset", "record"] as const;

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
  const toNotice = usePmoErrorNotice();
  const { values, set, query } = useQueryState(KEYS);
  const chosen = values.record ?? null;
  const [page, setPage] = useState<Page<ChangeRecordView> | null>(null);
  const [bpTypes, setBpTypes] = useState<string[]>([]);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const filterText = JSON.stringify(FILTER_KEYS.map((k) => values[k] ?? ""));
  // The form is drawn again from the address on Back and Forward, not after its own Apply.
  const form = useFormKey(filterText);
  const filters = useMemo<Filters>(() => {
    const list = JSON.parse(filterText) as string[];
    return Object.fromEntries(
      FILTER_KEYS.flatMap((k, i) => (list[i] ? [[k, list[i]]] : [])),
    ) as Filters;
  }, [filterText]);
  const offset = Number(values.offset ?? 0) || 0;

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
