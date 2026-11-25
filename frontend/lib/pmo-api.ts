import { request } from "@/lib/api";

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

export const SOURCE_KINDS = ["p6_xer", "p6_xml", "aconex", "unifier", "erp"] as const;
export type SourceKind = (typeof SOURCE_KINDS)[number];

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
};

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
    return request(
      `/projects/${id(projectId)}/contract-role`,
      json("PUT", { contract_role: role }),
    );
  },
  getPmoSettings(projectId: string): Promise<PmoSettings> {
    return request(`/projects/${id(projectId)}/pmo/settings`);
  },
  putPmoSettings(projectId: string, body: PmoSettingsIn): Promise<PmoSettings> {
    return request(`/projects/${id(projectId)}/pmo/settings`, json("PUT", body));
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
    return request(`/projects/${id(projectId)}/pmo/imports`, { method: "POST", body: form });
  },
  listImports(projectId: string): Promise<ImportSummary[]> {
    return request(`/projects/${id(projectId)}/pmo/imports`);
  },
  getImport(importId: string): Promise<ImportView> {
    return request(`/pmo/imports/${id(importId)}`);
  },
  listProfiles(): Promise<ProfileView[]> {
    return request("/pmo/profiles");
  },
  confirmMapping(
    importId: string,
    mapping: Record<string, string | null>,
    valueMaps: Record<string, Record<string, string>>,
  ): Promise<{ import_id: string; status: ImportStatus }> {
    return request(
      `/pmo/imports/${id(importId)}/mapping`,
      json("PUT", { mapping, value_maps: valueMaps }),
    );
  },
};
