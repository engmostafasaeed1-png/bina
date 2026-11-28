"use client";

import { useTranslations } from "next-intl";
import { useId } from "react";

import { FIELD_CLASS } from "./Field";

/** Two date inputs (from, to) for a range filter; an emptied input reports `null`. */
export function DateRange({
  from,
  to,
  onChange,
  label,
}: {
  from?: string;
  to?: string;
  onChange: (v: { from: string | null; to: string | null }) => void;
  label: string;
}) {
  const t = useTranslations("filters");
  const id = useId();
  return (
    <div role="group" aria-label={label} className="flex flex-wrap items-end gap-2">
      <div className="flex flex-col gap-1">
        <label htmlFor={`${id}-from`} className="text-sm text-muted">
          {t("from")}
        </label>
        <input
          id={`${id}-from`}
          type="date"
          className={FIELD_CLASS}
          value={from ?? ""}
          max={to || undefined}
          onChange={(e) => onChange({ from: e.target.value || null, to: to ?? null })}
        />
      </div>
      <div className="flex flex-col gap-1">
        <label htmlFor={`${id}-to`} className="text-sm text-muted">
          {t("to")}
        </label>
        <input
          id={`${id}-to`}
          type="date"
          className={FIELD_CLASS}
          value={to ?? ""}
          min={from || undefined}
          onChange={(e) => onChange({ from: from ?? null, to: e.target.value || null })}
        />
      </div>
    </div>
  );
}
