"use client";

import { useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
import { Suspense, use, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ChangeRecordDetail } from "@/components/pmo/ChangeRecordDetail";
import { ChangeRecordFilters, ChangeRecordList } from "@/components/pmo/ChangeRecordList";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { Notice, Pager } from "@/components/pmo/ui";
import { EmptyState } from "@/components/ui/EmptyState";
import { ListSearch } from "@/components/ui/ListSearch";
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

/**
 * The project's Unifier change records, filtered and a page at a time, newest first, beside the
 * chosen record's fields (`?record=<id>`; the first record's on wide screens when none is chosen).
 * The boundary lets the page render statically without the query.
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
  const chosen = useSearchParams()?.get("record") || null;
  const [filters, setFilters] = useState<Filters>({});
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<Page<ChangeRecordView> | null>(null);
  const [bpTypes, setBpTypes] = useState<string[]>([]);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [search, setSearch] = useState("");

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
  // The chosen record, else (not on this page, or none chosen) the page's first one.
  const selected = page?.items.find((r) => r.id === chosen) ?? page?.items[0] ?? null;

  return (
    <>
      {/* The list's filters: with a record chosen, narrow screens show the record alone. */}
      <div className={chosen ? "hidden lg:block" : ""}>
        <ChangeRecordFilters
          bpTypes={bpTypes}
          onApply={(f) => {
            setFilters(f);
            setOffset(0);
          }}
        />
      </div>
      {error && <Notice notice={error} />}
      {page === null && !error && <SkeletonCards />}
      {page && page.items.length === 0 && <EmptyState title={t("empty")} />}
      {page && page.items.length > 0 && (
        <MasterDetail
          listLabel={t("title")}
          narrow={chosen ? "detail" : "list"}
          back={
            <Link href={listHref} className="text-sm underline-offset-2 hover:underline">
              {t("backToList")}
            </Link>
          }
          list={
            <>
              <ListSearch label={t("find")} value={search} onChange={setSearch} />
              <ChangeRecordList
                records={page.items}
                selectedId={selected?.id ?? null}
                selectedWide={!chosen}
                search={search}
                hrefFor={(id) => `${listHref}?record=${encodeURIComponent(id)}`}
              />
              <Pager total={page.total} offset={offset} pageSize={PAGE_SIZE} onChange={setOffset} />
            </>
          }
          detail={selected && <ChangeRecordDetail record={selected} />}
        />
      )}
    </>
  );
}
