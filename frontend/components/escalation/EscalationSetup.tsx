"use client";

import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { useEscalationAccess } from "@/components/licence/useAccess";
import { dualDateText } from "@/components/pmo/DualDate";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { NOTICE } from "@/components/ui/notice";
import { Link } from "@/i18n/navigation";
import {
  CURRENCIES,
  defaultBaseMonth,
  escalationApi,
  moneyText,
  THRESHOLD_MODES,
  plainDecimal,
  unitsText,
  useEscalationError,
  weightUnits,
  type ContractIn,
  type Currency,
  type EscalationView,
  type SuggestionData,
  type ThresholdMode,
} from "@/lib/escalation-api";

import { SuggestFromClause } from "./SuggestFromClause";
import { escalationHref, seriesName, useSeries } from "./useEscalation";

const MAX_ITEMS = 10;
const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const MONEY = /^\d+(\.\d{1,4})?$/;
const PERCENT = /^\d+(\.\d{1,2})?$/;

type ItemRow = { series_id: string; weight: string; label: string };

function Section({
  id,
  title,
  intro,
  children,
}: {
  id: string;
  title: string;
  intro?: string;
  children: React.ReactNode;
}) {
  return (
    <Card as="section" aria-labelledby={`${id}-title`} className="space-y-3 p-4">
      <div>
        <h2 id={`${id}-title`} className="font-display text-lg font-semibold">
          {title}
        </h2>
        {intro && <p className="mt-1 text-sm text-muted">{intro}</p>}
      </div>
      {children}
    </Card>
  );
}

/**
 * The escalation setup: currency, contract value and dates (each with its Hijri date beside it),
 * the base month (the month 28 days before the tender date, changeable), the lag, and the formula
 * a + Σ b·(In/I0): the fixed portion and one weight per index series of the library. The sum must
 * be exactly 1.0000 or Save stays off. Then the threshold and its mode, the cap and, for an
 * employer, the PMO party whose invoices fill the periods. A reader sees the same form without
 * Save. "Suggest from the contract" only fills the form; nothing is saved until Save.
 */
export function EscalationSetup({
  projectId,
  escalation,
  onSaved,
}: {
  projectId: string;
  escalation: EscalationView;
  onSaved: (view: EscalationView) => void;
}) {
  const t = useTranslations("escalation.setup");
  const locale = useLocale();
  const lang = locale === "ar" ? "ar" : "en";
  const toNotice = useEscalationError();
  const { decide } = useEscalationAccess();
  const { series, error: seriesError } = useSeries();
  const c = escalation.contract;

  const [currency, setCurrency] = useState<Currency>(c?.currency ?? "SAR");
  const [value, setValue] = useState(plainDecimal(c?.contract_value));
  const [completion, setCompletion] = useState(c?.completion_date ?? "");
  const [tender, setTender] = useState(c?.tender_date ?? "");
  const [baseMonth, setBaseMonth] = useState(c?.base_month.slice(0, 7) ?? "");
  const [baseTouched, setBaseTouched] = useState(c !== null);
  const [lag, setLag] = useState(String(c?.lag_months ?? 0));
  const [fixed, setFixed] = useState(plainDecimal(c?.fixed_portion));
  const [items, setItems] = useState<ItemRow[]>(
    escalation.items.map((i) => ({
      series_id: i.series_id,
      weight: plainDecimal(i.weight),
      label: i.label ?? "",
    })),
  );
  const [thresholdPct, setThresholdPct] = useState(plainDecimal(c?.threshold_pct));
  const [mode, setMode] = useState<ThresholdMode>(c?.threshold_mode ?? "excess");
  const [capPct, setCapPct] = useState(plainDecimal(c?.cap_pct));
  const [pmoParty, setPmoParty] = useState(c?.pmo_party ?? "");
  const [suggested, setSuggested] = useState<SuggestionData | null>(null);
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<ErrorNotice | null>(null);

  const touch =
    <T,>(set: (v: T) => void) =>
    (v: T) => {
      setSaved(false);
      set(v);
    };

  // The weights as ten-thousandths, so the sum is exact (no floating point).
  const fixedUnits = weightUnits(fixed);
  const weightList = items.map((i) => weightUnits(i.weight));
  const sumUnits = (fixedUnits ?? 0) + weightList.reduce<number>((n, w) => n + (w ?? 0), 0);
  const sumOk =
    fixedUnits !== null && weightList.every((w) => w !== null && w > 0) && sumUnits === 10_000;
  const sumText = `${unitsText(fixedUnits ?? 0)} + Σ ${unitsText(sumUnits - (fixedUnits ?? 0))} = ${unitsText(sumUnits)}`;

  const chosen = items.map((i) => i.series_id).filter(Boolean);
  const seriesOk =
    items.length >= 1 && items.every((i) => i.series_id) && new Set(chosen).size === chosen.length;
  const baseGiven =
    MONTH.test(baseMonth) || (DATE.test(tender) && defaultBaseMonth(tender) !== null);
  const thresholdOk =
    thresholdPct === "" || (PERCENT.test(thresholdPct) && Number(thresholdPct) <= 100);
  const capOk =
    capPct === "" || (PERCENT.test(capPct) && Number(capPct) > 0 && Number(capPct) <= 100);
  const valid =
    MONEY.test(value) &&
    Number(value) > 0 &&
    DATE.test(completion) &&
    (tender === "" || DATE.test(tender)) &&
    baseGiven &&
    /^\d{1,2}$/.test(lag) &&
    Number(lag) <= 12 &&
    seriesOk &&
    sumOk &&
    thresholdOk &&
    capOk;

  const hijri = (iso: string) => (DATE.test(iso) ? dualDateText(iso, lang) : undefined);
  const show = (cond: boolean, message: string) => (tried && cond ? message : undefined);

  function changeTender(next: string) {
    setSaved(false);
    setTender(next);
    if (!baseTouched) setBaseMonth(defaultBaseMonth(next)?.slice(0, 7) ?? "");
  }

  function apply(s: SuggestionData) {
    setSaved(false);
    if (s.fixed_portion !== null) setFixed(plainDecimal(s.fixed_portion));
    if (s.lag_months !== null && s.lag_months >= 0 && s.lag_months <= 12)
      setLag(String(s.lag_months));
    if (s.threshold_pct !== null) {
      setThresholdPct(plainDecimal(s.threshold_pct));
      setMode(s.threshold_mode ?? "excess");
    }
    if (s.cap_pct !== null) setCapPct(plainDecimal(s.cap_pct));
    setSuggested(s);
  }

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setTried(true);
    setSaved(false);
    if (!valid) return;
    setBusy(true);
    setError(null);
    const body: ContractIn = {
      currency,
      contract_value: value,
      completion_date: completion,
      tender_date: tender || null,
      base_month: MONTH.test(baseMonth) ? `${baseMonth}-01` : null,
      lag_months: Number(lag),
      fixed_portion: fixed,
      items: items.map((i) => ({
        series_id: i.series_id,
        weight: i.weight,
        label: i.label.trim() || null,
      })),
      threshold_pct: thresholdPct || null,
      threshold_mode: thresholdPct ? mode : null,
      cap_pct: capPct || null,
      pmo_party: escalation.wording === "exposure" ? pmoParty.trim() || null : null,
    };
    try {
      onSaved(await escalationApi.saveContract(projectId, body));
      setSaved(true);
    } catch (err) {
      setError(toNotice(err));
    } finally {
      setBusy(false);
    }
  }

  const editItem = (i: number, change: Partial<ItemRow>) => {
    setSaved(false);
    setItems((list) => list.map((r, j) => (j === i ? { ...r, ...change } : r)));
  };

  return (
    <div className="space-y-6">
      {!decide && <p className={NOTICE.info}>{t("readOnly")}</p>}
      <form onSubmit={(e) => void save(e)} className="space-y-6" aria-label={t("formLabel")}>
        <fieldset disabled={!decide} className="min-w-0 space-y-6 border-0 p-0">
          <Section id="contract" title={t("contract.title")} intro={t("contract.intro")}>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field
                as="select"
                label={t("contract.currency")}
                value={currency}
                onChange={(e) => touch(setCurrency)(e.target.value as Currency)}
              >
                {CURRENCIES.map((cur) => (
                  <option key={cur} value={cur}>
                    {cur}
                  </option>
                ))}
              </Field>
              <Field
                label={t("contract.value")}
                inputMode="decimal"
                dir="ltr"
                value={value}
                onChange={(e) => touch(setValue)(e.target.value)}
                hint={
                  MONEY.test(value) ? (moneyText(value, currency, locale) ?? undefined) : undefined
                }
                error={show(!MONEY.test(value) || Number(value) <= 0, t("contract.valueInvalid"))}
              />
              <Field
                label={t("contract.completion")}
                type="date"
                value={completion}
                onChange={(e) => touch(setCompletion)(e.target.value)}
                hint={hijri(completion)}
                error={show(!DATE.test(completion), t("contract.dateRequired"))}
              />
              <Field
                label={t("contract.tender")}
                type="date"
                value={tender}
                onChange={(e) => changeTender(e.target.value)}
                hint={hijri(tender)}
              />
              <Field
                label={t("contract.baseMonth")}
                type="month"
                value={baseMonth}
                onChange={(e) => {
                  setBaseTouched(true);
                  touch(setBaseMonth)(e.target.value);
                }}
                hint={
                  MONTH.test(baseMonth)
                    ? `${t("contract.baseHint")} ${dualDateText(`${baseMonth}-01`, lang)}`
                    : t("contract.baseHint")
                }
                error={show(!baseGiven, t("contract.baseRequired"))}
              />
              <Field
                label={t("contract.lag")}
                type="number"
                min={0}
                max={12}
                dir="ltr"
                value={lag}
                onChange={(e) => touch(setLag)(e.target.value)}
                hint={t("contract.lagHint")}
                error={show(!/^\d{1,2}$/.test(lag) || Number(lag) > 12, t("contract.lagInvalid"))}
              />
            </div>
          </Section>

          <Section id="formula" title={t("formula.title")} intro={t("formula.intro")}>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field
                label={t("formula.fixed")}
                inputMode="decimal"
                dir="ltr"
                value={fixed}
                onChange={(e) => touch(setFixed)(e.target.value)}
                hint={t("formula.fixedHint")}
                error={show(fixedUnits === null, t("formula.weightInvalid"))}
              />
            </div>

            {suggested && suggested.items.length > 0 && (
              <div className="space-y-2 rounded-[var(--radius-ctl)] border border-line p-3">
                <h3 className="text-sm font-medium">{t("formula.fromClause")}</h3>
                <ul className="space-y-1 text-sm">
                  {suggested.items.map((s, i) => (
                    <li key={i} className="flex flex-wrap items-center justify-between gap-2">
                      <bdi>{s.description}</bdi>
                      <span className="flex items-center gap-2">
                        <span className="tabular-nums" dir="ltr">
                          {s.weight}
                        </span>
                        {decide && items.length < MAX_ITEMS && (
                          <Button
                            kind="ghost"
                            onClick={() =>
                              setItems((list) => [
                                ...list,
                                {
                                  series_id: "",
                                  weight: plainDecimal(s.weight),
                                  label: s.description,
                                },
                              ])
                            }
                          >
                            {t("formula.addAsRow")}
                          </Button>
                        )}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {series && series.length === 0 && (
              <p className={NOTICE.info}>
                {t("formula.noSeries")}{" "}
                <Link href={escalationHref(projectId, "indices")} className="underline">
                  {t("formula.openIndices")}
                </Link>
              </p>
            )}
            {seriesError && <Notice notice={seriesError} />}

            {items.map((row, i) => (
              <div
                key={i}
                data-testid="formula-item"
                className="grid items-start gap-3 sm:grid-cols-[2fr_8rem_1fr_auto]"
              >
                <Field
                  as="select"
                  label={t("formula.series")}
                  value={row.series_id}
                  onChange={(e) => editItem(i, { series_id: e.target.value })}
                  error={show(
                    !row.series_id || chosen.filter((s) => s === row.series_id).length > 1,
                    row.series_id ? t("formula.seriesTwice") : t("formula.seriesRequired"),
                  )}
                >
                  <option value="">{t("formula.pickSeries")}</option>
                  {(series ?? []).map((s) => (
                    <option key={s.id} value={s.id}>
                      {seriesName(s, locale)}
                    </option>
                  ))}
                </Field>
                <Field
                  label={t("formula.weight")}
                  inputMode="decimal"
                  dir="ltr"
                  value={row.weight}
                  onChange={(e) => editItem(i, { weight: e.target.value })}
                  error={show(
                    weightList[i] === null || (weightList[i] ?? 0) <= 0,
                    t("formula.weightInvalid"),
                  )}
                />
                <Field
                  label={t("formula.label")}
                  maxLength={200}
                  dir="auto"
                  value={row.label}
                  onChange={(e) => editItem(i, { label: e.target.value })}
                />
                <Button
                  kind="ghost"
                  className="sm:mt-6"
                  aria-label={t("formula.remove", { n: i + 1 })}
                  onClick={() => {
                    setSaved(false);
                    setItems((list) => list.filter((_, j) => j !== i));
                  }}
                >
                  {t("formula.removeShort")}
                </Button>
              </div>
            ))}

            <div className="flex flex-wrap items-center gap-3">
              <Button
                kind="ghost"
                disabled={items.length >= MAX_ITEMS}
                onClick={() => {
                  setSaved(false);
                  setItems((list) => [...list, { series_id: "", weight: "", label: "" }]);
                }}
              >
                {t("formula.addItem")}
              </Button>
              <p
                data-testid="weights-sum"
                data-ok={sumOk ? "true" : "false"}
                role="status"
                className={`text-sm font-medium tabular-nums ${sumOk ? "text-on-green" : "text-on-amber"}`}
                dir="ltr"
              >
                {sumText}
              </p>
            </div>
            {!sumOk && <p className="text-sm text-on-amber">{t("formula.sumMustBeOne")}</p>}
          </Section>

          <Section id="limits" title={t("limits.title")} intro={t("limits.intro")}>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              <Field
                label={t("limits.threshold")}
                inputMode="decimal"
                dir="ltr"
                value={thresholdPct}
                onChange={(e) => touch(setThresholdPct)(e.target.value)}
                hint={t("limits.thresholdHint")}
                error={show(!thresholdOk, t("limits.percentInvalid"))}
              />
              {thresholdPct !== "" && (
                <Field
                  as="select"
                  label={t("limits.mode")}
                  value={mode}
                  onChange={(e) => touch(setMode)(e.target.value as ThresholdMode)}
                  hint={t(`limits.modeHint.${mode}`)}
                >
                  {THRESHOLD_MODES.map((m) => (
                    <option key={m} value={m}>
                      {t(`limits.modes.${m}`)}
                    </option>
                  ))}
                </Field>
              )}
              <Field
                label={t("limits.cap")}
                inputMode="decimal"
                dir="ltr"
                value={capPct}
                onChange={(e) => touch(setCapPct)(e.target.value)}
                hint={t("limits.capHint")}
                error={show(!capOk, t("limits.capInvalid"))}
              />
              {escalation.wording === "exposure" && (
                <Field
                  label={t("limits.pmoParty")}
                  maxLength={200}
                  dir="auto"
                  value={pmoParty}
                  onChange={(e) => touch(setPmoParty)(e.target.value)}
                  hint={t("limits.pmoPartyHint")}
                />
              )}
            </div>
          </Section>
        </fieldset>

        {error && <Notice notice={error} />}
        {tried && !valid && sumOk && (
          <p role="alert" className={NOTICE.warn}>
            {t("fixErrors")}
          </p>
        )}
        {decide && (
          <div className="flex flex-wrap items-center gap-3">
            <Button type="submit" kind="brass" disabled={busy || !sumOk}>
              {t("save")}
            </Button>
            {saved && (
              <span role="status" className="text-sm text-on-green">
                {t("saved")}
              </span>
            )}
          </div>
        )}
      </form>

      {decide && (
        <Section id="suggest" title={t("suggestTitle")} intro={t("suggestIntro")}>
          <SuggestFromClause
            projectId={projectId}
            saved={c !== null}
            suggestion={escalation.suggestion}
            onView={onSaved}
            onApply={apply}
          />
        </Section>
      )}
    </div>
  );
}
