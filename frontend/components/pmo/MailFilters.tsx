"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { Card } from "@/components/ui/Card";
import { ListSearch } from "@/components/ui/ListSearch";
import {
  MAIL_CATEGORIES,
  MAIL_DIRECTIONS,
  MAIL_STATUSES,
  type MailFilters as Filters,
} from "@/lib/pmo-api";

import { usePmoText } from "./reasonText";
import { field, primary } from "./ui";

const EMPTY: Filters = {};

/**
 * Filters of the mail register: category, direction (relative to our organisation), from
 * organisation (part of the name), reply status, sent date range and a search of number or
 * subject. The filters apply when the form is sent; the "due in 7 days" card's filter rides along.
 */
export function MailFilters({
  initial = EMPTY,
  onApply,
}: {
  initial?: Filters;
  onApply: (filters: Filters) => void;
}) {
  const t = useTranslations("pmo.mail.filters");
  const tf = useTranslations("pmo.filters");
  const td = useTranslations("pmo.directions");
  const hint = useTranslations("pmo.mail")("directionHint");
  const say = usePmoText();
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
        {t("category")}
        <select className={field} value={value.category ?? ""} onChange={set("category")}>
          <option value="">{tf("any")}</option>
          {MAIL_CATEGORIES.map((c) => (
            <option key={c} value={c}>
              {say.enumValue("mail_type", c)}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1">
        {t("direction")}
        <select className={field} value={value.direction ?? ""} onChange={set("direction")}>
          <option value="">{tf("any")}</option>
          {MAIL_DIRECTIONS.map((d) => (
            <option key={d} value={d}>
              {td(d)}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1">
        {t("status")}
        <select className={field} value={value.status ?? ""} onChange={set("status")}>
          <option value="">{tf("any")}</option>
          {MAIL_STATUSES.map((s) => (
            <option key={s} value={s}>
              {t(s === "awaiting" ? "statusAwaiting" : "statusReplied")}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1">
        {t("fromOrg")}
        <input
          className={field}
          dir="auto"
          value={value.from_org ?? ""}
          onChange={set("from_org")}
        />
      </label>
      <label className="flex flex-col gap-1">
        {t("sentFrom")}
        <input
          type="date"
          className={field}
          value={value.sent_from ?? ""}
          onChange={set("sent_from")}
        />
      </label>
      <label className="flex flex-col gap-1">
        {t("sentTo")}
        <input
          type="date"
          className={field}
          value={value.sent_to ?? ""}
          onChange={set("sent_to")}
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
      <p className="basis-full text-xs text-muted">{hint}</p>
    </Card>
  );
}
