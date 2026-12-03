import { useTranslations } from "next-intl";
import { useCallback, useRef } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { api, ApiError, request, requestBlob, type Citation, type DocumentView } from "@/lib/api";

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
  "exposure",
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
  /** The total the ranking uses. */
  rank_basis: RankBasis;
  awarded_bidder_id: string | null;
  /** When the sealed uploads close (an ISO time with its zone), or null. */
  submission_deadline: string | null;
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

/**
 * An import warning: its code (shown from `tenders.importWarnings.<code>`), the file row it is
 * on, and the backend's English sentence, shown only for a code the screens don't know yet.
 */
export type ImportWarning = { code: string; row: number | null; text: string };

export type BoqImportView = {
  imported: number;
  sections: string[];
  skipped: number;
  header_row: number | null;
  warnings: ImportWarning[];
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
  warnings: ImportWarning[];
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
  /** The model's explanation of an outlier, beside the rule's figures. */
  ai_note: string | null;
  ai_note_citations: Citation[] | null;
  ai_note_at: string | null;
};

export type RunKind =
  | "tender_check"
  | "bid_analysis"
  | "tender_recommendation"
  | "bid_pdf_extract"
  | "tender_question"
  | "bid_clarifications"
  | "bid_risk_check"
  | "outlier_explain";
export type RunStatus = "queued" | "running" | "done" | "failed";
/** A run in these statuses has not finished: poll it. */
export const RUN_RUNNING: readonly RunStatus[] = ["queued", "running"];
/** How often a running AI run is polled. */
export const RUN_POLL_MS = 3000;

export type RunView = {
  id: string;
  tender_id: string;
  bid_id: string | null;
  /** A PDF extraction's bidder and the document it reads (null for the other kinds). */
  bidder_id?: string | null;
  document_id?: string | null;
  kind: RunKind;
  status: RunStatus;
  error_code: string | null;
  model: string | null;
  provider: string | null;
  uncited_count: number;
  invalid_count: number;
  /** Findings the checking pass did not support (not stored). */
  unverified_count: number;
  requested_by: string;
  created_at: string;
  finished_at: string | null;
};

/** What one AI button would cost: tokens, USD (null with no price; see `reason`) and model. */
export type KindEstimate = {
  input_tokens: number;
  output_tokens: number;
  usd: string | null;
  model: string | null;
  reason?: string | null;
};
export type AiEstimate = { kinds: Record<string, KindEstimate>; label: "estimate" };

export type FindingFilters = { kind?: FindingKind; bid?: string; status?: FindingStatus };

// --- The tender assistant: questions in threads ---

export type QuestionLanguage = "en" | "ar";

/** The longest question the API takes (`QUESTION_MAX_LENGTH` in `app/tenders/models.py`). */
export const QUESTION_MAX_LENGTH = 2000;

export type AnswerPart = { text: string; citations: Citation[] };

export type TenderAnswer = {
  parts: AnswerPart[];
  message?: string | null;
  code?: string | null;
};

export type QuestionView = {
  id: string;
  thread_id: string;
  question: string;
  /** The answer's language: `ar` when the question has Arabic letters. */
  language: QuestionLanguage;
  /** Null until the run has answered (and when it failed: see `run.error_code`). */
  answer: TenderAnswer | null;
  run: RunView;
  asked_by: string;
  created_at: string;
};

export type ThreadView = {
  thread_id: string;
  first_question: string;
  count: number;
  last_at: string;
};

// --- The tender agent: conversations, turns and proposed actions ---

export type AgentLanguage = "en" | "ar";
/** A turn's status; a turn whose job died shows `error` (or `incomplete`) with `interrupted`. */
export type AgentMessageStatus = "streaming" | "done" | "incomplete" | "error";
export type AgentActionStatus = "proposed" | "confirmed" | "cancelled" | "done" | "failed";
/** The events of a turn's stream (`GET /agent/messages/{id}/events`, server-sent events). */
export type AgentEventType =
  "text" | "step" | "action_proposed" | "figures_checked" | "done" | "error";

export type AgentConversationView = {
  id: string;
  tender_id: string;
  title: string;
  language: AgentLanguage;
  created_by: string;
  created_at: string;
  updated_at: string;
  /** A turn of the conversation has not finished. */
  running: boolean;
};

export type AgentToolCall = { id: string; name: string; input: Record<string, unknown> };
export type AgentToolResult = {
  call_id: string;
  name: string;
  content: string;
  is_error: boolean;
  action_id?: string;
};
/** A model step (`text`, `tool_calls`) or the results of its calls (`tool_results`). */
export type AgentStep = {
  text?: string;
  tool_calls?: AgentToolCall[];
  tool_results?: AgentToolResult[];
};
/** A sentence whose figures no tool or calculator result of the turn backs (offsets into
 * `content.text`). */
export type AgentFigureFlag = { start: number; end: number; sentence: string; figures: string[] };

/** A second opinion on an answer. `same_model`: the reviewer is the provider that wrote the
 * answer (a weaker opinion, to be labelled). A disagreement is always shown. */
export type AgentReviewView = {
  id: string;
  provider: string;
  model: string;
  verdict: "agrees" | "disagrees" | "unsure";
  reasons: string;
  same_model: boolean;
  created_at: string;
};

/** The latest review run of an answer: running, or the code of why it failed (worded under
 * `tenders.failed`). */
export type AgentReviewRun = { running: boolean; error_code: string | null };

export type AgentMessageView = {
  id: string;
  seq: number;
  role: "user" | "assistant" | "tool";
  status: AgentMessageStatus;
  error_code: string | null;
  /** A person's message: `{text, user, can_act}`; a turn: `{text, steps, recommends, stop,
   * follow_up?}`; a tool message: an action's outcome `{action_id, tool_results}`. */
  content: {
    text?: string;
    steps?: AgentStep[];
    recommends?: string | null;
    stop?: string;
    follow_up?: string;
    action_id?: string;
    tool_results?: AgentToolResult[];
    [key: string]: unknown;
  };
  figure_flags: AgentFigureFlag[];
  model: string | null;
  provider: string | null;
  created_at: string;
  /** Every second opinion of this answer, oldest first. */
  reviews: AgentReviewView[];
  review: AgentReviewRun;
};

export type AgentActionView = {
  id: string;
  message_id: string;
  tool: string;
  /** The full input, shown in plain words on the card. */
  input: Record<string, unknown>;
  estimate: KindEstimate & { label?: string };
  /** Proposed after the agent read bidder or web text: the card says to check it. */
  untrusted_context: boolean;
  status: AgentActionStatus;
  run: RunView | null;
  decided_by: string | null;
  decided_at: string | null;
  created_at: string;
};

export type AgentConversationDetail = {
  conversation: AgentConversationView;
  messages: AgentMessageView[];
  actions: AgentActionView[];
};

/** A queued turn: `message_id` is the turn's assistant message, whose events are the stream. */
export type AgentQueued = { message_id: string; user_message_id: string | null };

// --- A priced BOQ read from a PDF: the extraction draft a person confirms ---

export type DraftStatus = "draft" | "confirmed" | "discarded";
/** The values of a draft row a reviewer can edit, as text exactly as read. */
export const DRAFT_ROW_FIELDS = ["ref", "description", "unit", "qty", "rate", "amount"] as const;
export type DraftRowField = (typeof DRAFT_ROW_FIELDS)[number];

export type DraftRowView = {
  id: string;
  ref: string | null;
  description: string;
  unit: string | null;
  qty: string | null;
  rate: string | null;
  amount: string | null;
  /** The page the row was read from, in the document `document_id`. */
  document_id: string;
  page: number;
  cited_text: string;
  /** Quantity x rate is not the amount, by the rules' arithmetic tolerance. */
  check: boolean;
};

export type DraftRowIn = Pick<DraftRowView, "id" | DraftRowField>;

export type ExtractionDraftView = {
  id: string;
  tender_id: string;
  bidder_id: string;
  run_id: string;
  document_id: string;
  document_title: string;
  status: DraftStatus;
  rows: DraftRowView[];
  created_at: string;
  updated_by: string | null;
  updated_at: string | null;
  confirmed_by: string | null;
  confirmed_at: string | null;
  discarded_by: string | null;
  discarded_at: string | null;
};

export type ExtractionConfirmed = { draft: ExtractionDraftView; import: BidImportView };

/** Where a benchmark rate comes from (backend `models.LibrarySource`). */
export const LIBRARY_SOURCES = ["history", "market", "ai_estimate"] as const;
export type LibrarySource = (typeof LIBRARY_SOURCES)[number];

// --- Rate library and match proposals (backend/app/tenders/api.py) ------------------------

/** A company rate library entry; `source_ref` is a detail (a file name), never the label. */
export type LibraryItemView = {
  id: string;
  code: string | null;
  description: string;
  unit: string | null;
  rate: string;
  currency: string;
  source: LibrarySource;
  source_ref: string | null;
  as_of: string | null;
  region: string | null;
  created_at: string;
};

export type LibraryUploadView = {
  imported: number;
  skipped: number;
  header_row: number | null;
  warnings: ImportWarning[];
};

/** At most this many entries come back from `GET /rate-library` (its `limit` ceiling). */
export const LIBRARY_LIMIT = 1000;

/** A company-level web research run for current Saudi material prices (no tender). */
export type MarketRunView = {
  id: string;
  status: RunStatus;
  /** `not_supported` when the analysis provider can't search the web (worded in `tenders.failed`). */
  error_code: string | null;
  /** The materials asked about: from a tender's BOQ, or the default list. */
  materials: string[];
  model: string | null;
  provider: string | null;
  uncited_count: number;
  invalid_count: number;
  requested_by: string;
  created_at: string;
  finished_at: string | null;
};

/** A price found on the web, with its source. Shown labelled "web source"; never a benchmark. */
export type MarketSignalView = {
  id: string;
  material: string;
  price_text: string;
  url: string;
  title: string | null;
  cited_text: string | null;
  retrieved_at: string;
  run_id: string;
  source: "web source";
};

/** The signals of the latest finished run (newest first) and the latest run (any status). */
export type MarketSignals = { signals: MarketSignalView[]; run: MarketRunView | null };

export type ProposalStatus = "proposed" | "accepted" | "dismissed";
export type Confidence = "high" | "medium" | "low";

export type MatchProposalView = {
  id: string;
  tender_id: string;
  boq_item_id: string;
  library_item_id: string;
  confidence: Confidence;
  status: ProposalStatus;
  decided_by: string | null;
  decided_at: string | null;
  created_at: string;
};

/** A proposal with the BOQ item it is for and the library entry it proposes. */
export type MatchProposal = MatchProposalView & {
  boq_item: {
    id: string;
    seq: number;
    ref: string | null;
    description: string;
    unit: string | null;
  };
  library_item: {
    id: string;
    code: string | null;
    description: string;
    unit: string | null;
    rate: string;
    currency: string;
    source: LibrarySource;
    source_ref: string | null;
    as_of: string | null;
  };
};

// --- Levelling (backend/app/tenders/levelling.py), keyed by bid id ------------------------

/** A finding on a cell (or, under `bid_flags`, on a whole bid). */
export type Flag = {
  finding_id: string;
  kind: FindingKind;
  severity: Severity;
  source: "rule" | "ai";
  status: FindingStatus;
};

export type RateCell = {
  rate: string | null;
  amount: string | null;
  corrected_amount: string | null;
  /** A rate given as text ("Included"). */
  note: string | null;
};

export const PLUG_BASES = ["median", "benchmark", "manual"] as const;
export type PlugBasis = (typeof PLUG_BASES)[number];
export const RANK_BASES = ["corrected", "normalised"] as const;
export type RankBasis = (typeof RANK_BASES)[number];

/** A reviewer's rate in a bid's missing rate (never the bid's own rate). */
export type PlugCell = {
  id: string;
  rate: string;
  basis: PlugBasis;
  note: string | null;
  /** rate × quantity: what it adds to the normalised total. */
  amount: string | null;
  created_by: string;
  created_at: string;
};

/** A plug as kept in the audit trail, removed ones too. */
export type PlugView = {
  id: string;
  tender_id: string;
  bid_id: string;
  boq_item_id: string;
  rate: string;
  basis: PlugBasis;
  note: string | null;
  created_by: string;
  created_at: string;
  removed_at: string | null;
  removed_by: string | null;
};

/** `rate` only for a manual plug, which also needs a `note`. */
export type PlugIn = {
  bid_id: string;
  boq_item_id: string;
  basis: PlugBasis;
  rate?: string;
  note?: string;
};

export type BenchmarkView = {
  rate: string;
  source: LibrarySource;
  as_of: string | null;
  library_item_id: string;
};

export type LevellingItem = {
  id: string;
  seq: number;
  ref: string | null;
  section: string | null;
  description: string;
  unit: string | null;
  quantity: string | null;
  /** By bid id; a bid that did not price the item has no entry. */
  rates: Record<string, RateCell>;
  median: string | null;
  benchmark: BenchmarkView | null;
  /** By bid id. */
  flags: Record<string, Flag[]>;
  /** Active plugs, by bid id. */
  plugs: Record<string, PlugCell>;
};

export type BidColumn = {
  bid_id: string;
  bidder_id: string;
  name: string;
  technical_score: string | null;
};

export type TotalsView = {
  stated: string | null;
  computed: string | null;
  corrected: string;
  /** The corrected total plus the active plugs. */
  normalised: string;
};

export type SectionView = {
  section: string | null;
  first_seq: number;
  median: string | null;
  totals: Record<string, string>;
  index: Record<string, string | null>;
};

/** `commercial`, `overall` and `rank` on the tender's `rank_basis`. */
export type ScoreView = {
  commercial: string | null;
  technical: string | null;
  overall: string | null;
  rank: number | null;
  commercial_corrected: string | null;
  commercial_normalised: string | null;
};

/**
 * Whether a bid flagged unbalanced decides the ranking (`rules.rerank_at_median`): its rank and
 * total on the ranking's basis now, and with its sections priced at the median section totals.
 */
export type RankingCheck = {
  finding_id: string;
  bidder_id: string | null;
  rank_now: number | null;
  rank_at_median: number | null;
  changed: boolean;
  total_now: string;
  total_at_median: string;
};

export type LevellingView = {
  tender_id: string;
  currency: string;
  commercial_weight: string;
  rank_basis: RankBasis;
  /** In the order the bidders were added. */
  bids: BidColumn[];
  items: LevellingItem[];
  totals: Record<string, TotalsView>;
  sections: SectionView[];
  scores: Record<string, ScoreView>;
  bid_flags: Record<string, Flag[]>;
  /** By bid id: each bid with an unbalanced finding that is not dismissed. */
  ranking_checks: Record<string, RankingCheck>;
  open_findings: number;
};

// --- Recommendation and award (backend/app/tenders/api.py) ---------------------------------

export type RecommendationDraft = {
  run_id: string;
  en: string;
  ar: string;
  model: string | null;
  provider: string | null;
  drafted_at: string | null;
  /** The stored figures the drafts were written from. */
  figures: Record<string, unknown>;
};

export type RecommendationView = {
  /** The latest run, whatever its status. */
  run: RunView | null;
  /** The latest finished drafts. */
  draft: RecommendationDraft | null;
};

/** One bid's clarification questions and negotiation brief (``/bids/{id}/clarifications``). */
export type ClarificationDraft = {
  run_id: string;
  en: string;
  ar: string;
  model: string | null;
  drafted_at: string | null;
};

export type ClarificationView = {
  /** The latest run for the bid, whatever its status. */
  run: RunView | null;
  /** The latest finished draft for the bid. */
  draft: ClarificationDraft | null;
};

export type TenderPatch = {
  title?: string;
  status?: TenderStatus;
  awarded_bidder_id?: string;
  currency?: string;
  commercial_weight?: string;
  rank_basis?: RankBasis;
};

export type BidderPatch = { name?: string; technical_score?: string };

// --- Sealed submission (backend/app/tenders/submission.py) ---------------------------------

export type EnvelopeKind = "technical" | "commercial";
export const ENVELOPE_KINDS: readonly EnvelopeKind[] = ["technical", "commercial"];

export type EnvelopeFileView = {
  id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  sha256: string;
  received_at: string;
};

/** One bidder's envelope of one kind. `files` is null while the kind is sealed. */
export type EnvelopeView = {
  count: number;
  last_received_at: string | null;
  opened_at: string | null;
  files: EnvelopeFileView[] | null;
};

export type BidderSubmissionView = {
  bidder_id: string;
  name: string;
  technical_score: string | null;
  link: { active: boolean; created_at: string | null };
  technical: EnvelopeView;
  commercial: EnvelopeView;
};

export type SubmissionsView = {
  tender_id: string;
  deadline: string | null;
  server_time: string;
  open: boolean;
  technical_opened_at: string | null;
  technical_opened_by: string | null;
  commercial_opened_at: string | null;
  commercial_opened_by: string | null;
  commercial_override_reason: string | null;
  bidders: BidderSubmissionView[];
  /** The company's work time zone (IANA): the deadline is entered and shown in it. */
  timezone: string;
};

/** A new link: the token is in this answer only, never shown again. */
export type LinkIssued = { bidder_id: string; token: string; path: string; created_at: string };

export type CommercialImportView = {
  bidder_id: string;
  filename: string | null;
  result: BidImportView | null;
  /** Why the import was refused (an import code, or "no_priced_bid"); null when it ran. */
  code: string | null;
  /** The envelope's PDF, filed as a document and linked as the bid's covering letter. */
  letter_document_id: string | null;
  /** Why that PDF could not be filed (a document intake code), else null. */
  letter_code: string | null;
};

export type CommercialOpenView = { submissions: SubmissionsView; imports: CommercialImportView[] };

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
  /** File the bidder's priced BOQ (a PDF with text) and queue its AI extraction (202). */
  uploadBidPdf(bidderId: string, file: File): Promise<RunView> {
    const form = new FormData();
    form.set("file", file);
    return request(`/bidders/${id(bidderId)}/bid-pdf`, { method: "POST", body: form });
  },
  listExtractionDrafts(tenderId: string, status?: DraftStatus): Promise<ExtractionDraftView[]> {
    const query = status ? `?status=${id(status)}` : "";
    return request(`/tenders/${id(tenderId)}/extraction-drafts${query}`);
  },
  /** Save the reviewer's rows (edited, removed); each keeps its page citation. */
  editExtractionDraft(draftId: string, rows: DraftRowIn[]): Promise<ExtractionDraftView> {
    return request(`/extraction-drafts/${id(draftId)}`, json("PATCH", { rows }));
  },
  /** Import the reviewed rows as the bidder's bid, through the bid import. */
  confirmExtractionDraft(draftId: string): Promise<ExtractionConfirmed> {
    return request(`/extraction-drafts/${id(draftId)}/confirm`, { method: "POST" });
  },
  discardExtractionDraft(draftId: string): Promise<ExtractionDraftView> {
    return request(`/extraction-drafts/${id(draftId)}/discard`, { method: "POST" });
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
  /** The estimated cost of each AI button; the bid kinds only with `bidId`. */
  getAiEstimate(tenderId: string, bidId?: string): Promise<AiEstimate> {
    const query = bidId ? `?bid_id=${id(bidId)}` : "";
    return request(`/tenders/${id(tenderId)}/ai-estimate${query}`);
  },
  /** Change the tender; `status: "awarded"` with `awarded_bidder_id` awards it (final). */
  updateTender(tenderId: string, body: TenderPatch): Promise<TenderView> {
    return request(`/tenders/${id(tenderId)}`, json("PATCH", body));
  },
  updateBidder(bidderId: string, body: BidderPatch): Promise<BidderView> {
    return request(`/bidders/${id(bidderId)}`, json("PATCH", body));
  },
  /** The levelling table as of the last rules run (writes nothing). */
  getLevelling(tenderId: string): Promise<LevellingView> {
    return request(`/tenders/${id(tenderId)}/levelling`);
  },
  /** Run the rules again and store their findings; answers with the new table. */
  runLevelling(tenderId: string): Promise<LevellingView> {
    return request(`/tenders/${id(tenderId)}/levelling/run`, { method: "POST" });
  },
  /** Plug a bid's missing rate; the rules run again and the new table comes back. */
  addPlug(tenderId: string, body: PlugIn): Promise<LevellingView> {
    return request(`/tenders/${id(tenderId)}/plugs`, json("POST", body));
  },
  /** Mark a plug removed (it is kept in the trail); answers with the new table. */
  removePlug(plugId: string): Promise<LevellingView> {
    return request(`/plugs/${id(plugId)}/remove`, { method: "POST" });
  },
  /** Every plug of the tender, removed ones too, oldest first. */
  listPlugs(tenderId: string): Promise<PlugView[]> {
    return request(`/tenders/${id(tenderId)}/plugs`);
  },
  /** Accept or dismiss a finding; `open` reopens it. */
  decideFinding(findingId: string, status: FindingStatus): Promise<FindingView> {
    return request(`/findings/${id(findingId)}`, json("PATCH", { status }));
  },
  /** Queue the deep-model reading of a bid's covering letter (202 with the run). */
  analyseBid(bidId: string): Promise<RunView> {
    return request(`/bids/${id(bidId)}/analyse`, { method: "POST" });
  },

  /** Queue the risk vs. exclusion cross-check of the contract against the bid's letter. */
  riskCheck(bidId: string): Promise<RunView> {
    return request(`/bids/${id(bidId)}/risk-check`, { method: "POST" });
  },
  /** Queue the explanation of the tender's open outliers (a note on each finding). */
  explainOutliers(tenderId: string): Promise<RunView> {
    return request(`/tenders/${id(tenderId)}/explain-outliers`, { method: "POST" });
  },
  /** The assistant has moved to the agent: the API answers 410 `moved_to_agent`. */
  askQuestion(tenderId: string, question: string, threadId?: string): Promise<QuestionView> {
    const body = threadId ? { question, thread_id: threadId } : { question };
    return request(`/tenders/${id(tenderId)}/questions`, json("POST", body));
  },
  /** The tender's questions with their answers, oldest first (one thread's with `threadId`). */
  listQuestions(tenderId: string, threadId?: string): Promise<QuestionView[]> {
    const query = threadId ? `?thread_id=${id(threadId)}` : "";
    return request(`/tenders/${id(tenderId)}/questions${query}`);
  },
  /** The tender's threads, the most recently asked first. */
  listThreads(tenderId: string): Promise<ThreadView[]> {
    return request(`/tenders/${id(tenderId)}/threads`);
  },
  /** Start a conversation with the agent about the tender (every reader). */
  createConversation(
    tenderId: string,
    body: { title?: string; language?: AgentLanguage } = {},
  ): Promise<AgentConversationView> {
    return request(`/tenders/${id(tenderId)}/agent/conversations`, json("POST", body));
  },
  /** The tender's conversations, the most recently used first. */
  listConversations(tenderId: string): Promise<AgentConversationView[]> {
    return request(`/tenders/${id(tenderId)}/agent/conversations`);
  },
  /** A conversation with its messages (oldest first) and its proposed actions. */
  getConversation(conversationId: string): Promise<AgentConversationDetail> {
    return request(`/agent/conversations/${id(conversationId)}`);
  },
  /** Send a message and queue the agent's turn (202). 409 `run_in_progress` while a turn of
   * the conversation runs, or while the tender has three running. */
  sendAgentMessage(conversationId: string, text: string): Promise<AgentQueued> {
    return request(`/agent/conversations/${id(conversationId)}/messages`, json("POST", { text }));
  },
  /** The URL of a turn's event stream (server-sent events), from after `after`. */
  agentEventsPath(messageId: string, after = 0): string {
    return `/agent/messages/${id(messageId)}/events?after=${after}`;
  },
  /** Run a proposed action (an editor). 409 `tender_decided` or `action_not_pending`. */
  confirmAgentAction(actionId: string): Promise<AgentActionView> {
    return request(`/agent/actions/${id(actionId)}/confirm`, { method: "POST" });
  },
  /** Ask for a second opinion on an answer (an editor; 202). Poll the conversation: the message's
   * `review.running`, then its `reviews`. 409 `run_in_progress` or `not_reviewable`. */
  requestAgentReview(messageId: string): Promise<{ message_id: string }> {
    return request(`/agent/messages/${id(messageId)}/review`, { method: "POST" });
  },
  /** Cancel a proposed action (an editor): the agent is told, and no turn starts. */
  cancelAgentAction(actionId: string): Promise<AgentActionView> {
    return request(`/agent/actions/${id(actionId)}/cancel`, { method: "POST" });
  },
  /** Queue the award recommendation drafts, EN and AR (202 with the run). */
  runRecommendation(tenderId: string): Promise<RunView> {
    return request(`/tenders/${id(tenderId)}/recommendation`, { method: "POST" });
  },
  getRecommendation(tenderId: string): Promise<RecommendationView> {
    return request(`/tenders/${id(tenderId)}/recommendation`);
  },
  /** Queue a bid's clarification questions and negotiation brief, EN and AR (202 with the run). */
  runClarifications(bidId: string): Promise<RunView> {
    return request(`/bids/${id(bidId)}/clarifications`, { method: "POST" });
  },
  getClarifications(bidId: string): Promise<ClarificationView> {
    return request(`/bids/${id(bidId)}/clarifications`);
  },
  /** The company's rate library, newest price first (`q` matches the code or description). */
  listLibrary(
    options: { q?: string; source?: LibrarySource; limit?: number } = {},
  ): Promise<LibraryItemView[]> {
    const query = new URLSearchParams();
    if (options.q) query.set("q", options.q);
    if (options.source) query.set("source", options.source);
    query.set("limit", String(options.limit ?? LIBRARY_LIMIT));
    return request(`/rate-library?${query.toString()}`);
  },
  /** Add a market price list (Excel or CSV); its file name becomes each entry's `source_ref`. */
  uploadMarketRates(file: File): Promise<LibraryUploadView> {
    const form = new FormData();
    form.set("file", file);
    return request("/rate-library/upload", { method: "POST", body: form });
  },
  /** Queue a web research run for current Saudi material prices (editors): the materials come
   * from the tender's BOQ when one is named. One run per company at a time (409
   * `run_in_progress`). */
  refreshMarketSignals(tenderId?: string): Promise<MarketRunView> {
    const body = tenderId ? { tender_id: tenderId } : {};
    return request("/rate-library/market-signals/refresh", json("POST", body));
  },
  /** What "Refresh from web" would cost (the same for every tender, so none is named). */
  getMarketSignalsEstimate(): Promise<AiEstimate> {
    return request("/rate-library/market-signals/estimate");
  },
  listMarketSignals(): Promise<MarketSignals> {
    return request("/rate-library/market-signals");
  },
  /** Remove a market or AI-estimate entry (history is kept: 409 `history_kept`). */
  deleteLibraryItem(itemId: string): Promise<void> {
    return request(`/rate-library/${id(itemId)}`, { method: "DELETE" });
  },
  listMatchProposals(tenderId: string, status?: ProposalStatus): Promise<MatchProposal[]> {
    const query = status ? `?status=${encodeURIComponent(status)}` : "";
    return request(`/tenders/${id(tenderId)}/match-proposals${query}`);
  },
  /** Confirm the proposed entry as the item's benchmark. */
  acceptProposal(proposalId: string): Promise<MatchProposalView> {
    return request(`/match-proposals/${id(proposalId)}/accept`, { method: "POST" });
  },
  dismissProposal(proposalId: string): Promise<MatchProposalView> {
    return request(`/match-proposals/${id(proposalId)}/dismiss`, { method: "POST" });
  },
  /** Set (or clear, with null) when the sealed uploads close: an ISO time with its zone. */
  setSubmissionDeadline(tenderId: string, deadline: string | null): Promise<TenderView> {
    return request(`/tenders/${id(tenderId)}/submission-deadline`, json("PUT", { deadline }));
  },
  getSubmissions(tenderId: string): Promise<SubmissionsView> {
    return request(`/tenders/${id(tenderId)}/submissions`);
  },
  /** A new secret link for the bidder (rotating its old one); the token is shown once. */
  issueSubmissionLink(bidderId: string): Promise<LinkIssued> {
    return request(`/bidders/${id(bidderId)}/submission-link`, { method: "POST" });
  },
  revokeSubmissionLink(bidderId: string): Promise<void> {
    return request(`/bidders/${id(bidderId)}/submission-link`, { method: "DELETE" });
  },
  openTechnical(tenderId: string): Promise<SubmissionsView> {
    return request(`/tenders/${id(tenderId)}/envelopes/technical/open`, { method: "POST" });
  },
  /** Open the commercial envelopes; `overrideReason` when technical scores are missing. */
  openCommercial(tenderId: string, overrideReason: string | null): Promise<CommercialOpenView> {
    return request(
      `/tenders/${id(tenderId)}/envelopes/commercial/open`,
      json("POST", overrideReason ? { override_reason: overrideReason } : {}),
    );
  },
  /** Downloads an opened envelope's file (the API needs the token, so a plain link can't). */
  async downloadEnvelopeFile(file: EnvelopeFileView): Promise<void> {
    const blob = await requestBlob(`/envelope-files/${id(file.id)}`);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = file.filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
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

/** The rate library's filters in the address. */
export const LIBRARY_FILTERS = {
  source: { kind: "enum", values: LIBRARY_SOURCES },
  q: { kind: "text" },
} as const;

export type LibraryFilters = { source?: string; q?: string };

/** The entries the filters keep (the search looks at the code and description); `skip` leaves
 * the source filter out (its cards ignore it). */
export function filterLibrary(
  items: readonly LibraryItemView[],
  filters: LibraryFilters,
  skip?: "source",
): LibraryItemView[] {
  const needle = (filters.q ?? "").trim().toLocaleLowerCase();
  return items.filter((x) => {
    if (skip !== "source" && filters.source && x.source !== filters.source) return false;
    if (!needle) return true;
    return [x.code, x.description].some((w) => (w ?? "").toLocaleLowerCase().includes(needle));
  });
}

/** How many entries come from each source. */
export function summariseLibrary(items: readonly LibraryItemView[]): Record<LibrarySource, number> {
  const out = Object.fromEntries(LIBRARY_SOURCES.map((s) => [s, 0])) as Record<
    LibrarySource,
    number
  >;
  for (const x of items) if (x.source in out) out[x.source] += 1;
  return out;
}

/** The latest run of a kind among `GET /ai-runs` (one per kind, per bid for analyses, per
 * bidder for PDF extractions). */
export function latestRun(
  runs: readonly RunView[],
  kind: RunKind,
  bidId: string | null = null,
  bidderId: string | null = null,
): RunView | null {
  return (
    runs.find((r) => r.kind === kind && r.bid_id === bidId && (r.bidder_id ?? null) === bidderId) ??
    null
  );
}

/**
 * `next` read over `known`: the same run (by id) is replaced; for one kind and bid (or bidder) the later
 * run wins, so a run just started is not lost to an older read of the list.
 */
export function mergeRuns(known: readonly RunView[], next: readonly RunView[]): RunView[] {
  const out = [...known];
  for (const run of next) {
    const at = out.findIndex(
      (r) =>
        r.kind === run.kind &&
        r.bid_id === run.bid_id &&
        (r.bidder_id ?? null) === (run.bidder_id ?? null),
    );
    if (at < 0) out.push(run);
    else if (out[at].id === run.id || run.created_at >= out[at].created_at) out[at] = run;
  }
  return out;
}

/** After this many failed reads in a row, polling stops and says so. */
export const POLL_FAILURE_LIMIT = 5;

const SEVERITY_RANK: Record<Severity, number> = { high: 3, medium: 2, low: 1 };

/**
 * The worst severity among a cell's flags that still count: a dismissed finding does not, and
 * neither does a benchmark outlier against an AI estimate (an estimate never drives a flag).
 */
export function worstFlag(
  flags: readonly Flag[] | undefined,
  benchmarkSource: LibrarySource | null = null,
): Severity | null {
  let worst: Severity | null = null;
  for (const f of flags ?? []) {
    if (f.status === "dismissed") continue;
    if (f.kind === "outlier_benchmark" && benchmarkSource === "ai_estimate") continue;
    if (worst === null || SEVERITY_RANK[f.severity] > SEVERITY_RANK[worst]) worst = f.severity;
  }
  return worst;
}

/** Bids by rank (1 first); bids without a rank last, in their own order. */
export function rankedBids(view: LevellingView): BidColumn[] {
  const rank = (b: BidColumn) => view.scores[b.bid_id]?.rank ?? Number.POSITIVE_INFINITY;
  return [...view.bids].sort((a, b) => rank(a) - rank(b));
}

// --- Errors -------------------------------------------------------------------------------

/** Tender API codes with their own sentence under `tenders.errors`. */
/** Figure keys a rule finding carries that are not shown (ids). Every other key has a label
 * under `tenders.figures.labels` (checked by the backend's rules tests). */
export const HIDDEN_FIGURES = ["library_item_id", "bidder_id"] as const;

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
  "no_letter",
  "no_contract_documents",
  "no_outliers",
  "no_bids",
  "no_bid",
  "award_needs_bidder",
  "bidder_needs_award",
  "already_awarded",
  "award_final",
  "tender_cancelled",
  "history_kept",
  "library_wrong_file_type",
  "library_not_tabular",
  "library_no_header",
  "library_no_description",
  "library_no_rate",
  "library_no_rows",
  "tender_decided",
  "bad_transition",
  "rate_given",
  "no_quantity",
  "already_plugged",
  "plug_removed",
  "no_median",
  "no_benchmark",
  "plug_rate_not_allowed",
  "plug_needs_rate",
  "plug_needs_note",
  "no_deadline",
  "submission_closed",
  "before_deadline",
  "already_opened",
  "technical_not_opened",
  "scores_missing",
  "envelopes_opened",
  "deadline_past",
  "deadline_locked",
  "not_pdf",
  "too_many_pages",
  "no_text_layer",
  "draft_open",
  "draft_closed",
  "unknown_row",
  "empty_description",
  "document_duplicate",
  "moved_to_agent",
  "conversation_not_found",
  "action_not_pending",
  "message_not_found",
  "not_reviewable",
  "message_empty",
  "action_not_found",
  "action_not_runnable",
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
  "no_text_layer",
  "no_rows",
  "draft_open",
  "no_document",
  "no_bid",
  "no_letter",
  "no_contract_documents",
  "no_outliers",
  "verify_failed",
  "draft_rejected",
  "not_supported",
  "no_tender",
  "no_bids",
  "empty_answer",
  "answer_not_verified",
  "answer_cut_off",
  "module_not_licensed",
  "licence_expired_read_only",
  "provider_off",
  "provider_not_passed",
  "provider_changed",
  // The agent's own turn codes (a turn's or a second opinion's `error_code`).
  "bad_request",
  "not_built",
  "tools_not_supported",
  "max_tokens",
  "budget_reached",
  "step_limit",
  "scanned_needs_claude",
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
