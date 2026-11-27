"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { EmptyState } from "@/components/ui/EmptyState";
import { ListSearch } from "@/components/ui/ListSearch";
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

import { MailDetail } from "./MailDetail";
import { MailFilters } from "./MailFilters";
import { MailList } from "./MailList";
import { usePmoErrorNotice } from "./reasonText";
import { ToolHeader } from "./ToolHeader";
import { Notice, Pager } from "./ui";

/**
 * The project's Aconex mail register, filtered and a page at a time, newest first, beside the
 * chosen mail (`selectedId`, from the mail's address), or beside the page's first mail on the
 * list's address (wide screens only: narrow ones show the list alone).
 */
export function CorrespondenceView({
  projectId,
  selectedId,
}: {
  projectId: string;
  selectedId?: string;
}) {
  const t = useTranslations("pmo.mail");
  const toNotice = usePmoErrorNotice();
  const [filters, setFilters] = useState<Filters>({});
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<Page<MailView> | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [search, setSearch] = useState("");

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
    <section className="space-y-3">
      <ToolHeader tool="correspondence" />
      {/* The list's filters: on a mail's address, narrow screens show the mail alone. */}
      <div className={selectedId ? "hidden lg:block" : ""}>
        <MailFilters
          onApply={(f) => {
            setFilters(f);
            setOffset(0);
          }}
        />
      </div>
      {error && <Notice notice={error} />}
      {emptyList && <EmptyState title={t("empty")} />}
      {!emptyList && (selectedId || !error) && (
        <MasterDetail
          listLabel={t("title")}
          narrow={selectedId ? "detail" : "list"}
          back={
            <Link href={listHref} className="text-sm underline-offset-2 hover:underline">
              {t("detail.back")}
            </Link>
          }
          list={
            <>
              <ListSearch label={t("find")} value={search} onChange={setSearch} />
              {page === null ? (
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
                    search={search}
                    hrefFor={(id) => `${listHref}/${encodeURIComponent(id)}`}
                  />
                  <Pager
                    total={page.total}
                    offset={offset}
                    pageSize={PAGE_SIZE}
                    onChange={setOffset}
                  />
                </>
              )}
            </>
          }
          detail={
            detailId ? <MailDetail key={detailId} projectId={projectId} mailId={detailId} /> : null
          }
        />
      )}
    </section>
  );
}
