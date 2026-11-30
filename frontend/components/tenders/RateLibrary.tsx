"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState, type FormEvent } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { DualDate } from "@/components/pmo/DualDate";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { Field } from "@/components/ui/Field";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch } from "@/components/ui/ListSearch";
import { SkeletonCards } from "@/components/ui/Skeleton";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import {
  filterLibrary,
  LIBRARY_FILTERS,
  LIBRARY_LIMIT,
  LIBRARY_SOURCES,
  summariseLibrary,
  tendersApi,
  useTenderError,
  type LibraryItemView,
  type LibraryUploadView,
} from "@/lib/tenders-api";
import { useListFilters } from "@/lib/useListFilters";

import { BenchmarkSource, SOURCE_TONE, useCanEditTenders, useNumber } from "./parts";

/**
 * The company's rate library: cards by source (a card filters the table), a search, a source
 * filter and the saved views of the screen `rate-library`, all kept in the address. An AI
 * estimate is always labelled "AI estimate — not a market price"; its own reference shows only
 * under "Source detail". An editor uploads a market price list (its import report shows after)
 * and deletes market or AI-estimate entries after a confirm step; history is kept.
 */
export function RateLibrary() {
  const t = useTranslations("tenders.library");
  const tSource = useTranslations("tenders.benchmark");
  const toNotice = useTenderError();
  const number = useNumber();
  const canEdit = useCanEditTenders();
  const { filters, set, clear, active } = useListFilters(LIBRARY_FILTERS);
  const [items, setItems] = useState<LibraryItemView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [version, setVersion] = useState(0);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .listLibrary()
      .then((list) => {
        if (cancelled) return;
        setItems(list);
        setError(null);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [version, toNotice]);

  const remove = async (item: LibraryItemView) => {
    setDeleting(true);
    setDeleteError(null);
    try {
      await tendersApi.deleteLibraryItem(item.id);
      setConfirming(null);
      setVersion((v) => v + 1);
    } catch (err) {
      setDeleteError(toNotice(err));
    } finally {
      setDeleting(false);
    }
  };

  const all = items ?? [];
  const shown = filterLibrary(all, filters);
  // Each card ignores its own filter and follows the search, as on the tenders list.
  const counts = summariseLibrary(filterLibrary(all, filters, "source"));
  const cards: SummaryCard[] = LIBRARY_SOURCES.map((source) => ({
    key: source,
    label: tSource(source),
    value: counts[source],
    tone: SOURCE_TONE[source],
    pressed: filters.source === source,
    onToggle: () => set({ source: filters.source === source ? null : source }),
  }));

  const columns: Column<LibraryItemView>[] = [
    { key: "code", header: t("columns.code"), cell: (r) => r.code ?? "", sortValue: (r) => r.code },
    {
      key: "description",
      header: t("columns.description"),
      cell: (r) => <span dir="auto">{r.description}</span>,
      sortValue: (r) => r.description,
    },
    { key: "unit", header: t("columns.unit"), cell: (r) => <span dir="auto">{r.unit ?? ""}</span> },
    {
      key: "rate",
      header: t("columns.rate"),
      align: "end",
      cellClass: "tabular-nums",
      cell: (r) => `${number(r.rate)} ${r.currency}`,
      sortValue: (r) => Number(r.rate),
    },
    {
      key: "source",
      header: t("columns.source"),
      cell: (r) => <BenchmarkSource source={r.source} pill />,
      sortValue: (r) => LIBRARY_SOURCES.indexOf(r.source),
    },
    {
      key: "asOf",
      header: t("columns.asOf"),
      cell: (r) => <DualDate value={r.as_of} />,
      sortValue: (r) => r.as_of,
    },
    {
      key: "region",
      header: t("columns.region"),
      cell: (r) => <span dir="auto">{r.region ?? ""}</span>,
    },
    {
      key: "detail",
      header: t("columns.detail"),
      cell: (r) => (
        <span dir="auto" className="text-muted" data-testid="source-detail">
          {r.source_ref ?? ""}
        </span>
      ),
    },
  ];
  if (canEdit) {
    columns.push({
      key: "actions",
      header: <span className="sr-only">{t("columns.actions")}</span>,
      cell: (r) =>
        // History comes from awarded tenders and is kept.
        r.source === "history" ? null : confirming === r.id ? (
          <span className="flex flex-wrap items-center gap-2" role="group">
            <span className="text-sm">{t("confirmDelete")}</span>
            <Button kind="dark" disabled={deleting} onClick={() => void remove(r)}>
              {t("confirm")}
            </Button>
            <Button kind="ghost" disabled={deleting} onClick={() => setConfirming(null)}>
              {t("cancel")}
            </Button>
          </span>
        ) : (
          <Button
            kind="ghost"
            aria-label={t("deleteLabel", { name: r.code ?? r.description })}
            onClick={() => {
              setDeleteError(null);
              setConfirming(r.id);
            }}
          >
            {t("delete")}
          </Button>
        ),
    });
  }

  return (
    <div className="space-y-4">
      {canEdit && <MarketUpload onUploaded={() => setVersion((v) => v + 1)} />}
      {error && <Notice notice={error} />}
      {items === null && !error && (
        <>
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <SkeletonCards />
        </>
      )}
      {items !== null && (
        <>
          <SummaryStrip cards={cards} label={t("summaryLabel")} />
          <FilterBar
            active={active}
            onClear={clear}
            views={{ screen: "rate-library", keys: [...Object.keys(LIBRARY_FILTERS), "sort"] }}
          >
            <ListSearch
              label={t("find")}
              value={filters.q ?? ""}
              onChange={(q) => set({ q: q || null })}
            />
            <Field
              as="select"
              label={t("sourceFilter")}
              value={filters.source ?? ""}
              onChange={(e) => set({ source: e.target.value || null })}
              wrapperClassName="min-w-56"
            >
              <option value="">{t("allSources")}</option>
              {LIBRARY_SOURCES.map((s) => (
                <option key={s} value={s}>
                  {tSource(s)}
                </option>
              ))}
            </Field>
          </FilterBar>
          {deleteError && <Notice notice={deleteError} />}
          {all.length >= LIBRARY_LIMIT && (
            <p className="text-sm text-muted">{t("limited", { n: number(LIBRARY_LIMIT) })}</p>
          )}
          {all.length === 0 ? (
            <EmptyState title={t("empty")} body={t("emptyBody")} />
          ) : shown.length === 0 ? (
            <p className="text-muted">{t("noMatches")}</p>
          ) : (
            <Card className="overflow-hidden">
              <DataTable
                caption={t("caption")}
                columns={columns}
                rows={shown}
                rowKey={(r) => r.id}
              />
            </Card>
          )}
        </>
      )}
    </div>
  );
}

/** An editor's market price list upload, with the import report after. */
function MarketUpload({ onUploaded }: { onUploaded: () => void }) {
  const t = useTranslations("tenders.library");
  const toNotice = useTenderError();
  const [file, setFile] = useState<File | null>(null);
  const [inputKey, setInputKey] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [report, setReport] = useState<LibraryUploadView | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      setReport(await tendersApi.uploadMarketRates(file));
      setFile(null);
      setInputKey((k) => k + 1);
      onUploaded();
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Card as="section" className="space-y-3 p-5" aria-labelledby="library-upload-heading">
        <h2 id="library-upload-heading" className="font-display text-lg font-semibold">
          {t("uploadHeading")}
        </h2>
        <p className="max-w-prose text-sm text-muted">{t("uploadIntro")}</p>
        <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
          <Field
            key={inputKey}
            label={t("file")}
            type="file"
            accept=".xlsx,.csv"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            wrapperClassName="min-w-64"
          />
          <Button kind="brass" type="submit" disabled={busy || !file}>
            {busy ? t("uploading") : t("upload")}
          </Button>
        </form>
        {error && <Notice notice={error} />}
      </Card>
      {report && <UploadReport report={report} />}
    </>
  );
}

function UploadReport({ report }: { report: LibraryUploadView }) {
  const t = useTranslations("tenders.library");
  const number = useNumber();
  return (
    <Card
      as="section"
      className="space-y-2 p-5"
      aria-labelledby="library-report-heading"
      data-testid="library-report"
    >
      <h2 id="library-report-heading" className="font-display text-lg font-semibold">
        {t("reportHeading")}
      </h2>
      <ul className="space-y-1 text-sm">
        <li>{t("imported", { count: report.imported, n: number(report.imported) })}</li>
        <li className={report.skipped > 0 ? "text-on-amber" : ""}>
          {t("skipped", { count: report.skipped, n: number(report.skipped) })}
        </li>
        {report.header_row !== null && <li>{t("headerRow", { n: number(report.header_row) })}</li>}
      </ul>
      {report.warnings.length > 0 && (
        <div className="space-y-1">
          <h3 className="text-sm font-semibold">{t("warnings")}</h3>
          <ul className="list-disc space-y-1 ps-5 text-sm text-muted">
            {report.warnings.map((w, i) => (
              <li key={i} dir="auto">
                {w}
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}
