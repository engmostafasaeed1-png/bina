"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useRef, useState, type ReactNode } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { DualDate } from "@/components/pmo/DualDate";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import {
  latestRun,
  RUN_FAILURE_CODES,
  RUN_RUNNING,
  tendersApi,
  useTenderError,
  type BidView,
  type ClarificationDraft,
  type RunKind,
  type RunView,
  type TenderView,
} from "@/lib/tenders-api";

import { Estimate, isDecided, Unverified, useAiEstimate } from "./ai-parts";
import { useAiRuns } from "./useAiRuns";

const FAILURE_CODES: readonly string[] = RUN_FAILURE_CODES;
const KINDS = ["bid_analysis", "bid_risk_check", "bid_clarifications"] as const;

type Put = (run: RunView) => void;

/**
 * The deep-model work on each bid, each run polled while it goes:
 * - "Analyse bid" reads the covering letter for deviations and qualifications
 *   (`POST /bids/{id}/analyse`);
 * - "Check exclusions against the contract" cross-checks the letter against the tender's
 *   contract documents (`POST /bids/{id}/risk-check`): what the bidder excludes but the contract
 *   puts on them is an `exposure` finding;
 * - "Draft clarifications" writes the questions to the bidder and a negotiation brief, in
 *   English and Arabic (`POST /bids/{id}/clarifications`), shown here with a copy button.
 *
 * What the first two find is on the Findings tab. Each button shows its estimated cost. On a
 * decided tender the risk check and clarifications are not offered (a drafted pack stays
 * readable).
 */
export function BidAnalysis({ tender, canEdit }: { tender: TenderView; canEdit: boolean }) {
  const t = useTranslations("tenders.analysis");
  const toNotice = useTenderError();
  const { runs, put, refresh, stalled, resume } = useAiRuns(tender.id, KINDS);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [starting, setStarting] = useState<string | null>(null);
  const bids = tender.bidders.filter((b) => b.bid);
  if (bids.length === 0) return null;
  const decided = isDecided(tender.status);

  const start = async (key: string, call: () => Promise<RunView>) => {
    setStarting(key);
    setError(null);
    try {
      put(await call());
    } catch (err) {
      setError(toNotice(err));
      void refresh();
    } finally {
      setStarting(null);
    }
  };

  return (
    <Card as="section" className="space-y-3 p-5" aria-labelledby="analysis-heading">
      <div className="max-w-prose space-y-1">
        <h2 id="analysis-heading" className="font-display text-lg font-semibold">
          {t("heading")}
        </h2>
        <p className="text-sm text-muted">{t("intro")}</p>
      </div>
      <ul className="divide-y divide-line">
        {bids.map((b) => (
          <BidRow
            key={b.id}
            tenderId={tender.id}
            name={b.name}
            bid={b.bid!}
            runs={runs}
            put={put}
            canEdit={canEdit}
            decided={decided}
            starting={starting}
            start={start}
          />
        ))}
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

function BidRow({
  tenderId,
  name,
  bid,
  runs,
  put,
  canEdit,
  decided,
  starting,
  start,
}: {
  tenderId: string;
  name: string;
  bid: BidView;
  runs: RunView[] | null;
  put: Put;
  canEdit: boolean;
  decided: boolean;
  starting: string | null;
  start: (key: string, call: () => Promise<RunView>) => void;
}) {
  const t = useTranslations("tenders.analysis");
  const tRisk = useTranslations("tenders.deep.risk");
  const tClar = useTranslations("tenders.deep.clarifications");
  // Only an editor sees the buttons, so only an editor needs their cost.
  const usd = useAiEstimate(canEdit ? tenderId : null, bid.id);
  const runOf = (kind: RunKind) => (runs ? latestRun(runs, kind, bid.id) : null);
  const analysis = runOf("bid_analysis");
  const risk = runOf("bid_risk_check");
  const clar = runOf("bid_clarifications");
  const hasLetter = !!bid.letter_document_id;
  const isRunning = (run: RunView | null) => run !== null && RUN_RUNNING.includes(run.status);

  return (
    <li className="space-y-2 py-3" data-testid="bid-analysis">
      <p dir="auto" className="font-medium">
        {name}
      </p>
      <Action
        testId="analysis-action"
        run={analysis}
        status={
          !hasLetter
            ? t("needsLetter")
            : analysis === null
              ? t("never")
              : analysis.status === "queued"
                ? t("queued")
                : analysis.status === "running"
                  ? t("running")
                  : analysis.status === "done"
                    ? t("done")
                    : null
        }
        button={
          canEdit && (
            <Button
              kind="ghost"
              onClick={() => start(`analyse:${bid.id}`, () => tendersApi.analyseBid(bid.id))}
              disabled={!hasLetter || isRunning(analysis) || starting === `analyse:${bid.id}`}
            >
              {t("analyse")}
            </Button>
          )
        }
        usd={usd.bid_analysis}
      />
      <Action
        testId="risk-action"
        run={risk}
        status={
          !hasLetter
            ? tRisk("needsLetter")
            : risk === null
              ? tRisk("never")
              : risk.status === "queued"
                ? tRisk("queued")
                : risk.status === "running"
                  ? tRisk("running")
                  : risk.status === "done"
                    ? tRisk("done")
                    : null
        }
        button={
          canEdit &&
          !decided && (
            <Button
              kind="ghost"
              onClick={() => start(`risk:${bid.id}`, () => tendersApi.riskCheck(bid.id))}
              disabled={!hasLetter || isRunning(risk) || starting === `risk:${bid.id}`}
            >
              {tRisk("run")}
            </Button>
          )
        }
        usd={usd.bid_risk_check}
        showUsd={canEdit && !decided}
      />
      <Action
        testId="clarifications-action"
        run={clar}
        status={
          clar === null
            ? tClar("never")
            : clar.status === "queued"
              ? tClar("queued")
              : clar.status === "running"
                ? tClar("running")
                : clar.status === "done"
                  ? tClar("done")
                  : null
        }
        button={
          canEdit &&
          !decided && (
            <Button
              kind="ghost"
              onClick={() => start(`clar:${bid.id}`, () => tendersApi.runClarifications(bid.id))}
              disabled={isRunning(clar) || starting === `clar:${bid.id}`}
            >
              {tClar("run")}
            </Button>
          )
        }
        usd={usd.bid_clarifications}
        showUsd={canEdit && !decided}
      />
      <Clarifications bidId={bid.id} run={clar} put={put} />
    </li>
  );
}

/** One AI action of a bid: its status (or why it failed), its button and its estimate. */
function Action({
  testId,
  run,
  status,
  button,
  usd,
  showUsd = true,
}: {
  testId: string;
  run: RunView | null;
  status: ReactNode;
  button: ReactNode;
  usd: string | null | undefined;
  showUsd?: boolean;
}) {
  const tFailed = useTranslations("tenders.failed");
  const failure = (code: string | null) =>
    code && FAILURE_CODES.includes(code) ? tFailed(code) : tFailed("generic");
  return (
    <div className="flex flex-wrap items-center justify-between gap-3" data-testid={testId}>
      <div className="space-y-0.5">
        <p role="status" className="text-sm text-muted">
          {status}
          {run?.status === "failed" && (
            <span className="text-on-red">{failure(run.error_code)}</span>
          )}
        </p>
        <Unverified run={run} />
      </div>
      {button && (
        <span className="flex flex-wrap items-center gap-2">
          {button}
          {showUsd && <Estimate usd={usd} />}
        </span>
      )}
    </div>
  );
}

/**
 * A bid's clarification questions and negotiation brief (`GET /bids/{id}/clarifications`), the
 * latest finished draft in English or Arabic, with a copy button. Read once, and again when a
 * run finishes.
 */
function Clarifications({ bidId, run, put }: { bidId: string; run: RunView | null; put: Put }) {
  const t = useTranslations("tenders.deep.clarifications");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const [draft, setDraft] = useState<ClarificationDraft | null>(null);
  const [failed, setFailed] = useState(false);
  const [lang, setLang] = useState<"en" | "ar">(locale);
  const [copy, setCopy] = useState<"copied" | "copyUnavailable" | null>(null);
  const fetchedFor = useRef<string | null>(null);
  // The first read has answered: until then a finished run needs no second read.
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .getClarifications(bidId)
      .then((view) => {
        if (cancelled || !view) return;
        setDraft(view.draft);
        if (view.draft) fetchedFor.current = view.draft.run_id;
        if (view.run?.status === "done") fetchedFor.current = view.run.id;
        if (view.run) put(view.run);
        setLoaded(true);
      })
      .catch(() => {
        if (cancelled) return;
        setFailed(true);
        setLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, [bidId, put]);

  // A run that has just finished: read its draft once.
  useEffect(() => {
    if (!loaded || !run || run.status !== "done" || fetchedFor.current === run.id) return;
    fetchedFor.current = run.id;
    let cancelled = false;
    tendersApi
      .getClarifications(bidId)
      .then((view) => {
        if (cancelled || !view) return;
        setDraft(view.draft);
        setFailed(false);
      })
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
    };
  }, [loaded, run, bidId]);

  if (failed && !draft) return <p className="text-sm text-muted">{t("loadFailed")}</p>;
  if (!draft) return null;
  const other = lang === "en" ? "ar" : "en";

  const copyText = async () => {
    const text = draft[lang];
    try {
      if (!navigator.clipboard?.writeText) throw new Error("no clipboard");
      await navigator.clipboard.writeText(text);
      setCopy("copied");
    } catch {
      setCopy("copyUnavailable");
    }
  };

  return (
    <div className="space-y-2" data-testid="clarifications">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-muted">
          {t("aiDraft")}
          {draft.drafted_at && (
            <>
              {" · "}
              <DualDate value={draft.drafted_at} timestamp />
            </>
          )}
          {draft.model ? ` · ${draft.model}` : ""}
        </p>
        <span className="flex flex-wrap items-center gap-2">
          <Button
            kind="ghost"
            onClick={() => {
              setLang(other);
              setCopy(null);
            }}
          >
            {t(other === "ar" ? "showArabic" : "showEnglish")}
          </Button>
          <Button kind="ghost" onClick={() => void copyText()}>
            {t("copy")}
          </Button>
        </span>
      </div>
      {copy && (
        <p role="status" className="text-sm text-muted">
          {t(copy)}
        </p>
      )}
      <div
        lang={lang}
        dir={lang === "ar" ? "rtl" : "ltr"}
        className="rounded-[var(--radius-ctl)] border border-line p-4 whitespace-pre-line"
        data-testid="clarifications-text"
      >
        {draft[lang]}
      </div>
    </div>
  );
}
