"use client";

import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useEscalationAccess } from "@/components/licence/useAccess";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { useMonthName } from "@/components/ui/Charts";
import { NOTICE } from "@/components/ui/notice";
import {
  escalationApi,
  moneyText,
  plainDecimal,
  useEscalationError,
  type EscalationView,
  type PeriodIn,
  type PmoProposal,
} from "@/lib/escalation-api";

import { CsvUpload } from "./CsvUpload";

type Row = { month: string; amount: string; note: string; source: PeriodIn["source"] };

const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;
const AMOUNT = /^\d+(\.\d{1,4})?$/;

const toRow = (p: {
  month: string;
  amount: string;
  note: string | null;
  source: PeriodIn["source"];
}): Row => ({
  month: p.month.slice(0, 7),
  amount: plainDecimal(p.amount),
  note: p.note ?? "",
  source: p.source,
});

const toIn = (r: Row): PeriodIn => ({
  month: `${r.month}-01`,
  amount: r.amount,
  source: r.source,
  note: r.note.trim() || null,
});

/** The month after the latest one in the list (this month for an empty list). */
function nextMonth(rows: readonly Row[]): string {
  const last = rows
    .map((r) => r.month)
    .filter((m) => MONTH.test(m))
    .sort()
    .at(-1);
  const base = last ? new Date(`${last}-01T00:00:00Z`) : new Date();
  const d = last ? new Date(Date.UTC(base.getUTCFullYear(), base.getUTCMonth() + 1, 1)) : base;
  return d.toISOString().slice(0, 7);
}

/**
 * The payment periods: rows to add, edit and remove, a CSV upload (`month,amount[,note]`) and,
 * when the PMO module is licensed, "Fill from PMO", which shows what the cost lines say was
 * invoiced per month in a confirm step first (months in another currency are counted, months that
 * net below zero are listed) and saves only when confirmed. A reader sees the periods in the
 * table above and no controls here.
 */
export function PeriodsEditor({
  projectId,
  escalation,
  onSaved,
}: {
  projectId: string;
  escalation: EscalationView;
  onSaved: (view: EscalationView) => void;
}) {
  const t = useTranslations("escalation.periods");
  const locale = useLocale();
  const { decide, upload } = useEscalationAccess();
  const toNotice = useEscalationError();
  const monthName = useMonthName();
  const contract = escalation.contract;
  const [rows, setRows] = useState<Row[]>(() => (contract?.periods ?? []).map(toRow));
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [proposal, setProposal] = useState<PmoProposal | null>(null);

  if (!contract) return null;
  const currency = contract.currency;

  const months = rows.map((r) => r.month);
  const rowError = (r: Row): string | undefined => {
    if (!tried) return undefined;
    if (!MONTH.test(r.month)) return t("monthInvalid");
    if (months.filter((m) => m === r.month).length > 1) return t("monthDuplicate");
    return undefined;
  };
  const amountError = (r: Row): string | undefined =>
    tried && !AMOUNT.test(r.amount) ? t("amountInvalid") : undefined;
  const valid = rows.every(
    (r) =>
      MONTH.test(r.month) &&
      AMOUNT.test(r.amount) &&
      months.filter((m) => m === r.month).length === 1,
  );

  const edit = (i: number, change: Partial<Row>) => {
    setSaved(false);
    setRows((list) => list.map((r, j) => (j === i ? { ...r, ...change } : r)));
  };

  async function save(list: Row[]) {
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const view = await escalationApi.savePeriods(projectId, list.map(toIn));
      onSaved(view);
      setRows((view.contract?.periods ?? []).map(toRow));
      setSaved(true);
      setTried(false);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  async function fillFromPmo() {
    setBusy(true);
    setError(null);
    try {
      setProposal(await escalationApi.getPmoPeriods(projectId));
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  async function confirmProposal() {
    if (!proposal) return;
    // The proposed months replace the same months in the list; the other months stay.
    const proposed = new Map(proposal.rows.map((p) => [p.month.slice(0, 7), toRow(p)]));
    const kept = rows.filter((r) => !proposed.has(r.month));
    const keptValid = kept.every(
      (r) =>
        MONTH.test(r.month) &&
        AMOUNT.test(r.amount) &&
        kept.filter((k) => k.month === r.month).length === 1,
    );
    if (!keptValid) {
      // Mark the rows to fix and keep the proposal open, rather than send a list the API refuses.
      setTried(true);
      return;
    }
    const merged = [...kept, ...proposed.values()].sort((a, b) => a.month.localeCompare(b.month));
    setProposal(null);
    await save(merged);
  }

  return (
    <Card as="section" aria-labelledby="escalation-periods" className="space-y-4 p-4">
      <div>
        <h2 id="escalation-periods" className="font-display text-lg font-semibold">
          {t("title")}
        </h2>
        <p className="mt-1 text-sm text-muted">{t("intro", { currency })}</p>
      </div>

      {!decide && <p className={NOTICE.info}>{t("readOnly")}</p>}

      {proposal && (
        <div
          role="group"
          aria-label={t("proposal.title")}
          data-testid="pmo-proposal"
          className="space-y-3 rounded-[var(--radius-ctl)] border border-line p-3"
        >
          <h3 className="font-medium">{t("proposal.title")}</h3>
          <p className="text-sm">{t("proposal.body", { count: proposal.rows.length })}</p>
          {proposal.skipped_other_currency > 0 && (
            <p className={NOTICE.warn}>
              {t("proposal.skippedCurrency", {
                count: proposal.skipped_other_currency,
                currency,
              })}
            </p>
          )}
          {proposal.skipped_negative_months.length > 0 && (
            <p className={NOTICE.warn}>
              {t("proposal.skippedNegative", {
                months: proposal.skipped_negative_months
                  .map((m) => monthName(m.slice(0, 7)))
                  .join(", "),
              })}
            </p>
          )}
          {proposal.rows.length > 0 && (
            <ul aria-label={t("proposal.title")} className="grid gap-1 text-sm sm:grid-cols-2">
              {proposal.rows.map((p) => (
                <li key={p.month} className="flex justify-between gap-3">
                  <span>{monthName(p.month.slice(0, 7))}</span>
                  <span className="tabular-nums">{moneyText(p.amount, currency, locale)}</span>
                </li>
              ))}
            </ul>
          )}
          <div className="flex flex-wrap gap-2">
            <Button
              kind="brass"
              disabled={busy || proposal.rows.length === 0}
              onClick={() => void confirmProposal()}
            >
              {t("proposal.confirm")}
            </Button>
            <Button kind="ghost" disabled={busy} onClick={() => setProposal(null)}>
              {t("proposal.cancel")}
            </Button>
          </div>
        </div>
      )}

      {decide && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setTried(true);
            if (valid) void save(rows);
          }}
          className="space-y-3"
        >
          {rows.length === 0 && <p className="text-sm text-muted">{t("empty")}</p>}
          {rows.map((r, i) => (
            <div
              key={i}
              data-testid="period-row"
              className="grid items-start gap-3 sm:grid-cols-[10rem_1fr_1fr_auto]"
            >
              <Field
                label={t("month")}
                type="month"
                value={r.month}
                onChange={(e) => edit(i, { month: e.target.value })}
                error={rowError(r)}
              />
              <Field
                label={t("amount", { currency })}
                inputMode="decimal"
                dir="ltr"
                value={r.amount}
                onChange={(e) => edit(i, { amount: e.target.value, source: "manual" })}
                error={amountError(r)}
              />
              <Field
                label={t("note")}
                maxLength={500}
                dir="auto"
                value={r.note}
                onChange={(e) => edit(i, { note: e.target.value })}
              />
              <Button
                kind="ghost"
                className="sm:mt-6"
                aria-label={t("remove", { month: r.month || String(i + 1) })}
                onClick={() => {
                  setSaved(false);
                  setRows((list) => list.filter((_, j) => j !== i));
                }}
              >
                {t("removeShort")}
              </Button>
            </div>
          ))}
          <div className="flex flex-wrap items-center gap-2">
            <Button
              kind="ghost"
              onClick={() => {
                setSaved(false);
                setRows((list) => [
                  ...list,
                  { month: nextMonth(list), amount: "", note: "", source: "manual" },
                ]);
              }}
            >
              {t("add")}
            </Button>
            {escalation.pmo_available && (
              <Button kind="ghost" disabled={busy} onClick={() => void fillFromPmo()}>
                {t("fillPmo")}
              </Button>
            )}
            <Button type="submit" kind="brass" disabled={busy}>
              {t("save")}
            </Button>
            {saved && (
              <span role="status" className="text-sm text-on-green">
                {t("saved")}
              </span>
            )}
          </div>
        </form>
      )}

      {error && <Notice notice={error} />}

      {upload && (
        <CsvUpload
          label={t("csv")}
          hint={t("csvHint")}
          upload={(file) => escalationApi.uploadPeriodsCsv(projectId, file)}
          onDone={() => {
            escalationApi
              .getEscalation(projectId)
              .then((view) => {
                onSaved(view);
                setRows((view.contract?.periods ?? []).map(toRow));
              })
              .catch((err) => setError(toNotice(err)));
          }}
        />
      )}
    </Card>
  );
}
