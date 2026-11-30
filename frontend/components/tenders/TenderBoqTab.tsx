"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState, type FormEvent } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Field } from "@/components/ui/Field";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  tendersApi,
  useTenderError,
  type BoqImportView,
  type BoqItemView,
  type TenderView,
} from "@/lib/tenders-api";

import { useNumber } from "./parts";

/**
 * The tender's BOQ: an editor imports it (again, replacing every item, until a bid is in), the
 * import's report (items, sections, skipped rows, warnings) shows after, and the items under.
 */
export function TenderBoqTab({
  tender,
  canEdit,
  onReload,
}: {
  tender: TenderView;
  canEdit: boolean;
  /** Read the tender again (its item count changed). */
  onReload: () => void;
}) {
  const t = useTranslations("tenders.boq");
  const toNotice = useTenderError();
  const number = useNumber();
  const [items, setItems] = useState<BoqItemView[] | null>(null);
  const [report, setReport] = useState<BoqImportView | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [inputKey, setInputKey] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [loadError, setLoadError] = useState<ErrorNotice | null>(null);
  const [version, setVersion] = useState(0);
  const locked = tender.bidders.some((b) => b.bid !== null);

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .getBoq(tender.id)
      .then((list) => {
        if (cancelled) return;
        setItems(list);
        setLoadError(null);
      })
      .catch((err) => !cancelled && setLoadError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [tender.id, version, toNotice]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      setReport(await tendersApi.importBoq(tender.id, file));
      setFile(null);
      setInputKey((k) => k + 1);
      setVersion((v) => v + 1);
      onReload();
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  };

  const columns: Column<BoqItemView>[] = [
    {
      key: "seq",
      header: t("columns.seq"),
      cellClass: "tabular-nums",
      cell: (r) => number(r.seq),
      sortValue: (r) => r.seq,
    },
    { key: "ref", header: t("columns.ref"), cell: (r) => r.ref ?? "", sortValue: (r) => r.ref },
    {
      key: "section",
      header: t("columns.section"),
      cell: (r) => <span dir="auto">{r.section ?? ""}</span>,
      sortValue: (r) => r.section,
    },
    {
      key: "description",
      header: t("columns.description"),
      cell: (r) => <span dir="auto">{r.description}</span>,
      sortValue: (r) => r.description,
    },
    { key: "unit", header: t("columns.unit"), cell: (r) => r.unit ?? "" },
    {
      key: "quantity",
      header: t("columns.quantity"),
      align: "end",
      cellClass: "tabular-nums",
      cell: (r) => number(r.quantity),
      sortValue: (r) => (r.quantity === null ? null : Number(r.quantity)),
    },
  ];

  return (
    <div className="space-y-4">
      {canEdit && (
        <Card as="section" className="space-y-3 p-5" aria-labelledby="boq-import-heading">
          <h2 id="boq-import-heading" className="font-display text-lg font-semibold">
            {t("heading")}
          </h2>
          <p className="max-w-prose text-sm text-muted">{t("intro")}</p>
          {locked ? (
            <p className="text-sm text-muted">{t("locked")}</p>
          ) : (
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
          )}
          {error && <Notice notice={error} />}
        </Card>
      )}
      {report && <BoqReport report={report} />}
      <Card as="section" className="space-y-3 p-5" aria-labelledby="boq-items-heading">
        <h2 id="boq-items-heading" className="font-display text-lg font-semibold">
          {t("itemsHeading")}
        </h2>
        {loadError && <Notice notice={loadError} />}
        {items === null && !loadError && <Skeleton lines={3} />}
        {items !== null && items.length === 0 && <p className="text-sm text-muted">{t("empty")}</p>}
        {items !== null && items.length > 0 && (
          <DataTable
            caption={t("caption")}
            columns={columns}
            rows={items}
            rowKey={(r) => r.id}
            sortParam="boqSort"
          />
        )}
      </Card>
    </div>
  );
}

function BoqReport({ report }: { report: BoqImportView }) {
  const t = useTranslations("tenders.boq");
  const number = useNumber();
  return (
    <Card
      as="section"
      className="space-y-2 p-5"
      aria-labelledby="boq-report-heading"
      data-testid="boq-report"
    >
      <h2 id="boq-report-heading" className="font-display text-lg font-semibold">
        {t("reportHeading")}
      </h2>
      <ul className="space-y-1 text-sm">
        <li>{t("imported", { count: report.imported, n: number(report.imported) })}</li>
        <li className={report.skipped > 0 ? "text-on-amber" : ""}>
          {t("skipped", { count: report.skipped, n: number(report.skipped) })}
        </li>
        {report.header_row !== null && <li>{t("headerRow", { n: number(report.header_row) })}</li>}
        <li dir="auto">
          {report.sections.length > 0
            ? t("sections", { list: report.sections.join(" · ") })
            : t("noSections")}
        </li>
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
