"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import {
  latestRun,
  RUN_FAILURE_CODES,
  RUN_RUNNING,
  tendersApi,
  useTenderError,
  type TenderView,
} from "@/lib/tenders-api";

import { useAiRuns } from "./useAiRuns";

const FAILURE_CODES: readonly string[] = RUN_FAILURE_CODES;
const KINDS = ["bid_analysis"] as const;

/**
 * The deep-model reading of each bid's covering letter (`POST /bids/{id}/analyse`): one
 * "Analyse bid" per bid with a letter, its run polled while it goes. What it finds (deviations,
 * qualifications) is on the Findings tab.
 */
export function BidAnalysis({ tender, canEdit }: { tender: TenderView; canEdit: boolean }) {
  const t = useTranslations("tenders.analysis");
  const tFailed = useTranslations("tenders.failed");
  const toNotice = useTenderError();
  const { runs, put, refresh, stalled, resume } = useAiRuns(tender.id, KINDS);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [starting, setStarting] = useState<string | null>(null);
  const bids = tender.bidders.filter((b) => b.bid);
  if (bids.length === 0) return null;

  const start = async (bidId: string) => {
    setStarting(bidId);
    setError(null);
    try {
      put(await tendersApi.analyseBid(bidId));
    } catch (err) {
      setError(toNotice(err));
      void refresh();
    } finally {
      setStarting(null);
    }
  };
  const failure = (code: string | null) =>
    code && FAILURE_CODES.includes(code) ? tFailed(code) : tFailed("generic");

  return (
    <Card as="section" className="space-y-3 p-5" aria-labelledby="analysis-heading">
      <div className="max-w-prose space-y-1">
        <h2 id="analysis-heading" className="font-display text-lg font-semibold">
          {t("heading")}
        </h2>
        <p className="text-sm text-muted">{t("intro")}</p>
      </div>
      <ul className="divide-y divide-line">
        {bids.map((b) => {
          const bid = b.bid!;
          const run = runs ? latestRun(runs, "bid_analysis", bid.id) : null;
          const running = run !== null && RUN_RUNNING.includes(run.status);
          return (
            <li
              key={b.id}
              className="flex flex-wrap items-center justify-between gap-3 py-3"
              data-testid="bid-analysis"
            >
              <div className="space-y-0.5">
                <p dir="auto" className="font-medium">
                  {b.name}
                </p>
                <p role="status" className="text-sm text-muted">
                  {!bid.letter_document_id
                    ? t("needsLetter")
                    : run === null
                      ? t("never")
                      : run.status === "queued"
                        ? t("queued")
                        : run.status === "running"
                          ? t("running")
                          : run.status === "done"
                            ? t("done")
                            : null}
                  {run?.status === "failed" && (
                    <span className="text-on-red">{failure(run.error_code)}</span>
                  )}
                </p>
              </div>
              {canEdit && (
                <Button
                  kind="ghost"
                  onClick={() => start(bid.id)}
                  disabled={!bid.letter_document_id || running || starting === bid.id}
                >
                  {t("analyse")}
                </Button>
              )}
            </li>
          );
        })}
      </ul>
      {stalled && (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-sm text-on-red">
          <p>{t("stalled")}</p>
          <Button kind="ghost" onClick={resume}>
            {t("checkAgain")}
          </Button>
        </div>
      )}
      {error && <Notice notice={error} />}
    </Card>
  );
}
