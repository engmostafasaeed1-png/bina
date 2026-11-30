"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import { CitationList } from "@/components/documents/CitationList";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Pill } from "@/components/ui/Pill";
import { formatDualTimestamp } from "@/lib/hijri";
import {
  CHECK_KINDS,
  latestRun,
  RUN_FAILURE_CODES,
  RUN_POLL_MS,
  RUN_RUNNING,
  tendersApi,
  useTenderError,
  type FindingView,
  type RunView,
} from "@/lib/tenders-api";

import { Estimate, Unverified, useAiEstimate } from "./ai-parts";
import { SeverityPill, useNumber } from "./parts";

const FAILURE_CODES: readonly string[] = RUN_FAILURE_CODES;

const checkFindings = (all: FindingView[]) => all.filter((f) => CHECK_KINDS.includes(f.kind));

/**
 * The tender check: "Run check" queues the deep-model reading of the tender's documents
 * (`POST /tenders/{id}/check`); while the run is queued or running its status is polled every
 * `RUN_POLL_MS` (`GET /tenders/{id}/ai-runs`), and once it ends the findings are read again.
 * The polling stops when the run ends or the tab goes away. Findings are the check's kinds only
 * (gap, conflict, risky clause), each with the text it cites.
 */
export function TenderCheck({
  tenderId,
  hasDocuments,
  canEdit,
}: {
  tenderId: string;
  hasDocuments: boolean;
  canEdit: boolean;
}) {
  const t = useTranslations("tenders.check");
  const tFailed = useTranslations("tenders.failed");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const number = useNumber();
  const toNotice = useTenderError();
  const usd = useAiEstimate(canEdit ? tenderId : null);
  const [run, setRun] = useState<RunView | null>(null);
  const [findings, setFindings] = useState<FindingView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [starting, setStarting] = useState(false);
  // Bumped after a failed poll, so the next one is still scheduled.
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let cancelled = false;
    Promise.all([tendersApi.listAiRuns(tenderId), tendersApi.listFindings(tenderId)])
      .then(([runs, all]) => {
        if (cancelled) return;
        // A run started meanwhile is newer than what this read saw.
        setRun((started) => started ?? latestRun(runs, "tender_check"));
        setFindings((seen) => seen ?? checkFindings(all));
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [tenderId, toNotice]);

  const running = run !== null && RUN_RUNNING.includes(run.status);
  useEffect(() => {
    if (!running) return;
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const next = latestRun(await tendersApi.listAiRuns(tenderId), "tender_check");
        if (cancelled) return;
        if (next && !RUN_RUNNING.includes(next.status)) {
          const all = await tendersApi.listFindings(tenderId);
          if (cancelled) return;
          setFindings(checkFindings(all));
        }
        setRun(next);
      } catch {
        if (!cancelled) setRetry((n) => n + 1);
      }
    }, RUN_POLL_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [running, run, retry, tenderId]);

  const start = async () => {
    setStarting(true);
    setError(null);
    try {
      setRun(await tendersApi.runCheck(tenderId));
    } catch (err) {
      setError(toNotice(err));
      // A check already running shows as such.
      tendersApi
        .listAiRuns(tenderId)
        .then((runs) => setRun(latestRun(runs, "tender_check")))
        .catch(() => {});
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
    <Card as="section" className="space-y-4 p-5" aria-labelledby="tender-check-heading">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-prose space-y-1">
          <h2 id="tender-check-heading" className="font-display text-lg font-semibold">
            {t("heading")}
          </h2>
          <p className="text-sm text-muted">{t("intro")}</p>
        </div>
        {canEdit && (
          <span className="flex flex-wrap items-center gap-2">
            <Button kind="brass" onClick={start} disabled={!hasDocuments || running || starting}>
              {t("run")}
            </Button>
            <Estimate usd={usd.tender_check} />
          </span>
        )}
      </div>
      {!hasDocuments && <p className="text-sm text-muted">{t("needsDocuments")}</p>}
      <div role="status" className="text-sm">
        {run === null && findings !== null && <p className="text-muted">{t("never")}</p>}
        {run?.status === "queued" && <p>{t("queued")}</p>}
        {run?.status === "running" && <p>{t("running")}</p>}
        {run?.status === "done" && (
          <p className="text-muted">{t("done", { when: when(run.finished_at) })}</p>
        )}
        {run?.status === "failed" && <p className="text-on-red">{failure(run.error_code)}</p>}
        {run?.status === "done" && run.uncited_count > 0 && (
          <p className="text-muted">{t("uncited", { n: number(run.uncited_count) })}</p>
        )}
        <Unverified run={run} />
      </div>
      {error && <Notice notice={error} />}
      {findings !== null && (
        <div className="space-y-3">
          <h3 className="font-semibold">{t("findingsHeading")}</h3>
          {findings.length === 0 ? (
            <p className="text-sm text-muted">{t("none")}</p>
          ) : (
            <ul className="space-y-3">
              {findings.map((f) => (
                <FindingItem key={f.id} finding={f} />
              ))}
            </ul>
          )}
        </div>
      )}
    </Card>
  );
}

function FindingItem({ finding }: { finding: FindingView }) {
  const t = useTranslations("tenders");
  return (
    <li
      className="space-y-2 rounded-[var(--radius-ctl)] border border-line p-4"
      data-testid="finding"
    >
      <div className="flex flex-wrap items-center gap-2">
        <SeverityPill severity={finding.severity} />
        <Pill tone="lapis">{t(`kinds.${finding.kind}`)}</Pill>
        {finding.status !== "open" && (
          <Pill tone="grey">{t(`findingStatus.${finding.status}`)}</Pill>
        )}
      </div>
      <p dir="auto" className="font-medium">
        {finding.title}
      </p>
      {finding.detail && (
        <p dir="auto" className="text-sm text-muted">
          {finding.detail}
        </p>
      )}
      {finding.source === "ai" && <p className="text-xs text-muted">{t("check.aiLabel")}</p>}
      {finding.citations.length > 0 && <CitationList citations={finding.citations} openAtPage />}
    </li>
  );
}
