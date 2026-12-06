"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import {
  escalationApi,
  figureText,
  MAX_CLAUSE_CHARS,
  percentText,
  useEscalationError,
  type EscalationView,
  type SuggestionData,
} from "@/lib/escalation-api";

const POLL_MS = 2500;
const POLL_LIMIT = 48;

/**
 * "Suggest from the contract": paste the price adjustment clause, ask the AI for a proposal and
 * read it beside the form. A suggestion only fills the form when "Apply to form" is pressed, and
 * nothing is saved until the setup's own Save. The AI reads a clause for the setup that is saved,
 * so before the first Save the button asks for that first. Without a usable AI the job skips and
 * the screen says so.
 */
export function SuggestFromClause({
  projectId,
  saved,
  suggestion,
  onView,
  onApply,
}: {
  projectId: string;
  /** The setup is saved (the API needs it before it reads a clause). */
  saved: boolean;
  suggestion: EscalationView["suggestion"];
  onView: (view: EscalationView) => void;
  onApply: (suggestion: SuggestionData) => void;
}) {
  const t = useTranslations("escalation.suggest");
  const toNotice = useEscalationError();
  const locale = useLocale();
  const [clause, setClause] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [waiting, setWaiting] = useState(suggestion?.status === "pending");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const gone = useRef(false);

  useEffect(() => {
    gone.current = false;
    return () => {
      gone.current = true;
      if (timer.current) clearTimeout(timer.current);
    };
  }, []);

  function poll(tries: number) {
    timer.current = setTimeout(async () => {
      try {
        const view = await escalationApi.getEscalation(projectId);
        if (gone.current) return;
        onView(view);
        if (view.suggestion?.status !== "pending") {
          setWaiting(false);
          return;
        }
      } catch {
        // a failed read is tried again until the limit
      }
      if (gone.current) return;
      if (tries >= POLL_LIMIT) setWaiting(false);
      else poll(tries + 1);
    }, POLL_MS);
  }

  // A suggestion already running when the screen opens is followed to its end.
  useEffect(() => {
    if (suggestion?.status === "pending") {
      setWaiting(true);
      poll(1);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function ask() {
    setBusy(true);
    setError(null);
    try {
      await escalationApi.requestSuggestion(projectId, clause);
      setWaiting(true);
      poll(1);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  const s = waiting ? null : suggestion;
  const data = s?.status === "ready" ? s.suggestion : null;
  const tooLong = clause.length > MAX_CLAUSE_CHARS;

  return (
    <div className="space-y-3" data-testid="suggest-from-clause">
      <Field
        as="textarea"
        label={t("clause")}
        hint={t("clauseHint")}
        rows={6}
        dir="auto"
        value={clause}
        maxLength={MAX_CLAUSE_CHARS}
        onChange={(e) => setClause(e.target.value)}
        error={tooLong ? t("tooLong") : undefined}
        disabled={!saved}
      />
      <div className="flex flex-wrap items-center gap-3">
        <Button
          kind="ghost"
          disabled={!saved || busy || waiting || clause.trim() === "" || tooLong}
          onClick={() => void ask()}
        >
          {t("ask")}
        </Button>
        <span className="text-xs text-muted tabular-nums" data-testid="clause-count">
          {t("counter", { count: clause.length, max: MAX_CLAUSE_CHARS })}
        </span>
        {!saved && <span className="text-xs text-muted">{t("saveFirst")}</span>}
      </div>
      {waiting && (
        <p role="status" className={NOTICE.info}>
          {t("pending")}
        </p>
      )}
      {error && <Notice notice={error} />}
      {s?.status === "skipped" && (
        <p role="status" className={NOTICE.warn}>
          {t("skipped")}
        </p>
      )}
      {s?.status === "failed" && (
        <p role="alert" className={NOTICE.error}>
          {t("failed")}
        </p>
      )}
      {data && (
        <div
          className="space-y-3 rounded-[var(--radius-ctl)] border border-line p-3"
          data-testid="suggestion"
        >
          <h3 className="font-medium">{t("title")}</h3>
          <p className="text-sm text-muted">{t("notSaved")}</p>
          <dl className="grid gap-2 text-sm sm:grid-cols-2">
            <Row label={t("fixed")} value={figureText(data.fixed_portion)} />
            <Row
              label={t("lag")}
              value={data.lag_months === null ? "—" : String(data.lag_months)}
            />
            <Row label={t("threshold")} value={percentText(data.threshold_pct, locale) ?? "—"} />
            <Row
              label={t("mode")}
              value={data.threshold_mode ? t(`modes.${data.threshold_mode}`) : "—"}
            />
            <Row label={t("cap")} value={percentText(data.cap_pct, locale) ?? "—"} />
            <Row label={t("sum")} value={figureText(data.weights_sum)} />
          </dl>
          {data.base_date_rule && (
            <p className="text-sm">
              <span className="text-muted">{t("baseRule")} </span>
              <bdi>{data.base_date_rule}</bdi>
            </p>
          )}
          {data.items.length > 0 && (
            <ul aria-label={t("items")} className="space-y-1 text-sm">
              {data.items.map((item, i) => (
                <li key={i} className="flex flex-wrap justify-between gap-3">
                  <bdi>{item.description}</bdi>
                  <span className="tabular-nums" dir="ltr">
                    {item.weight}
                  </span>
                </li>
              ))}
            </ul>
          )}
          <p className="text-xs text-muted">{t("mapNote")}</p>
          <Button kind="brass" onClick={() => onApply(data)}>
            {t("apply")}
          </Button>
        </div>
      )}
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs font-medium text-muted">{label}</dt>
      <dd className="mt-0.5 tabular-nums">{value}</dd>
    </div>
  );
}
