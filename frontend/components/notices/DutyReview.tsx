"use client";

import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { buttonClass } from "@/components/ui/Button";
import { FIELD_BASE, FIELD_TEXTAREA } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import {
  isTheirs,
  MONTH_CALENDARS,
  noticesApi,
  PERIOD_UNITS,
  periodProblem,
  useNoticeError,
  type DutyView,
  type MonthCalendar,
  type OwedBy,
  type PeriodUnit,
} from "@/lib/notices-api";

type Props = { duty: DutyView; onDecided: (duty: DutyView) => void };

const OWED_BY: readonly OwedBy[] = ["us", "other_side"];

const field = FIELD_BASE;
const fieldTextarea = FIELD_TEXTAREA;
const secondary = buttonClass("ghost");
// Not yellow: the view's one yellow button is the page's main action.
const primary = buttonClass("dark");

/**
 * Confirm (with the period, editable) or reject (with a required reason) one proposed duty.
 * Shown only to roles that may decide; the API checks the role again.
 */
export function DutyReview({ duty, onDecided }: Props) {
  const t = useTranslations("register");
  const toNotice = useNoticeError();
  const formId = useId();
  const [mode, setMode] = useState<"idle" | "confirm" | "reject">("idle");
  const [value, setValue] = useState(duty.period_value === null ? "" : String(duty.period_value));
  const [unit, setUnit] = useState<PeriodUnit | null>(duty.period_unit);
  // The calendar of a months period is always chosen by the person confirming it.
  const [calendar, setCalendar] = useState<MonthCalendar | null>(null);
  // Due at once (the contract says immediately): no number, so nothing to count.
  const [immediate, setImmediate] = useState(duty.immediate);
  // Whose the duty is: sent only when the person corrects it (audited by the API).
  const extractedOwedBy: OwedBy = isTheirs(duty) ? "other_side" : "us";
  const [owedBy, setOwedBy] = useState<OwedBy>(extractedOwedBy);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const number = value.trim() === "" ? null : Number(value);
  const problem = immediate ? null : periodProblem(number, unit, calendar);

  async function run(call: () => Promise<DutyView>) {
    setBusy(true);
    setError(null);
    try {
      onDecided(await call());
      setMode("idle");
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  const open = (next: "confirm" | "reject") => {
    setError(null);
    setMode(next);
  };

  if (mode === "idle") {
    return (
      <div className="flex flex-wrap gap-2">
        <button type="button" className={secondary} onClick={() => open("confirm")}>
          {t("confirm")}
        </button>
        <button type="button" className={secondary} onClick={() => open("reject")}>
          {t("reject")}
        </button>
      </div>
    );
  }

  const alert = error && (
    <p role="alert" dir="auto" className={NOTICE.error}>
      {error.text}
      {error.signInAgain && <SignInAgainButton />}
    </p>
  );

  if (mode === "reject") {
    const trimmed = reason.trim();
    return (
      <form
        className="flex min-w-56 flex-col gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (trimmed) void run(() => noticesApi.rejectDuty(duty.id, trimmed));
        }}
      >
        <label htmlFor={`${formId}-reason`} className="text-sm font-medium">
          {t("rejectReason")}
        </label>
        <textarea
          id={`${formId}-reason`}
          dir="auto"
          required
          rows={2}
          maxLength={2000}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          className={fieldTextarea}
        />
        {alert}
        <div className="flex gap-2">
          <button type="submit" className={secondary} disabled={!trimmed || busy}>
            {busy ? t("saving") : t("rejectSubmit")}
          </button>
          <button type="button" className={secondary} onClick={() => setMode("idle")}>
            {t("cancel")}
          </button>
        </div>
      </form>
    );
  }

  return (
    <form
      className="flex min-w-56 flex-col gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        const owed = owedBy !== extractedOwedBy ? { owed_by: owedBy } : {};
        if (immediate) {
          void run(() =>
            noticesApi.confirmDuty(duty.id, {
              period_value: null,
              period_unit: null,
              month_calendar: null,
              immediate: true,
              ...owed,
            }),
          );
        } else if (problem === null && number !== null && unit !== null) {
          void run(() =>
            noticesApi.confirmDuty(duty.id, {
              period_value: number,
              period_unit: unit,
              month_calendar: unit === "months" ? calendar : null,
              immediate: false,
              ...owed,
            }),
          );
        }
      }}
    >
      <fieldset className="flex flex-col gap-2">
        <legend className="text-sm font-medium">{t("form.legend")}</legend>
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            data-testid="duty-immediate"
            className="mt-1"
            checked={immediate}
            onChange={(e) => setImmediate(e.target.checked)}
          />
          <span className="flex flex-col">
            {t("form.immediate")}
            <span className="text-xs text-muted">{t("form.immediateHint")}</span>
          </span>
        </label>
        {!immediate && (
          <div className="flex flex-wrap gap-2">
            <label className="flex flex-col text-xs text-muted">
              {t("form.value")}
              <input
                type="number"
                inputMode="numeric"
                min={1}
                step={1}
                value={value}
                onChange={(e) => setValue(e.target.value)}
                aria-invalid={problem === "value"}
                className={`${field} w-20 tabular-nums`}
              />
            </label>
            <label className="flex flex-col text-xs text-muted">
              {t("form.unit")}
              <select
                value={unit ?? ""}
                onChange={(e) => {
                  const next = (e.target.value || null) as PeriodUnit | null;
                  setUnit(next);
                  if (next !== "months") setCalendar(null); // no calendar on day units
                }}
                className={field}
              >
                {unit === null && <option value="" />}
                {PERIOD_UNITS.map((u) => (
                  <option key={u} value={u}>
                    {t(`form.units.${u}`)}
                  </option>
                ))}
              </select>
            </label>
          </div>
        )}
        {problem === "value" && <p className="text-xs text-on-red">{t("form.valueInvalid")}</p>}
        {!immediate && unit === "months" && (
          <fieldset className="flex flex-col gap-1">
            <legend className="text-xs text-muted">{t("form.calendar")}</legend>
            <div className="flex gap-3">
              {MONTH_CALENDARS.map((c) => (
                <label key={c} className="flex items-center gap-1 text-sm">
                  <input
                    type="radio"
                    name={`${formId}-calendar`}
                    value={c}
                    checked={calendar === c}
                    onChange={() => setCalendar(c)}
                  />
                  {t(`calendars.${c}`)}
                </label>
              ))}
            </div>
            {calendar === null && (
              <p className="text-xs text-muted">
                <span>{t("form.calendarRequired")}</span>
                {duty.month_calendar && (
                  <span className="ms-1">
                    {t("form.suggested", { calendar: t(`calendars.${duty.month_calendar}`) })}
                  </span>
                )}
              </p>
            )}
          </fieldset>
        )}
        <label className="flex flex-col text-xs text-muted">
          {t("form.owedBy")}
          <select
            value={owedBy}
            onChange={(e) => setOwedBy(e.target.value as OwedBy)}
            className={field}
          >
            {OWED_BY.map((o) => (
              <option key={o} value={o}>
                {t(`owedBy.${o}`)}
              </option>
            ))}
          </select>
        </label>
      </fieldset>
      {alert}
      <div className="flex gap-2">
        <button type="submit" className={primary} disabled={problem !== null || busy}>
          {busy ? t("saving") : t("confirmSubmit")}
        </button>
        <button type="button" className={secondary} onClick={() => setMode("idle")}>
          {t("cancel")}
        </button>
      </div>
    </form>
  );
}
