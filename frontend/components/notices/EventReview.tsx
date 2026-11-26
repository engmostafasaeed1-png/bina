"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import { CitationList } from "@/components/documents/CitationList";
import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Link } from "@/i18n/navigation";
import { ApiError } from "@/lib/api";
import { formatDual, type DualLocale } from "@/lib/hijri";
import {
  currentConfirmedDuties,
  isTheirs,
  noticesApi,
  takesTheirNotice,
  useEventError,
  type ClockView,
  type DeadlineView,
  type DutyView,
  type EventView,
} from "@/lib/notices-api";

import { LatenessNote } from "./DeadlineList";
import { OwnerPicker } from "./OwnerPicker";

export const field =
  "rounded-sm border border-line bg-surface px-2 py-1.5 text-sm text-text focus-visible:outline-2 focus-visible:outline-steel";
export const secondary =
  "rounded-sm border border-line px-3 py-1.5 text-sm hover:border-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-steel disabled:cursor-not-allowed disabled:opacity-50";
// Not yellow: the view's one yellow button is the page's main action.
export const primary =
  "rounded-sm bg-ink px-3 py-1.5 text-sm font-medium text-white hover:bg-ink/90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-steel disabled:cursor-not-allowed disabled:opacity-50";

const STATUS_CLASS: Record<EventView["status"], string> = {
  proposed: "border-line text-muted",
  confirmed: "border-done text-done",
  dismissed: "border-urgent text-urgent",
};

/** The locale's dual-calendar date for an ISO date, or null outside the supported range. */
export function useDualDate(): (isoDate: string) => string | null {
  const locale: DualLocale = useLocale() === "ar" ? "ar" : "en";
  return (isoDate) => {
    try {
      return formatDual(isoDate, locale);
    } catch {
      return null;
    }
  };
}

/**
 * A duty's label in a picker, with whose it is: the two halves of an F2 pair share their
 * clause and title, so only the side tells them apart.
 */
export function useDutyLabel(): (duty: DutyView) => string {
  const t = useTranslations("events.form");
  const tSide = useTranslations("register.owedBy");
  return (duty) =>
    t("dutyOption", {
      clause: duty.clause_ref,
      title: duty.title,
      side: tSide(isTheirs(duty) ? "other_side" : "us"),
    });
}

/**
 * Labels for the other side's periods in the clock picker: the start date and the letter each
 * came from; labels that would still be the same are numbered, so no two read alike.
 */
function useClockLabels(): (clocks: DeadlineView[]) => string[] {
  const t = useTranslations("events.form");
  const dual = useDualDate();
  return (clocks) => {
    const labels = clocks.map((c) => {
      const start = c.start_date ? (dual(c.start_date) ?? c.start_date) : t("clockNoStart");
      return c.letter_title
        ? t("clockOptionLetter", { clause: c.clause_ref, start, letter: c.letter_title })
        : t("clockOption", { clause: c.clause_ref, start });
    });
    const seen = new Map<string, number>();
    return labels.map((label) => {
      const repeats = labels.filter((other) => other === label).length;
      if (repeats === 1) return label;
      const n = (seen.get(label) ?? 0) + 1;
      seen.set(label, n);
      return `${label} (${n})`;
    });
  };
}

/** Today's date in the browser's time zone, as an ISO date (the API checks it again). */
function todayIso(): string {
  return new Date().toLocaleDateString("en-CA");
}

export function Alert({ notice }: { notice: ErrorNotice }) {
  return (
    <p
      role="alert"
      dir="auto"
      className="rounded-sm border-s-4 border-s-urgent bg-surface p-2 text-sm"
    >
      {notice.text}
      {notice.signInAgain && <SignInAgainButton />}
    </p>
  );
}

type CardProps = {
  event: EventView;
  /** The user may confirm or dismiss (a UI hint: the API checks the role again). */
  canDecide: boolean;
  /** The event after a decision, and the clock a confirmation started. */
  onDecided: (event: EventView, clock?: ClockView) => void;
  /** The clock this event started in this session, if any. */
  clock?: ClockView;
  /** Link to the letter the event came from (for lists outside the letter page). */
  showLetter?: boolean;
};

/** One possible event: what happened, its date in both calendars, its duty and its source. */
export function EventCard({ event, canDecide, onDecided, clock, showLetter = false }: CardProps) {
  const t = useTranslations("events");
  const locale = useLocale();
  const dual = useDualDate();
  const date = event.event_date ? dual(event.event_date) : null;

  return (
    <li
      data-testid={`event-${event.id}`}
      className="space-y-2 rounded-sm border border-line bg-surface p-4"
    >
      <p className="flex flex-wrap items-center gap-2 text-xs">
        <span className="rounded-sm border border-line px-1.5 py-0.5 font-medium text-text">
          {t(`kinds.${event.kind}`)}
        </span>
        {event.kind === "received_notice" && (
          <span className="rounded-sm border border-soon px-1.5 py-0.5 font-medium text-text">
            {t("replyNeeded")}
          </span>
        )}
        <span className={`rounded-sm border px-1.5 py-0.5 ${STATUS_CLASS[event.status]}`}>
          {t(`statuses.${event.status}`)}
        </span>
        {event.confidence && (
          <span className="text-muted">
            {t("confidence.label", { level: t(`confidence.${event.confidence}`) })}
          </span>
        )}
        {event.source === "manual" && <span className="text-muted">{t("manualSource")}</span>}
        {showLetter && event.letter_id && (
          <Link
            href={`/letters/${event.letter_id}`}
            className="text-steel underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-steel"
          >
            {t("openLetter")}
          </Link>
        )}
      </p>
      <p dir="auto" className="font-medium">
        {event.what}
      </p>
      <div className="space-y-1 text-sm">
        <div>
          {event.event_date ? (
            <span className="tabular-nums">{t("date", { date: date ?? t("dateOutOfRange") })}</span>
          ) : (
            <span className="text-urgent">{t("noDate")}</span>
          )}
          {event.event_date_text && (
            <span className="ms-2 text-muted">
              {t("dateInLetter")} <bdi>{event.event_date_text}</bdi>
            </span>
          )}
        </div>
        <div>
          {event.duty_clause_ref ? (
            <span>{t("duty", { clause: event.duty_clause_ref })}</span>
          ) : (
            <span className="text-urgent">{t("noDuty")}</span>
          )}
        </div>
      </div>
      {event.status === "dismissed" && event.dismiss_reason && (
        <p dir="auto" className="text-xs text-muted">
          {t("dismissedBecause", { reason: event.dismiss_reason })}
        </p>
      )}
      {event.citations.length > 0 ? (
        <CitationList citations={event.citations} openAtPage />
      ) : (
        event.source === "ai" && <p className="text-xs text-muted">{t("noSource")}</p>
      )}
      {clock?.status === "received" && (
        <div
          role="status"
          data-testid="notice-recorded"
          className="space-y-1 rounded-sm border-s-4 border-s-done bg-concrete px-2 py-1 text-sm"
        >
          <p className="font-medium">{t("noticeRecorded")}</p>
          <LatenessNote lateBy={clock.late_by_days} />
        </div>
      )}
      {clock && clock.status !== "received" && (
        <div
          role="status"
          data-testid="clock-started"
          className="space-y-1 rounded-sm border-s-4 border-s-done bg-concrete px-2 py-1 text-sm"
        >
          <p className="font-medium">
            {t("clockStarted", {
              date: (locale === "ar" ? clock.due_dual_ar : clock.due_dual_en) ?? "",
            })}
          </p>
          <p className="text-muted">
            {locale === "ar" ? clock.explanation_ar : clock.explanation_en}
          </p>
          {clock.falls_on_non_working_day && (
            <p data-testid="non-working-day" className="font-medium text-text">
              <span aria-hidden="true">⚠ </span>
              {t("nonWorkingDay")}
            </p>
          )}
        </div>
      )}
      {canDecide && event.status === "proposed" && (
        <EventReview event={event} onDecided={onDecided} />
      )}
    </li>
  );
}

type ReviewProps = Pick<CardProps, "event" | "onDecided">;

/**
 * Confirm a proposed event into a deadline clock (start date, owner, and the duty when the
 * reading matched none), or dismiss it with a required reason.
 */
export function EventReview({ event, onDecided }: ReviewProps) {
  const t = useTranslations("events");
  const toNotice = useEventError();
  const dual = useDualDate();
  const dutyLabel = useDutyLabel();
  const clockLabels = useClockLabels();
  const formId = useId();
  // The other side's own notice: its date is when it arrived, not the start of their period,
  // so the start is left to the reviewer and may stay empty (lateness is then not worked out).
  const theirs = event.kind === "other_side_notice";
  // Their notice read with no date: the date it was received is asked for (received_on).
  const needsReceivedOn = theirs && event.event_date === null;
  const [mode, setMode] = useState<"idle" | "confirm" | "dismiss">("idle");
  const [startDate, setStartDate] = useState(theirs ? "" : (event.event_date ?? ""));
  const [receivedOn, setReceivedOn] = useState("");
  // Their periods that can take the notice; null until read. A failed read offers a retry.
  const [watching, setWatching] = useState<DeadlineView[] | null>(null);
  const [watchingFailed, setWatchingFailed] = useState(false);
  const [watchingReads, setWatchingReads] = useState(0);
  const [clockId, setClockId] = useState("");
  const [owner, setOwner] = useState("");
  const [ownersReady, setOwnersReady] = useState(false);
  const [dutyId, setDutyId] = useState("");
  const [duties, setDuties] = useState<DutyView[] | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const needsDuty = event.duty_id === null;
  useEffect(() => {
    if (mode !== "confirm" || !needsDuty) return;
    let cancelled = false;
    noticesApi
      .getRegister(event.contract_id)
      .then((view) => {
        if (cancelled) return;
        const current = currentConfirmedDuties(view);
        // Their notice goes only on a notice or claim the other side owes (not_their_duty).
        setDuties(theirs ? current.filter(takesTheirNotice) : current);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [mode, needsDuty, theirs, event.contract_id, toNotice]);

  // Their periods on the duty that wait for a notice, running or proposed (ruling FW-R2):
  // with several, the reviewer picks the one (F10).
  useEffect(() => {
    if (mode !== "confirm" || !theirs) return;
    let cancelled = false;
    noticesApi
      .listDeadlines("other_side")
      .then(
        (rows) =>
          !cancelled &&
          setWatching(
            rows.filter(
              (r) => isTheirs(r) && (r.status === "running" || r.status === "proposed"),
            ),
          ),
      )
      .catch(() => !cancelled && setWatchingFailed(true));
    return () => {
      cancelled = true;
    };
  }, [mode, theirs, watchingReads]);
  const readWatchingAgain = () => {
    setWatchingFailed(false);
    setWatchingReads((n) => n + 1);
  };
  const chosenDuty = needsDuty ? dutyId : event.duty_id;
  const running = (watching ?? []).filter((c) => c.duty_id === chosenDuty);
  const needsClock = theirs && running.length > 1;
  const runningLabels = clockLabels(running);

  async function run(call: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await call();
      setMode("idle");
    } catch (err) {
      setError(toNotice(err));
      // The periods changed since they were read: read them again so one can be chosen.
      if (err instanceof ApiError && err.code === "clock_required") readWatchingAgain();
    } finally {
      setBusy(false);
    }
  }

  const open = (next: "confirm" | "dismiss") => {
    setError(null);
    setMode(next);
  };

  if (mode === "idle") {
    return (
      <div className="flex flex-wrap gap-2">
        <button type="button" className={secondary} onClick={() => open("confirm")}>
          {t("confirm")}
        </button>
        <button type="button" className={secondary} onClick={() => open("dismiss")}>
          {t("dismiss")}
        </button>
      </div>
    );
  }

  if (mode === "dismiss") {
    const trimmed = reason.trim();
    return (
      <form
        className="flex max-w-xl flex-col gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (trimmed)
            void run(async () => onDecided(await noticesApi.dismissEvent(event.id, trimmed)));
        }}
      >
        <label htmlFor={`${formId}-reason`} className="text-sm font-medium">
          {t("dismissReason")}
        </label>
        <textarea
          id={`${formId}-reason`}
          dir="auto"
          required
          rows={2}
          maxLength={2000}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          className={field}
        />
        {error && <Alert notice={error} />}
        <div className="flex gap-2">
          <button type="submit" className={secondary} disabled={!trimmed || busy}>
            {busy ? t("saving") : t("dismissSubmit")}
          </button>
          <button type="button" className={secondary} onClick={() => setMode("idle")}>
            {t("cancel")}
          </button>
        </div>
      </form>
    );
  }

  const startDual = startDate ? dual(startDate) : null;
  const ready =
    owner !== "" &&
    ownersReady &&
    (theirs || startDate !== "") &&
    (!needsReceivedOn || receivedOn !== "") &&
    (!theirs || watching !== null) &&
    (!needsDuty || dutyId !== "") &&
    (!needsClock || running.some((c) => c.id === clockId)) &&
    !busy;

  return (
    <form
      className="flex max-w-xl flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (!ready) return;
        void run(async () => {
          const clock = await noticesApi.confirmEvent(event.id, {
            owner_user_id: owner,
            start_date: startDate || null,
            duty_id: needsDuty ? dutyId : null,
            ...(needsClock && { clock_id: clockId }),
            ...(needsReceivedOn && { received_on: receivedOn }),
          });
          const confirmed = { duty_id: clock.duty_id, duty_clause_ref: clock.clause_ref };
          onDecided({ ...event, ...confirmed, status: "confirmed" }, clock);
        });
      }}
    >
      <fieldset className="flex flex-col gap-3">
        <legend className="mb-1 text-sm font-medium">
          {t(theirs ? "form.theirLegend" : "form.legend")}
        </legend>
        {needsDuty && (
          <div className="flex flex-col gap-1">
            <label htmlFor={`${formId}-duty`} className="text-xs text-muted">
              {t("form.duty")}
            </label>
            {duties === null ? (
              !error && <p className="text-xs text-muted">{t("form.dutiesLoading")}</p>
            ) : duties.length === 0 ? (
              <p className="text-xs text-urgent">{t("form.noDuties")}</p>
            ) : (
              <select
                id={`${formId}-duty`}
                value={dutyId}
                onChange={(e) => setDutyId(e.target.value)}
                aria-invalid={dutyId === ""}
                className={field}
              >
                <option value="">{t("form.chooseDuty")}</option>
                {duties.map((d) => (
                  <option key={d.id} value={d.id}>
                    {dutyLabel(d)}
                  </option>
                ))}
              </select>
            )}
            {duties !== null && duties.length > 0 && dutyId === "" && (
              <p className="text-xs text-muted">{t("form.dutyRequired")}</p>
            )}
          </div>
        )}
        {needsClock && (
          <div className="flex flex-col gap-1">
            <label htmlFor={`${formId}-clock`} className="text-xs text-muted">
              {t("form.clock")}
            </label>
            <select
              id={`${formId}-clock`}
              value={clockId}
              onChange={(e) => setClockId(e.target.value)}
              aria-invalid={clockId === ""}
              className={field}
            >
              <option value="">{t("form.chooseClock")}</option>
              {running.map((c, i) => (
                <option key={c.id} value={c.id}>
                  {runningLabels[i]}
                </option>
              ))}
            </select>
          </div>
        )}
        {theirs && watchingFailed && (
          <div
            role="alert"
            className="flex flex-wrap items-center gap-2 rounded-sm border-s-4 border-s-urgent bg-surface p-2 text-sm"
          >
            <span>{t("form.clocksUnavailable")}</span>
            <button type="button" className={secondary} onClick={readWatchingAgain}>
              {t("form.retry")}
            </button>
          </div>
        )}
        {needsReceivedOn && (
          <div className="flex flex-col gap-1">
            <label htmlFor={`${formId}-received`} className="text-xs text-muted">
              {t("form.receivedOn")}
            </label>
            <input
              id={`${formId}-received`}
              type="date"
              required
              max={todayIso()}
              value={receivedOn}
              onChange={(e) => setReceivedOn(e.target.value)}
              aria-invalid={receivedOn === ""}
              className={`${field} w-44 tabular-nums`}
            />
            {receivedOn === "" ? (
              <p className="text-xs text-urgent">{t("form.receivedOnRequired")}</p>
            ) : (
              <p className="text-xs text-muted tabular-nums">
                {dual(receivedOn) ?? t("dateOutOfRange")}
              </p>
            )}
          </div>
        )}
        <div className="flex flex-col gap-1">
          <label htmlFor={`${formId}-start`} className="text-xs text-muted">
            {t(theirs ? "form.theirStart" : "form.startDate")}
          </label>
          <input
            id={`${formId}-start`}
            type="date"
            required={!theirs}
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
            aria-invalid={!theirs && startDate === ""}
            className={`${field} w-44 tabular-nums`}
          />
          {startDate === "" ? (
            theirs ? (
              <p className="text-xs text-muted">{t("form.theirStartHint")}</p>
            ) : (
              <p className="text-xs text-urgent">{t("form.startRequired")}</p>
            )
          ) : (
            <p data-testid="start-dual" className="text-xs text-muted tabular-nums">
              {startDual ?? t("dateOutOfRange")}
            </p>
          )}
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={`${formId}-owner`} className="text-xs text-muted">
            {t("form.owner")}
          </label>
          <OwnerPicker
            id={`${formId}-owner`}
            value={owner}
            onChange={setOwner}
            onAvailable={setOwnersReady}
            className={field}
          />
          {ownersReady && owner === "" && (
            <p className="text-xs text-muted">{t("form.ownerRequired")}</p>
          )}
        </div>
      </fieldset>
      {error && <Alert notice={error} />}
      <div className="flex gap-2">
        <button type="submit" className={primary} disabled={!ready}>
          {busy ? t("saving") : t(theirs ? "theirSubmit" : "confirmSubmit")}
        </button>
        <button type="button" className={secondary} onClick={() => setMode("idle")}>
          {t("cancel")}
        </button>
      </div>
    </form>
  );
}
