"use client";

import { useTranslations } from "next-intl";

import { useUsageFormat } from "@/components/platform/ai/usageFormat";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { AI_JOBS, USAGE_MAX_YEAR, USAGE_MIN_YEAR } from "@/lib/platform-api";

export type UsageFilterValues = {
  /** `YYYY-MM`, always valid. */
  month: string;
  company: string;
  job: string;
  provider: string;
};

export type CompanyChoice = { id: string; label: string };

const MONTHS = Array.from({ length: 12 }, (_, i) => i + 1);
const pad = (n: number) => String(n).padStart(2, "0");

/**
 * The filters of the Token use screen. The month is two selects (year, month) that only offer
 * valid months, so an invalid one cannot be made. "" in the others means all.
 */
export function UsageFilters({
  values,
  companies,
  providers,
  currentYear,
  onChange,
}: {
  values: UsageFilterValues;
  companies: CompanyChoice[];
  providers: string[];
  currentYear: number;
  onChange: (changes: Partial<UsageFilterValues>) => void;
}) {
  const t = useTranslations("platform.ai.usage.filters");
  const f = useUsageFormat();
  const year = Number(values.month.slice(0, 4));
  const month = values.month.slice(5, 7);
  const last = Math.min(USAGE_MAX_YEAR, Math.max(currentYear, year));
  const years = Array.from({ length: last - USAGE_MIN_YEAR + 1 }, (_, i) => last - i);
  const filtered = !!(values.company || values.job || values.provider);

  return (
    <fieldset className="flex flex-wrap items-end gap-3">
      <legend className="sr-only">{t("label")}</legend>
      <Field
        as="select"
        label={t("month")}
        wrapperClassName="min-w-36"
        value={month}
        onChange={(e) => onChange({ month: `${year}-${e.target.value}` })}
      >
        {MONTHS.map((m) => (
          <option key={m} value={pad(m)}>
            {f.monthName(m)}
          </option>
        ))}
      </Field>
      <Field
        as="select"
        label={t("year")}
        wrapperClassName="min-w-28"
        value={String(year)}
        onChange={(e) => onChange({ month: `${e.target.value}-${month}` })}
      >
        {years.map((y) => (
          <option key={y} value={String(y)}>
            {f.year(y)}
          </option>
        ))}
      </Field>
      <Field
        as="select"
        label={t("company")}
        wrapperClassName="min-w-48"
        value={values.company}
        onChange={(e) => onChange({ company: e.target.value })}
      >
        <option value="">{t("allCompanies")}</option>
        {companies.map((c) => (
          <option key={c.id} value={c.id}>
            {c.label}
          </option>
        ))}
      </Field>
      <Field
        as="select"
        label={t("job")}
        wrapperClassName="min-w-44"
        value={values.job}
        onChange={(e) => onChange({ job: e.target.value })}
      >
        <option value="">{t("allJobs")}</option>
        {AI_JOBS.map((j) => (
          <option key={j} value={j}>
            {f.job(j)}
          </option>
        ))}
      </Field>
      <Field
        as="select"
        label={t("provider")}
        wrapperClassName="min-w-44"
        value={values.provider}
        onChange={(e) => onChange({ provider: e.target.value })}
      >
        <option value="">{t("allProviders")}</option>
        {providers.map((p) => (
          <option key={p} value={p}>
            {p}
          </option>
        ))}
      </Field>
      {filtered && (
        <Button kind="ghost" onClick={() => onChange({ company: "", job: "", provider: "" })}>
          {t("clear")}
        </Button>
      )}
    </fieldset>
  );
}
