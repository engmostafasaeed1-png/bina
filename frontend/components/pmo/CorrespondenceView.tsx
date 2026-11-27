"use client";

import { useTranslations } from "next-intl";
import { Suspense, useEffect, useMemo, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { EmptyState } from "@/components/ui/EmptyState";
import { MasterDetail } from "@/components/ui/MasterDetail";
import { SkeletonCards } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import {
  PAGE_SIZE,
  pmoApi,
  todayIso,
  type MailFilters as Filters,
  type MailView,
  type Page,
} from "@/lib/pmo-api";
import { useFormKey } from "@/lib/useFormKey";
import { useQueryState } from "@/lib/useQueryState";

import { MailDetail } from "./MailDetail";
import { MailFilters } from "./MailFilters";
import { MailList } from "./MailList";
import { usePmoErrorNotice } from "./reasonText";
import { ToolHeader } from "./ToolHeader";
import { Notice, Pager } from "./ui";

const FILTER_KEYS = ["category", "direction", "from_org", "sent_from", "sent_to", "q"] as const;
const KEYS = [...FILTER_KEYS, "offset"] as const;

type Props = { projectId: string; selectedId?: string };

/**
 * The project's Aconex mail register, filtered and a page at a time, newest first, beside the
 * chosen mail (`selectedId`, from the mail's address), or beside the page's first mail on the
 * list's address (wide screens only: narrow ones show the list alone). The filters, the search
 * and the page live in the address's query, which every card and the way back carry, so
 * choosing a mail keeps the list as it was.
 */
export function CorrespondenceView(props: Props) {
  return (
    <section className="space-y-3">
      <ToolHeader tool="correspondence" />
      <Suspense fallback={<SkeletonCards />}>
        <Correspondence {...props} />
      </Suspense>
    </section>
  );
}

function Correspondence({ projectId, selectedId }: Props) {
  const t = useTranslations("pmo.mail");
  const toNotice = usePmoErrorNotice();
  const { values, set, query } = useQueryState(KEYS);
  const [page, setPage] = useState<Page<MailView> | null>(null);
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

  const listHref = projectHref(projectId, "correspondence");
  const detailId = selectedId ?? page?.items[0]?.id ?? null;
  const emptyList = page !== null && page.items.length === 0 && !selectedId;

  return (
    <>
      {/* The list's filters: on a mail's address, narrow screens show the mail alone. */}
      <div className={selectedId && !emptyList ? "hidden lg:block" : ""}>
        {/* Keyed by the address's filters: Back and Forward re-read them into the form. */}
        <MailFilters
          key={form.key}
          initial={filters}
          onApply={(f) => {
            form.markApplied(JSON.stringify(FILTER_KEYS.map((k) => f[k] || "")));
            set({ ...Object.fromEntries(FILTER_KEYS.map((k) => [k, f[k] ?? null])), offset: null });
          }}
        />
      </div>
      {error && <Notice notice={error} />}
      {emptyList && <EmptyState title={t("empty")} />}
      {/* A failed reload keeps the list last loaded, under the notice. */}
      {!emptyList && (selectedId || page !== null || !error) && (
        <MasterDetail
          listLabel={t("title")}
          narrow={selectedId ? "detail" : "list"}
          back={
            <Link
              href={`${listHref}${query}`}
              className="text-sm underline-offset-2 hover:underline"
            >
              {t("detail.back")}
            </Link>
          }
          list={
            page === null ? (
              !error && (
                <>
                  <p role="status" className="sr-only">
                    {t("loading")}
                  </p>
                  <SkeletonCards />
                </>
              )
            ) : (
              <>
                <MailList
                  mails={page.items}
                  today={todayIso()}
                  selectedId={detailId}
                  selectedWide={!selectedId}
                  hrefFor={(id) => `${listHref}/${encodeURIComponent(id)}${query}`}
                />
                <Pager
                  total={page.total}
                  offset={offset}
                  pageSize={PAGE_SIZE}
                  onChange={(o) => set({ offset: o ? String(o) : null })}
                />
              </>
            )
          }
          detail={
            detailId ? <MailDetail key={detailId} projectId={projectId} mailId={detailId} /> : null
          }
        />
      )}
    </>
  );
}
