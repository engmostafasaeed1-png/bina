"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { formatDualTimestamp } from "@/lib/hijri";
import {
  latestRun,
  RUN_FAILURE_CODES,
  RUN_RUNNING,
  tendersApi,
  useTenderError,
  type TenderView,
} from "@/lib/tenders-api";

import { Estimate, isDecided, useAiEstimate } from "./ai-parts";
import { useAiRuns } from "./useAiRuns";

const FAILURE_CODES: readonly string[] = RUN_FAILURE_CODES;
const KINDS = ["outlier_explain"] as const;

/**
 * "Explain outliers" (`POST /tenders/{id}/explain-outliers`): the deep model writes a note on
 * each open outlier finding, beside the rule's figures (it never changes them). The run is
 * polled while it goes; `onDone` is called when one finishes, so the findings can be read
 * again. Not offered on a decided tender, nor to a reader (the status still shows).
 */
export function ExplainOutliers({
  tender,
  canEdit,
  onDone,
}: {
  tender: TenderView;
  canEdit: boolean;
  onDone?: () => void;
}) {
  const t = useTranslations("tenders.deep.outliers");
  const tFailed = useTranslations("tenders.failed");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = useTenderError();
  const { runs, put, refresh, stalled, resume } = useAiRuns(tender.id, KINDS);
  const editable = canEdit && !isDecided(tender.status);
  const usd = useAiEstimate(editable ? tender.id : null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [starting, setStarting] = useState(false);
  const run = runs ? latestRun(runs, "outlier_explain") : null;
  const running = run !== null && RUN_RUNNING.includes(run.status);

  // Tell the parent once per run that ends while this screen watches it.
  const seen = useRef<string | null | undefined>(undefined);
  const latestOnDone = useRef(onDone);
  latestOnDone.current = onDone;
  useEffect(() => {
    if (runs === null) return;
    if (seen.current === undefined) {
      // The first read: a run already finished needs no reload.
      seen.current = run && run.status === "done" ? run.id : null;
      return;
    }
    if (run && run.status === "done" && seen.current !== run.id) {
      seen.current = run.id;
      latestOnDone.current?.();
    }
  }, [runs, run]);

  const start = async () => {
    setStarting(true);
    setError(null);
    try {
      put(await tendersApi.explainOutliers(tender.id));
    } catch (err) {
      setError(toNotice(err));
      void refresh();
    } finally {
      setStarting(false);
    }
  };

  const when = (value: string | null) => {
    if (!value) return "";
    try {
      return formatDualTimestamp(value, locale);
    } catch {
      return value;
    }
  };
  const failure = (code: string | null) =>
    code && FAILURE_CODES.includes(code) ? tFailed(code) : tFailed("generic");

  return (
    <Card
      as="section"
      className="space-y-3 p-5"
      aria-labelledby="outliers-heading"
      data-testid="explain-outliers"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-prose space-y-1">
          <h2 id="outliers-heading" className="font-display text-lg font-semibold">
            {t("heading")}
          </h2>
          <p className="text-sm text-muted">{t("intro")}</p>
        </div>
        {editable && (
          <span className="flex flex-wrap items-center gap-2">
            <Button kind="ghost" onClick={start} disabled={running || starting}>
              {t("run")}
            </Button>
            <Estimate usd={usd.outlier_explain} />
          </span>
        )}
      </div>
      <div role="status" className="text-sm">
        {runs !== null && run === null && <p className="text-muted">{t("never")}</p>}
        {run?.status === "queued" && <p>{t("queued")}</p>}
        {run?.status === "running" && <p>{t("running")}</p>}
        {run?.status === "done" && (
          <p className="text-muted">{t("done", { when: when(run.finished_at) })}</p>
        )}
        {run?.status === "failed" && <p className="text-on-red">{failure(run.error_code)}</p>}
      </div>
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
