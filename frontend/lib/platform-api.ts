import { request } from "@/lib/api";

/**
 * The platform console API (backend `app/platform/*_api.py`), for the platform owner only:
 * AI settings, the read-only company list and the import check.
 */

export const AI_STATUSES = ["ok", "cap_reached", "off"] as const;
export type AiStatus = (typeof AI_STATUSES)[number];

/**
 * The server's AI mode (`BINA_AI_BACKEND`). Only `settings` sends calls by the providers, the
 * routing and the pins; `claude` and `fake` send every call to the server's fixed set-up.
 */
export const AI_MODES = ["claude", "fake", "settings"] as const;
export type AiMode = (typeof AI_MODES)[number];

/** `GET /platform/ai`: the master switch and the monthly cap. Providers and keys are separate. */
export type AiSettings = {
  enabled: boolean;
  monthly_cap_usd: number;
  month_spend_usd: number;
  status: AiStatus;
  mode: AiMode;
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
export const AI_JOBS = [
  "questions",
  "reading",
  "drafting",
  "links",
  "analysis",
  "agent",
  "agent_fast",
  "agent_quick",
  "agent_review",
] as const;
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
  /** A decimal string from 0 to 1 ("0.9500"): never a float. */
  score: string;
  ran_at: string;
  prompt_version: string;
  /** False when it was run on another model or address, or with older prompts. */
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
  /** USD per million tokens, as decimal strings ("0.500000"): never floats. */
  price_in_usd: string;
  price_out_usd: string;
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
  /**
   * Missing or "" keeps the saved key, `REMOVE_KEY` removes it. A new `base_url` on a provider
   * with a saved key needs a new key or `REMOVE_KEY`, and `confirmed: true`, in the same change.
   */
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

/** `GET /platform/ai/providers/{id}/tools-check`: what a run would use and cost (an estimate). */
export type ToolsCheckEstimate = {
  /** False for Claude: it needs no tools check. */
  needed: boolean;
  cases: number;
  input_tokens: number;
  output_tokens: number;
  /** A decimal string in USD, never a float. */
  usd_estimate: string;
};

/** `POST /platform/ai/providers/{id}/tools-check`: the stored result of the run. */
export type ToolsCheckRun = {
  result: ProviderResult;
  cases: number;
  passed_cases: number;
  usd_estimate: string;
};

/** One job of `GET /platform/ai/routing`. `*_ok`: the choice is allowed right now (reports only). */
export type RoutingJob = {
  /** Null only when the job has no routing row (a broken install). */
  primary_id: string | null;
  fallback_id: string | null;
  cited: boolean;
  /** The job calls tools: a provider that is not Claude needs a passed tools check for it. */
  tools: boolean;
  primary_ok: boolean;
  /** Null when the job has no fallback. */
  fallback_ok: boolean | null;
};

/** A company pinned to one provider: every job of it goes there, with no fallback. */
export type RoutingPin = {
  tenant_id: string;
  /** Null when the company no longer exists. */
  tenant_name: string | null;
  provider_id: string;
  ok: boolean;
};

/** A company that can be pinned (not the demo company, not the Platform company). */
export type CompanyOption = { tenant_id: string; name: string };

/** `GET /platform/ai/routing`. Providers appear by id only. */
export type Routing = {
  jobs: Record<AiJob, RoutingJob>;
  pins: RoutingPin[];
  companies: CompanyOption[];
};

/** A job's primary and optional fallback, as `PUT /platform/ai/routing` takes them. */
export type JobChoice = { primary_id: string; fallback_id: string | null };

/**
 * `PUT /platform/ai/routing`, all-or-nothing. `jobs`: every job, or left out to keep the
 * routing. `pins`: only the companies listed change; `provider_id` null unpins one.
 */
export type RoutingChange = {
  jobs?: Record<AiJob, JobChoice>;
  pins?: { tenant_id: string; provider_id: string | null }[];
};

/** Jobs whose answers carry citations (backend `CITED_JOBS`): their provider needs a pass. */
export const CITED_JOBS: readonly AiJob[] = [
  "questions",
  "reading",
  "drafting",
  "analysis",
  "agent",
  "agent_review",
];

/**
 * Jobs that call tools (backend `TOOL_JOBS`): on a provider that is not Claude they also need a
 * current pass on the tools check. The agent's history summaries and its second opinion call
 * none.
 */
export const TOOL_JOBS: readonly AiJob[] = ["agent"];

/** The eval job name of the tools check in a provider's results. */
export const TOOLS_EVAL_JOB = "tools";

/**
 * The job whose accuracy result gates a job (backend `GATE_JOB`): drafting and tender analysis
 * use reading.
 */
export const GATE_JOB: Record<AiJob, AiJob> = {
  questions: "questions",
  reading: "reading",
  drafting: "reading",
  links: "links",
  analysis: "reading",
  agent: "reading",
  agent_fast: "reading",
  agent_quick: "reading",
  agent_review: "reading",
};

/** Whether the provider holds a current pass for the job's gate (from its accuracy results). */
function passed(p: Provider, job: AiJob): boolean {
  const r = p.results.find((x) => x.job === GATE_JOB[job]);
  return !!r && r.current && r.passed;
}

/** Whether the provider holds a current pass on the tools check. */
export function toolsPassed(p: Provider): boolean {
  const r = p.results.find((x) => x.job === TOOLS_EVAL_JOB);
  return !!r && r.current && r.passed;
}

/**
 * Why a provider may not do a job, by the router's rule: switched off, or (not Claude, on a
 * cited job) no current pass, or (not Claude, on a tools job) no current tools check. `"pin"`
 * asks for every job, since a pin sends all there. Null when it may. The API re-checks on save.
 */
export function blockReason(
  p: Provider,
  job: AiJob | "pin",
  cited: boolean,
): "off" | "notPassed" | "toolsRequired" | null {
  if (!p.enabled) return "off";
  if (p.kind === "claude") return null;
  if (job === "pin") {
    if (!AI_JOBS.every((j) => !CITED_JOBS.includes(j) || passed(p, j))) return "notPassed";
    return toolsPassed(p) ? null : "toolsRequired";
  }
  if (cited && !passed(p, job)) return "notPassed";
  return TOOL_JOBS.includes(job) && !toolsPassed(p) ? "toolsRequired" : null;
}

// Arabic-Indic (U+0660-0669) and Eastern Arabic-Indic (U+06F0-06F9) digits.
const ARABIC_DIGITS = /[٠-٩۰-۹]/g;

/**
 * A number as typed, in Latin digits with "." as the decimal mark: Arabic-Indic digits are
 * converted, and "," or the Arabic decimal mark "٫" becomes ".". Nothing else is changed.
 */
export function toAsciiNumber(value: string): string {
  return latinDigits(value).replace(/[,٫]/g, ".");
}

function latinDigits(value: string): string {
  return value.trim().replace(ARABIC_DIGITS, (d) => String(d.charCodeAt(0) & 0xf));
}

/**
 * Whether an amount as typed looks like thousands grouped with commas ("1,000", "12,500",
 * "1,000,000"): a comma before exactly three digits and no other decimal mark. Read as a
 * decimal mark that would be 1, so the form asks instead of guessing. "0,125" and "1,5" are
 * plain decimals.
 */
export function looksGrouped(value: string): boolean {
  return /^[1-9]\d{0,2}(,\d{3})+$/.test(latinDigits(value));
}

/** A decimal string without trailing zeros ("0.500000" → "0.5", "25.000000" → "25"). */
export function plainDecimal(value: string): string {
  if (!/^-?\d+(\.\d+)?$/.test(value)) return value;
  return value.includes(".") ? value.replace(/\.?0+$/, "") : value;
}

/** Whether two decimal strings are the same amount, compared as text: never as floats. */
export function sameDecimal(a: string, b: string): boolean {
  const norm = (v: string) => plainDecimal(v).replace(/^(-?)0+(?=\d)/, "$1");
  return norm(a) === norm(b);
}

/** A decimal string as `Intl.NumberFormat` takes it exactly (never through a float). */
export function decimalInput(value: string): Intl.StringNumericLiteral | number {
  return /^-?\d+(\.\d+)?$/.test(value) ? (value as Intl.StringNumericLiteral) : Number.NaN;
}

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
  "key_required_for_new_address",
  "routing_not_active",
  "kind_locked",
  "invalid_request",
  "answer_not_verified",
  "scanned_needs_claude",
  "provider_not_passed",
  "provider_off",
  "tools_check_required",
  "tools_check_unconfirmed",
  "tools_check_not_needed",
  "tools_check_running",
  "tools_check_timeout",
  "provider_changed",
  "unknown_job",
  "primary_required",
  "same_provider",
  "unknown_provider",
  "unknown_company",
  "demo_company",
  "platform_company",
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

/** How `GET /platform/ai/usage` groups the calls. */
export const USAGE_GROUPS = ["day", "company", "job", "provider"] as const;
export type UsageGroup = (typeof USAGE_GROUPS)[number];

/** Recorded outcomes of a call (backend `ai_usage.outcome`). */
export const USAGE_OUTCOMES = ["answered", "refused", "error", "not_verified"] as const;
export type UsageOutcome = (typeof USAGE_OUTCOMES)[number];

/** The years the usage month filter accepts (backend `MIN_YEAR`, `MAX_YEAR`). */
export const USAGE_MIN_YEAR = 2000;
export const USAGE_MAX_YEAR = 9998;

/** The calls page size of the Token use screen (the API takes 1 to 200). */
export const USAGE_PAGE_SIZE = 50;

/** Figures of a group or of the whole month. `usd_estimate` is a decimal string: never a float. */
export type UsageTotals = {
  calls: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  usd_estimate: string;
};

/**
 * One group. `day`: key and label `YYYY-MM-DD` (UTC); `company`: key the company id, label its
 * name (the id when removed); `job`: the job; `provider`: key `<provider>|<model>`, label
 * `<provider> · <model>`.
 */
export type UsageRow = UsageTotals & { key: string; label: string };

/** `GET /platform/ai/usage`: one UTC month of filtered calls, grouped; `totals` sum the rows. */
export type Usage = { month: string; totals: UsageTotals; rows: UsageRow[] };

/** The filters of both usage calls. `month` is `YYYY-MM`; absent means the current UTC month. */
export type UsageFilter = {
  month?: string;
  tenant_id?: string;
  job?: string;
  provider?: string;
};

/** One recorded call. `tenant_name` is null when the company no longer exists. */
export type UsageCall = {
  at: string;
  tenant_id: string;
  tenant_name: string | null;
  job: string;
  task: string;
  provider: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  usd_estimate: string;
  outcome: UsageOutcome | string;
};

/** `GET /platform/ai/usage/calls`: newest first; `total` counts every filtered call. */
export type UsageCalls = { total: number; items: UsageCall[] };

/** `?month=…&tenant_id=…` of the given filter and extras; empty values are left out. */
function usageQuery(filter: UsageFilter, extra: Record<string, string | number> = {}): string {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries({ ...filter, ...extra })) {
    if (v !== undefined && v !== null && v !== "") params.set(k, String(v));
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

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
  getToolsCheck(id: string): Promise<ToolsCheckEstimate> {
    return request(`/platform/ai/providers/${encodeURIComponent(id)}/tools-check`);
  },
  /** A paid call: only after the owner has read the estimate (`confirmed: true`). */
  runToolsCheck(id: string): Promise<ToolsCheckRun> {
    return request(`/platform/ai/providers/${encodeURIComponent(id)}/tools-check`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirmed: true }),
    });
  },
  getRouting(): Promise<Routing> {
    return request("/platform/ai/routing");
  },
  putRouting(change: RoutingChange): Promise<Routing> {
    return request("/platform/ai/routing", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(change),
    });
  },
  getUsage(filter: UsageFilter, group: UsageGroup): Promise<Usage> {
    return request(`/platform/ai/usage${usageQuery(filter, { group })}`);
  },
  getUsageCalls(filter: UsageFilter, limit: number, offset: number): Promise<UsageCalls> {
    return request(`/platform/ai/usage/calls${usageQuery(filter, { limit, offset })}`);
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
