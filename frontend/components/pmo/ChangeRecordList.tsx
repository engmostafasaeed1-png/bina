"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import {
  BP_CATEGORIES,
  type ChangeRecordFilters as Filters,
  type ChangeRecordView,
} from "@/lib/pmo-api";

import { DualDate } from "./DualDate";
import { Money } from "./Money";
import { cell, field, primary } from "./ui";

const EMPTY: Filters = {};

/**
 * Filters of the change records: business-process type and status (each the whole value as
 * Unifier wrote it), category, and a search of number or title. They apply when the form is sent.
 */
export function ChangeRecordFilters({
  bpTypes,
  onApply,
}: {
  /** Types seen so far, offered as suggestions. */
  bpTypes: readonly string[];
  onApply: (filters: Filters) => void;
}) {
  const t = useTranslations("pmo.changes.filters");
  const tf = useTranslations("pmo.filters");
  const tc = useTranslations("pmo.bpCategories");
  const [value, setValue] = useState<Filters>(EMPTY);
  const set = (name: keyof Filters) => (e: { target: { value: string } }) =>
    setValue((v) => ({ ...v, [name]: e.target.value }));
  return (
    <form
      aria-label={t("title")}
      className="flex flex-wrap items-end gap-3 rounded-sm bg-surface p-3 text-sm"
      onSubmit={(e) => {
        e.preventDefault();
        onApply(value);
      }}
    >
      <label className="flex flex-col gap-1">
        {t("bpType")}
        <input
          className={field}
          dir="auto"
          list="pmo-bp-types"
          title={t("bpTypeHint")}
          value={value.bp_type ?? ""}
          onChange={set("bp_type")}
        />
        <datalist id="pmo-bp-types">
          {bpTypes.map((b) => (
            <option key={b} value={b} />
          ))}
        </datalist>
      </label>
      <label className="flex flex-col gap-1">
        {t("category")}
        <select className={field} value={value.category ?? ""} onChange={set("category")}>
          <option value="">{tf("any")}</option>
          {BP_CATEGORIES.map((c) => (
            <option key={c} value={c}>
              {tc(c)}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1">
        {t("status")}
        <input
          className={field}
          dir="auto"
          title={t("statusHint")}
          value={value.status ?? ""}
          onChange={set("status")}
        />
      </label>
      <label className="flex flex-col gap-1">
        {t("search")}
        <input
          type="search"
          className={field}
          dir="auto"
          value={value.q ?? ""}
          onChange={set("q")}
        />
      </label>
      <button type="submit" className={primary}>
        {tf("apply")}
      </button>
      <button
        type="button"
        className="text-sm underline underline-offset-2"
        onClick={() => {
          setValue(EMPTY);
          onApply(EMPTY);
        }}
      >
        {tf("clear")}
      </button>
    </form>
  );
}

/** One page of the project's Unifier records; amounts in the record's currency. */
export function ChangeRecordList({ records }: { records: readonly ChangeRecordView[] }) {
  const t = useTranslations("pmo.changes");
  const tc = useTranslations("pmo.bpCategories");
  const columns = [
    "number",
    "bpType",
    "category",
    "title",
    "status",
    "created",
    "due",
    "amount",
    "approved",
  ] as const;
  if (records.length === 0) return <p className="text-muted">{t("empty")}</p>;
  return (
    <div className="overflow-x-auto rounded-sm bg-surface">
      <table className="w-full text-start text-sm">
        <thead>
          <tr className="border-b border-line text-muted">
            {columns.map((c) => (
              <th key={c} scope="col" className={`${cell} font-medium`}>
                {t(`columns.${c}`)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {records.map((r) => (
            <tr
              key={r.id}
              data-testid="change-row"
              className="border-b border-line last:border-b-0"
            >
              <td className={`${cell} tabular-nums`} dir="auto">
                {r.record_number}
              </td>
              <td className={cell} dir="auto">
                {r.bp_type}
              </td>
              <td className={cell}>{tc(r.category)}</td>
              <td className={cell} dir="auto">
                {r.title}
              </td>
              <td className={cell} dir="auto">
                {r.status_raw}
              </td>
              <td className={cell}>
                <DualDate value={r.created_on} />
              </td>
              <td className={cell}>
                <DualDate value={r.due_on} />
              </td>
              <td className={cell}>
                <Money amount={r.amount} currency={r.currency} />
              </td>
              <td className={cell}>
                <Money amount={r.approved_amount} currency={r.currency} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
