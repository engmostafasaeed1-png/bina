"use client";

import { useTranslations } from "next-intl";
import { useEffect, useId, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import {
  currentConfirmedDuties,
  noticesApi,
  takesTheirNotice,
  useEventError,
  type ContractView,
  type DutyView,
  type EventView,
} from "@/lib/notices-api";

import { Card } from "@/components/ui/Card";
import {
  Alert,
  field,
  fieldTextarea,
  primary,
  secondary,
  useDualDate,
  useDutyLabel,
} from "./EventReview";

type Props = {
  contracts: ContractView[];
  onCreated: (event: EventView) => void;
  onCancel?: () => void;
};

/**
 * Logs an event by hand (no letter) against a confirmed duty: what happened and its date,
 * entered in the Gregorian calendar and shown in both. The event is created as proposed.
 */
export function ManualEvent({ contracts, onCreated, onCancel }: Props) {
  const t = useTranslations("events.manual");
  const te = useTranslations("events");
  const dutyLabel = useDutyLabel();
  const toNotice = useEventError();
  const dual = useDualDate();
  const formId = useId();
  const main = contracts.find((c) => c.is_main) ?? contracts[0];
  const [contractId, setContractId] = useState(main?.id ?? "");
  const [duties, setDuties] = useState<DutyView[] | null>(null);
  const [dutyId, setDutyId] = useState("");
  const [what, setWhat] = useState("");
  const [date, setDate] = useState("");
  const [theirNotice, setTheirNotice] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    if (!contractId) return;
    let cancelled = false;
    noticesApi
      .getRegister(contractId)
      .then((view) => !cancelled && setDuties(currentConfirmedDuties(view)))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [contractId, toNotice]);

  const dateDual = date ? dual(date) : null;
  const ready = dutyId !== "" && what.trim() !== "" && date !== "" && dateDual !== null && !busy;
  // Only a notice or claim the other side owes can take their notice (not_their_duty).
  const chosen = duties?.find((d) => d.id === dutyId);
  const canBeTheirs = !!chosen && takesTheirNotice(chosen);
  const asTheirs = canBeTheirs && theirNotice;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      onCreated(
        await noticesApi.addEvent(contractId, {
          duty_id: dutyId,
          what: what.trim(),
          event_date: date,
          ...(asTheirs && { as_their_notice: true }),
        }),
      );
      setDutyId("");
      setWhat("");
      setDate("");
      setTheirNotice(false);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="max-w-xl p-4">
      <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-3">
        <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
        {contracts.length > 1 && (
          <label htmlFor={`${formId}-contract`} className="flex flex-col gap-1 text-xs text-muted">
            {t("contract")}
            <select
              id={`${formId}-contract`}
              value={contractId}
              onChange={(e) => {
                setContractId(e.target.value);
                setError(null); // an earlier contract's load error no longer applies
                setDuties(null);
                setDutyId("");
              }}
              className={field}
            >
              {contracts.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.title}
                </option>
              ))}
            </select>
          </label>
        )}
        <div className="flex flex-col gap-1">
          <label htmlFor={`${formId}-duty`} className="text-xs text-muted">
            {t("duty")}
          </label>
          {duties === null ? (
            !error && <p className="text-xs text-muted">{te("form.dutiesLoading")}</p>
          ) : duties.length === 0 ? (
            <p className="text-sm text-on-red">{t("noDuties")}</p>
          ) : (
            <select
              id={`${formId}-duty`}
              value={dutyId}
              onChange={(e) => setDutyId(e.target.value)}
              className={field}
            >
              <option value="">{te("form.chooseDuty")}</option>
              {duties.map((d) => (
                <option key={d.id} value={d.id}>
                  {dutyLabel(d)}
                </option>
              ))}
            </select>
          )}
        </div>
        {canBeTheirs && (
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={theirNotice}
              onChange={(e) => setTheirNotice(e.target.checked)}
            />
            {t("asTheirNotice")}
          </label>
        )}
        <label htmlFor={`${formId}-what`} className="flex flex-col gap-1 text-xs text-muted">
          {t("what")}
          <textarea
            id={`${formId}-what`}
            dir="auto"
            rows={2}
            maxLength={2000}
            value={what}
            onChange={(e) => setWhat(e.target.value)}
            className={fieldTextarea}
          />
        </label>
        <div className="flex flex-col gap-1">
          <label htmlFor={`${formId}-date`} className="text-xs text-muted">
            {t("date")}
          </label>
          <input
            id={`${formId}-date`}
            type="date"
            value={date}
            onChange={(e) => setDate(e.target.value)}
            className={`${field} w-44 tabular-nums`}
          />
          {date && (
            <p data-testid="manual-dual" className="text-xs text-muted tabular-nums">
              {dateDual ?? te("dateOutOfRange")}
            </p>
          )}
        </div>
        {error && <Alert notice={error} />}
        <div className="flex gap-2">
          <button type="submit" className={primary} disabled={!ready}>
            {busy ? te("saving") : t("submit")}
          </button>
          {onCancel && (
            <button type="button" className={secondary} onClick={onCancel}>
              {te("cancel")}
            </button>
          )}
        </div>
      </form>
    </Card>
  );
}
