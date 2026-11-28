"use client";

import { useLocale, useTranslations } from "next-intl";
import { useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { noticesApi, useClockError, type ClockDetail, type SentView } from "@/lib/notices-api";

import { Alert, field, primary, secondary, useDualDate } from "./EventReview";
import { ConfirmFollowOn } from "./FollowOnProposals";
import { MarkSentDialog } from "./MarkSentDialog";

type Props = {
  clock: ClockDetail;
  /** May edit, withdraw, reopen and confirm (licence allows writes, and the seat is held). */
  canWrite: boolean;
  /** May mark sent (role and seat). */
  canMarkSent: boolean;
  /** The clock's contract has loaded; mark sent waits for it (and stays off if it failed). */
  contractReady: boolean;
  /** The clock changed: reload it (its history too). */
  onChanged: () => void;
  onSent: (result: SentView) => void;
};

type Mode = "idle" | "sent" | "withdraw" | "edit";

/**
 * A contracts manager's actions on a clock (a UI hint: the API checks the role again):
 * running → mark sent, edit start date, withdraw; proposed → confirm, edit start, decline;
 * withdrawn → reopen.
 */
export function ClockActions({
  clock,
  canWrite,
  canMarkSent,
  contractReady,
  onChanged,
  onSent,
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
              date: ar ? updated.due_dual_ar : updated.due_dual_en,
              calculation: ar ? updated.explanation_ar : updated.explanation_en,
            }),
          );
          onChanged();
        }}
      />
    );
  }

  const changeable = clock.status === "running" || clock.status === "proposed";
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {canMarkSent && clock.status === "running" && (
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
        className={field}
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

function EditStartForm({
  clock,
  onCancel,
  onDone,
}: FormProps & { onDone: (updated: ClockDetail) => void }) {
  const t = useTranslations("clock.actions");
  const toNotice = useClockError();
  const dual = useDualDate();
  const formId = useId();
  const [startDate, setStartDate] = useState(clock.start_date);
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
            className={field}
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
