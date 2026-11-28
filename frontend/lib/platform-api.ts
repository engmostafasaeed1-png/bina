import { request } from "@/lib/api";

/**
 * The platform console API (backend `app/platform/*_api.py`), for the platform owner only:
 * AI settings, the read-only company list and the import check.
 */

export const AI_STATUSES = ["ok", "cap_reached", "off"] as const;
export type AiStatus = (typeof AI_STATUSES)[number];

/** `GET /platform/ai`: the master switch and the monthly cap. Providers and keys are separate. */
export type AiSettings = {
  enabled: boolean;
  monthly_cap_usd: number;
  month_spend_usd: number;
  status: AiStatus;
};

/** `PUT /platform/ai`: every field optional. */
export type AiSettingsChange = {
  enabled?: boolean;
  monthly_cap_usd?: string;
};

/** In a provider change, this `api_key` removes the saved key ("" or missing keeps it). */
export const REMOVE_KEY = "-";

/** `POST /platform/ai/providers/test`: ok, or the provider's error type (never its message). */
export type AiTestResult = { ok: boolean; code: string | null };

export const PROVIDER_KINDS = ["claude", "openai_compatible"] as const;
export type ProviderKind = (typeof PROVIDER_KINDS)[number];

/** The jobs the AI does (backend `app/ai/jobs.py`). */
export const AI_JOBS = ["questions", "reading", "drafting", "links"] as const;
export type AiJob = (typeof AI_JOBS)[number];

/** Presets that fill the address of an OpenAI-compatible provider. The owner can type any. */
export const PROVIDER_PRESETS = [
  { key: "openai", name: "OpenAI", base_url: "https://api.openai.com/v1" },
  { key: "openrouter", name: "OpenRouter", base_url: "https://openrouter.ai/api/v1" },
  { key: "groq", name: "Groq", base_url: "https://api.groq.com/openai/v1" },
  { key: "mistral", name: "Mistral", base_url: "https://api.mistral.ai/v1" },
  {
    key: "gemini",
    name: "Gemini",
    base_url: "https://generativelanguage.googleapis.com/v1beta/openai",
  },
  { key: "ollama", name: "Ollama (local)", base_url: "http://host.docker.internal:11434/v1" },
] as const;

/** The latest accuracy result of one job on a provider. */
export type ProviderResult = {
  job: AiJob | string;
  passed: boolean;
  score: number;
  ran_at: string;
  prompt_version: string;
  /** False when it was run on another model or an older quote-and-verify prompt. */
  current: boolean;
};

/** One row of `GET /platform/ai/providers`. The key is never sent: only its mask. */
export type Provider = {
  id: string;
  name: string;
  kind: ProviderKind;
  base_url: string | null;
  model: string;
  key_set: boolean;
  key_masked: string | null;
  /** USD per million tokens. */
  price_in_usd: number;
  price_out_usd: number;
  context_tokens: number;
  confirmed_by: string | null;
  confirmed_at: string | null;
  enabled: boolean;
  /** Routing or a company pin uses it: it cannot be deleted. */
  in_use: boolean;
  results: ProviderResult[];
};

/** `POST /platform/ai/providers`. `api_key` is write-only. */
export type ProviderIn = {
  name: string;
  kind: ProviderKind;
  base_url?: string | null;
  model: string;
  api_key?: string | null;
  price_in_usd: string;
  price_out_usd: string;
  context_tokens: number;
  confirmed: boolean;
  enabled: boolean;
};

/** `PUT /platform/ai/providers/{id}`: every field optional; `kind` cannot change. */
export type ProviderChange = {
  name?: string;
  base_url?: string | null;
  model?: string;
  /** Missing or "" keeps the saved key, `REMOVE_KEY` removes it. */
  api_key?: string;
  price_in_usd?: string;
  price_out_usd?: string;
  context_tokens?: number;
  confirmed?: boolean;
  enabled?: boolean;
  /** Needed to switch off a provider that routing or a company pin still uses. */
  force?: boolean;
};

/** A saved provider (`id`, nothing else) or a draft with a typed key (used once, not stored). */
export type ProviderTest =
  | { id: string }
  | { kind: ProviderKind; base_url?: string | null; model: string; api_key?: string | null };

/**
 * Codes the AI console says in words (`platform.ai.codes`): API refusals and the error types
 * of a connection test. Anything else is shown as the code.
 */
export const AI_CODES = [
  "no_ai_key",
  "invalid_api_key",
  "invalid_provider_address",
  "provider_in_use",
  "provider_name_taken",
  "provider_not_found",
  "confirmation_required",
  "kind_locked",
  "invalid_request",
  "answer_not_verified",
  "scanned_needs_claude",
  "provider_not_passed",
  "provider_off",
  "authentication_error",
  "permission_error",
  "not_found_error",
  "rate_limit_error",
  "invalid_request_error",
  "overloaded_error",
  "connection_error",
  "api_error",
  "unexpected_response",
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
  listProviders(): Promise<Provider[]> {
    return request("/platform/ai/providers");
  },
  createProvider(body: ProviderIn): Promise<Provider> {
    return request("/platform/ai/providers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  },
  updateProvider(id: string, change: ProviderChange): Promise<Provider> {
    return request(`/platform/ai/providers/${encodeURIComponent(id)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(change),
    });
  },
  deleteProvider(id: string): Promise<void> {
    return request(`/platform/ai/providers/${encodeURIComponent(id)}`, { method: "DELETE" });
  },
  testProvider(body: ProviderTest): Promise<AiTestResult> {
    return request("/platform/ai/providers/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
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
