"use client";

import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Pill } from "@/components/ui/Pill";
import type { Tone } from "@/lib/status";
import {
  RUN_FAILURE_CODES,
  type AgentActionView,
  type AgentFigureFlag,
  type AgentMessageView,
  type AgentReviewView,
} from "@/lib/tenders-api";

import { AgentActionCard } from "./AgentActionCard";

const FAILURE_CODES: readonly string[] = RUN_FAILURE_CODES;
const STOP_NOTES = ["budget_reached", "max_steps"];
const KNOWN_TOOLS = [
  "get_levelling",
  "get_item",
  "list_findings",
  "get_finding",
  "read_document",
  "search_documents",
  "get_bid",
  "get_scores",
  "search_past_tenders",
  "get_past_rates",
  "get_bidder_history",
  "search_web",
  "get_market_signals",
  "calculate",
  "run_levelling",
  "run_check",
  "run_risk_check",
  "explain_outliers",
  "draft_clarifications",
  "draft_recommendation",
];

const VERDICT_TONE: Record<AgentReviewView["verdict"], Tone> = {
  agrees: "green",
  disagrees: "red",
  unsure: "amber",
};

const ARABIC = /[؀-ۿ]/;

/** A text's language for `lang`/`dir`: Arabic when it has Arabic letters, else `fallback`. */
export function textLanguage(text: string, fallback: "en" | "ar" = "en"): "en" | "ar" {
  if (ARABIC.test(text)) return "ar";
  return /[A-Za-z]/.test(text) ? "en" : fallback;
}

/** One tool call of a turn, for its chip. */
export type StepChip = { id: string; tool: string; failed: boolean; label?: string };

/** The tool calls of a finished (or saved) turn, in order, each marked if its result was an
 * error. */
export function stepsOf(message: AgentMessageView): StepChip[] {
  const steps = message.content.steps ?? [];
  const failed = new Set<string>();
  for (const step of steps) {
    for (const r of step.tool_results ?? []) if (r.is_error) failed.add(r.call_id);
  }
  return steps.flatMap((step) =>
    (step.tool_calls ?? []).map((call) => ({
      id: call.id,
      tool: call.name,
      failed: failed.has(call.id),
    })),
  );
}

/**
 * The answer cut into plain runs and flagged sentences. The flags' offsets count characters
 * as the backend does (code points), so an emoji or other astral character before a flag does
 * not shift it. Overlapping or out-of-range flags are skipped.
 */
export function flagSegments(
  text: string,
  flags: readonly AgentFigureFlag[],
): { text: string; flag: AgentFigureFlag | null }[] {
  const chars = Array.from(text);
  const out: { text: string; flag: AgentFigureFlag | null }[] = [];
  let at = 0;
  for (const flag of [...flags].sort((a, b) => a.start - b.start)) {
    if (flag.start < at || flag.end <= flag.start || flag.end > chars.length) continue;
    if (flag.start > at) out.push({ text: chars.slice(at, flag.start).join(""), flag: null });
    out.push({ text: chars.slice(flag.start, flag.end).join(""), flag });
    at = flag.end;
  }
  if (at < chars.length) out.push({ text: chars.slice(at).join(""), flag: null });
  return out;
}

/** The text of an answer with its unverified figures underlined, each with its tooltip. */
function FlaggedText({ text, flags }: { text: string; flags: readonly AgentFigureFlag[] }) {
  const t = useTranslations("tenders.agent");
  return (
    <p className="whitespace-pre-line">
      {flagSegments(text, flags).map((seg, i) =>
        seg.flag ? (
          <span
            key={i}
            tabIndex={0}
            title={t("flag")}
            data-testid="figure-flag"
            className="underline decoration-amber decoration-wavy decoration-2 underline-offset-4 focus-visible:outline-2 focus-visible:outline-lapis"
          >
            {seg.text}
            <span className="sr-only"> ({t("flag")})</span>
          </span>
        ) : (
          <span key={i}>{seg.text}</span>
        ),
      )}
    </p>
  );
}

/** The turn's tool calls as chips, folded behind a "N steps" toggle (open while streaming). */
function StepChips({ steps, open: startOpen }: { steps: readonly StepChip[]; open: boolean }) {
  const t = useTranslations("tenders.agent");
  const [toggled, setToggled] = useState<boolean | null>(null);
  const listId = useId();
  if (steps.length === 0) return null;
  const open = toggled ?? startOpen;
  return (
    <div className="space-y-1" data-testid="steps">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setToggled(!open)}
        className="text-xs font-medium text-lapis underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-lapis"
      >
        {t("steps", { count: steps.length })}
      </button>
      {open && (
        <ul id={listId} className="flex flex-wrap gap-1.5">
          {steps.map((s) => (
            <li
              key={s.id}
              title={s.label ?? s.tool}
              data-testid="step-chip"
              className={`rounded-full border px-2.5 py-0.5 text-xs ${
                s.failed ? "border-on-red text-on-red" : "border-line bg-surface-2"
              }`}
            >
              {KNOWN_TOOLS.includes(s.tool)
                ? t(`tools.${s.tool}`)
                : t("toolOther", { tool: s.tool })}
              {s.failed && <span> — {t("stepFailed")}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Every second opinion of an answer, its running state or failure, and the button to ask. */
function ReviewPanel({
  message,
  canEdit,
  busy,
  onReview,
}: {
  message: AgentMessageView;
  canEdit: boolean;
  busy: boolean;
  onReview: (message: AgentMessageView) => void;
}) {
  const t = useTranslations("tenders.agent.review");
  const tFailed = useTranslations("tenders.failed");
  const reviews = message.reviews ?? [];
  const running = message.review?.running ?? false;
  const failure = message.review?.error_code ?? null;
  if (reviews.length === 0 && !running && !failure && !canEdit) return null;
  return (
    <div className="space-y-2" data-testid="review-panel">
      {reviews.map((r) => {
        const lang = textLanguage(r.reasons);
        return (
          <div
            key={r.id}
            className="space-y-1 rounded-[var(--radius-ctl)] border border-line p-3 text-sm"
            data-testid="review"
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{t("heading")}</span>
              <Pill tone={VERDICT_TONE[r.verdict] ?? "grey"}>{t(`verdict.${r.verdict}`)}</Pill>
              {r.same_model && (
                <span title={t("sameModelHint")}>
                  <Pill tone="grey" data-testid="same-model">
                    {t("sameModel")}
                  </Pill>
                </span>
              )}
              <span className="text-xs text-muted">{t("by", { model: r.model })}</span>
            </div>
            <p lang={lang} dir={lang === "ar" ? "rtl" : "ltr"} className="whitespace-pre-line">
              {r.reasons}
            </p>
          </div>
        );
      })}
      <div role="status" className="text-sm">
        {running && <p>{t("running")}</p>}
        {!running && failure && (
          <p className="text-on-red">
            {FAILURE_CODES.includes(failure) ? tFailed(failure) : tFailed("generic")}
          </p>
        )}
      </div>
      {canEdit && !running && (
        <Button kind="ghost" disabled={busy} onClick={() => onReview(message)}>
          {t("ask")}
        </Button>
      )}
    </div>
  );
}

/** The live part of the turn being streamed: its text so far and its step events. */
export type LiveTurn = { messageId: string; text: string; steps: StepChip[] };

/**
 * One message of the conversation: a person's (their text) or the agent's turn (its steps, the
 * answer with unverified figures underlined, the model badge, a stop or failure note with Retry,
 * the actions it proposed and the second opinions). Each message carries its own `lang` and
 * `dir`, so an Arabic answer reads right to left in the English UI and the other way round.
 */
export function AgentMessage({
  message,
  live,
  actions,
  canEdit,
  decided = false,
  busy,
  onRetry,
  onConfirm,
  onCancel,
  onReview,
}: {
  message: AgentMessageView;
  live: LiveTurn | null;
  actions: readonly AgentActionView[];
  canEdit: boolean;
  /** The tender is decided: no Confirm (a second opinion is still allowed). */
  decided?: boolean;
  busy: boolean;
  /** Re-send the person's message of this turn; only given on the last failed turn. */
  onRetry?: () => void;
  onConfirm: (action: AgentActionView) => void;
  onCancel: (action: AgentActionView) => void;
  onReview: (message: AgentMessageView) => void;
}) {
  const t = useTranslations("tenders.agent");
  const tFailed = useTranslations("tenders.failed");

  if (message.role === "user") {
    const text = message.content.text ?? "";
    const lang = textLanguage(text);
    return (
      <li className="flex justify-end" data-testid="user-message">
        <div
          lang={lang}
          dir={lang === "ar" ? "rtl" : "ltr"}
          className="max-w-[85%] rounded-[var(--radius-ctl)] bg-tint-lapis px-4 py-2"
        >
          <p className="sr-only">{t("you")}</p>
          <p className="whitespace-pre-line">{text}</p>
        </div>
      </li>
    );
  }

  const streaming = message.status === "streaming";
  // Live events replace what was saved of the turn once they arrive (they start from its first).
  const text = live?.text || (message.content.text ?? "");
  const steps = live?.steps.length ? live.steps : stepsOf(message);
  const lang = textLanguage(text);
  const flags = streaming ? [] : (message.figure_flags ?? []);
  const stop = message.content.stop;
  const failed = message.status === "error" || message.status === "incomplete";
  const failure = message.error_code;

  return (
    <li className="space-y-2" data-testid="agent-message">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
        <span className="font-medium text-text">{t("agentName")}</span>
        {message.model && (
          <span title={message.provider ?? undefined} data-testid="model-badge">
            <Pill tone="lapis">{t("model", { model: message.model })}</Pill>
          </span>
        )}
      </div>
      <StepChips steps={steps} open={streaming} />
      <div
        lang={lang}
        dir={lang === "ar" ? "rtl" : "ltr"}
        aria-live="polite"
        aria-busy={streaming}
        className="space-y-2 border-s-2 border-s-lapis ps-3"
        data-testid="answer"
      >
        {text ? <FlaggedText text={text} flags={flags} /> : null}
        {streaming && <p className="text-sm text-muted">{t("working")}</p>}
      </div>
      {!streaming && text && <p className="text-xs text-muted">{t("aiAnswer")}</p>}
      {flags.length > 0 && (
        <p className="text-xs text-on-amber" data-testid="flags-note">
          {t("flagsNote", { count: flags.length })}
        </p>
      )}
      {message.status === "done" && stop && STOP_NOTES.includes(stop) && (
        <p className="text-sm text-on-amber">{t(`stop.${stop}`)}</p>
      )}
      {failed && (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-sm text-on-red">
          <p>
            {message.status === "incomplete" ? `${t("incomplete")} ` : ""}
            {failure && FAILURE_CODES.includes(failure) ? tFailed(failure) : tFailed("generic")}
          </p>
          {onRetry && (
            <Button kind="ghost" disabled={busy} onClick={onRetry}>
              {t("retry")}
            </Button>
          )}
        </div>
      )}
      {actions.map((a) => (
        <AgentActionCard
          key={a.id}
          action={a}
          canEdit={canEdit}
          decided={decided}
          busy={busy}
          onConfirm={onConfirm}
          onCancel={onCancel}
        />
      ))}
      {message.status === "done" && text && (
        <ReviewPanel message={message} canEdit={canEdit} busy={busy} onReview={onReview} />
      )}
    </li>
  );
}
