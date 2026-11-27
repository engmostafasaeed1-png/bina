"use client";

import { useTranslations } from "next-intl";
import { use, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { ChangeRecordFilters, ChangeRecordList } from "@/components/pmo/ChangeRecordList";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { Notice, Pager } from "@/components/pmo/ui";
import {
  PAGE_SIZE,
  pmoApi,
  type ChangeRecordFilters as Filters,
  type ChangeRecordView,
  type Page,
} from "@/lib/pmo-api";

/** The project's Unifier change records, filtered and a page at a time, newest first. */
export default function PmoChangeRecordsPage({ params }: { params: Promise<{ id: string }> }) {
  const { id: projectId } = use(params);
  const t = useTranslations("pmo.changes");
  const toNotice = usePmoErrorNotice();
  const [filters, setFilters] = useState<Filters>({});
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<Page<ChangeRecordView> | null>(null);
  const [bpTypes, setBpTypes] = useState<string[]>([]);
  const [error, setError] = useState<ErrorNotice | null>(null);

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

  return (
    <section className="space-y-3">
      <ToolHeader tool="change-records" />
      <h2 className="font-display text-lg font-medium">{t("title")}</h2>
      <ChangeRecordFilters
        bpTypes={bpTypes}
        onApply={(f) => {
          setFilters(f);
          setOffset(0);
        }}
      />
      {error && <Notice notice={error} />}
      {page === null && !error && <p className="text-muted">{t("loading")}</p>}
      {page && (
        <>
          <ChangeRecordList records={page.items} />
          <Pager total={page.total} offset={offset} pageSize={PAGE_SIZE} onChange={setOffset} />
        </>
      )}
    </section>
  );
}
