"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { Card } from "@/components/ui/Card";
import { ListCard } from "@/components/ui/ListCard";
import { ListSearch } from "@/components/ui/ListSearch";
import {
  BP_CATEGORIES,
  type ChangeRecordFilters as Filters,
  type ChangeRecordView,
} from "@/lib/pmo-api";

import { field, primary } from "./ui";

const EMPTY: Filters = {};

/**
 * Filters of the change records: business-process type and status (each the whole value as
 * Unifier wrote it), category, the created date range, and a search of number or title. They
 * apply when the form is sent; the cards' own filters (open, overdue) ride along unchanged.
 */
export function ChangeRecordFilters({
  bpTypes,
  initial = EMPTY,
  onApply,
}: {
  /** Types seen so far, offered as suggestions. */
  bpTypes: readonly string[];
  /** The filters applied now (from the address). */
  initial?: Filters;
  onApply: (filters: Filters) => void;
}) {
  const t = useTranslations("pmo.changes.filters");
  const tf = useTranslations("pmo.filters");
  const tc = useTranslations("pmo.bpCategories");
  const [value, setValue] = useState<Filters>(initial);
  const set = (name: keyof Filters) => (e: { target: { value: string } }) =>
    setValue((v) => ({ ...v, [name]: e.target.value }));
  return (
    <Card
      as="form"
      aria-label={t("title")}
      className="flex flex-wrap items-end gap-3 p-3 text-sm"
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
        {t("createdFrom")}
        <input
          type="date"
          className={field}
          value={value.created_from ?? ""}
          onChange={set("created_from")}
        />
      </label>
      <label className="flex flex-col gap-1">
        {t("createdTo")}
        <input
          type="date"
          className={field}
          value={value.created_to ?? ""}
          onChange={set("created_to")}
        />
      </label>
      <ListSearch
        label={t("search")}
        showLabel
        value={value.q ?? ""}
        onChange={(q) => setValue((v) => ({ ...v, q }))}
      />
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
    </Card>
  );
}

/** "CO-001 · Extra rebar at core": the record's reference and title. */
export function changeRecordName(r: ChangeRecordView): string {
  return `${r.record_number} · ${r.title}`;
}

/**
 * One page of the project's Unifier records as selectable cards, in the API's order: reference
 * and title, then status and category in words. `hrefFor` is the record's selection on the
 * same page; `selectedId` null marks no card (none chosen, or the chosen one is not listed).
 */
export function ChangeRecordList({
  records,
  selectedId,
  selectedWide = false,
  hrefFor,
}: {
  records: readonly ChangeRecordView[];
  selectedId: string | null;
  /** The selection is the default first one, shown beside the list on wide screens only. */
  selectedWide?: boolean;
  hrefFor: (id: string) => string;
}) {
  const tc = useTranslations("pmo.bpCategories");
  return (
    <ul className="flex flex-col gap-2" data-testid="change-list">
      {records.map((r) => (
        <ListCard
          key={r.id}
          testId="change-row"
          href={hrefFor(r.id)}
          selected={r.id === selectedId && (selectedWide ? "wide" : true)}
          title={changeRecordName(r)}
          sub={
            <>
              <bdi>{r.status_raw}</bdi> · {tc(r.category)}
            </>
          }
        />
      ))}
    </ul>
  );
}
