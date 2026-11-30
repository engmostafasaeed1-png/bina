import { useTranslations } from "next-intl";
import { useCallback, useRef } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { api, ApiError, request, type Citation, type DocumentView } from "@/lib/api";

// --- Shapes of backend/app/tenders/api.py (amounts and scores are decimal strings) ---------

export const TENDER_STATUSES = ["draft", "issued", "evaluating", "awarded", "cancelled"] as const;
export type TenderStatus = (typeof TENDER_STATUSES)[number];

/** A document's role in a tender (backend `models.DocumentRole`). */
export const TENDER_DOCUMENT_ROLES = [
  "contract",
  "specification",
  "boq",
  "drawings_list",
  "addendum",
  "other",
] as const;
export type TenderDocumentRole = (typeof TENDER_DOCUMENT_ROLES)[number];

export const FINDING_KINDS = [
  "gap",
  "conflict",
  "risk_clause",
  "missing_rate",
  "arithmetic",
  "outlier_bidders",
  "outlier_benchmark",
  "unbalanced",
  "deviation",
  "qualification",
] as const;
export type FindingKind = (typeof FINDING_KINDS)[number];
/** The kinds the tender check (`POST /tenders/{id}/check`) finds. */
export const CHECK_KINDS: readonly FindingKind[] = ["gap", "conflict", "risk_clause"];
export type Severity = "high" | "medium" | "low";
export type FindingStatus = "open" | "accepted" | "dismissed";

export type TenderSummary = {
  id: string;
  project_id: string;
  title: string;
  status: TenderStatus;
  currency: string;
  bidder_count: number;
  item_count: number;
  created_at: string;
  updated_at: string;
};

export type TenderIn = { title: string; currency?: string; commercial_weight?: string };

export type TenderDocumentView = { document_id: string; title: string; role: TenderDocumentRole };

export type BidView = {
  id: string;
  submitted_on: string | null;
  source_filename: string | null;
  stated_total: string | null;
  currency: string | null;
  letter_document_id: string | null;
  created_at: string;
};

export type BidderView = {
  id: string;
  tender_id: string;
  name: string;
  technical_score: string | null;
  created_at: string;
  bid: BidView | null;
};

export type TenderView = {
  id: string;
  project_id: string;
  title: string;
  status: TenderStatus;
  currency: string;
  commercial_weight: string;
  awarded_bidder_id: string | null;
  created_by: string;
  created_at: string;
  updated_at: string;
  item_count: number;
  documents: TenderDocumentView[];
  bidders: BidderView[];
};

export type BoqItemView = {
  id: string;
  seq: number;
  ref: string | null;
  section: string | null;
  description: string;
  unit: string | null;
  quantity: string | null;
  library_item_id: string | null;
};

export type BoqImportView = {
  imported: number;
  sections: string[];
  skipped: number;
  header_row: number | null;
  /** The importer's own sentences (English). */
  warnings: string[];
};

export type UnmatchedRowView = {
  row: number;
  ref: string | null;
  description: string;
  rate: string | null;
  amount: string | null;
  reason: "no_match" | "duplicate";
};

export type BidImportView = {
  bid_id: string;
  matched: number;
  matched_by_ref: number;
  matched_by_description: number;
  unpriced_items: number;
  unmatched_rows: UnmatchedRowView[];
  stated_total: string | null;
  skipped: number;
  warnings: string[];
};

export type FindingView = {
  id: string;
  tender_id: string;
  bid_id: string | null;
  boq_item_id: string | null;
  kind: FindingKind;
  severity: Severity;
  source: "rule" | "ai";
  title: string;
  detail: string | null;
  /** A rule finding's figures (computed by `app/tenders/rules.py`). */
  figures: Record<string, unknown> | null;
  /** An AI finding's citations. */
  citations: Citation[];
  status: FindingStatus;
  decided_by: string | null;
  decided_at: string | null;
  created_at: string;
};

export type RunKind = "tender_check" | "bid_analysis" | "tender_recommendation";
export type RunStatus = "queued" | "running" | "done" | "failed";
/** A run in these statuses has not finished: poll it. */
export const RUN_RUNNING: readonly RunStatus[] = ["queued", "running"];
/** How often a running AI run is polled. */
export const RUN_POLL_MS = 3000;

export type RunView = {
  id: string;
  tender_id: string;
  bid_id: string | null;
  kind: RunKind;
  status: RunStatus;
  error_code: string | null;
  model: string | null;
  provider: string | null;
  uncited_count: number;
  invalid_count: number;
  requested_by: string;
  created_at: string;
  finished_at: string | null;
};

export type FindingFilters = { kind?: FindingKind; bid?: string; status?: FindingStatus };

const id = encodeURIComponent;
const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const tendersApi = {
  listTenders(projectId: string): Promise<TenderSummary[]> {
    return request(`/projects/${id(projectId)}/tenders`);
  },
  createTender(projectId: string, body: TenderIn): Promise<TenderView> {
    return request(`/projects/${id(projectId)}/tenders`, json("POST", body));
  },
  getTender(tenderId: string): Promise<TenderView> {
    return request(`/tenders/${id(tenderId)}`);
  },
  /** Attach a stored document in a role; attaching it again changes its role. */
  attachDocument(
    tenderId: string,
    documentId: string,
    role: TenderDocumentRole,
  ): Promise<TenderView> {
    return request(
      `/tenders/${id(tenderId)}/documents`,
      json("POST", { document_id: documentId, role }),
    );
  },
  /** The company's stored documents, to attach to a tender. */
  listDocuments(): Promise<DocumentView[]> {
    return api.listDocuments();
  },
  /** Replace the tender's BOQ with the file's items (refused once bids exist). */
  importBoq(tenderId: string, file: File): Promise<BoqImportView> {
    const form = new FormData();
    form.set("file", file);
    return request(`/tenders/${id(tenderId)}/boq`, { method: "POST", body: form });
  },
  getBoq(tenderId: string): Promise<BoqItemView[]> {
    return request(`/tenders/${id(tenderId)}/boq`);
  },
  addBidder(tenderId: string, name: string): Promise<BidderView> {
    return request(`/tenders/${id(tenderId)}/bidders`, json("POST", { name }));
  },
  /** Import the bidder's priced BOQ, replacing its earlier one. */
  importBid(
    bidderId: string,
    file: File,
    options: { letterDocumentId: string | null; submittedOn: string | null },
  ): Promise<BidImportView> {
    const form = new FormData();
    form.set("file", file);
    if (options.letterDocumentId) form.set("letter_document_id", options.letterDocumentId);
    if (options.submittedOn) form.set("submitted_on", options.submittedOn);
    return request(`/bidders/${id(bidderId)}/bid`, { method: "POST", body: form });
  },
  listFindings(tenderId: string, filters: FindingFilters = {}): Promise<FindingView[]> {
    const query = new URLSearchParams(
      Object.entries(filters).filter((entry): entry is [string, string] => !!entry[1]),
    ).toString();
    return request(`/tenders/${id(tenderId)}/findings${query ? `?${query}` : ""}`);
  },
  /** Queue the deep-model check of the tender's documents and BOQ (202 with the run). */
  runCheck(tenderId: string): Promise<RunView> {
    return request(`/tenders/${id(tenderId)}/check`, { method: "POST" });
  },
  /** The latest run of each kind (and bid), newest first. */
  listAiRuns(tenderId: string): Promise<RunView[]> {
    return request(`/tenders/${id(tenderId)}/ai-runs`);
  },
};

// --- The list's filters and cards ---------------------------------------------------------

/** The tenders list's filters in the address. */
export const TENDER_FILTERS = {
  status: { kind: "enum", values: TENDER_STATUSES },
  q: { kind: "text" },
} as const;

export type TenderFilters = { status?: string; q?: string };

/** The tenders the filters keep; `skip` leaves the status filter out (its cards ignore it). */
export function filterTenders(
  tenders: readonly TenderSummary[],
  filters: TenderFilters,
  skip?: "status",
): TenderSummary[] {
  const needle = (filters.q ?? "").trim().toLocaleLowerCase();
  return tenders.filter((x) => {
    if (skip !== "status" && filters.status && x.status !== filters.status) return false;
    return !needle || x.title.toLocaleLowerCase().includes(needle);
  });
}

/** How many tenders are in each status. */
export function summariseTenders(tenders: readonly TenderSummary[]): Record<TenderStatus, number> {
  const out = Object.fromEntries(TENDER_STATUSES.map((s) => [s, 0])) as Record<
    TenderStatus,
    number
  >;
  for (const x of tenders) if (x.status in out) out[x.status] += 1;
  return out;
}

/** The latest run of a kind among `GET /ai-runs` (one per kind, and per bid for analyses). */
export function latestRun(
  runs: readonly RunView[],
  kind: RunKind,
  bidId: string | null = null,
): RunView | null {
  return runs.find((r) => r.kind === kind && r.bid_id === bidId) ?? null;
}

// --- Errors -------------------------------------------------------------------------------

/** Tender API codes with their own sentence under `tenders.errors`. */
export const TENDER_ERROR_CODES = [
  "too_large",
  "wrong_file_type",
  "not_tabular",
  "no_header",
  "no_description",
  "no_rate",
  "no_items",
  "bids_exist",
  "no_boq",
  "bidder_exists",
  "run_in_progress",
  "no_documents",
] as const;
const TENDER_CODES: readonly string[] = TENDER_ERROR_CODES;

/** Why an AI run failed, with its own sentence under `tenders.failed` (others: `generic`). */
export const RUN_FAILURE_CODES = [
  "no_documents",
  "interrupted",
  "ai_unavailable",
  "no_ai_key",
  "ai_off",
  "spend_cap_reached",
  "refused",
  "timeout",
  "document_too_large",
  "document_unreadable",
  "storage_unavailable",
  "internal_error",
] as const;

/** Like useErrorNotice, with the tender API's own codes localised too. */
export function useTenderError(): (error: unknown) => ErrorNotice {
  const toNotice = useErrorNotice();
  const t = useTranslations("tenders.errors");
  const latest = useRef(t);
  latest.current = t;
  return useCallback(
    (error) => {
      if (error instanceof ApiError) {
        // A proxy may refuse an oversize upload with a bare 413.
        const code = error.code ?? (error.status === 413 ? "too_large" : undefined);
        if (code && TENDER_CODES.includes(code)) {
          return { text: latest.current(code), signInAgain: false };
        }
      }
      return toNotice(error);
    },
    [toNotice],
  );
}
