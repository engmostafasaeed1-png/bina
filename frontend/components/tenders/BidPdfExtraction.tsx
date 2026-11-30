"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState, type FormEvent } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { DualDate } from "@/components/pmo/DualDate";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { useOwnerNames } from "@/lib/notices-api";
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
 * `next` read over `known`: a draft whose `updated_at` and status did not change keeps its
 * object, so a re-read (another bidder's extraction finished) never resets a review in progress.
 */
export function mergeDrafts(
  known: readonly ExtractionDraftView[],
  next: readonly ExtractionDraftView[],
): ExtractionDraftView[] {
  return next.map((d) => {
    const old = known.find((k) => k.id === d.id);
    return old && old.updated_at === d.updated_at && old.status === d.status ? old : d;
  });
}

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
  const owners = useOwnerNames();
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
      .listExtractionDrafts(tender.id)
      .then((list) => !cancelled && setDrafts((known) => mergeDrafts(known, list)))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [tender.id, finished, toNotice]);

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
    setDrafts((list) => list.map((d) => (d.id === draft.id ? draft : d)));
  const open = drafts.filter((d) => d.status === "draft");
  const confirmed = drafts.filter((d) => d.status === "confirmed");

  const statuses = tender.bidders
    .map((b) => ({ bidder: b, run: runs ? latestRun(runs, "bid_pdf_extract", null, b.id) : null }))
    .filter(({ run }) => run !== null && run.status !== "done");

  if (!canEdit && drafts.length === 0 && statuses.length === 0) return null;
  // Who confirmed, by name from the user directory; never an email (ruling R17).
  const confirmer = (userId: string | null) => (userId && owners[userId]) || t("someone");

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
      {confirmed.length > 0 && (
        <div className="space-y-1">
          <h3 className="text-sm font-semibold">{t("confirmedHeading")}</h3>
          <ul className="space-y-1 text-sm text-muted">
            {confirmed.map((d) => (
              <li key={d.id} data-testid="extraction-confirmed" dir="auto">
                {t("confirmedBy", {
                  name: names.get(d.bidder_id) ?? "",
                  by: confirmer(d.confirmed_by),
                })}{" "}
                <DualDate value={d.confirmed_at} />
              </li>
            ))}
          </ul>
        </div>
      )}
      {open.map((draft) => (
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
