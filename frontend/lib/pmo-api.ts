import { request } from "@/lib/api";
import { invalidate, OVERVIEW_PREFIX, PROJECTS_PREFIX, written } from "@/lib/cache";

import codes from "./pmo-codes.json";

/**
 * The PMO API (backend `app/pmo/api.py`, `settings.py`, and the project's contract role in
 * `app/projects/router.py`). Every call goes through `request`, so errors are `ApiError`s.
 */

/** Every PMO code the backend can send, by kind (exported from backend `app/pmo/reasons.py`). */
export const PMO_CODES = codes;
const ALL_CODES: ReadonlySet<string> = new Set(
  Object.entries(codes)
    .filter(([kind]) => kind !== "flags")
    .flatMap(([, list]) => list),
);

/** The code is a PMO code with its own sentence under `pmo.codes`. */
export function isPmoCode(code: string | null | undefined): code is string {
  return !!code && ALL_CODES.has(code);
}

export const CONTRACT_ROLES = ["contractor", "employer", "employer_agent"] as const;
export type ContractRole = (typeof CONTRACT_ROLES)[number];

/** A project as `GET /projects` lists it. */
export type PmoProjectView = {
  id: string;
  name: string;
  code: string;
  contract_role: ContractRole;
  created_at: string;
  /** The other side has claims on it: they stay in view after a role switch (missing: none). */
  has_claims?: boolean;
};

export const ERP_SYSTEMS = ["oracle_fusion", "sap_s4hana", "sap_b1"] as const;
export type ErpSystem = (typeof ERP_SYSTEMS)[number];

export type PmoSettingsIn = {
  currency: string | null;
  own_organisation: string | null;
  erp_system: string | null;
  erp_project_ref: string | null;
};

/** `p6_project_code` is set by schedule imports, never by hand. */
export type PmoSettings = PmoSettingsIn & { p6_project_code: string | null };

/** ERP imports need the project currency and ERP system (backend `pmo_settings_incomplete`). */
export function erpSettingsComplete(s: PmoSettings | null): boolean {
  return !!s?.currency && !!s.erp_system;
}

export const SOURCE_KINDS = ["p6_xer", "p6_xml", "aconex", "unifier", "erp", "escrow"] as const;
export type SourceKind = (typeof SOURCE_KINDS)[number];
/** The kinds of a PMO licence; the escrow files are offered with the escrow licence (`importKinds`). */
export const PMO_SOURCE_KINDS: readonly SourceKind[] = SOURCE_KINDS.filter((k) => k !== "escrow");
/** The P6 kinds: the ones either licence may import (backend `create_import`). */
export const P6_SOURCE_KINDS: readonly SourceKind[] = ["p6_xer", "p6_xml"];

/**
 * The systems an upload offers: the P6 kinds always, the other PMO kinds with the PMO licence,
 * and the escrow files (units, payments, bank statement) only with the escrow licence.
 */
export function importKinds(opts: { pmo: boolean; escrow: boolean }): readonly SourceKind[] {
  return SOURCE_KINDS.filter((k) =>
    P6_SOURCE_KINDS.includes(k) ? true : k === "escrow" ? opts.escrow : opts.pmo,
  );
}

/** The off-plan escrow import profiles (units, payments, bank statement). */
export const isEscrowProfile = (p: { system: string }): boolean => p.system === "escrow";

export type ImportStatus = "queued" | "parsing" | "needs_mapping" | "done" | "failed";
/** Statuses of an import whose job has not ended. */
export const IMPORT_RUNNING: readonly ImportStatus[] = ["queued", "parsing"];
/** An open import screen asks for news this often while the import runs, and for this long. */
export const POLL_MS = 3_000;
export const POLL_LIMIT_MS = 15 * 60_000;

export type ImportCounts = {
  imported: number;
  updated: number;
  unchanged: number;
  skipped: number;
  unmapped: number;
};

/** A report lists at most this many skipped rows (backend `report.MAX_SKIPPED_ROWS`). */
export const MAX_LISTED_ROWS = 1000;

/** `pmo_imports.report` (backend `app/pmo/report.py`). */
export type ImportReport = {
  counts: ImportCounts;
  skipped_by_reason: Record<string, number>;
  skipped_rows: { row: number | null; code: string; detail: string | null }[];
  unmapped: { field: string; value: string; count: number }[];
  warnings: string[];
  /** Details per warning, such as the columns it is about (reports since the final fix wave). */
  warning_details?: Record<string, string[]>;
  flags: Record<string, number>;
  extra: Record<string, number>;
  /** Set when the import was refused, for example the P6 project codes to choose from. */
  error_detail?: Record<string, unknown>;
};

export type ImportSummary = {
  id: string;
  project_id: string;
  source_kind: SourceKind;
  profile_key: string | null;
  status: ImportStatus;
  error_code: string | null;
  counts: ImportCounts | null;
  created_by: string;
  created_at: string;
  finished_at: string | null;
  /** The primary file first. */
  filenames: string[];
};

/** The imports' cards: the newest import, how many show `failed`, and links to decide. */
export type ImportsSummary = {
  last: ImportSummary | null;
  /** The newest import's day (`YYYY-MM-DD`) in the company's time zone. */
  last_day?: string | null;
  failed: number;
  links_proposed: number;
  /** Per source that has any import: its latest import and when one last finished `done`. */
  by_source?: Partial<Record<SourceKind, SourceSync>>;
};

/** A source's latest import, whatever its outcome, and its last successful finish. */
export type SourceSync = { last: ImportSummary; last_done_at: string | null };

/** The history's filters (`status` is the one shown in the list; the dates are inclusive). */
export type ImportFilters = { status?: ImportStatus; from?: string; to?: string };

export type MappingProposal = {
  profile_key: string;
  headers: string[];
  mapping: Record<string, string | null>;
  missing_required: string[];
  sample_rows: Record<string, string>[];
};

export type ImportView = ImportSummary & {
  options: Record<string, unknown>;
  report: ImportReport | null;
  mapping_proposal: MappingProposal | null;
  result_ref: string | null;
  files: { role: string; filename: string; size_bytes: number; sha256: string; active: boolean }[];
};

export type ProfileField = {
  name: string;
  required: boolean;
  type: "text" | "amount" | "date" | "enum";
};

export type ProfileView = {
  key: string;
  system: string;
  record: string;
  status: "draft" | "verified" | string;
  source_report: string;
  /** How a line is told apart; null for profiles that are not ERP cost. */
  line_identity_mode: "key" | "period" | "key_or_period" | "snapshot" | null;
  fields: ProfileField[];
};

/** The canonical values an enum field may take (backend `profiles.ENUM_VALUES`). */
export const ENUM_VALUES: Record<string, readonly string[]> = {
  status: ["available", "reserved", "sold", "cancelled"], // an escrow unit's
  kind: ["reservation", "instalment", "refund"], // an escrow payment's
  mail_type: [
    "letter",
    "instruction",
    "site_instruction",
    "rfi",
    "rfi_response",
    "notice",
    "transmittal",
    "submittal",
    "minutes",
    "other",
  ],
  doc_type: [
    "actual_cost",
    "supplier_invoice",
    "customer_invoice",
    "receipt",
    "supplier_credit",
    "customer_credit",
  ],
};

export const LINE_KINDS = [
  "actual_cost",
  "supplier_invoice",
  "customer_invoice",
  "receipt",
] as const;
export const SNAPSHOT_KINDS = ["budget", "commitment"] as const;
export const BP_CATEGORIES = ["change_order", "variation", "rfi", "other"] as const;

const SNAPSHOT_RECORDS = new Set(["budget", "commitment", "any_snapshot"]);
const LINE_RECORDS = new Set([
  "actual_cost",
  "supplier_invoice",
  "customer_invoice",
  "receipt",
  "mixed_lines",
  "any_line",
]);

/** An ERP cost profile (lines or a snapshot), as opposed to the Aconex and Unifier ones. */
export function isErpProfile(p: ProfileView): boolean {
  return SNAPSHOT_RECORDS.has(p.record) || LINE_RECORDS.has(p.record);
}

/**
 * What the upload asks for besides the file (backend `cost.import_problem`). By the line identity
 * mode: a snapshot takes an as-of date (blank: today), `period` lines need the period, and
 * `key_or_period` lines take one only when they have no ids. By the record: the generic
 * profiles need the kind of record.
 */
export function profileNeeds(p: ProfileView): {
  asOfDate: boolean;
  period: "required" | "optional" | null;
  recordKinds: readonly string[] | null;
} {
  const mode = p.line_identity_mode;
  return {
    asOfDate: mode === "snapshot",
    period: mode === "period" ? "required" : mode === "key_or_period" ? "optional" : null,
    recordKinds:
      p.record === "any_line" ? LINE_KINDS : p.record === "any_snapshot" ? SNAPSHOT_KINDS : null,
  };
}

/** The form fields of an upload besides the files; a blank or absent value is not sent. */
export type ImportOptions = {
  profile_key?: string;
  record_kind?: string;
  as_of_date?: string;
  period_start?: string;
  period_end?: string;
  data_date?: string;
  is_baseline?: boolean;
  p6_project_code?: string;
  bp_type?: string;
  bp_category?: string;
  /** Day first or month first for dates that fit both (CSV and XLSX sources). */
  date_order?: DateOrder;
};

/** How dates that fit both readings (03/04/2026) are read; blank: as the export type usually writes them. */
export const DATE_ORDERS = ["dmy", "mdy"] as const;
export type DateOrder = (typeof DATE_ORDERS)[number];

/** One P6 update (backend `schedule.UpdateView`); dates are P6's naive timestamps. */
export type ScheduleUpdate = {
  id: string;
  number: number;
  data_date: string;
  finish_date: string | null;
  /** Days the finish moved against the update before it by data date; null for the first. */
  finish_change_days: number | null;
  is_baseline: boolean;
  activity_count: number;
  critical_count: number;
  import_id: string;
};

export type TrendPoint = {
  number: number;
  data_date: string;
  finish_date: string | null;
  baseline_finish_date: string | null;
};

export type ActivityView = {
  id: string;
  code: string;
  name: string;
  status: string;
  total_float_days: number | null;
  is_critical: boolean;
  driving_path: boolean | null;
  early_start: string | null;
  early_finish: string | null;
};

export type CriticalPath = {
  update: ScheduleUpdate;
  statement_key: "critical_path_as_scheduled";
  activities: ActivityView[];
};

export const MAIL_CATEGORIES = ENUM_VALUES.mail_type;
/** Relative to the project's own organisation (PMO settings). */
export const MAIL_DIRECTIONS = ["incoming", "outgoing", "other"] as const;

export type MailView = {
  id: string;
  project_id: string;
  mail_number: string;
  mail_type_raw: string | null;
  category: string;
  direction: string;
  subject: string | null;
  from_user: string | null;
  from_org: string | null;
  to_users: string[];
  to_orgs: string[];
  cc: string[];
  sent_on: string;
  sent_at: string | null;
  response_required_by: string | null;
  in_reply_to: string | null;
  thread_ref: string | null;
  thread_root: string;
  status_raw: string | null;
  attachment_count: number;
  /**
   * Ruling T14-R1: a mail of the thread names it in `in_reply_to`, or a later mail in the
   * opposite direction answers it (our reminder or their chaser does not).
   */
  has_reply: boolean;
};

export type MailDetail = MailView & {
  attachments: { document_id: string; title: string; filename: string }[];
  thread: {
    id: string;
    mail_number: string;
    subject: string | null;
    sent_on: string;
    direction: string;
  }[];
};

export type Page<T> = { items: T[]; total: number };
/** Rows a list screen asks for at a time. */
export const PAGE_SIZE = 50;

export const MAIL_STATUSES = ["awaiting", "replied"] as const;
export const MAIL_DUE = ["7d"] as const;

export type MailFilters = {
  category?: string;
  direction?: string;
  from_org?: string;
  sent_from?: string;
  sent_to?: string;
  q?: string;
  /** "awaiting" (no reply yet) or "replied". */
  status?: string;
  /** "7d": awaiting mail whose reply-by date falls in the next 7 days. */
  due?: string;
};

/** The register's cards; the month is the company's current one. */
export type MailSummary = {
  awaiting: number;
  due_7d: number;
  in_month: number;
  out_month: number;
  month_from: string;
  month_to: string;
};

export type ChangeRecordFilters = {
  bp_type?: string;
  category?: string;
  /** The whole status as exported (any case). */
  status?: string;
  q?: string;
  /** "1": every record not yet approved. */
  open?: string;
  /** "1": open records due before the company's today. */
  overdue?: string;
  created_from?: string;
  created_to?: string;
};

/** One currency's total; the amount is a decimal string. */
export type CurrencyAmount = { currency: string | null; amount: string };

/** The change records' cards: records not yet approved, overdue ones, and money of approved ones. */
export type ChangeRecordSummary = {
  open: number;
  overdue: number;
  claimed: CurrencyAmount[];
  approved: CurrencyAmount[];
};

export type ChangeRecordView = {
  id: string;
  project_id: string;
  bp_type: string;
  category: string;
  record_number: string;
  title: string | null;
  status_raw: string | null;
  created_on: string | null;
  due_on: string | null;
  amount: string | null;
  approved_amount: string | null;
  currency: string | null;
  cost_code: string | null;
  references: string[];
  aconex_mail_ref: string | null;
};

/** The six cost columns, as the API names them (backend `cost.ElementTotals`). */
export const COST_COLUMNS = [
  "budget",
  "committed",
  "actual",
  "supplier_invoiced",
  "billed",
  "received",
] as const;
export type CostColumn = (typeof COST_COLUMNS)[number];
/** Decimal strings, never floats. */
export type CostAmounts = Record<CostColumn, string>;

export type CostElementTotals = CostAmounts & {
  cost_element_id: string;
  code: string;
  name: string | null;
};

/** `GET /projects/{id}/pmo/cost/elements` (backend `cost_api.CostElementsView`). */
export type CostElementsView = {
  currency: string | null;
  /** One page of the elements, by code. */
  items: CostElementTotals[];
  /** How many cost elements the project has. */
  total: number;
  /** The totals row over every element (not just the page), summed by the backend. */
  totals: CostAmounts;
  /** Current lines left out of the totals, by `"<kind>.<flag>"`. */
  left_out: Record<string, number>;
  /** The date of the current budget and commitment snapshot. */
  as_of: { budget: string | null; commitment: string | null };
};

/** The ERP kind behind each cost column: snapshots (budget, commitment) or lines. */
export const COLUMN_KIND: Record<CostColumn, string> = {
  budget: "budget",
  committed: "commitment",
  actual: "actual_cost",
  supplier_invoiced: "supplier_invoice",
  billed: "customer_invoice",
  received: "receipt",
};

type LineAmounts = {
  id: string;
  description: string | null;
  party: string | null;
  amount_project: string | null;
  project_currency: string | null;
  amount_txn: string | null;
  txn_currency: string | null;
  flag: string | null;
};

export type CostLineView = LineAmounts & {
  kind: string;
  erp_line_id: string | null;
  posting_date: string;
  document_ref: string | null;
};

export type SnapshotLineView = LineAmounts & {
  erp_ref: string | null;
  budget_version: string | null;
};

export type SnapshotLines = { as_of: string | null; items: SnapshotLineView[] };

export type EvReason =
  "no_schedule" | "no_links" | "no_budget" | "no_baseline" | "no_counted_elements";
export const BAC_SOURCES = ["erp_budget", "p6_cost_loading", "mixed"] as const;

/** `GET /projects/{id}/pmo/earned-value` (backend `earned_value.EvResult`). */
export type EarnedValue = {
  shown: boolean;
  reason: EvReason | null;
  /** The latest update's data date (a naive P6 timestamp). */
  data_date: string | null;
  pv: string | null;
  ev: string | null;
  ac: string | null;
  spi: string | null;
  cpi: string | null;
  cpi_reason: "no_actuals" | null;
  elements_counted: number;
  elements_left_out: number;
  not_in_baseline: number;
  bac: string | null;
  bac_source: (typeof BAC_SOURCES)[number] | null;
  activities_left_out: number;
  lines_left_out: Record<string, number>;
};

export const LINK_KINDS = [
  "activity_cost_element",
  "mail_unifier",
  "unifier_cost_element",
] as const;
export type LinkKind = (typeof LINK_KINDS)[number];
export const LINK_STATUSES = ["proposed", "confirmed", "rejected"] as const;
export type LinkStatus = (typeof LINK_STATUSES)[number];
export type LinkEndType = "activity" | "cost_element" | "mail" | "unifier_record";

/** The two ends each kind of link joins, left then right, and the field naming each. */
export const LINK_ENDS: Record<
  LinkKind,
  readonly [{ type: LinkEndType; field: keyof LinkIn }, { type: LinkEndType; field: keyof LinkIn }]
> = {
  activity_cost_element: [
    { type: "activity", field: "activity_code" },
    { type: "cost_element", field: "cost_element_id" },
  ],
  mail_unifier: [
    { type: "mail", field: "mail_id" },
    { type: "unifier_record", field: "unifier_record_id" },
  ],
  unifier_cost_element: [
    { type: "unifier_record", field: "unifier_record_id" },
    { type: "cost_element", field: "cost_element_id" },
  ],
};

export type LinkItem = {
  id: string;
  kind: LinkKind;
  status: LinkStatus;
  basis: "code_match" | "name_match" | "reference_match" | "ai" | "manual";
  confidence: "low" | "medium" | "high";
  reason: string | null;
  left: { type: LinkEndType; id: string; label: string };
  right: { type: LinkEndType; id: string; label: string };
};

/** `GET /projects/{id}/pmo/links` (backend `links_api.LinkPage`). */
export type LinkPage = Page<LinkItem> & {
  proposing: boolean;
  ai_unavailable: boolean;
  /** Why, when the company may not use the AI (the proposal job ended at once). */
  ai_error:
    "no_ai_key" | "ai_off" | "spend_cap_reached" | "provider_off" | "provider_not_passed" | null;
  ai_warning: "ai_budget_reached" | null;
  ai_pairs_not_sent: number | null;
};

/** A manual link: the kind and exactly the two ends it joins. */
export type LinkIn = {
  kind: LinkKind;
  activity_code?: string;
  cost_element_id?: string;
  mail_id?: string;
  unifier_record_id?: string;
};

export type LinkFilters = { status?: LinkStatus; kind?: LinkKind | "" };

/**
 * A record picker (manual links) searches once the text has this many characters, this long
 * after the last key, and shows at most this many matches (backend search default 20, max 50).
 */
export const PICKER_MIN_CHARS = 2;
export const PICKER_DEBOUNCE_MS = 300;
export const PICKER_LIMIT = 20;

/** A cost element as a picker lists it (backend `cost_api.CostElementChoice`), no amounts. */
export type CostElementChoice = { cost_element_id: string; code: string; name: string | null };

/** A query string of the filters and the page; blank filters are left out. */
export function listQuery(
  filters: Record<string, string | undefined>,
  offset = 0,
  limit = PAGE_SIZE,
): string {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(filters)) {
    const trimmed = value?.trim();
    if (trimmed) query.set(name, trimmed);
  }
  query.set("limit", String(limit));
  if (offset > 0) query.set("offset", String(offset));
  return query.toString();
}

/** The user's calendar day, `YYYY-MM-DD`. */
export function todayIso(now: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** The reply-by date has passed and nothing in the thread answers the mail. */
export function replyOverdue(mail: MailView, today: string = todayIso()): boolean {
  return !!mail.response_required_by && mail.response_required_by < today && !mail.has_reply;
}

const id = encodeURIComponent;
const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const pmoApi = {
  listProjects(): Promise<PmoProjectView[]> {
    return request("/projects");
  },
  setContractRole(projectId: string, role: ContractRole): Promise<PmoProjectView> {
    return written(
      request(`/projects/${id(projectId)}/contract-role`, json("PUT", { contract_role: role })),
      OVERVIEW_PREFIX,
      PROJECTS_PREFIX,
    );
  },
  getPmoSettings(projectId: string): Promise<PmoSettings> {
    return request(`/projects/${id(projectId)}/pmo/settings`);
  },
  putPmoSettings(projectId: string, body: PmoSettingsIn): Promise<PmoSettings> {
    return written(
      request(`/projects/${id(projectId)}/pmo/settings`, json("PUT", body)),
      OVERVIEW_PREFIX,
    );
  },
  uploadImport(
    projectId: string,
    sourceKind: SourceKind,
    file: File | null,
    attachments: File | null,
    options: ImportOptions,
  ): Promise<{ import_id: string }> {
    const form = new FormData();
    form.set("source_kind", sourceKind);
    if (file) form.set("file", file);
    if (attachments) form.set("attachments", attachments);
    for (const [name, value] of Object.entries(options)) {
      if (value === undefined || value === "" || value === false) continue;
      form.set(name, String(value));
    }
    return written(
      request(`/projects/${id(projectId)}/pmo/imports`, { method: "POST", body: form }),
      OVERVIEW_PREFIX,
    );
  },
  listImports(projectId: string, filters: ImportFilters = {}): Promise<ImportSummary[]> {
    const query = new URLSearchParams(
      Object.entries(filters).filter((entry): entry is [string, string] => !!entry[1]),
    ).toString();
    return request(`/projects/${id(projectId)}/pmo/imports${query ? `?${query}` : ""}`);
  },
  /** The cards' figures: `failed` follows the date range, the others no filter. */
  getImportsSummary(
    projectId: string,
    range: Pick<ImportFilters, "from" | "to"> = {},
  ): Promise<ImportsSummary> {
    const query = new URLSearchParams(
      Object.entries(range).filter((entry): entry is [string, string] => !!entry[1]),
    ).toString();
    return request(`/projects/${id(projectId)}/pmo/imports/summary${query ? `?${query}` : ""}`);
  },
  getImport(importId: string): Promise<ImportView> {
    // An import ends in the background, after the upload that started it: when it is seen
    // ended, what the Overview shows of it has changed.
    return request<ImportView>(`/pmo/imports/${id(importId)}`).then((view) => {
      if (!IMPORT_RUNNING.includes(view.status) && view.status !== "needs_mapping") {
        invalidate(OVERVIEW_PREFIX);
      }
      return view;
    });
  },
  listProfiles(): Promise<ProfileView[]> {
    return request("/pmo/profiles");
  },
  confirmMapping(
    importId: string,
    mapping: Record<string, string | null>,
    valueMaps: Record<string, Record<string, string>>,
  ): Promise<{ import_id: string; status: ImportStatus }> {
    return written(
      request(
        `/pmo/imports/${id(importId)}/mapping`,
        json("PUT", { mapping, value_maps: valueMaps }),
      ),
      OVERVIEW_PREFIX,
    );
  },
  listScheduleUpdates(projectId: string): Promise<ScheduleUpdate[]> {
    return request(`/projects/${id(projectId)}/pmo/schedule/updates`);
  },
  getScheduleTrend(projectId: string): Promise<TrendPoint[]> {
    return request(`/projects/${id(projectId)}/pmo/schedule/trend`);
  },
  getCriticalPath(projectId: string): Promise<CriticalPath> {
    return request(`/projects/${id(projectId)}/pmo/schedule/critical-path`);
  },
  setBaseline(updateId: string, isBaseline: boolean): Promise<ScheduleUpdate> {
    return written(
      request(`/pmo/schedule-updates/${id(updateId)}`, json("PATCH", { is_baseline: isBaseline })),
      OVERVIEW_PREFIX,
    );
  },
  listMail(
    projectId: string,
    filters: MailFilters,
    offset = 0,
    limit = PAGE_SIZE,
  ): Promise<Page<MailView>> {
    return request(`/projects/${id(projectId)}/pmo/mail?${listQuery(filters, offset, limit)}`);
  },
  /** The cards' figures: they follow `category`, `from_org` and `q` only. */
  getMailSummary(
    projectId: string,
    filters: Pick<MailFilters, "category" | "from_org" | "q">,
  ): Promise<MailSummary> {
    const query = new URLSearchParams();
    for (const [name, value] of Object.entries(filters)) {
      if (value?.trim()) query.set(name, value.trim());
    }
    const text = query.toString();
    return request(`/projects/${id(projectId)}/pmo/mail/summary${text ? `?${text}` : ""}`);
  },
  getMail(mailId: string): Promise<MailDetail> {
    return request(`/pmo/mail/${id(mailId)}`);
  },
  listChangeRecords(
    projectId: string,
    filters: ChangeRecordFilters,
    offset = 0,
    limit = PAGE_SIZE,
  ): Promise<Page<ChangeRecordView>> {
    return request(
      `/projects/${id(projectId)}/pmo/change-records?${listQuery(filters, offset, limit)}`,
    );
  },
  /** The cards' figures: they follow `bp_type`, `category`, `q` and the created dates only. */
  getChangeRecordSummary(
    projectId: string,
    filters: Pick<
      ChangeRecordFilters,
      "bp_type" | "category" | "q" | "created_from" | "created_to"
    >,
  ): Promise<ChangeRecordSummary> {
    const query = new URLSearchParams();
    for (const [name, value] of Object.entries(filters)) {
      if (value?.trim()) query.set(name, value.trim());
    }
    const text = query.toString();
    return request(
      `/projects/${id(projectId)}/pmo/change-records/summary${text ? `?${text}` : ""}`,
    );
  },
  /** A page of the cost elements; with `q`, those whose code or name contains it. */
  listCostElements(
    projectId: string,
    offset = 0,
    limit = PAGE_SIZE,
    q = "",
  ): Promise<CostElementsView> {
    const query = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (q.trim()) query.set("q", q.trim());
    return request(`/projects/${id(projectId)}/pmo/cost/elements?${query}`);
  },
  /** Cost elements whose code or name contains `q` (2+ characters), without amounts. */
  searchCostElements(
    projectId: string,
    q: string,
    limit = PICKER_LIMIT,
  ): Promise<CostElementChoice[]> {
    const query = new URLSearchParams({ q, limit: String(limit) });
    return request(`/projects/${id(projectId)}/pmo/cost-elements/search?${query}`);
  },
  getEarnedValue(projectId: string): Promise<EarnedValue> {
    return request(`/projects/${id(projectId)}/pmo/earned-value`);
  },
  listElementLines(elementId: string, kind: string, offset = 0): Promise<Page<CostLineView>> {
    return request(`/pmo/cost-elements/${id(elementId)}/lines?${listQuery({ kind }, offset)}`);
  },
  listElementSnapshotLines(elementId: string, kind: string): Promise<SnapshotLines> {
    return request(
      `/pmo/cost-elements/${id(elementId)}/snapshot-lines?kind=${encodeURIComponent(kind)}`,
    );
  },
  listActivities(updateId: string, q: string, limit = PAGE_SIZE): Promise<Page<ActivityView>> {
    return request(
      `/pmo/schedule-updates/${id(updateId)}/activities?${listQuery({ q }, 0, limit)}`,
    );
  },
  listLinks(projectId: string, filters: LinkFilters, offset = 0): Promise<LinkPage> {
    return request(`/projects/${id(projectId)}/pmo/links?${listQuery(filters, offset)}`);
  },
  confirmLinks(projectId: string, ids: string[]): Promise<{ confirmed: number; ignored: number }> {
    return written(
      request(`/projects/${id(projectId)}/pmo/links/confirm`, json("POST", { ids })),
      OVERVIEW_PREFIX,
    );
  },
  rejectLinks(
    projectId: string,
    ids: string[],
    reason: string,
  ): Promise<{ rejected: number; ignored: number }> {
    return written(
      request(`/projects/${id(projectId)}/pmo/links/reject`, json("POST", { ids, reason })),
      OVERVIEW_PREFIX,
    );
  },
  createLink(projectId: string, body: LinkIn): Promise<LinkItem> {
    return written(
      request(`/projects/${id(projectId)}/pmo/links`, json("POST", body)),
      OVERVIEW_PREFIX,
    );
  },
  proposeLinks(projectId: string): Promise<{ proposing: boolean }> {
    return written(
      request(`/projects/${id(projectId)}/pmo/links/propose`, { method: "POST" }),
      OVERVIEW_PREFIX,
    );
  },
};
