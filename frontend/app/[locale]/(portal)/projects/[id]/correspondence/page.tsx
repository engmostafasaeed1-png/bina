"use client";

import { useTranslations } from "next-intl";
import { use, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { ToolHeader } from "@/components/pmo/ToolHeader";
import { MailFilters } from "@/components/pmo/MailFilters";
import { MailList } from "@/components/pmo/MailList";
import { usePmoErrorNotice } from "@/components/pmo/reasonText";
import { Notice, Pager } from "@/components/pmo/ui";
import {
  PAGE_SIZE,
  pmoApi,
  todayIso,
  type MailFilters as Filters,
  type MailView,
  type Page,
} from "@/lib/pmo-api";

/** The project's Aconex mail register, filtered and a page at a time, newest first. */
export default function PmoCorrespondencePage({ params }: { params: Promise<{ id: string }> }) {
  const { id: projectId } = use(params);
  const t = useTranslations("pmo.mail");
  const toNotice = usePmoErrorNotice();
  const [filters, setFilters] = useState<Filters>({});
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<Page<MailView> | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    pmoApi
      .listMail(projectId, filters, offset)
      .then((p) => {
        if (cancelled) return;
        setPage(p);
        setError(null);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [projectId, filters, offset, toNotice]);

  return (
    <section className="space-y-3">
      <ToolHeader tool="correspondence" />
      <h2 className="font-display text-lg font-medium">{t("title")}</h2>
      <MailFilters
        onApply={(f) => {
          setFilters(f);
          setOffset(0);
        }}
      />
      {error && <Notice notice={error} />}
      {page === null && !error && <p className="text-muted">{t("loading")}</p>}
      {page && (
        <>
          <MailList projectId={projectId} mails={page.items} today={todayIso()} />
          <Pager total={page.total} offset={offset} pageSize={PAGE_SIZE} onChange={setOffset} />
        </>
      )}
    </section>
  );
}
