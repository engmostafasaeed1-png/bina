"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState, type FormEvent } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import {
  latestRun,
  RUN_FAILURE_CODES,
  RUN_RUNNING,
  tendersApi,
  useTenderError,
  type BidImportView,
  type ExtractionDraftView,
  type TenderView,
} from "@/lib/tenders-api";

import { ExtractionReview } from "./ExtractionReview";
import { useAiRuns } from "./useAiRuns";

const FAILURE_CODES: readonly string[] = RUN_FAILURE_CODES;
const KINDS = ["bid_pdf_extract"] as const;

/**
 * A bidder's priced BOQ as a PDF or a scan with text (`POST /bidders/{id}/bid-pdf`): an editor
 * uploads it, the AI reads its rows (the run is polled while it goes), and the rows wait as a
 * draft for review (`ExtractionReview`). Only a confirmed draft becomes the bidder's bid.
 */
export function BidPdfExtraction({
  tender,
  canEdit,
  onImported,
}: {
  tender: TenderView;
  canEdit: boolean;
  /** A draft was confirmed: its import report, and the tender should be read again. */
  onImported: (name: string, view: BidImportView) => void;
}) {
  const t = useTranslations("tenders.extraction");
  const tFailed = useTranslations("tenders.failed");
  const toNotice = useTenderError();
  const { runs, put, refresh, stalled, resume } = useAiRuns(tender.id, KINDS);
  const [drafts, setDrafts] = useState<ExtractionDraftView[]>([]);
  const [bidderId, setBidderId] = useState(tender.bidders[0]?.id ?? "");
  const [file, setFile] = useState<File | null>(null);
  const [inputKey, setInputKey] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const bidder = tender.bidders.find((b) => b.id === bidderId) ?? tender.bidders[0];
  const ready = tender.item_count > 0 && tender.bidders.length > 0;
  const names = new Map(tender.bidders.map((b) => [b.id, b.name]));
  // Read the open drafts again whenever an extraction finishes.
  const finished = (runs ?? [])
    .filter((r) => r.kind === "bid_pdf_extract" && r.status === "done")
    .map((r) => r.id)
    .join(",");

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .listExtractionDrafts(tender.id, "draft")
      .then((list) => !cancelled && setDrafts(list))
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [tender.id, finished]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!file || !bidder) return;
    setBusy(true);
    setError(null);
    try {
      put(await tendersApi.uploadBidPdf(bidder.id, file));
      setFile(null);
      setInputKey((k) => k + 1);
    } catch (err) {
      setError(toNotice(err));
      void refresh();
    } finally {
      setBusy(false);
    }
  };
  const failure = (code: string | null) =>
    code && FAILURE_CODES.includes(code) ? tFailed(code) : tFailed("generic");
  const replace = (draft: ExtractionDraftView) =>
    setDrafts((list) =>
      draft.status === "draft"
        ? list.map((d) => (d.id === draft.id ? draft : d))
        : list.filter((d) => d.id !== draft.id),
    );

  const statuses = tender.bidders
    .map((b) => ({ bidder: b, run: runs ? latestRun(runs, "bid_pdf_extract", null, b.id) : null }))
    .filter(({ run }) => run !== null && run.status !== "done");

  if (!canEdit && drafts.length === 0 && statuses.length === 0) return null;

  return (
    <Card as="section" className="space-y-4 p-5" aria-labelledby="extraction-heading">
      <div className="max-w-prose space-y-1">
        <h2 id="extraction-heading" className="font-display text-lg font-semibold">
          {t("heading")}
        </h2>
        <p className="text-sm text-muted">{t("intro")}</p>
      </div>
      {canEdit && tender.item_count === 0 && <p className="text-sm text-muted">{t("needsBoq")}</p>}
      {canEdit && tender.item_count > 0 && tender.bidders.length === 0 && (
        <p className="text-sm text-muted">{t("needsBidder")}</p>
      )}
      {canEdit && ready && (
        <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 lg:items-end">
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
            accept=".pdf,application/pdf"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
          <div>
            <Button kind="brass" type="submit" disabled={busy || !file}>
              {busy ? t("uploading") : t("upload")}
            </Button>
          </div>
        </form>
      )}
      {statuses.length > 0 && (
        <ul className="space-y-1 text-sm" aria-label={t("runsLabel")}>
          {statuses.map(({ bidder: b, run }) => (
            <li key={b.id} role="status" data-testid="extraction-run">
              <span dir="auto" className="font-medium">
                {b.name}
              </span>
              {": "}
              {run && RUN_RUNNING.includes(run.status) ? (
                t(run.status === "queued" ? "queued" : "running")
              ) : (
                <span className="text-on-red">{failure(run?.error_code ?? null)}</span>
              )}
            </li>
          ))}
        </ul>
      )}
      {stalled && (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-sm text-on-red">
          <p>{t("stalled")}</p>
          <Button kind="ghost" onClick={resume}>
            {t("checkAgain")}
          </Button>
        </div>
      )}
      {error && <Notice notice={error} />}
      {drafts.map((draft) => (
        <ExtractionReview
          key={draft.id}
          draft={draft}
          bidderName={names.get(draft.bidder_id) ?? ""}
          canEdit={canEdit}
          onSaved={replace}
          onDiscarded={replace}
          onConfirmed={(result) => {
            replace(result.draft);
            onImported(names.get(result.draft.bidder_id) ?? "", result.import);
          }}
        />
      ))}
    </Card>
  );
}
