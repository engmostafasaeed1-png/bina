"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState, type FormEvent } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { DualDate } from "@/components/pmo/DualDate";
import { Money } from "@/components/pmo/Money";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Field } from "@/components/ui/Field";
import type { DocumentView } from "@/lib/api";
import {
  tendersApi,
  useTenderError,
  type BidderView,
  type BidImportView,
  type TenderView,
  type UnmatchedRowView,
} from "@/lib/tenders-api";

import { BidAnalysis } from "./BidAnalysis";
import { BidPdfExtraction } from "./BidPdfExtraction";
import { useNumber } from "./parts";
import { SubmissionPanel } from "./SubmissionPanel";

/**
 * The tender's bidders and their priced BOQs. An editor adds a bidder and imports a bidder's
 * priced BOQ (again, replacing its rates), with its covering letter and submission date; the
 * import's report says how the rows matched the BOQ and lists the rows that matched no item.
 * A priced BOQ in a PDF or a scan is read by the AI into a draft a person confirms
 * (`BidPdfExtraction`); the confirmed rows go through the same import and report.
 */
export function TenderBidsTab({
  tender,
  canEdit,
  onReload,
}: {
  tender: TenderView;
  canEdit: boolean;
  /** Read the tender again (a bidder or a bid was added). */
  onReload: () => void;
}) {
  const t = useTranslations("tenders.bids");
  const [report, setReport] = useState<{ name: string; view: BidImportView } | null>(null);

  const columns: Column<BidderView>[] = [
    {
      key: "name",
      header: t("columns.name"),
      cell: (b) => <span dir="auto">{b.name}</span>,
      sortValue: (b) => b.name,
    },
    {
      key: "file",
      header: t("columns.file"),
      cell: (b) =>
        b.bid?.source_filename ? (
          <span dir="auto">{b.bid.source_filename}</span>
        ) : (
          <span className="text-muted">{t("noBid")}</span>
        ),
    },
    {
      key: "total",
      header: t("columns.total"),
      align: "end",
      cell: (b) => (
        <Money amount={b.bid?.stated_total} currency={b.bid?.currency ?? tender.currency} />
      ),
      sortValue: (b) => (b.bid?.stated_total ? Number(b.bid.stated_total) : null),
    },
    {
      key: "submitted",
      header: t("columns.submitted"),
      cell: (b) => <DualDate value={b.bid?.submitted_on} />,
      sortValue: (b) => b.bid?.submitted_on,
    },
  ];

  return (
    <div className="space-y-4">
      <Card as="section" className="space-y-3 p-5" aria-labelledby="bidders-heading">
        <h2 id="bidders-heading" className="font-display text-lg font-semibold">
          {t("heading")}
        </h2>
        {tender.bidders.length === 0 ? (
          <p className="text-sm text-muted">{t("none")}</p>
        ) : (
          <DataTable
            caption={t("caption")}
            columns={columns}
            rows={tender.bidders}
            rowKey={(b) => b.id}
            sortParam="bidSort"
          />
        )}
        {canEdit && <AddBidderForm tenderId={tender.id} onAdded={onReload} />}
      </Card>
      <SubmissionPanel tender={tender} canEdit={canEdit} onReload={onReload} />
      <BidAnalysis tender={tender} canEdit={canEdit} />
      {canEdit && (
        <BidUpload
          tender={tender}
          onImported={(name, view) => {
            setReport({ name, view });
            onReload();
          }}
        />
      )}
      <BidPdfExtraction
        tender={tender}
        canEdit={canEdit}
        onImported={(name, view) => {
          setReport({ name, view });
          onReload();
        }}
      />
      {report && <BidReport name={report.name} report={report.view} currency={tender.currency} />}
    </div>
  );
}

function AddBidderForm({ tenderId, onAdded }: { tenderId: string; onAdded: () => void }) {
  const t = useTranslations("tenders.bids");
  const toNotice = useTenderError();
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await tendersApi.addBidder(tenderId, name.trim());
      setName("");
      onAdded();
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-2 border-t border-line pt-3">
      <h3 className="font-semibold">{t("addHeading")}</h3>
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        <Field
          label={t("name")}
          value={name}
          onChange={(e) => setName(e.target.value)}
          required
          maxLength={200}
          dir="auto"
          wrapperClassName="min-w-64"
        />
        <Button kind="ghost" type="submit" disabled={busy || !name.trim()}>
          {busy ? t("adding") : t("add")}
        </Button>
      </form>
      {error && <Notice notice={error} />}
    </div>
  );
}

function BidUpload({
  tender,
  onImported,
}: {
  tender: TenderView;
  onImported: (name: string, view: BidImportView) => void;
}) {
  const t = useTranslations("tenders.bids");
  const toNotice = useTenderError();
  const [bidderId, setBidderId] = useState(tender.bidders[0]?.id ?? "");
  const [file, setFile] = useState<File | null>(null);
  const [inputKey, setInputKey] = useState(0);
  const [letter, setLetter] = useState("");
  const [submittedOn, setSubmittedOn] = useState("");
  const [documents, setDocuments] = useState<DocumentView[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const bidder = tender.bidders.find((b) => b.id === bidderId) ?? tender.bidders[0];
  const ready = tender.item_count > 0 && tender.bidders.length > 0;

  useEffect(() => {
    let cancelled = false;
    // The letters are optional: without the list, the bid imports without one.
    tendersApi
      .listDocuments()
      .then(
        (list) =>
          !cancelled && setDocuments([...list].sort((a, b) => a.title.localeCompare(b.title))),
      )
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!file || !bidder) return;
    setBusy(true);
    setError(null);
    try {
      const view = await tendersApi.importBid(bidder.id, file, {
        letterDocumentId: letter || null,
        submittedOn: submittedOn || null,
      });
      setFile(null);
      setInputKey((k) => k + 1);
      onImported(bidder.name, view);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card as="section" className="space-y-3 p-5" aria-labelledby="bid-upload-heading">
      <h2 id="bid-upload-heading" className="font-display text-lg font-semibold">
        {t("uploadHeading")}
      </h2>
      {tender.item_count === 0 && <p className="text-sm text-muted">{t("needsBoq")}</p>}
      {tender.item_count > 0 && tender.bidders.length === 0 && (
        <p className="text-sm text-muted">{t("needsBidder")}</p>
      )}
      {ready && (
        <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 lg:items-end">
          <Field
            as="select"
            label={t("bidder")}
            value={bidder?.id ?? ""}
            onChange={(e) => setBidderId(e.target.value)}
          >
            {tender.bidders.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </Field>
          <Field
            key={inputKey}
            label={t("file")}
            type="file"
            accept=".xlsx,.csv"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
          <Field
            as="select"
            label={t("letter")}
            value={letter}
            onChange={(e) => setLetter(e.target.value)}
          >
            <option value="">{t("noLetter")}</option>
            {documents.map((d) => (
              <option key={d.id} value={d.id}>
                {d.title}
              </option>
            ))}
          </Field>
          <Field
            label={t("submittedOn")}
            type="date"
            value={submittedOn}
            onChange={(e) => setSubmittedOn(e.target.value)}
          />
          <div>
            <Button kind="brass" type="submit" disabled={busy || !file}>
              {busy ? t("uploading") : t("upload")}
            </Button>
          </div>
        </form>
      )}
      {error && <Notice notice={error} />}
    </Card>
  );
}

function BidReport({
  name,
  report,
  currency,
}: {
  name: string;
  report: BidImportView;
  currency: string;
}) {
  const t = useTranslations("tenders.bids");
  const number = useNumber();
  const columns: Column<UnmatchedRowView>[] = [
    {
      key: "row",
      header: t("unmatchedColumns.row"),
      cellClass: "tabular-nums",
      cell: (r) => number(r.row),
      sortValue: (r) => r.row,
    },
    { key: "ref", header: t("unmatchedColumns.ref"), cell: (r) => r.ref ?? "" },
    {
      key: "description",
      header: t("unmatchedColumns.description"),
      cell: (r) => <span dir="auto">{r.description}</span>,
      sortValue: (r) => r.description,
    },
    {
      key: "rate",
      header: t("unmatchedColumns.rate"),
      align: "end",
      cellClass: "tabular-nums",
      cell: (r) => number(r.rate),
    },
    {
      key: "amount",
      header: t("unmatchedColumns.amount"),
      align: "end",
      cellClass: "tabular-nums",
      cell: (r) => number(r.amount),
    },
    { key: "reason", header: t("unmatchedColumns.reason"), cell: (r) => t(`reasons.${r.reason}`) },
  ];
  return (
    <Card
      as="section"
      className="space-y-3 p-5"
      aria-labelledby="bid-report-heading"
      data-testid="bid-report"
    >
      <div>
        <h2 id="bid-report-heading" className="font-display text-lg font-semibold">
          {t("reportHeading")}
        </h2>
        <p dir="auto" className="text-sm text-muted">
          {t("reportFor", { name })}
        </p>
      </div>
      <ul className="space-y-1 text-sm">
        <li>{t("matched", { count: report.matched, n: number(report.matched) })}</li>
        <li className="ps-4 text-muted">{t("byRef", { n: number(report.matched_by_ref) })}</li>
        <li className="ps-4 text-muted">
          {t("byDescription", { n: number(report.matched_by_description) })}
        </li>
        <li className={report.unpriced_items > 0 ? "text-on-amber" : ""}>
          {t("unpriced", { n: number(report.unpriced_items) })}
        </li>
        <li>{t("skipped", { n: number(report.skipped) })}</li>
        <li>
          {report.stated_total !== null ? (
            <>
              {t("statedTotal")}: <Money amount={report.stated_total} currency={currency} />
            </>
          ) : (
            t("noStatedTotal")
          )}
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
      <div className="space-y-2">
        <h3 className="font-semibold">{t("unmatchedHeading")}</h3>
        {report.unmatched_rows.length === 0 ? (
          <p className="text-sm text-muted">{t("noUnmatched")}</p>
        ) : (
          <DataTable
            caption={t("unmatchedCaption")}
            columns={columns}
            rows={report.unmatched_rows}
            rowKey={(r) => `${r.row}`}
            sortParam="unmatchedSort"
          />
        )}
      </div>
    </Card>
  );
}
