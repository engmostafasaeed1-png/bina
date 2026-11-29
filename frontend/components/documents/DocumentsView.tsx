"use client";

import { useTranslations } from "next-intl";
import { Suspense, useCallback, useEffect, useState } from "react";

import { DocumentDetail } from "@/components/documents/DocumentDetail";
import { DocumentList, useKindText } from "@/components/documents/DocumentList";
import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import { UploadButton } from "@/components/documents/UploadButton";
import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { useCoreAccess } from "@/components/licence/useAccess";
import { DateRange } from "@/components/ui/DateRange";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch, matchesSearch } from "@/components/ui/ListSearch";
import { MasterDetail } from "@/components/ui/MasterDetail";
import { NOTICE } from "@/components/ui/notice";
import { PageHeader } from "@/components/ui/PageHeader";
import { SkeletonCards } from "@/components/ui/Skeleton";
import { BarChart, MonthColumns, monthBuckets, useMonthName } from "@/components/ui/Charts";
import { StackedBars } from "@/components/ui/ChartsMore";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import { Link } from "@/i18n/navigation";
import { api, type DocumentKind, type DocumentView } from "@/lib/api";
import {
  DOCUMENT_FILTERS,
  DOCUMENT_KINDS,
  filterDocuments,
  summariseDocuments,
} from "@/lib/summaries/documents";
import { useListFilters } from "@/lib/useListFilters";
import { withQuery } from "@/lib/useQueryState";

/**
 * The documents beside the chosen one (`selectedId`, from the document's address), or beside the
 * first one on the list's address (wide screens only: narrow ones show the list alone). The
 * filters and search are in the query (`?kind=`, `?text=`, `?from=`, `?to=`, `?q=`), which the
 * cards and the way back carry, so choosing a document keeps them. The boundary lets the page render statically without the query.
 */
export function DocumentsView(props: { selectedId?: string }) {
  return (
    <Suspense fallback={<SkeletonCards />}>
      <Documents {...props} />
    </Suspense>
  );
}

function Documents({ selectedId }: { selectedId?: string }) {
  const t = useTranslations("documents");
  const toNotice = useErrorNotice();
  const { upload } = useCoreAccess();
  const [documents, setDocuments] = useState<DocumentView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const { filters, set } = useListFilters(DOCUMENT_FILTERS);
  const search = filters.q ?? "";
  const query = withQuery("", filters);
  const tSummary = useTranslations("summary.documents");
  const tc = useTranslations("charts.titles");
  const monthName = useMonthName();
  const kindText = useKindText();

  const load = useCallback(async () => {
    try {
      setDocuments(await api.listDocuments());
      setError(null);
    } catch (err) {
      setError(toNotice(err));
    }
  }, [toNotice]);

  useEffect(() => {
    void load();
  }, [load]);

  const matchesQ = (d: DocumentView) =>
    matchesSearch(search, d.title, kindText(d.kind), d.has_text_layer ? null : t("scanned"));
  const shown = documents ? filterDocuments(documents, filters, matchesQ) : null;
  const narrowed = Object.keys(filters).length > 0;

  // Each card ignores its own filter and follows the others, so its figure is the number of
  // rows the list shows once it is chosen.
  const noKind = summariseDocuments(filterDocuments(documents ?? [], filters, matchesQ, "kind"));
  const noText = summariseDocuments(filterDocuments(documents ?? [], filters, matchesQ, "text"));
  const toggle = (key: "kind" | "text", value: string) => () =>
    set({ [key]: filters[key] === value ? null : value });
  const kindCard = (kind: DocumentKind): SummaryCard => ({
    key: kind,
    label: tSummary(kind),
    value: noKind.byKind[kind],
    tone: "lapis",
    pressed: filters.kind === kind,
    onToggle: toggle("kind", kind),
  });
  const cards: SummaryCard[] = [
    {
      key: "total",
      label: tSummary("total"),
      value: shown?.length ?? 0,
      tone: "grey",
    },
    ...DOCUMENT_KINDS.map(kindCard),
    {
      key: "noText",
      label: tSummary("noText"),
      value: noText.noText,
      tone: "amber",
      pressed: filters.text === "none",
      onToggle: toggle("text", "none"),
    },
  ];

  const detailId = selectedId ?? shown?.[0]?.id ?? null;
  const emptyList = documents !== null && documents.length === 0 && !selectedId;

  return (
    <section>
      <PageHeader
        title={t("title")}
        guide={{ screen: "documents" }}
        actions={upload ? <UploadButton onUploaded={() => void load()} /> : undefined}
      />
      {error && (
        <p role="alert" dir="auto" className={`mb-4 ${NOTICE.error}`}>
          {error.text}
          {error.signInAgain && <SignInAgainButton />}
        </p>
      )}
      {!error && (
        <div className="mb-4 space-y-3">
          <SummaryStrip
            cards={cards}
            loading={documents === null}
            label={t("summaryLabel")}
            charts={{
              screen: "documents",
              title: tc("documentsByKind"),
              centre: tSummary("total"),
              exclude: ["total", "noText"],
              extra: (
                <>
                  <MonthColumns
                    title={tc("documentsPerMonth")}
                    dates={(shown ?? []).map((d) => d.uploaded_at)}
                  />
                  <StackedBars
                    title={tc("documentsMonthByKind")}
                    testId="chart-documents-months"
                    series={DOCUMENT_KINDS.map((kind, i) => ({
                      key: kind,
                      label: kindText(kind),
                      tone: (["lapis", "green", "amber", "grey", "red"] as const)[i % 5],
                    }))}
                    rows={monthBuckets([], 6).map((m) => ({
                      key: m.key,
                      label: monthName(m.key),
                      values: DOCUMENT_KINDS.map(
                        (kind) =>
                          (shown ?? []).filter(
                            (d) => d.kind === kind && d.uploaded_at.slice(0, 7) === m.key,
                          ).length,
                      ),
                    }))}
                  />
                  <BarChart
                    title={tc("sizeByKind")}
                    testId="chart-documents-size"
                    format={(bytes) => `${(bytes / 1_048_576).toFixed(1)} MB`}
                    items={DOCUMENT_KINDS.map((kind, i) => ({
                      key: kind,
                      label: kindText(kind),
                      value: (shown ?? [])
                        .filter((d) => d.kind === kind)
                        .reduce((n, d) => n + d.size_bytes, 0),
                      tone: (["lapis", "green", "amber", "grey", "red"] as const)[i % 5],
                    }))}
                  />
                </>
              ),
            }}
          />
          <FilterBar
            active={narrowed}
            onClear={() => set({ kind: null, text: null, from: null, to: null, q: null })}
            views={{ screen: "documents", keys: Object.keys(DOCUMENT_FILTERS) }}
          >
            <DateRange
              label={t("dateRange")}
              from={filters.from}
              to={filters.to}
              onChange={(range) => set(range)}
            />
          </FilterBar>
        </div>
      )}
      {emptyList && <DocumentList documents={[]} />}
      {/* A failed reload keeps the list last loaded, under the notice. */}
      {!emptyList && (selectedId || documents !== null || !error) && (
        <MasterDetail
          listLabel={t("title")}
          narrow={selectedId ? "detail" : "list"}
          back={
            <Link
              href={`/documents${query}`}
              className="text-sm underline-offset-2 hover:underline"
            >
              {t("back")}
            </Link>
          }
          list={
            <>
              <ListSearch
                label={t("find")}
                value={search}
                onChange={(q) => set({ q: q || null })}
              />
              {documents === null ? (
                !error && (
                  <>
                    <p role="status" className="sr-only">
                      {t("loading")}
                    </p>
                    <SkeletonCards />
                  </>
                )
              ) : (
                <DocumentList
                  documents={shown ?? []}
                  filtered={narrowed}
                  selectedId={detailId}
                  selectedWide={!selectedId}
                  query={query}
                />
              )}
            </>
          }
          detail={detailId ? <DocumentDetail key={detailId} id={detailId} /> : null}
        />
      )}
    </section>
  );
}
