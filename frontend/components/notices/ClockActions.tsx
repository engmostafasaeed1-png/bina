"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { Card } from "@/components/ui/Card";
import {
  isTheirs,
  noticesApi,
  useClockError,
  type ClockDetail,
  type LetterSummary,
  type ReceivedView,
  type SentView,
} from "@/lib/notices-api";

import { Alert, field, fieldTextarea, primary, secondary, useDualDate } from "./EventReview";
import { ConfirmFollowOn } from "./FollowOnProposals";
import { localToday, MarkSentDialog } from "./MarkSentDialog";

type Props = {
  clock: ClockDetail;
  /** May edit, withdraw, reopen and confirm (licence allows writes, and the seat is held). */
  canWrite: boolean;
  /** May mark sent (role and seat). */
  canMarkSent: boolean;
  /** The clock's contract has loaded; mark sent waits for it (and stays off if it failed). */
  contractReady: boolean;
  /** The clock's project, for the letters their notice can be filed with; null while loading. */
  projectId?: string | null;
  /** The clock changed: reload it (its history too). */
  onChanged: () => void;
  onSent: (result: SentView) => void;
  /** The other side's notice was recorded on this watching clock. */
  onReceived?: (result: ReceivedView) => void;
};

type Mode = "idle" | "sent" | "received" | "withdraw" | "edit";

/**
 * A contracts manager's actions on a clock (a UI hint: the API checks the role again):
 * running → mark sent, edit start date, withdraw; proposed → confirm, edit start, decline;
 * withdrawn → reopen. A watching clock (the other side owes the notice) is never marked sent:
 * running or proposed → record their notice (like mark sent, open while read-only), and once
 * received its start can still be edited, or it can be withdrawn.
 */
export function ClockActions({
  clock,
  canWrite,
  canMarkSent,
  contractReady,
  projectId = null,
  onChanged,
  onSent,
  onReceived = () => {},
}: Props) {
  const t = useTranslations("clock.actions");
  const locale = useLocale();
  const toNotice = useClockError();
  const [mode, setMode] = useState<Mode>("idle");
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const open = (next: Mode) => {
    setError(null);
    setNote(null);
    setMode(next);
  };

  async function reopen() {
    setBusy(true);
    setError(null);
    try {
      await noticesApi.reopenClock(clock.id);
      setNote(t("reopened"));
      onChanged();
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  if (mode === "sent" && contractReady) {
    return (
      <MarkSentDialog
        clock={clock}
        onCancel={() => setMode("idle")}
        onSent={(result) => {
          setMode("idle");
          onSent(result);
        }}
      />
    );
  }
  if (mode === "received") {
    return (
      <RecordReceivedDialog
        clock={clock}
        projectId={projectId}
        onCancel={() => setMode("idle")}
        onReceived={(result) => {
          setMode("idle");
          onReceived(result);
        }}
      />
    );
  }
  if (mode === "withdraw") {
    return (
      <WithdrawForm
        clock={clock}
        onCancel={() => setMode("idle")}
        onDone={() => {
          setMode("idle");
          setNote(t("withdrawn"));
          onChanged();
        }}
      />
    );
  }
  if (mode === "edit") {
    return (
      <EditStartForm
        clock={clock}
        onCancel={() => setMode("idle")}
        onDone={(updated) => {
          setMode("idle");
          const ar = locale === "ar";
          setNote(
            t("newCalculation", {
              date: (ar ? updated.due_dual_ar : updated.due_dual_en) ?? "",
              calculation: (ar ? updated.explanation_ar : updated.explanation_en) ?? "",
            }),
          );
          onChanged();
        }}
      />
    );
  }

  const theirs = isTheirs(clock);
  const counting = clock.status === "running" || clock.status === "proposed";
  // A received notice of theirs keeps its start editable (a start found later) and withdrawable.
  const changeable = counting || (theirs && clock.status === "received");
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {canMarkSent && theirs && counting && (
          <button type="button" className={primary} onClick={() => open("received")}>
            {t("recordReceived")}
          </button>
        )}
        {canMarkSent && !theirs && clock.status === "running" && (
          <button
            type="button"
            className={primary}
            disabled={!contractReady}
            onClick={() => open("sent")}
          >
            {t("markSent")}
          </button>
        )}
        {canWrite && changeable && (
          <>
            <button type="button" className={secondary} onClick={() => open("edit")}>
              {t("editStart")}
            </button>
            <button type="button" className={secondary} onClick={() => open("withdraw")}>
              {clock.status === "proposed" ? t("decline") : t("withdraw")}
            </button>
          </>
        )}
        {canWrite && clock.status === "withdrawn" && (
          <button type="button" className={secondary} disabled={busy} onClick={reopen}>
            {busy ? t("saving") : t("reopen")}
          </button>
        )}
      </div>
      {canWrite && clock.status === "proposed" && (
        <ConfirmFollowOn clock={clock} onConfirmed={onChanged} />
      )}
      {note && (
        <p role="status" data-testid="action-note" className="text-sm font-medium">
          {note}
        </p>
      )}
      {error && <Alert notice={error} />}
    </div>
  );
}

type FormProps = { clock: ClockDetail; onCancel: () => void };

function WithdrawForm({ clock, onCancel, onDone }: FormProps & { onDone: () => void }) {
  const t = useTranslations("clock.actions");
  const toNotice = useClockError();
  const formId = useId();
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const trimmed = reason.trim();
  return (
    <form
      className="flex max-w-xl flex-col gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (!trimmed || busy) return;
        setBusy(true);
        setError(null);
        noticesApi
          .withdrawClock(clock.id, trimmed)
          .then(onDone)
          .catch((err: unknown) => setError(toNotice(err)))
          .finally(() => setBusy(false));
      }}
    >
      <label htmlFor={`${formId}-reason`} className="text-sm font-medium">
        {t("withdrawReason")}
      </label>
      <textarea
        id={`${formId}-reason`}
        dir="auto"
        required
        rows={2}
        maxLength={2000}
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        aria-invalid={!trimmed}
        className={fieldTextarea}
      />
      {!trimmed && <p className="text-xs text-muted">{t("reasonRequired")}</p>}
      {error && <Alert notice={error} />}
      <div className="flex gap-2">
        <button type="submit" className={secondary} disabled={!trimmed || busy}>
          {busy ? t("saving") : t("withdrawSubmit")}
        </button>
        <button type="button" className={secondary} onClick={onCancel}>
          {t("cancel")}
        </button>
      </div>
    </form>
  );
}

/**
 * Record the day the other side's notice arrived, which can't be in the future, and optionally
 * the letter of this contract it came in. Lateness is worked out by the API from the dates.
 */
function RecordReceivedDialog({
  clock,
  projectId,
  onCancel,
  onReceived,
}: FormProps & { projectId: string | null; onReceived: (result: ReceivedView) => void }) {
  const t = useTranslations("clock.received");
  const ta = useTranslations("clock.actions");
  const toNotice = useClockError();
  const dual = useDualDate();
  const formId = useId();
  const today = localToday();
  const [receivedOn, setReceivedOn] = useState("");
  const [letters, setLetters] = useState<LetterSummary[]>([]);
  const [letterId, setLetterId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  // The letters filed against this clock's contract; none to offer if they can't be read.
  useEffect(() => {
    if (!projectId) return;
    let cancelled = false;
    noticesApi
      .listLetters(projectId)
      .then((all) => {
        if (!cancelled) setLetters(all.filter((l) => l.contract_id === clock.contract_id));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [projectId, clock.contract_id]);

  const future = receivedOn !== "" && receivedOn > today;
  const ready = receivedOn !== "" && !future && !busy;

  return (
    <Card
      as="form"
      aria-labelledby={`${formId}-legend`}
      className="flex max-w-xl flex-col gap-3 p-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (!ready) return;
        setBusy(true);
        setError(null);
        noticesApi
          .markReceived(clock.id, receivedOn, letterId || null)
          .then(onReceived)
          .catch((err: unknown) => setError(toNotice(err)))
          .finally(() => setBusy(false));
      }}
    >
      <p id={`${formId}-legend`} className="font-medium">
        {t("legend")}
      </p>
      <div className="flex flex-col gap-1">
        <label htmlFor={`${formId}-date`} className="text-xs text-muted">
          {t("receivedOn")}
        </label>
        <input
          id={`${formId}-date`}
          type="date"
          required
          max={today}
          value={receivedOn}
          onChange={(e) => setReceivedOn(e.target.value)}
          aria-invalid={future}
          className={`${field} w-44 tabular-nums`}
        />
        {receivedOn === "" ? (
          <p className="text-xs text-muted">{t("required")}</p>
        ) : future ? (
          <p className="text-xs text-on-red">{t("future")}</p>
        ) : (
          <p className="text-xs text-muted tabular-nums">{dual(receivedOn)}</p>
        )}
      </div>
      {letters.length > 0 && (
        <div className="flex flex-col gap-1">
          <label htmlFor={`${formId}-letter`} className="text-xs text-muted">
            {t("letter")}
          </label>
          <select
            id={`${formId}-letter`}
            value={letterId}
            onChange={(e) => setLetterId(e.target.value)}
            className={field}
          >
            <option value="">{t("noLetter")}</option>
            {letters.map((l) => (
              <option key={l.id} value={l.id}>
                {l.title}
              </option>
            ))}
          </select>
        </div>
      )}
      {error && <Alert notice={error} />}
      <div className="flex gap-2">
        <button type="submit" className={primary} disabled={!ready}>
          {busy ? ta("saving") : t("submit")}
        </button>
        <button type="button" className={secondary} onClick={onCancel}>
          {ta("cancel")}
        </button>
      </div>
    </Card>
  );
}

function EditStartForm({
  clock,
  onCancel,
  onDone,
}: FormProps & { onDone: (updated: ClockDetail) => void }) {
  const t = useTranslations("clock.actions");
  const toNotice = useClockError();
  const dual = useDualDate();
  const formId = useId();
  const [startDate, setStartDate] = useState(clock.start_date ?? "");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const trimmed = reason.trim();
  const ready = startDate !== "" && trimmed !== "" && !busy;
  return (
    <form
      className="flex max-w-xl flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (!ready) return;
        setBusy(true);
        setError(null);
        noticesApi
          .editClockStart(clock.id, startDate, trimmed)
          .then(onDone)
          .catch((err: unknown) => setError(toNotice(err)))
          .finally(() => setBusy(false));
      }}
    >
      <fieldset className="flex flex-col gap-3">
        <legend className="mb-1 text-sm font-medium">{t("editLegend")}</legend>
        <div className="flex flex-col gap-1">
          <label htmlFor={`${formId}-start`} className="text-xs text-muted">
            {t("newStart")}
          </label>
          <input
            id={`${formId}-start`}
            type="date"
            required
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
            aria-invalid={startDate === ""}
            className={`${field} w-44 tabular-nums`}
          />
          <p className="text-xs text-muted tabular-nums">
            {startDate === "" ? t("startRequired") : dual(startDate)}
          </p>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={`${formId}-reason`} className="text-xs text-muted">
            {t("editReason")}
          </label>
          <textarea
            id={`${formId}-reason`}
            dir="auto"
            required
            rows={2}
            maxLength={2000}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            aria-invalid={!trimmed}
            className={fieldTextarea}
          />
          {!trimmed && <p className="text-xs text-muted">{t("reasonRequired")}</p>}
        </div>
      </fieldset>
      {error && <Alert notice={error} />}
      <div className="flex gap-2">
        <button type="submit" className={primary} disabled={!ready}>
          {busy ? t("saving") : t("editSubmit")}
        </button>
        <button type="button" className={secondary} onClick={onCancel}>
          {t("cancel")}
        </button>
      </div>
    </form>
  );
}
