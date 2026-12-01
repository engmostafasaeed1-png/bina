"use client";

import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Pill } from "@/components/ui/Pill";
import type { Tone } from "@/lib/status";
import type { AgentActionStatus, AgentActionView } from "@/lib/tenders-api";

import { estimateUsd } from "./ai-parts";

const STATUS_TONE: Record<AgentActionStatus, Tone> = {
  proposed: "amber",
  confirmed: "lapis",
  cancelled: "grey",
  done: "green",
  failed: "red",
};

const KNOWN_TOOLS = [
  "run_levelling",
  "run_check",
  "run_risk_check",
  "explain_outliers",
  "draft_clarifications",
  "draft_recommendation",
];
const KNOWN_FIELDS = ["bid_ref", "bid_id"];

/** A value of the action's input in plain words (a nested value as compact JSON). */
function said(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return JSON.stringify(value);
}

/**
 * A run the agent proposed: what it is, its full input in words, the estimate, and Confirm /
 * Cancel for an editor (a reader sees that it waits for one). When the agent had read bidder or
 * web text before proposing it, the card says to check it: the proposal may come from that
 * text, and only a person's click ever runs it.
 */
export function AgentActionCard({
  action,
  canEdit,
  decided = false,
  busy,
  onConfirm,
  onCancel,
}: {
  action: AgentActionView;
  canEdit: boolean;
  /** The tender is awarded or cancelled: nothing can be run on it (the API answers 409
   * `tender_decided`), so there is no Confirm; Cancel stays. */
  decided?: boolean;
  busy: boolean;
  onConfirm: (action: AgentActionView) => void;
  onCancel: (action: AgentActionView) => void;
}) {
  const t = useTranslations("tenders.agent.action");
  const tDeep = useTranslations("tenders.deep");
  const title = KNOWN_TOOLS.includes(action.tool) ? t(`tools.${action.tool}`) : action.tool;
  const fields = Object.entries(action.input ?? {});
  const usd = estimateUsd(action.estimate?.usd);
  const rulesOnly = action.tool === "run_levelling";
  const headingId = `action-${action.id}`;

  return (
    <section
      aria-labelledby={headingId}
      className="space-y-2 rounded-[var(--radius-ctl)] border border-line bg-surface p-3"
      data-testid="action-card"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id={headingId} className="text-sm font-semibold">
          {t("heading")}: {title}
        </h3>
        <Pill tone={STATUS_TONE[action.status] ?? "grey"}>{t(`status.${action.status}`)}</Pill>
      </div>
      <div className="text-sm">
        <p className="text-xs text-muted">{t("input")}</p>
        {fields.length === 0 ? (
          <p>{t("wholeTender")}</p>
        ) : (
          <dl
            className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-3"
            data-testid="action-input"
          >
            {fields.map(([key, value]) => (
              <div key={key} className="contents">
                <dt className="text-muted">
                  {KNOWN_FIELDS.includes(key) ? t(`fields.${key}`) : key}
                </dt>
                <dd dir="auto" className="break-all">
                  {said(value)}
                </dd>
              </div>
            ))}
          </dl>
        )}
      </div>
      {action.untrusted_context && (
        <p role="note" className="text-sm font-medium text-on-amber" data-testid="untrusted">
          {t("untrusted")}
        </p>
      )}
      <p className="text-sm text-muted tabular-nums" data-testid="action-estimate">
        {rulesOnly ? t("rulesOnly") : usd !== null ? tDeep("estimate", { usd }) : null}
      </p>
      {action.status === "proposed" &&
        (canEdit ? (
          <div className="flex flex-wrap items-center gap-2">
            {decided ? (
              <p className="text-sm text-muted" data-testid="action-decided">
                {t("decided")}
              </p>
            ) : (
              <Button kind="brass" disabled={busy} onClick={() => onConfirm(action)}>
                {t("confirm")}
              </Button>
            )}
            <Button kind="ghost" disabled={busy} onClick={() => onCancel(action)}>
              {t("cancel")}
            </Button>
          </div>
        ) : (
          <p className="text-sm text-muted">{t("waiting")}</p>
        ))}
    </section>
  );
}
