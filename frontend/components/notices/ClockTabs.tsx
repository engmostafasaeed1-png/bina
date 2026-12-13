"use client";

import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
import { useId, useState } from "react";

import { CitationList } from "@/components/documents/CitationList";
import { Card } from "@/components/ui/Card";
import { Link } from "@/i18n/navigation";
import { formatDualDateTimeInZone } from "@/lib/hijri";
import {
  isTheirs,
  type ClockDetail,
  type DutyView,
  type EventView,
  type HistoryView,
  type StepView,
} from "@/lib/notices-api";

import { LatenessNote, ReminderFailedWarning, UrgencyBadge, useDaysLeftText } from "./DeadlineList";
import { useDualDate } from "./EventReview";
import { useReasonText } from "./reasonText";

export const CLOCK_TABS = ["general", "evidence", "draft", "history"] as const;
export type ClockTab = (typeof CLOCK_TABS)[number];

const link =
  "text-lapis underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-lapis";

type Props = {
  clock: ClockDetail;
  /** The clock's duty and event; undefined while loading, null when there is none. */
  duty: DutyView | null | undefined;
  event: EventView | null | undefined;
  ownerNames: Record<string, string>;
  /** The Letter draft tab's content. */
  draftPanel: React.ReactNode;
};

/**
 * The clock detail tabs: General, Evidence, Letter draft and History. `?tab=<name>` in the
 * address opens on that tab when the clock shows it (a claim's "Open the reply draft" links to
 * `?tab=draft`); otherwise on General.
 */
export function ClockTabs({ clock, duty, event, ownerNames, draftPanel }: Props) {
  const t = useTranslations("clock.tabs");
  const baseId = useId();
  // A watching clock (the other side's notice) has no letter of ours to draft.
  const tabs: readonly ClockTab[] = isTheirs(clock)
    ? CLOCK_TABS.filter((name) => name !== "draft")
    : CLOCK_TABS;
  // Null outside the app router's context (some tests render the tabs bare).
  const asked = useSearchParams()?.get("tab");
  const [tab, setTab] = useState<ClockTab>(() => tabs.find((name) => name === asked) ?? "general");

  function onKeyDown(e: React.KeyboardEvent) {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    // Arrow keys follow the reading direction: in Arabic, ArrowLeft is "next".
    const rtl = getComputedStyle(e.currentTarget).direction === "rtl";
    const i = tabs.indexOf(tab) + (rtl ? -step : step);
    const next = tabs[(i + tabs.length) % tabs.length];
    setTab(next);
    document.getElementById(`${baseId}-tab-${next}`)?.focus(); // focus follows the selection
  }

  return (
    <div className="space-y-4">
      <div
        role="tablist"
        aria-label={t("label")}
        onKeyDown={onKeyDown}
        className="flex flex-wrap gap-1 border-b border-line"
      >
        {tabs.map((name) => (
          <button
            key={name}
            type="button"
            role="tab"
            id={`${baseId}-tab-${name}`}
            aria-selected={tab === name}
            aria-controls={tab === name ? `${baseId}-panel-${name}` : undefined}
            tabIndex={tab === name ? 0 : -1}
            onClick={() => setTab(name)}
            className={`-mb-px border-b-[3px] px-3 py-2 text-sm focus-visible:outline-2 focus-visible:outline-lapis ${
              tab === name ? "border-b-lapis font-medium" : "border-b-transparent text-muted"
            }`}
          >
            {t(name)}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`${baseId}-panel-${tab}`} aria-labelledby={`${baseId}-tab-${tab}`}>
        {tab === "general" && (
          <GeneralPanel clock={clock} duty={duty} event={event} ownerNames={ownerNames} />
        )}
        {tab === "evidence" && <EvidencePanel clock={clock} duty={duty} event={event} />}
        {tab === "draft" && tabs.includes("draft") && draftPanel}
        {tab === "history" && <HistoryPanel clock={clock} ownerNames={ownerNames} />}
      </div>
    </div>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-1 sm:grid-cols-[12rem_1fr]">
      <dt className="text-sm text-muted">{label}</dt>
      <dd className="space-y-1 text-sm">{children}</dd>
    </div>
  );
}

function usePeriodText(): (duty: DutyView) => string | null {
  const t = useTranslations("clock.periods");
  return (duty) => {
    if (duty.immediate) return t("immediate");
    if (duty.period_value === null || duty.period_unit === null) return null;
    const key =
      duty.period_unit === "months"
        ? `months_${duty.month_calendar ?? "gregorian"}`
        : duty.period_unit;
    return t(key, { count: duty.period_value });
  };
}

type PanelProps = Pick<Props, "clock" | "duty" | "event">;

function GeneralPanel({ clock, duty, event, ownerNames }: PanelProps & Pick<Props, "ownerNames">) {
  const t = useTranslations("clock");
  const td = useTranslations("deadlines");
  const locale = useLocale();
  const dual = useDualDate();
  const daysText = useDaysLeftText();
  const periodText = usePeriodText();
  const reasonText = useReasonText();
  const ar = locale === "ar";
  const theirs = isTheirs(clock);
  const dateOf = (iso: string) => dual(iso) ?? td("dateOutOfRange");
  const period = duty ? periodText(duty) : null;

  return (
    <dl className="space-y-4" data-testid="general">
      {(clock.failed_reminders ?? 0) > 0 && (
        <Row label={t("tabs.history")}>
          <ReminderFailedWarning count={clock.failed_reminders} />
        </Row>
      )}
      <Row label={t("general.duty")}>
        <p className="font-medium">
          {t("general.clause", { clause: clock.clause_ref, title: clock.title })}
        </p>
        <p>
          {t("general.kind")}: {t(theirs ? `theirKinds.${clock.kind}` : `kinds.${clock.kind}`)}
        </p>
        {period && (
          <p>
            {t("general.period")}: {period}
          </p>
        )}
        {duty?.from_party && duty.to_party && (
          <p dir="auto">{t("general.parties", { from: duty.from_party, to: duty.to_party })}</p>
        )}
        {duty?.consequence && (
          <p dir="auto">
            {t("general.consequence")}: {duty.consequence}
          </p>
        )}
      </Row>
      <Row label={t("general.event")}>
        {clock.event_id === null ? (
          <p>
            {t("general.noEvent")}{" "}
            {clock.parent_clock_id && (
              <Link href={`/notices/${clock.parent_clock_id}`} className={link}>
                {t("general.parent")}
              </Link>
            )}
          </p>
        ) : event ? (
          <>
            <p dir="auto">{event.what}</p>
            {event.event_date && (
              <p className="tabular-nums">
                {t("general.eventDate", { date: dateOf(event.event_date) })}
              </p>
            )}
          </>
        ) : null}
      </Row>
      <Row label={t("general.start")}>
        <p className="tabular-nums">
          {clock.start_date ? dateOf(clock.start_date) : t("general.noStart")}
        </p>
        <p className="text-muted">
          {t("general.startReason")}{" "}
          <bdi data-testid="start-reason">
            {reasonText(
              clock.start_reason,
              clock.start_reason_code ? [clock.start_reason_code] : null,
            )}
          </bdi>
        </p>
      </Row>
      <Row label={t("general.due")}>
        <p className="flex flex-wrap items-center gap-2">
          <span className="font-medium tabular-nums">
            {(ar ? clock.due_dual_ar : clock.due_dual_en) ?? t("general.noStart")}
          </span>
          {(clock.status === "running" || clock.status === "proposed") &&
            clock.urgency &&
            clock.days_left !== null && (
              <>
                <UrgencyBadge urgency={clock.urgency} theirs={theirs} />
                <span className="tabular-nums">{daysText(clock.days_left, theirs)}</span>
              </>
            )}
        </p>
        {clock.falls_on_non_working_day && (
          <p data-testid="non-working-day" className="font-medium">
            <span aria-hidden="true">⚠ </span>
            {td("nonWorkingDay")}
          </p>
        )}
      </Row>
      <Row label={t("general.calculation")}>
        <p data-testid="calculation">{ar ? clock.explanation_ar : clock.explanation_en}</p>
      </Row>
      <Row label={t("general.owner")}>
        <p>{ownerNames[clock.owner_user_id] ?? clock.owner_user_id}</p>
      </Row>
      {clock.status === "received" && (
        <Row label={t("statuses.received")}>
          {clock.received_on && (
            <p className="tabular-nums">
              {t("general.receivedOn", { date: dateOf(clock.received_on) })}
            </p>
          )}
          <LatenessNote lateBy={clock.late_by_days} />
        </Row>
      )}
      {clock.sent_on && (
        <Row label={t("statuses.sent")}>
          <p className="tabular-nums">{t("general.sentOn", { date: dateOf(clock.sent_on) })}</p>
          {clock.signed_copy_document_id && (
            <Link href={`/documents/${clock.signed_copy_document_id}`} className={link}>
              {t("general.signedCopy")}
            </Link>
          )}
        </Row>
      )}
      {clock.withdraw_reason && (
        <Row label={t("statuses.withdrawn")}>
          <p>
            {t("general.withdrawnBecause")} <bdi>{clock.withdraw_reason}</bdi>
          </p>
        </Row>
      )}
    </dl>
  );
}

function EvidencePanel({ clock, duty, event }: PanelProps) {
  const t = useTranslations("clock.evidence");
  const loading = duty === undefined || (clock.event_id !== null && event === undefined);
  return (
    <div className="space-y-6" data-testid="evidence">
      {loading && <p className="text-sm text-muted">{t("loading")}</p>}
      {duty !== undefined && (
        <section className="space-y-2">
          <h3 className="font-medium">{t("duty")}</h3>
          {duty && duty.citations.length > 0 ? (
            <CitationList citations={duty.citations} openAtPage />
          ) : (
            <p className="text-sm text-muted">{t("none")}</p>
          )}
        </section>
      )}
      {clock.event_id !== null && event !== undefined && (
        <section className="space-y-2">
          <h3 className="font-medium">{t("event")}</h3>
          {event && event.citations.length > 0 ? (
            <CitationList citations={event.citations} openAtPage />
          ) : event?.source === "manual" ? (
            <p className="text-sm text-muted">{t("manual")}</p>
          ) : (
            <p className="text-sm text-muted">{t("none")}</p>
          )}
        </section>
      )}
    </div>
  );
}

/** Day (both calendars) and time of a timestamp in the tenant's time zone `timeZone`. */
export function useZonedTimestamp(timeZone: string): (timestamp: string) => string {
  const locale = useLocale() === "ar" ? "ar" : "en";
  return (timestamp) => {
    try {
      return formatDualDateTimeInZone(timestamp, locale, timeZone);
    } catch {
      return timestamp;
    }
  };
}

/**
 * Every reminder step with its status and reason (skipped, cancelled and failed steps
 * included; a system reason in the user's language, anything else as given), then the
 * clock's audit trail.
 */
export function HistoryPanel({
  clock,
  ownerNames,
}: {
  clock: ClockDetail;
  ownerNames: Record<string, string>;
}) {
  const t = useTranslations("clock.history");
  const when = useZonedTimestamp(clock.timezone);
  const generations = new Set(clock.steps.map((s) => s.generation)).size;
  return (
    <div className="space-y-6" data-testid="history">
      <p data-testid="time-zone" className="text-xs text-muted">
        {t("timesIn", { zone: clock.timezone })}
      </p>
      <section className="space-y-2">
        <h3 className="font-medium">{t("steps")}</h3>
        {clock.steps.length === 0 ? (
          <p className="text-sm text-muted">{t("noSteps")}</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-start text-sm">
              <thead className="text-xs text-muted">
                <tr>
                  <th className="p-2 text-start font-normal">{t("step")}</th>
                  <th className="p-2 text-start font-normal">{t("sendAt")}</th>
                  <th className="p-2 text-start font-normal">{t("status")}</th>
                  <th className="p-2 text-start font-normal">{t("reason")}</th>
                  <th className="p-2 text-start font-normal">{t("attempts")}</th>
                </tr>
              </thead>
              <tbody>
                {clock.steps.map((s) => (
                  <StepRow key={s.id} step={s} showGeneration={generations > 1} when={when} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <section className="space-y-2">
        <h3 className="font-medium">{t("audit")}</h3>
        {clock.history.length === 0 ? (
          <p className="text-sm text-muted">{t("noAudit")}</p>
        ) : (
          <ol className="space-y-2" data-testid="audit">
            {clock.history.map((h, i) => (
              <AuditRow key={i} row={h} ownerNames={ownerNames} when={when} />
            ))}
          </ol>
        )}
      </section>
    </div>
  );
}

const STEP_STATUS_CLASS: Record<StepView["status"], string> = {
  pending: "text-muted",
  sending: "text-text",
  sent: "text-on-green",
  skipped: "text-text",
  cancelled: "text-muted",
  failed: "text-on-red",
};

function StepRow({
  step,
  showGeneration,
  when,
}: {
  step: StepView;
  showGeneration: boolean;
  when: (timestamp: string) => string;
}) {
  const t = useTranslations("clock.history");
  const reasonText = useReasonText();
  const reason = reasonText(step.reason, step.reason_codes);
  return (
    <tr data-testid={`step-${step.id}`} className="border-t border-line align-top">
      <td className="p-2">
        {t(`stepKinds.${step.step}`)}
        {showGeneration && (
          <span className="block text-xs text-muted">
            {t("generation", { number: step.generation })}
          </span>
        )}
      </td>
      <td className="p-2 tabular-nums">{when(step.send_at)}</td>
      <td className={`p-2 font-medium ${STEP_STATUS_CLASS[step.status]}`}>
        {t(`stepStatuses.${step.status}`)}
        {step.sent_at && (
          <span className="block text-xs font-normal text-muted tabular-nums">
            {t("sentAt", { date: when(step.sent_at) })}
          </span>
        )}
      </td>
      <td className="p-2" data-testid="step-reason">
        {reason && <bdi>{reason}</bdi>}
      </td>
      <td className="p-2 tabular-nums">{step.attempts}</td>
    </tr>
  );
}

// Audit actions on a clock ("clock.sent" …), localised under `clock.history.actions`.
const KNOWN_ACTIONS = [
  "started",
  "confirmed",
  "start_edited",
  "sent",
  "follow_on_proposed",
  "withdrawn",
  "reopened",
  "signed_copy_uploaded",
  "received",
];

/** "clock.sent" → "sent"; their notice is audited as "notice.clock.received". */
function clockAction(action: string): string | null {
  for (const prefix of ["clock.", "notice.clock."]) {
    if (action.startsWith(prefix)) return action.slice(prefix.length);
  }
  return null;
}

function AuditRow({
  row,
  ownerNames,
  when,
}: {
  row: HistoryView;
  ownerNames: Record<string, string>;
  when: (timestamp: string) => string;
}) {
  const t = useTranslations("clock.history");
  const dual = useDualDate();
  const data = row.data ?? {};
  const text = (key: string) => (typeof data[key] === "string" ? (data[key] as string) : null);
  const reason = text("reason");
  const oldDue = text("old_due_date");
  const newDue = text("due_date");
  const oldStart = text("old_start_date");
  const newStart = text("start_date");
  const sentOn = text("sent_on");
  const receivedOn = text("received_on");
  const cancelled = typeof data.cancelled_steps === "number" ? data.cancelled_steps : 0;
  const action = clockAction(row.action);
  const outcome = ["ok", "failed", "refused"].includes(row.outcome)
    ? t(`outcomes.${row.outcome}`)
    : row.outcome;
  return (
    <Card as="li" className="p-2 text-sm">
      <p className="flex flex-wrap gap-x-3">
        <span className="font-medium">
          {action && KNOWN_ACTIONS.includes(action) ? t(`actions.${action}`) : row.action}
        </span>
        {row.outcome !== "ok" && <span className="text-on-red">{outcome}</span>}
        <span className="text-muted tabular-nums">{when(row.at)}</span>
        <span className="text-muted">
          {t("by")}: <bdi>{ownerNames[row.actor_id] ?? row.actor_id}</bdi>
        </span>
      </p>
      {oldStart && newStart && (
        <p className="text-xs tabular-nums">
          {t("startChange", { old: dual(oldStart) ?? oldStart, new: dual(newStart) ?? newStart })}
        </p>
      )}
      {oldDue && newDue && (
        <p className="text-xs tabular-nums">
          {t("dueChange", { old: dual(oldDue) ?? oldDue, new: dual(newDue) ?? newDue })}
        </p>
      )}
      {sentOn && (
        <p className="text-xs tabular-nums">{t("sentOn", { date: dual(sentOn) ?? sentOn })}</p>
      )}
      {receivedOn && (
        <p className="text-xs tabular-nums">
          {t("receivedOn", { date: dual(receivedOn) ?? receivedOn })}
        </p>
      )}
      {cancelled > 0 && <p className="text-xs">{t("cancelledSteps", { count: cancelled })}</p>}
      {reason && (
        <p className="text-xs">
          {t("reason")}: <bdi>{reason}</bdi>
        </p>
      )}
    </Card>
  );
}
