import { useTranslations } from "next-intl";
import { useCallback, useRef } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { ApiError, request, requestBlob } from "@/lib/api";
import { OVERVIEW_PREFIX, written } from "@/lib/cache";
import { saveBlob } from "@/lib/notices-api";

/**
 * The price escalation API (backend `app/escalation/api.py`, module `price_escalation`). Money,
 * weights, index values and Pn are decimal strings both ways (never floats); a month is the
 * first day of the month as `YYYY-MM-01`. A figure that cannot be worked out is `null`, never 0.
 */

export const CURRENCIES = ["SAR", "EGP", "AED", "QAR", "USD"] as const;
export type Currency = (typeof CURRENCIES)[number];
export const COUNTRIES = ["SA", "EG", "AE", "QA", "other"] as const;
export type Country = (typeof COUNTRIES)[number];
export const THRESHOLD_MODES = ["excess", "full"] as const;
export type ThresholdMode = (typeof THRESHOLD_MODES)[number];
export type ValueStatus = "provisional" | "final";
export type PeriodSource = "manual" | "csv" | "pmo";
/** `exposure`: the project pays the escalation (employer, agent); `claimable`: the contractor claims it. */
export type Wording = "exposure" | "claimable";

export type SeriesIn = {
  name_en: string;
  name_ar: string;
  country: Country;
  source: string;
  unit: string;
  catalogue_key: string | null;
};
export type SeriesView = SeriesIn & {
  id: string;
  latest_month: string | null;
  latest_value: string | null;
  latest_status: ValueStatus | null;
};

export type ValueIn = {
  month: string;
  value: string;
  status: ValueStatus;
  note?: string | null;
};
export type ValueView = {
  month: string;
  value: string;
  status: ValueStatus;
  /** The provisional figure a final one replaced. */
  provisional_value: string | null;
  note: string | null;
};
export type Saved = { created: number; updated: number };

/** A catalogue entry: a name and where it is published, never a value (always check the source). */
export type CatalogueEntry = {
  key: string;
  name_en: string;
  name_ar: string;
  country: Country;
  source: string;
  unit: string;
  verify_source: boolean;
};

export type ItemIn = { series_id: string; weight: string; label: string | null };
export type ContractIn = {
  currency: Currency;
  contract_value: string;
  completion_date: string;
  tender_date: string | null;
  base_month: string | null;
  lag_months: number;
  fixed_portion: string;
  items: ItemIn[];
  threshold_pct: string | null;
  threshold_mode: ThresholdMode | null;
  cap_pct: string | null;
  pmo_party: string | null;
};

export type PeriodIn = {
  month: string;
  amount: string;
  source: PeriodSource;
  note: string | null;
};
export type PmoProposal = {
  rows: PeriodIn[];
  skipped_other_currency: number;
  skipped_negative_months: string[];
};

export type ContractView = {
  id: string;
  currency: Currency;
  contract_value: string;
  completion_date: string;
  tender_date: string | null;
  base_month: string;
  lag_months: number;
  fixed_portion: string;
  threshold_pct: string | null;
  threshold_mode: ThresholdMode | null;
  cap_pct: string | null;
  pmo_party: string | null;
  periods: { month: string; amount: string; source: PeriodSource; note: string | null }[];
};
export type ItemView = {
  series_id: string;
  name_en: string;
  name_ar: string;
  weight: string;
  label: string | null;
  base_value: string | null;
};

export type PeriodResult = {
  month: string;
  index_month: string;
  amount: string;
  pn: string | null;
  factor: string | null;
  adjustment: string | null;
  cumulative: string;
  provisional: boolean;
  capped: boolean;
  /** The change a final index value made to a figure first worked out from a provisional one. */
  revision: string | null;
  missing: string[];
  index_values: Record<string, string | null>;
};
export type ForecastView = {
  remaining_value: string;
  months: number;
  monthly_amount: string;
  pn: string | null;
  adjustment: string | null;
  provisional: boolean;
  exposure: string | null;
};
export type ResultsView = {
  periods: PeriodResult[];
  cumulative: string;
  cap_amount: string | null;
  cap_used_pct: string | null;
  forecast: ForecastView;
  latest_pn: string | null;
  ratios: { series_id: string; points: [string, string | null][] }[];
};

export const WARNING_CODES = ["threshold_crossed", "index_missing", "cap_near"] as const;
export type WarningView = {
  /** Any string: a code this screen does not know yet is shown in general words. */
  code: string;
  severity: "warn" | "info";
  month: string | null;
  figures: Record<string, string>;
};

/** The model's proposal from the pasted clause; numbers are strings, any of them may be null. */
export type SuggestionData = {
  fixed_portion: string | null;
  items: { description: string; weight: string }[];
  base_date_rule: string | null;
  lag_months: number | null;
  threshold_pct: string | null;
  threshold_mode: ThresholdMode | null;
  cap_pct: string | null;
  weights_sum: string | null;
};
export type SuggestionView = {
  status: "pending" | "ready" | "skipped" | "failed";
  suggestion: SuggestionData | null;
  suggested_at: string | null;
};

export type EscalationView = {
  /** Null until the setup is saved. */
  contract: ContractView | null;
  items: ItemView[];
  results: ResultsView | null;
  warnings: WarningView[];
  wording: Wording;
  pmo_available: boolean;
  /** Where the claims work is, below the project's path; only when notices and claims is readable. */
  claims_link: string | null;
  suggestion: SuggestionView | null;
};

/** The longest clause text the API takes. */
export const MAX_CLAUSE_CHARS = 20_000;
/** The most rows of a CSV upload. */
export const MAX_CSV_ROWS = 2_000;

const id = encodeURIComponent;
const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});
const upload = (file: File): RequestInit => {
  const form = new FormData();
  form.set("file", file);
  return { method: "POST", body: form };
};

export const escalationApi = {
  getEscalation(projectId: string): Promise<EscalationView> {
    return request(`/projects/${id(projectId)}/escalation`);
  },
  saveContract(projectId: string, body: ContractIn): Promise<EscalationView> {
    return written(
      request(`/projects/${id(projectId)}/escalation`, json("PUT", body)),
      OVERVIEW_PREFIX,
    );
  },
  /** Replaces the whole list of payment periods. */
  savePeriods(projectId: string, rows: PeriodIn[]): Promise<EscalationView> {
    return written(
      request(`/projects/${id(projectId)}/escalation/periods`, json("PUT", rows)),
      OVERVIEW_PREFIX,
    );
  },
  /** `month,amount[,note]`: months are added or updated, the others stay. */
  uploadPeriodsCsv(projectId: string, file: File): Promise<Saved> {
    return written(
      request(`/projects/${id(projectId)}/escalation/periods/csv`, upload(file)),
      OVERVIEW_PREFIX,
    );
  },
  /** What the PMO cost lines say was invoiced per month; nothing is saved. */
  getPmoPeriods(projectId: string): Promise<PmoProposal> {
    return request(`/projects/${id(projectId)}/escalation/pmo-periods`);
  },
  /** The CSV export's API path; it needs the token, so download with `downloadExport`. */
  exportHref(projectId: string, lang: "en" | "ar"): string {
    return `/projects/${id(projectId)}/escalation/export.csv?lang=${lang}`;
  },
  async downloadExport(projectId: string, lang: "en" | "ar", filename: string): Promise<void> {
    saveBlob(await requestBlob(escalationApi.exportHref(projectId, lang)), filename);
  },
  /** Asks the AI to propose the formula from the clause; read the answer from `getEscalation`. */
  requestSuggestion(projectId: string, clauseText: string): Promise<{ job_id: string }> {
    return request(
      `/projects/${id(projectId)}/escalation/suggest`,
      json("POST", { clause_text: clauseText }),
    );
  },
  getCatalogue(): Promise<CatalogueEntry[]> {
    return request("/escalation/catalogue");
  },
  listSeries(): Promise<SeriesView[]> {
    return request("/escalation/series");
  },
  /** Creates a series, or changes the one given. */
  saveSeries(body: SeriesIn, seriesId?: string): Promise<SeriesView> {
    return written(
      seriesId
        ? request(`/escalation/series/${id(seriesId)}`, json("PATCH", body))
        : request("/escalation/series", json("POST", body)),
      OVERVIEW_PREFIX,
    );
  },
  deleteSeries(seriesId: string): Promise<void> {
    return written(
      request(`/escalation/series/${id(seriesId)}`, { method: "DELETE" }),
      OVERVIEW_PREFIX,
    );
  },
  getValues(seriesId: string): Promise<ValueView[]> {
    return request(`/escalation/series/${id(seriesId)}/values`);
  },
  saveValues(seriesId: string, values: ValueIn[]): Promise<Saved> {
    return written(
      request(`/escalation/series/${id(seriesId)}/values`, json("PUT", values)),
      OVERVIEW_PREFIX,
    );
  },
  /** `month,value[,status]`; any bad row refuses the file with `csv_invalid` and its `rows`. */
  uploadValuesCsv(seriesId: string, file: File): Promise<Saved> {
    return written(
      request(`/escalation/series/${id(seriesId)}/values/csv`, upload(file)),
      OVERVIEW_PREFIX,
    );
  },
};

/** The rows of a refused CSV (`422 csv_invalid`): the row number and what is wrong with it. */
export type CsvRowError = { row: number; error: string };

export function csvRowErrors(error: unknown): CsvRowError[] {
  if (!(error instanceof ApiError) || error.code !== "csv_invalid") return [];
  const rows = error.body?.rows;
  if (!Array.isArray(rows)) return [];
  return rows.flatMap((r): CsvRowError[] => {
    const row = r as { row?: unknown; error?: unknown };
    return typeof row.row === "number" && typeof row.error === "string"
      ? [{ row: row.row, error: row.error }]
      : [];
  });
}

/** Escalation API codes with their own sentence under `escalation.errors`. */
export const ESCALATION_ERROR_CODES = [
  "series_not_found",
  "series_name_taken",
  "series_in_use",
  "unknown_catalogue_key",
  "already_final",
  "duplicate_month",
  "csv_invalid",
  "file_too_large",
  "project_not_found",
  "setup_required",
  "base_month_required",
  "threshold_mode_mismatch",
  "weights_not_one",
  "no_items",
  "too_many_items",
  "duplicate_series",
  "clause_too_long",
  "bad_weight",
] as const;
const ESCALATION_CODES: readonly string[] = ESCALATION_ERROR_CODES;

/** Like useErrorNotice, with the escalation codes localised first (a bare 413 is `file_too_large`). */
export function useEscalationError(): (error: unknown) => ErrorNotice {
  const toNotice = useErrorNotice();
  const t = useTranslations("escalation.errors");
  const latest = useRef(t);
  latest.current = t;
  return useCallback(
    (error) => {
      if (error instanceof ApiError) {
        const code = error.code ?? (error.status === 413 ? "file_too_large" : undefined);
        if (code && ESCALATION_CODES.includes(code)) {
          return { text: latest.current(code), signInAgain: false };
        }
      }
      return toNotice(error);
    },
    [toNotice],
  );
}

/** A figure of the contract as the screen shows it: "1.050333", "0.3500"; "—" when absent. */
export function figureText(value: string | null | undefined): string {
  return value === null || value === undefined || value === "" ? "—" : value;
}

/** A percentage string as the screen shows it: "5%", "42.5%", Latin digits; null when absent. */
export function percentText(value: string | null | undefined, locale: string): string | null {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  if (!Number.isFinite(n)) return value;
  return `${new Intl.NumberFormat(`${locale}-u-nu-latn`, { maximumFractionDigits: 2 }).format(n)}%`;
}

/** An amount in the contract's currency, Latin digits ("SAR 250,000.00"); null when absent. */
export function moneyText(
  value: string | null | undefined,
  currency: string,
  locale: string,
): string | null {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  if (!Number.isFinite(n)) return value;
  return new Intl.NumberFormat(`${locale}-u-nu-latn`, { style: "currency", currency }).format(n);
}

/** "100000.0000" → "100000", "0.3500" → "0.35": a figure as a person would type it. */
export function plainDecimal(value: string | null | undefined): string {
  if (value === null || value === undefined) return "";
  return value.includes(".") ? value.replace(/0+$/, "").replace(/\.$/, "") : value;
}

/** The first day of the month of a date, as `YYYY-MM-01`; null when it is not a date. */
export function firstOfMonth(isoDate: string): string | null {
  return /^\d{4}-\d{2}-\d{2}$/.test(isoDate) && !Number.isNaN(Date.parse(isoDate))
    ? `${isoDate.slice(0, 7)}-01`
    : null;
}

/** The default base month: the month 28 days before the tender date (as `YYYY-MM-01`). */
export function defaultBaseMonth(tenderDate: string): string | null {
  if (firstOfMonth(tenderDate) === null) return null;
  const d = new Date(`${tenderDate}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 28);
  return firstOfMonth(d.toISOString().slice(0, 10));
}

/** Ten-thousandths of a weight typed by a person ("0.35" is 3500); null when it is not one. */
export function weightUnits(value: string): number | null {
  if (!/^\d+(\.\d{1,4})?$/.test(value.trim())) return null;
  const [whole, frac = ""] = value.trim().split(".");
  return Number(whole) * 10_000 + Number(frac.padEnd(4, "0"));
}

/** `0.9500` from 9500 ten-thousandths. */
export function unitsText(units: number): string {
  return `${Math.floor(units / 10_000)}.${String(units % 10_000).padStart(4, "0")}`;
}
