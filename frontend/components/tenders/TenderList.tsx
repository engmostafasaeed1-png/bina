"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { DualDate } from "@/components/pmo/DualDate";
import { Notice } from "@/components/pmo/ui";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch } from "@/components/ui/ListSearch";
import { SkeletonCards } from "@/components/ui/Skeleton";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import { useRouter } from "@/i18n/navigation";
import { projectHref } from "@/lib/nav";
import {
  filterTenders,
  summariseTenders,
  TENDER_FILTERS,
  TENDER_STATUSES,
  tendersApi,
  useTenderError,
  type TenderSummary,
} from "@/lib/tenders-api";
import { useListFilters } from "@/lib/useListFilters";

import { NewTenderForm } from "./NewTenderForm";
import { STATUS_TONE, StatusPill, useCanEditTenders, useNumber } from "./parts";

/** The address of one tender's page, on `tab` when given. */
export function tenderHref(projectId: string, tenderId: string, tab?: string | null): string {
  const base = `${projectHref(projectId, "tenders")}/${encodeURIComponent(tenderId)}`;
  return tab ? `${base}?tab=${encodeURIComponent(tab)}` : base;
}

/**
 * No tender yet: what the module is for first (checking the package before it is issued, and
 * bills of quantities in Arabic and English), then how to start.
 */
function EmptyTenders() {
  const t = useTranslations("tenders.list");
  const points = [
    { title: t("pitch.check"), body: t("pitch.checkBody") },
    { title: t("pitch.bilingual"), body: t("pitch.bilingualBody") },
  ];
  return (
    <Card className="space-y-5 px-6 py-10" data-testid="tenders-empty">
      <h2 className="text-center font-display text-lg font-semibold">{t("empty")}</h2>
      <ul className="mx-auto grid max-w-3xl gap-3 sm:grid-cols-2">
        {points.map((p) => (
          <li key={p.title} className="rounded-ctl border border-line bg-surface-2 p-4">
            <h3 className="font-semibold text-text">{p.title}</h3>
            <p className="mt-1 text-sm text-muted">{p.body}</p>
          </li>
        ))}
      </ul>
      <p className="mx-auto max-w-prose text-center text-muted">{t("emptyBody")}</p>
    </Card>
  );
}

/**
 * The project's tenders under status cards (a card filters the table), a search and the saved
 * views of the screen `tenders`, all kept in the address. `openTab` is the tab a row opens the
 * tender on (the launchpad's "Findings to review" sends `?tab=findings`). An editor also gets
 * the "New tender" form; a created tender opens at once.
 */
export function TenderList({ projectId, openTab }: { projectId: string; openTab: string | null }) {
  const t = useTranslations("tenders.list");
  const tStatus = useTranslations("tenders.status");
  const toNotice = useTenderError();
  const router = useRouter();
  const number = useNumber();
  const canEdit = useCanEditTenders();
  const { filters, set, clear, active } = useListFilters(TENDER_FILTERS);
  const [tenders, setTenders] = useState<TenderSummary[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .listTenders(projectId)
      .then((list) => {
        if (cancelled) return;
        setTenders(list);
        setError(null);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [projectId, toNotice]);

  const all = tenders ?? [];
  const shown = filterTenders(all, filters);
  // Each card ignores its own filter and follows the search, so its figure is what the table
  // shows once it is chosen.
  const counts = summariseTenders(filterTenders(all, filters, "status"));
  const cards: SummaryCard[] = TENDER_STATUSES.map((status) => ({
    key: status,
    label: tStatus(status),
    value: counts[status],
    tone: STATUS_TONE[status],
    pressed: filters.status === status,
    onToggle: () => set({ status: filters.status === status ? null : status }),
  }));

  const columns: Column<TenderSummary>[] = [
    {
      key: "title",
      header: t("columns.title"),
      cell: (r) => <span dir="auto">{r.title}</span>,
      sortValue: (r) => r.title,
    },
    {
      key: "status",
      header: t("columns.status"),
      cell: (r) => <StatusPill status={r.status} />,
      sortValue: (r) => TENDER_STATUSES.indexOf(r.status),
    },
    {
      key: "bidders",
      header: t("columns.bidders"),
      align: "end",
      cellClass: "tabular-nums",
      cell: (r) => number(r.bidder_count),
      sortValue: (r) => r.bidder_count,
    },
    {
      key: "items",
      header: t("columns.items"),
      align: "end",
      cellClass: "tabular-nums",
      cell: (r) => number(r.item_count),
      sortValue: (r) => r.item_count,
    },
    { key: "currency", header: t("columns.currency"), cell: (r) => r.currency },
    {
      key: "created",
      header: t("columns.created"),
      cell: (r) => <DualDate value={r.created_at} timestamp />,
      sortValue: (r) => r.created_at,
    },
  ];

  return (
    <div className="space-y-4">
      {error && <Notice notice={error} />}
      {tenders === null && !error && (
        <>
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <SkeletonCards />
        </>
      )}
      {tenders !== null && (
        <>
          <SummaryStrip
            cards={cards}
            label={t("summaryLabel")}
            charts={{ screen: "tenders", title: t("byStatus") }}
          />
          <FilterBar
            active={active}
            onClear={clear}
            views={{ screen: "tenders", keys: [...Object.keys(TENDER_FILTERS), "sort"] }}
          >
            <ListSearch
              label={t("find")}
              value={filters.q ?? ""}
              onChange={(q) => set({ q: q || null })}
            />
          </FilterBar>
          {all.length === 0 ? (
            <EmptyTenders />
          ) : shown.length === 0 ? (
            <p className="text-muted">{t("noMatches")}</p>
          ) : (
            <Card className="overflow-hidden">
              <DataTable
                caption={t("caption")}
                columns={columns}
                rows={shown}
                rowKey={(r) => r.id}
                rowHref={(r) => tenderHref(projectId, r.id, openTab)}
              />
            </Card>
          )}
        </>
      )}
      {canEdit && (
        <NewTenderForm
          projectId={projectId}
          onCreated={(created) => router.push(tenderHref(projectId, created.id))}
        />
      )}
    </div>
  );
}
