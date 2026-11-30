"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { DualDate } from "@/components/pmo/DualDate";
import { Money } from "@/components/pmo/Money";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { TABLE_CLASS, TD_CLASS, TH_CLASS } from "@/components/ui/DataTable";
import { Field, FIELD_BASE } from "@/components/ui/Field";
import { Pill } from "@/components/ui/Pill";
import { SkeletonCards } from "@/components/ui/Skeleton";
import {
  latestRun,
  RANK_BASES,
  rankedBids,
  RUN_FAILURE_CODES,
  RUN_RUNNING,
  tendersApi,
  useTenderError,
  type LevellingView,
  type RankBasis,
  type RecommendationDraft,
  type TenderView,
} from "@/lib/tenders-api";

import { Estimate, useAiEstimate } from "./ai-parts";
import { useNumber, useRankingCheckText } from "./parts";
import { useAiRuns } from "./useAiRuns";

const FAILURE_CODES: readonly string[] = RUN_FAILURE_CODES;
const KINDS = ["tender_recommendation"] as const;

/** A score or weight as typed: a number from 0 to 100, else null. */
function percent(text: string): string | null {
  const v = text.trim();
  if (!/^\d+(\.\d+)?$/.test(v)) return null;
  return Number(v) <= 100 ? v : null;
}

const same = (a: string | null, b: string | null) =>
  a === b || (a !== null && b !== null && Number(a) === Number(b));

/**
 * The award recommendation: the commercial weight and each bidder's technical score (an editor
 * changes them and the API ranks again), the total the ranking uses (the corrected total, or the
 * normalised one with the plugged rates; an editor switches it), the ranking from the API's
 * scores with both totals and their commercial scores, the ranking check of each bid flagged
 * unbalanced (would its rank change if priced at the median section totals), the AI's drafts in
 * English and Arabic, and the award itself, which asks to confirm, names the bidder and says
 * it cannot be undone. Once awarded, the tab shows the winner and no controls.
 */
export function RecommendationTab({
  tender,
  canEdit,
  onTender,
}: {
  tender: TenderView;
  canEdit: boolean;
  onTender: (view: TenderView) => void;
}) {
  const t = useTranslations("tenders.recommendation");
  const toNotice = useTenderError();
  const number = useNumber();
  const [view, setView] = useState<LevellingView | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [weight, setWeight] = useState(tender.commercial_weight);
  const [scores, setScores] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [invalid, setInvalid] = useState(false);
  const [basisSaving, setBasisSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .getLevelling(tender.id)
      .then((v) => {
        if (cancelled) return;
        setView(v);
        setScores(Object.fromEntries(v.bids.map((b) => [b.bidder_id, b.technical_score ?? ""])));
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [tender.id, toNotice]);

  const decided = tender.status === "awarded" || tender.status === "cancelled";
  const editable = canEdit && !decided;
  const winner = tender.bidders.find((b) => b.id === tender.awarded_bidder_id) ?? null;

  const save = async () => {
    if (view === null) return;
    const w = percent(weight);
    const typed = view.bids.map((b) => ({ b, text: (scores[b.bidder_id] ?? "").trim() }));
    if (w === null || typed.some(({ text }) => text !== "" && percent(text) === null)) {
      setInvalid(true);
      return;
    }
    setInvalid(false);
    setSaving(true);
    setError(null);
    try {
      if (!same(w, tender.commercial_weight)) {
        onTender(await tendersApi.updateTender(tender.id, { commercial_weight: w }));
      }
      for (const { b, text } of typed) {
        if (text !== "" && !same(text, b.technical_score)) {
          await tendersApi.updateBidder(b.bidder_id, { technical_score: text });
        }
      }
      setView(await tendersApi.getLevelling(tender.id));
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setSaving(false);
    }
  };

  const changeBasis = async (basis: RankBasis) => {
    setBasisSaving(true);
    setError(null);
    try {
      onTender(await tendersApi.updateTender(tender.id, { rank_basis: basis }));
      setView(await tendersApi.getLevelling(tender.id));
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBasisSaving(false);
    }
  };

  const ranked = view ? rankedBids(view) : [];
  const basis: RankBasis = view?.rank_basis ?? tender.rank_basis;

  return (
    <div className="space-y-4">
      <Card as="section" className="space-y-4 p-5" aria-labelledby="ranking-heading">
        <div className="max-w-prose space-y-1">
          <h2 id="ranking-heading" className="font-display text-lg font-semibold">
            {t("heading")}
          </h2>
          <p className="text-sm text-muted">{t("intro")}</p>
        </div>
        {tender.status === "awarded" && winner && (
          <p role="status" className="flex flex-wrap items-center gap-2" data-testid="awarded">
            <Pill tone="green">{t("awarded")}</Pill>
            <span dir="auto" className="font-medium">
              {t("awardedTo", { name: winner.name })}
            </span>
          </p>
        )}
        {error && <Notice notice={error} />}
        {view === null && !error && <SkeletonCards />}
        {view !== null && view.bids.length === 0 && (
          <p className="text-sm text-muted">{t("noBids")}</p>
        )}
        {view !== null && view.bids.length > 0 && (
          <>
            {editable ? (
              <Field
                label={t("weight")}
                hint={t("weightHint")}
                type="number"
                min={0}
                max={100}
                step="any"
                inputMode="decimal"
                value={weight}
                onChange={(e) => setWeight(e.target.value)}
                wrapperClassName="max-w-48"
              />
            ) : (
              <p className="text-sm">
                {t("weightShown", { weight: number(view.commercial_weight) })}
              </p>
            )}
            {editable ? (
              <fieldset className="space-y-1" data-testid="rank-basis">
                <legend className="text-sm font-medium">{t("basis.label")}</legend>
                <div className="flex flex-wrap gap-4">
                  {RANK_BASES.map((b) => (
                    <label key={b} className="flex items-center gap-2 text-sm">
                      <input
                        type="radio"
                        name="rank-basis"
                        value={b}
                        checked={basis === b}
                        disabled={basisSaving}
                        onChange={() => void changeBasis(b)}
                      />
                      {t(`basis.${b}`)}
                    </label>
                  ))}
                </div>
                <p className="text-xs text-muted">{t("basis.hint")}</p>
              </fieldset>
            ) : (
              <p className="text-sm" data-testid="rank-basis">
                {t("basis.shown", { basis: t(`basis.${basis}`) })}
              </p>
            )}
            <div className="overflow-x-auto">
              <table className={TABLE_CLASS} data-testid="ranking">
                <caption className="sr-only">{t("caption")}</caption>
                <thead>
                  <tr>
                    <th scope="col" className={TH_CLASS}>
                      {t("columns.rank")}
                    </th>
                    <th scope="col" className={TH_CLASS}>
                      {t("columns.bidder")}
                    </th>
                    <th scope="col" className={`${TH_CLASS} text-end`}>
                      {t("columns.total")}
                    </th>
                    <th scope="col" className={`${TH_CLASS} text-end`}>
                      {t("columns.normalised")}
                    </th>
                    <th scope="col" className={`${TH_CLASS} text-end`}>
                      {t("columns.commercial")}
                    </th>
                    <th scope="col" className={`${TH_CLASS} text-end`}>
                      {t("columns.technical")}
                    </th>
                    <th scope="col" className={`${TH_CLASS} text-end`}>
                      {t("columns.overall")}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {ranked.map((b) => {
                    const s = view.scores[b.bid_id];
                    return (
                      <tr key={b.bid_id} data-testid="ranking-row">
                        <td className={`${TD_CLASS} tabular-nums`}>
                          {s?.rank != null ? number(s.rank) : "—"}
                        </td>
                        <th scope="row" className={`${TD_CLASS} text-start font-medium`}>
                          <span dir="auto">{b.name}</span>
                        </th>
                        <td className={`${TD_CLASS} text-end`} data-testid="ranking-corrected">
                          <Money
                            amount={view.totals[b.bid_id]?.corrected}
                            currency={view.currency}
                          />
                          <span className="block text-xs text-muted tabular-nums">
                            {t("scoreLine", { score: number(s?.commercial_corrected) || "—" })}
                          </span>
                        </td>
                        <td className={`${TD_CLASS} text-end`} data-testid="ranking-normalised">
                          <Money
                            amount={view.totals[b.bid_id]?.normalised}
                            currency={view.currency}
                          />
                          <span className="block text-xs text-muted tabular-nums">
                            {t("scoreLine", { score: number(s?.commercial_normalised) || "—" })}
                          </span>
                        </td>
                        <td className={`${TD_CLASS} text-end tabular-nums`}>
                          {number(s?.commercial)}
                        </td>
                        <td className={`${TD_CLASS} text-end tabular-nums`}>
                          {editable ? (
                            <input
                              type="number"
                              min={0}
                              max={100}
                              step="any"
                              inputMode="decimal"
                              aria-label={t("scoreFor", { name: b.name })}
                              className={`${FIELD_BASE} w-24 text-end`}
                              value={scores[b.bidder_id] ?? ""}
                              onChange={(e) =>
                                setScores((all) => ({ ...all, [b.bidder_id]: e.target.value }))
                              }
                            />
                          ) : (
                            number(s?.technical)
                          )}
                        </td>
                        <td className={`${TD_CLASS} text-end font-medium tabular-nums`}>
                          {number(s?.overall)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {editable && (
              <div className="flex flex-wrap items-center gap-3">
                <Button kind="ghost" onClick={save} disabled={saving}>
                  {saving ? t("saving") : t("save")}
                </Button>
                {invalid && (
                  <p role="alert" className="text-sm text-on-red">
                    {t("range")}
                  </p>
                )}
              </div>
            )}
          </>
        )}
      </Card>
      {view !== null && <RankingChecks view={view} />}
      <DraftCard tender={tender} canEdit={editable} />
      {editable && view !== null && view.bids.length > 0 && (
        <AwardCard
          tender={tender}
          choices={ranked.map((b) => ({ id: b.bidder_id, name: b.name }))}
          onTender={onTender}
        />
      )}
    </div>
  );
}

/**
 * One card per bid flagged unbalanced: whether its rank would change if its sections were
 * priced at the median section totals, with its total now and at those rates. Nothing when no
 * bid is flagged (or its finding was dismissed).
 */
function RankingChecks({ view }: { view: LevellingView }) {
  const t = useTranslations("tenders.rankingCheck");
  const text = useRankingCheckText();
  const checks = view.bids.flatMap((b) => {
    const check = view.ranking_checks?.[b.bid_id];
    return check ? [{ bid: b, check }] : [];
  });
  if (checks.length === 0) return null;
  return (
    <section className="space-y-3" aria-labelledby="ranking-check-heading">
      <div className="max-w-prose space-y-1">
        <h2 id="ranking-check-heading" className="font-display text-lg font-semibold">
          {t("heading")}
        </h2>
        <p className="text-sm text-muted">{t("intro")}</p>
      </div>
      {checks.map(({ bid, check }) => {
        const { line, totals } = text(check, bid.name, view.currency);
        return (
          <Card
            key={bid.bid_id}
            className="flex flex-wrap items-start gap-3 p-4"
            data-testid="ranking-check"
            data-changed={check.changed}
          >
            <Pill tone={check.changed ? "amber" : "green"}>{t("heading")}</Pill>
            <div className="min-w-0 flex-1 space-y-1">
              <p className="font-medium" dir="auto">
                {line}
              </p>
              <p className="text-sm text-muted tabular-nums">{totals}</p>
            </div>
          </Card>
        );
      })}
    </section>
  );
}

/**
 * The AI's drafts, queued with "Draft recommendation" and polled while the run goes; shown in
 * the user's language with a switch to the other one.
 */
function DraftCard({ tender, canEdit }: { tender: TenderView; canEdit: boolean }) {
  const t = useTranslations("tenders.recommendation");
  const tFailed = useTranslations("tenders.failed");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = useTenderError();
  const { runs, put, refresh, stalled, resume } = useAiRuns(tender.id, KINDS);
  const usd = useAiEstimate(canEdit ? tender.id : null);
  const [draft, setDraft] = useState<RecommendationDraft | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [lang, setLang] = useState<"en" | "ar">(locale);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [starting, setStarting] = useState(false);
  const fetchedFor = useRef<string | null>(null);

  const run = runs ? latestRun(runs, "tender_recommendation") : null;
  const running = run !== null && RUN_RUNNING.includes(run.status);

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .getRecommendation(tender.id)
      .then((rec) => {
        if (cancelled) return;
        setDraft(rec.draft);
        if (rec.run) put(rec.run);
        if (rec.draft) fetchedFor.current = rec.draft.run_id;
        setLoaded(true);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(toNotice(err));
        setLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, [tender.id, toNotice, put]);

  // A run that has just finished: read its drafts once.
  useEffect(() => {
    if (!run || run.status !== "done" || fetchedFor.current === run.id) return;
    fetchedFor.current = run.id;
    let cancelled = false;
    tendersApi
      .getRecommendation(tender.id)
      .then((rec) => !cancelled && setDraft(rec.draft))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [run, tender.id, toNotice]);

  const start = async () => {
    setStarting(true);
    setError(null);
    try {
      put(await tendersApi.runRecommendation(tender.id));
    } catch (err) {
      setError(toNotice(err));
      void refresh();
    } finally {
      setStarting(false);
    }
  };

  const failure = (code: string | null) =>
    code && FAILURE_CODES.includes(code) ? tFailed(code) : tFailed("generic");
  const other = lang === "en" ? "ar" : "en";

  return (
    <Card as="section" className="space-y-4 p-5" aria-labelledby="draft-heading">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-prose space-y-1">
          <h2 id="draft-heading" className="font-display text-lg font-semibold">
            {t("draftHeading")}
          </h2>
          <p className="text-sm text-muted">{t("draftIntro")}</p>
        </div>
        {canEdit && (
          <span className="flex flex-wrap items-center gap-2">
            <Button kind="brass" onClick={start} disabled={running || starting}>
              {t("draft")}
            </Button>
            <Estimate usd={usd.tender_recommendation} />
          </span>
        )}
      </div>
      <div role="status" className="text-sm">
        {run?.status === "queued" && <p>{t("queued")}</p>}
        {run?.status === "running" && <p>{t("running")}</p>}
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
      {loaded && draft === null && !running && <p className="text-sm text-muted">{t("noDraft")}</p>}
      {draft && (
        <div className="space-y-2">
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
            <Button kind="ghost" onClick={() => setLang(other)}>
              {t(other === "ar" ? "showArabic" : "showEnglish")}
            </Button>
          </div>
          <div
            lang={lang}
            dir={lang === "ar" ? "rtl" : "ltr"}
            className="rounded-[var(--radius-ctl)] border border-line p-4 whitespace-pre-line"
            data-testid="draft-text"
          >
            {draft[lang]}
          </div>
        </div>
      )}
    </Card>
  );
}

function AwardCard({
  tender,
  choices,
  onTender,
}: {
  tender: TenderView;
  /** Bidders with a bid, best ranked first. */
  choices: { id: string; name: string }[];
  onTender: (view: TenderView) => void;
}) {
  const t = useTranslations("tenders.recommendation");
  const toNotice = useTenderError();
  const [chosen, setChosen] = useState(choices[0]?.id ?? "");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const name = choices.find((c) => c.id === chosen)?.name ?? "";

  const award = async () => {
    setBusy(true);
    setError(null);
    try {
      onTender(
        await tendersApi.updateTender(tender.id, {
          status: "awarded",
          awarded_bidder_id: chosen,
        }),
      );
      setConfirming(false);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card as="section" className="space-y-3 p-5" aria-labelledby="award-heading">
      <h2 id="award-heading" className="font-display text-lg font-semibold">
        {t("awardHeading")}
      </h2>
      <div className="flex flex-wrap items-end gap-3">
        <Field
          as="select"
          label={t("winner")}
          value={chosen}
          onChange={(e) => {
            setChosen(e.target.value);
            setConfirming(false);
          }}
          wrapperClassName="min-w-64"
        >
          {choices.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </Field>
        {!confirming && (
          <Button kind="brass" onClick={() => setConfirming(true)} disabled={!chosen}>
            {t("award")}
          </Button>
        )}
      </div>
      {confirming && (
        <div
          role="alertdialog"
          aria-labelledby="award-confirm"
          className="space-y-3 rounded-[var(--radius-ctl)] border border-line bg-tint-amber p-4"
        >
          <p id="award-confirm" className="text-on-amber">
            {t("confirm", { name })}
          </p>
          <div className="flex flex-wrap gap-2">
            <Button kind="brass" onClick={award} disabled={busy}>
              {t("confirmAward", { name })}
            </Button>
            <Button kind="ghost" onClick={() => setConfirming(false)} disabled={busy}>
              {t("cancel")}
            </Button>
          </div>
        </div>
      )}
      {error && <Notice notice={error} />}
    </Card>
  );
}
