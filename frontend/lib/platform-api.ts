import { request } from "@/lib/api";

/**
 * The platform console API (backend `app/platform/*_api.py`), for the platform owner only:
 * AI settings, the read-only company list and the import check.
 */

export const AI_STATUSES = ["ok", "no_key", "cap_reached", "off"] as const;
export type AiStatus = (typeof AI_STATUSES)[number];

/** `GET /platform/ai`. The key itself is never sent: only `key_masked` (`sk-ant-…` + last 4). */
export type AiSettings = {
  provider: string;
  model: string;
  models: string[];
  key_set: boolean;
  key_masked: string | null;
  enabled: boolean;
  monthly_cap_usd: number;
  month_spend_usd: number;
  status: AiStatus;
};

/** `PUT /platform/ai`: every field optional. `api_key` "-" removes the saved key. */
export type AiSettingsChange = {
  model?: string;
  api_key?: string;
  enabled?: boolean;
  monthly_cap_usd?: string;
};

export const REMOVE_KEY = "-";

/** `POST /platform/ai/test`: ok, or the provider's error type (never its message). */
export type AiTestResult = { ok: boolean; code: string | null };

/** Codes the AI settings screen says in words; anything else is shown as the code. */
export const AI_CODES = [
  "no_ai_key",
  "invalid_api_key",
  "authentication_error",
  "permission_error",
  "not_found_error",
  "rate_limit_error",
  "overloaded_error",
  "connection_error",
  "api_error",
  "secrets_key_missing",
  "secret_unreadable",
] as const;

/** One row of `GET /platform/companies`: the fields of `company list`. */
export type CompanyRow = {
  name: string;
  tenant_id: string;
  /** Null when the sign-in directory could not be read. */
  users: number | null;
  projects: number;
  licence_ends_on: string | null;
  label: "platform" | "demo" | "";
};

/** A built-in mapping profile (`GET /platform/import-check/profiles`). */
export type CheckProfile = {
  key: string;
  system: string;
  record: string;
  status: string;
  source_report: string;
};

/** `POST /platform/import-check`. Nothing of the file is stored. */
export type ImportCheck = {
  header_row: number | null;
  /** Every field the profile maps, in its order, with the column found (or null). */
  mapping: Record<string, string | null>;
  required: string[];
  missing_required: string[];
  /** The first 20 rows that cannot be read. */
  skips: { row: number | null; reason: string; detail: string | null }[];
  /** The file cannot be read (a PMO code such as `no_header`); nothing else is counted. */
  refused: string | null;
  warnings: string[];
  rows_read: number;
  rows_skipped: number;
  passed: boolean;
};

/**
 * The owner's commands, run in PowerShell in the laptop kit's folder. `manara.ps1 company …`
 * hands its arguments to `python -m app.platform company …` in the CLI container.
 */
export const CLI = ".\\manara.ps1";

/** A PowerShell single-quoted string: nothing inside is expanded; `'` is doubled. */
export function psQuote(value: string): string {
  return `'${value.replace(/'/g, "''")}'`;
}

export const COMMANDS = {
  create: `${CLI} company create --name '<company name>' --admin-email <email> --country SA --seats 5`,
  addUser: `${CLI} company user add --company '<company name>' --email <email> --role project_user --seat`,
  list: `${CLI} company list`,
  wipe: `${CLI} company wipe --name '<company name>' --confirm '<company name>'`,
  cleanup: `${CLI} company keycloak-cleanup --tenant <tenant id>`,
} as const;

/** The wipe command for one company, its name quoted for PowerShell. */
export function wipeCommand(name: string): string {
  const quoted = psQuote(name);
  return `${CLI} company wipe --name ${quoted} --confirm ${quoted}`;
}

export const platformApi = {
  getAi(): Promise<AiSettings> {
    return request("/platform/ai");
  },
  putAi(change: AiSettingsChange): Promise<AiSettings> {
    return request("/platform/ai", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(change),
    });
  },
  testAi(): Promise<AiTestResult> {
    return request("/platform/ai/test", { method: "POST" });
  },
  listCompanies(): Promise<CompanyRow[]> {
    return request("/platform/companies");
  },
  listProfiles(): Promise<CheckProfile[]> {
    return request("/platform/import-check/profiles");
  },
  checkImport(profileKey: string, file: File, sheetName?: string): Promise<ImportCheck> {
    const form = new FormData();
    form.set("profile_key", profileKey);
    form.set("file", file);
    if (sheetName?.trim()) form.set("sheet_name", sheetName.trim());
    return request("/platform/import-check", { method: "POST", body: form });
  },
};
