import { useTranslations } from "next-intl";
import { useCallback, useEffect, useRef, useState } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import {
  api,
  ApiError,
  request,
  requestBlob,
  type AiVerification,
  type Citation,
  type DocumentView,
} from "@/lib/api";
import { getAccessToken } from "@/lib/auth";
import { OVERVIEW_PREFIX, PROJECTS_PREFIX, written } from "@/lib/cache";
import type { ContractRole } from "@/lib/pmo-api";

// --- Shapes of backend/app/projects/router.py and backend/app/notices/router.py ------------

export type ProjectView = {
  id: string;
  name: string;
  code: string;
  created_at: string;
  /** Who the tenant is on this project; missing in older responses (then contractor). */
  contract_role?: ContractRole;
  /** The other side has claims on it (missing in older responses: none). */
  has_claims?: boolean;
};

/** Whose a duty is, for the role the register was read for: ours, or the other side's. */
export type OwedBy = "us" | "other_side";

/** Whether the other side owes it (a missing value is ours, ruling F30). */
export function isTheirs(x: { owed_by?: OwedBy | null } | null | undefined): boolean {
  return x?.owed_by === "other_side";
}

export const CONTRACT_FORMS = [
  "fidic_1999_red",
  "fidic_1999_yellow",
  "fidic_1999_silver",
  "fidic_2017_red",
  "fidic_2017_yellow",
  "fidic_2017_silver",
  "saudi_public_works",
  "other",
] as const;
export type ContractForm = (typeof CONTRACT_FORMS)[number];

export const DOCUMENT_ROLES = [
  "general_conditions",
  "particular_conditions",
  "appendix",
  "other",
] as const;
export type DocumentRole = (typeof DOCUMENT_ROLES)[number];

export const GOVERNING_LANGUAGES = ["ar", "en"] as const;
export const GOVERNING_LAWS = ["SA", "AE", "EG", "other"] as const;

export type ContractIn = {
  title: string;
  form: ContractForm;
  governing_language: (typeof GOVERNING_LANGUAGES)[number];
  governing_law: (typeof GOVERNING_LAWS)[number];
};

export type ContractDocumentView = {
  document_id: string;
  title: string;
  role: DocumentRole;
  page_count: number;
};

export type ContractView = ContractIn & {
  id: string;
  project_id: string;
  is_main: boolean;
  documents: ContractDocumentView[];
  has_general_conditions: boolean;
};

export const PERIOD_UNITS = ["calendar_days", "working_days", "months", "hours"] as const;
export type PeriodUnit = (typeof PERIOD_UNITS)[number];
export const MONTH_CALENDARS = ["hijri", "gregorian"] as const;
export type MonthCalendar = (typeof MONTH_CALENDARS)[number];
export const DUTY_KINDS = ["notice_to_send", "claim", "reply_to_received"] as const;
export type DutyKind = (typeof DUTY_KINDS)[number];
export type DutyStatus = "proposed" | "confirmed" | "rejected";

export type RegisterSummary = {
  id: string;
  version: number;
  status: "reading" | "ready" | "failed";
  error_code: string | null;
  gc_missing: boolean;
  uncited_count: number;
  invalid_count: number;
  model: string | null;
  /** Where the reading came from: null unless it ended ready. */
  ai_provider: string | null;
  ai_verification: AiVerification | null;
  created_at: string;
};

export type DutyView = {
  id: string;
  register_id: string;
  version: number;
  clause_ref: string;
  title: string;
  kind: DutyKind;
  trigger_text: string | null;
  period_value: number | null;
  period_unit: PeriodUnit | null;
  month_calendar: MonthCalendar | null;
  /** Due at once when its event happens: the contract says immediately; no period. */
  immediate: boolean;
  awareness_rule: string | null;
  from_party: string | null;
  to_party: string | null;
  consequence: string | null;
  source_role: string;
  standard_only: boolean;
  standard_label: string | null;
  checklist_key: string | null;
  checklist_note: string | null;
  citations: Citation[];
  legal_note: string | null;
  /** Set for a fixed legal note; the UI shows its own sentence for it, not `legal_note`. */
  legal_note_code?: "uae_time_bar" | null;
  follow_on_refs: string[];
  status: DutyStatus;
  decided_by: string | null;
  decided_at: string | null;
  reject_reason: string | null;
  label?: string | null;
  /** Whose the duty is; missing means ours. */
  owed_by?: OwedBy;
  /** The party the contract says owes it; null when not stated (then treated as ours). */
  owing_party?: string | null;
};

/** Duty kinds the other side's own notice can be recorded on (backend not_their_duty). */
export const THEIR_NOTICE_KINDS: readonly DutyKind[] = ["notice_to_send", "claim"];

/** A duty the other side owes whose notice or claim can be recorded as theirs. */
export function takesTheirNotice(duty: DutyView): boolean {
  return isTheirs(duty) && THEIR_NOTICE_KINDS.includes(duty.kind);
}

export type ChecklistGap = {
  key: string;
  clause_ref: string;
  title: string;
  kind: string;
  typical_period: string | null;
  note: string | null;
  message: string;
  /** Whose the item's duty would be; missing means ours. */
  owed_by?: OwedBy;
};

export type RegisterView = {
  contract_id: string;
  /** The latest register version; null before the contract was ever read. */
  register: RegisterSummary | null;
  duties: DutyView[];
  previous_confirmed: DutyView[];
  /**
   * The version whose confirmed duties are in use (letters, events, clocks): the latest one
   * with confirmed duties and none left to review, else the latest with confirmed duties.
   * Optional for responses from before it existed.
   */
  current_version?: number | null;
  unmatched_checklist: ChecklistGap[];
  checklist_available: boolean;
  checklist_message: string | null;
  checklists_verified: boolean;
  /** The role the latest version was read for; null before any register. */
  read_for_role?: ContractRole | null;
  /** The project's role now; when it differs from read_for_role, the register is stale. */
  project_role?: ContractRole;
};

export type ConfirmIn = (
  | {
      period_value: number;
      period_unit: PeriodUnit;
      month_calendar: MonthCalendar | null;
      immediate: false;
    }
  /** Due at once (the contract says immediately): no period goes with it. */
  | { period_value: null; period_unit: null; month_calendar: null; immediate: true }
) & {
  /** A correction of whose the duty is (audited); left out keeps the extracted value. */
  owed_by?: OwedBy;
};

// --- Letters, possible events and clocks (backend/app/notices/router.py) ------------------

export type ReadingStatus = "queued" | "reading" | "done" | "failed";
/** Reading statuses while the letter's reading job has not finished. */
export const LETTER_RUNNING: readonly ReadingStatus[] = ["queued", "reading"];

export type LetterFiledView = {
  letter_id: string;
  document_id: string;
  contract_id: string;
  reading_status: "queued";
};

export type LetterSummary = {
  id: string;
  contract_id: string;
  document_id: string;
  title: string;
  reading_status: ReadingStatus;
  error_code: string | null;
  event_count: number;
  /** Events still waiting for a decision. */
  proposed_count: number;
  created_at: string;
};

/** `other_side_notice`: the other side's own notice or claim under their duty. */
export type EventKind = "trigger" | "received_notice" | "other_side_notice";
export const CONFIDENCES = ["low", "medium", "high"] as const;
export type Confidence = (typeof CONFIDENCES)[number];
export type EventStatus = "proposed" | "confirmed" | "dismissed";

export type EventView = {
  id: string;
  letter_id: string | null;
  contract_id: string;
  /** The matched confirmed duty; null when the reading found none (the reviewer picks one). */
  duty_id: string | null;
  duty_clause_ref: string | null;
  kind: EventKind;
  what: string;
  /** Gregorian ISO date; null when the letter gave none that could be read. */
  event_date: string | null;
  event_date_display: { en: string; ar: string } | null;
  /** The date as the letter wrote it. */
  event_date_text: string | null;
  confidence: Confidence | null;
  citations: Citation[];
  source: "ai" | "manual";
  status: EventStatus;
  decided_by: string | null;
  decided_at: string | null;
  dismiss_reason: string | null;
  created_at: string;
};

export type LetterView = {
  id: string;
  project_id: string;
  contract_id: string;
  document_id: string;
  title: string;
  reading_status: ReadingStatus;
  error_code: string | null;
  uncited_count: number;
  invalid_count: number;
  model: string | null;
  /** Where the reading came from: null unless it ended done. */
  ai_provider: string | null;
  ai_verification: AiVerification | null;
  created_at: string;
  events: EventView[];
};

export type ManualEventIn = {
  duty_id: string;
  what: string;
  event_date: string;
  /** The letter is the other side's own notice under their duty (sent only when true). */
  as_their_notice?: boolean;
};

export type ConfirmEventIn = {
  owner_user_id: string;
  start_date: string | null;
  /** Needed when the event has no matched duty. */
  duty_id: string | null;
  /** Their notice: the watching clock it is for, when several on its duty wait for one. */
  clock_id?: string | null;
  /** Their notice: the date it was received, needed when the event has no date. */
  received_on?: string | null;
};

/** The clock a confirmed event started (the fields this UI shows). */
export type ClockView = {
  id: string;
  duty_id: string;
  clause_ref: string;
  title: string;
  /** `received`: the other side's notice of a watching clock arrived. */
  status: "proposed" | "running" | "sent" | "withdrawn" | "received";
  /** Null only for a watching clock whose notice came before any start was known. */
  start_date: string | null;
  due_date: string | null;
  owner_user_id: string;
  /** Null with no due date, and for a received clock (it counts down no more). */
  days_left: number | null;
  due_dual_en: string | null;
  due_dual_ar: string | null;
  /** The stored calculation in words, e.g. "event 3 Mar 2027 + 28 calendar days = …". */
  explanation_en: string | null;
  explanation_ar: string | null;
  /** The due date is a weekend day or holiday: shown as is, with a warning. */
  falls_on_non_working_day: boolean | null;
  /** Whose the clock is (from its duty); missing means ours. */
  owed_by?: OwedBy;
  /** When the other side's notice arrived. */
  received_on?: string | null;
  /**
   * Calendar days after the end of their period that their notice came (negative: before);
   * null when not worked out (no start, or not received). A count, never a verdict.
   */
  late_by_days?: number | null;
};

export type DirectoryUser = { user_id: string; name: string; email: string; roles: string[] };

// --- Deadlines, clock detail and letter drafts (Task 8, 10, 11 APIs) ----------------------

/** "immediate": a duty due at once, with no countdown (never overdue by days). */
export const URGENCIES = ["overdue", "le7", "le14", "later", "immediate"] as const;
export type Urgency = (typeof URGENCIES)[number];
export type ClockStatus = ClockView["status"];

/**
 * One row of GET /deadlines: a running or proposed clock with its countdown, or a watching
 * clock whose notice the other side gave in the last 28 days (status received).
 */
export type DeadlineView = ClockView & {
  contract_id: string;
  kind: DutyKind;
  event_id: string | null;
  /** Set for a follow-on clock proposed when its parent was marked sent. */
  parent_clock_id: string | null;
  start_reason: string;
  /** Set when the system wrote the start reason, so it can be said in the user's language. */
  start_reason_code?: ReasonCode | null;
  /** Null with no due date, and for a received clock. */
  urgency: Urgency | null;
  /** Reminder steps of this clock that gave up ("failed"): the row warns, see History. */
  failed_reminders?: number;
  /** The title of the letter the clock came from (Deadlines list only; null: none). */
  letter_title?: string | null;
  /** The project of the clock's contract (Deadlines list only). */
  project_id?: string | null;
  project_name?: string | null;
};

/** A stable code for one part of a reason Bina wrote itself (backend notices/reasons.py). */
export type ReasonCode = {
  code: string;
  attempt?: number | null;
  count?: number | null;
  clause_ref?: string | null;
};

export const STEP_KINDS = ["d14", "d7", "d3", "d1", "overdue", "new_deadline"] as const;
export const STEP_STATUSES = [
  "pending",
  "sending",
  "sent",
  "skipped",
  "cancelled",
  "failed",
] as const;

/**
 * A reminder step. `reason` is the backend's own words; `reason_codes` says the same in
 * stable codes (null when a part is not a known phrase: then the words are shown as given).
 */
export type StepView = {
  id: string;
  generation: number;
  step: (typeof STEP_KINDS)[number];
  send_at: string;
  status: (typeof STEP_STATUSES)[number];
  reason: string | null;
  reason_codes?: ReasonCode[] | null;
  attempts: number;
  sent_at: string | null;
};

/** One audit row about the clock, oldest first. */
export type HistoryView = {
  at: string;
  actor_id: string;
  action: string;
  outcome: string;
  data: Record<string, unknown> | null;
};

/** GET /clocks/{id}: the clock with its reminder steps and audit trail. */
export type ClockDetail = DeadlineView & {
  sent_on: string | null;
  signed_copy_document_id: string | null;
  withdraw_reason: string | null;
  created_by: string;
  created_at: string;
  steps: StepView[];
  history: HistoryView[];
  /** The tenant's IANA time zone: reminder steps go out at 08:00 in it. */
  timezone: string;
};

export type SentView = { clock: ClockDetail; follow_ons: ClockDetail[] };
/** A watching clock that received their notice, and the follow-ons proposed from it. */
export type ReceivedView = SentView;

export type DraftLanguage = "ar" | "en";
export type DraftStatus = "generating" | "ready" | "failed";

export type DraftView = {
  id: string;
  clock_id: string;
  language: DraftLanguage;
  version: number;
  status: DraftStatus;
  error_code: string | null;
  reference: string | null;
  addressee: string | null;
  subject: string | null;
  body: string | null;
  clause_ref: string;
  clause_title: string;
  citations: Citation[];
  /** Null for a version written by a person. */
  model: string | null;
  /** Where the draft came from: null unless it ended ready (and on a person's version). */
  ai_provider: string | null;
  ai_verification: AiVerification | null;
  created_by: string;
  created_at: string;
  /** The clock is marked sent; until then the letter is a draft, not sent. */
  sent: boolean;
};

export type DraftEditIn = { addressee: string; subject: string; body: string };

/** Clock statuses a letter can be drafted for (backend drafting.DRAFTABLE). */
export const DRAFTABLE: readonly ClockStatus[] = ["running", "sent"];

// --- Claims of a developer project (backend/app/notices/claims.py) ------------------------

export const CLAIM_STATUSES = ["open", "under_review", "responded", "closed"] as const;
export type ClaimStatus = (typeof CLAIM_STATUSES)[number];

/** A claim's row in the project's list. Dates and day counts are evidence, never a verdict. */
export type ClaimSummary = {
  id: string;
  title: string;
  status: ClaimStatus;
  claimed_days: number | null;
  /** When their notice came. */
  received_on: string | null;
  /**
   * When they (the claiming party) became aware: the start of their period as the received
   * clock records it (null: not stated; their letter's date is not used for it).
   */
  aware_on: string | null;
  /** The end of their period. */
  limit_date: string | null;
  /** Calendar days after the limit that their notice came (negative: before; null: unknown). */
  late_by_days: number | null;
  /** Our soonest running or proposed follow-on clock, and the days left on it. */
  next_due: string | null;
  next_due_days: number | null;
};

/** One activity as one schedule update has it; `found` false: the update lacks the activity. */
export type UpdateFigure = {
  update_number: number;
  data_date: string;
  found: boolean;
  total_float_days: number | null;
  is_critical: boolean | null;
  driving_path: boolean | null;
  finished: boolean | null;
};

/** An activity the claim names: the update when they became aware, and the newest update. */
export type ActivityEvidence = {
  code: string;
  name: string | null;
  before: UpdateFigure | null;
  latest: UpdateFigure | null;
};

export type ClaimReview = ClaimSummary & {
  contract_id: string;
  received_clock_id: string;
  activity_codes: string[];
  /** Our follow-on clocks of the claim, soonest due first. */
  clocks: DeadlineView[];
  citations: Citation[];
  /** Our running follow-on clock to draft the reply on; null when none is running. */
  draft_clock_id: string | null;
  evidence: ActivityEvidence[];
};

/** What a contracts manager may change; only the fields present are applied. */
export type ClaimChanges = {
  claimed_days?: number | null;
  activity_codes?: string[];
  status?: ClaimStatus;
};

const id = encodeURIComponent;
const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const noticesApi = {
  listProjects(): Promise<ProjectView[]> {
    return request("/projects");
  },
  createProject(body: {
    name: string;
    code: string;
    contract_role?: ContractRole;
  }): Promise<ProjectView> {
    return written(request("/projects", json("POST", body)), OVERVIEW_PREFIX, PROJECTS_PREFIX);
  },
  listContracts(projectId: string): Promise<ContractView[]> {
    return request(`/projects/${id(projectId)}/contracts`);
  },
  createContract(projectId: string, body: ContractIn): Promise<ContractView> {
    return written(
      request(`/projects/${id(projectId)}/contracts`, json("POST", body)),
      OVERVIEW_PREFIX,
    );
  },
  getContract(contractId: string): Promise<ContractView> {
    return request(`/contracts/${id(contractId)}`);
  },
  attachDocument(
    contractId: string,
    documentId: string,
    role: DocumentRole,
  ): Promise<ContractView> {
    return request(
      `/contracts/${id(contractId)}/documents/${id(documentId)}`,
      json("PUT", { role }),
    );
  },
  detachDocument(contractId: string, documentId: string): Promise<void> {
    return request(`/contracts/${id(contractId)}/documents/${id(documentId)}`, {
      method: "DELETE",
    });
  },
  listDocuments(): Promise<DocumentView[]> {
    return api.listDocuments();
  },
  getRegister(contractId: string): Promise<RegisterView> {
    return request(`/contracts/${id(contractId)}/register`);
  },
  startRegister(contractId: string): Promise<{ register_id: string; version: number }> {
    return written(
      request(`/contracts/${id(contractId)}/register`, { method: "POST" }),
      OVERVIEW_PREFIX,
    );
  },
  confirmDuty(dutyId: string, body: ConfirmIn): Promise<DutyView> {
    return written(request(`/duties/${id(dutyId)}/confirm`, json("POST", body)), OVERVIEW_PREFIX);
  },
  rejectDuty(dutyId: string, reason: string): Promise<DutyView> {
    return written(
      request(`/duties/${id(dutyId)}/reject`, json("POST", { reason })),
      OVERVIEW_PREFIX,
    );
  },
  listLetters(projectId: string): Promise<LetterSummary[]> {
    return request(`/projects/${id(projectId)}/letters`);
  },
  /** Files a letter against `contractId`, or the project's main contract when it is null. */
  uploadLetter(
    projectId: string,
    file: File,
    title: string | null,
    contractId: string | null,
  ): Promise<LetterFiledView> {
    const form = new FormData();
    form.set("file", file);
    if (title) form.set("title", title);
    if (contractId) form.set("contract_id", contractId);
    return written(
      request(`/projects/${id(projectId)}/letters`, { method: "POST", body: form }),
      OVERVIEW_PREFIX,
    );
  },
  getLetter(letterId: string): Promise<LetterView> {
    return request(`/letters/${id(letterId)}`);
  },
  /** The contract's events, newest first; "proposed": those still waiting for a decision. */
  listEvents(contractId: string, status?: EventStatus): Promise<EventView[]> {
    const query = status ? `?status=${encodeURIComponent(status)}` : "";
    return request(`/contracts/${id(contractId)}/events${query}`);
  },
  addEvent(contractId: string, body: ManualEventIn): Promise<EventView> {
    return written(
      request(`/contracts/${id(contractId)}/events`, json("POST", body)),
      OVERVIEW_PREFIX,
    );
  },
  dismissEvent(eventId: string, reason: string): Promise<EventView> {
    return written(
      request(`/events/${id(eventId)}/dismiss`, json("POST", { reason })),
      OVERVIEW_PREFIX,
    );
  },
  confirmEvent(eventId: string, body: ConfirmEventIn): Promise<ClockView> {
    return written(request(`/events/${id(eventId)}/confirm`, json("POST", body)), OVERVIEW_PREFIX);
  },
  listDirectoryUsers(): Promise<DirectoryUser[]> {
    return request("/directory/users");
  },
  /**
   * Both sides' deadlines; `side` keeps ours ("us") or the other side's only, `projectId` one
   * project's (with every notice of theirs received on it, however long ago).
   */
  listDeadlines(side?: OwedBy, projectId?: string): Promise<DeadlineView[]> {
    const query = new URLSearchParams();
    if (side) query.set("side", side);
    if (projectId) query.set("project_id", projectId);
    const qs = query.toString();
    return request(qs ? `/deadlines?${qs}` : "/deadlines");
  },
  listClaims(projectId: string): Promise<ClaimSummary[]> {
    return request(`/projects/${id(projectId)}/claims`);
  },
  getClaim(claimId: string): Promise<ClaimReview> {
    return request(`/claims/${id(claimId)}`);
  },
  updateClaim(claimId: string, patch: ClaimChanges): Promise<ClaimReview> {
    return written(request(`/claims/${id(claimId)}`, json("PATCH", patch)), OVERVIEW_PREFIX);
  },
  getClock(clockId: string): Promise<ClockDetail> {
    return request(`/clocks/${id(clockId)}`);
  },
  editClockStart(clockId: string, startDate: string, reason: string): Promise<ClockDetail> {
    return written(
      request(`/clocks/${id(clockId)}/start`, json("PATCH", { start_date: startDate, reason })),
      OVERVIEW_PREFIX,
    );
  },
  /**
   * Uploads the signed copy of a running clock's notice and returns its document id. The PDF
   * becomes a document of the clock's project, so mark-sent accepts it; it is not filed as a
   * letter and is never read. A file already in the same project is reused by the API; one
   * from elsewhere is refused (409 duplicate_elsewhere).
   */
  async uploadSignedCopy(clockId: string, file: File, title: string): Promise<string> {
    const form = new FormData();
    form.set("file", file);
    form.set("title", title);
    const uploaded: { document_id: string } = await request(`/clocks/${id(clockId)}/signed-copy`, {
      method: "POST",
      body: form,
    });
    return uploaded.document_id;
  },
  markClockSent(clockId: string, sentOn: string, signedCopyDocumentId: string): Promise<SentView> {
    return written(
      request(
        `/clocks/${id(clockId)}/sent`,
        json("POST", { sent_on: sentOn, signed_copy_document_id: signedCopyDocumentId }),
      ),
      OVERVIEW_PREFIX,
    );
  },
  /**
   * Records the day the other side's notice of a watching clock arrived, and the letter it came
   * in (a letter of the clock's contract) when given. Open while the licence is read-only.
   */
  markReceived(
    clockId: string,
    receivedOn: string,
    letterId: string | null,
  ): Promise<ReceivedView> {
    return written(
      request(
        `/clocks/${id(clockId)}/received`,
        json("POST", { received_on: receivedOn, letter_id: letterId }),
      ),
      OVERVIEW_PREFIX,
    );
  },
  /** Starts a proposed follow-on clock; a null owner keeps the proposed one. */
  confirmClock(clockId: string, ownerUserId: string | null): Promise<ClockDetail> {
    return written(
      request(`/clocks/${id(clockId)}/confirm`, json("POST", { owner_user_id: ownerUserId })),
      OVERVIEW_PREFIX,
    );
  },
  withdrawClock(clockId: string, reason: string): Promise<ClockDetail> {
    return written(
      request(`/clocks/${id(clockId)}/withdraw`, json("POST", { reason })),
      OVERVIEW_PREFIX,
    );
  },
  reopenClock(clockId: string): Promise<ClockDetail> {
    return written(request(`/clocks/${id(clockId)}/reopen`, { method: "POST" }), OVERVIEW_PREFIX);
  },
  listDrafts(clockId: string): Promise<DraftView[]> {
    return request(`/clocks/${id(clockId)}/drafts`);
  },
  requestDraft(clockId: string, language: DraftLanguage): Promise<DraftView> {
    return request(`/clocks/${id(clockId)}/drafts`, json("POST", { language }));
  },
  editDraft(draftId: string, body: DraftEditIn): Promise<DraftView> {
    return request(`/drafts/${id(draftId)}`, json("PUT", body));
  },
  draftDocxPath(draftId: string): string {
    return `/drafts/${id(draftId)}.docx`;
  },
  /** Downloads a draft as a Word file (the API needs the token, so a plain link can't). */
  async downloadDraft(draft: DraftView): Promise<void> {
    const blob = await requestBlob(noticesApi.draftDocxPath(draft.id));
    saveBlob(blob, `draft-${draft.clause_ref}-v${draft.version}-${draft.language}.docx`);
  },
  dismissedCsvPath(contractId: string): string {
    return `/contracts/${id(contractId)}/events/dismissed.csv`;
  },
  /** Downloads the contract's dismissed events as a CSV file (the API needs the token). */
  async downloadDismissedCsv(contractId: string): Promise<void> {
    const blob = await requestBlob(noticesApi.dismissedCsvPath(contractId));
    saveBlob(blob, `dismissed-events-${contractId}.csv`);
  },
};

/** Hands a downloaded file to the browser under `filename`. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000); // revoking at once can cancel it
}

/**
 * The contract's current confirmed duties, as the backend reads letters and confirms events
 * against them: those of the version the backend names as current (`current_version`). An
 * older response without it falls back to the latest version with a confirmed duty.
 */
export function currentConfirmedDuties(view: RegisterView): DutyView[] {
  const confirmed = [...view.duties, ...view.previous_confirmed].filter(
    (d) => d.status === "confirmed",
  );
  const current = view.current_version ?? Math.max(...confirmed.map((d) => d.version));
  return confirmed.filter((d) => d.version === current);
}

// --- Periods: the same rule as the backend's calendar.Period ------------------------------

/** What is wrong with a period, or null when the backend will accept it. */
export function periodProblem(
  value: number | null,
  unit: PeriodUnit | null,
  calendar: MonthCalendar | null,
): "value" | "unit" | "calendar" | null {
  if (value === null || !Number.isInteger(value) || value < 1) return "value";
  if (unit === null || !PERIOD_UNITS.includes(unit)) return "unit";
  if (unit === "months" ? calendar === null : calendar !== null) return "calendar";
  return null;
}

// --- Roles (UI hints only: the API enforces them) -----------------------------------------

/** Keycloak realm roles from an access token's payload; [] for anything unreadable. */
export function rolesFromToken(token: string): string[] {
  try {
    const payload = token.split(".")[1];
    if (!payload) return [];
    const base64 = payload.replace(/-/g, "+").replace(/_/g, "/");
    const text = new TextDecoder().decode(
      Uint8Array.from(atob(base64.padEnd(Math.ceil(base64.length / 4) * 4, "=")), (c) =>
        c.charCodeAt(0),
      ),
    );
    const roles = (JSON.parse(text) as { realm_access?: { roles?: unknown } }).realm_access?.roles;
    return Array.isArray(roles) ? roles.filter((r): r is string => typeof r === "string") : [];
  } catch {
    return [];
  }
}

/** The signed-in user's roles; null until known. Never redirects to sign-in. */
export function useRoles(): string[] | null {
  const [roles, setRoles] = useState<string[] | null>(null);
  useEffect(() => {
    let cancelled = false;
    getAccessToken()
      .then((token) => !cancelled && setRoles(rolesFromToken(token)))
      .catch(() => !cancelled && setRoles([]));
    return () => {
      cancelled = true;
    };
  }, []);
  return roles;
}

/** Owner names by user id; empty when the user directory can't be read (names are extra). */
export function useOwnerNames(): Record<string, string> {
  const [names, setNames] = useState<Record<string, string>>({});
  useEffect(() => {
    let cancelled = false;
    noticesApi
      .listDirectoryUsers()
      .then((users) => {
        if (!cancelled) setNames(Object.fromEntries(users.map((u) => [u.user_id, u.name])));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);
  return names;
}

/** Confirm/reject duties, create projects and contracts, attach documents (backend CAN_DECIDE). */
export function canDecide(roles: string[] | null): boolean {
  return !!roles && (roles.includes("admin") || roles.includes("contracts_manager"));
}

/** Upload letters and log events by hand (backend CAN_UPLOAD). */
export function canUpload(roles: string[] | null): boolean {
  return canDecide(roles) || (!!roles && roles.includes("project_user"));
}

// --- Errors -------------------------------------------------------------------------------

/** Notices API codes with their own sentence under `register.errors`. */
export const NOTICE_ERROR_CODES = [
  "no_documents",
  "register_in_progress",
  "already_decided",
  "stale_version",
  "invalid_period",
] as const;
const NOTICE_CODES: readonly string[] = NOTICE_ERROR_CODES;

/** Like useErrorNotice, with the notices API's own codes localised too. */
export function useNoticeError(): (error: unknown) => ErrorNotice {
  const toNotice = useErrorNotice();
  const t = useTranslations("register.errors");
  const latest = useRef(t);
  latest.current = t;
  return useCallback(
    (error) =>
      error instanceof ApiError && error.code && NOTICE_CODES.includes(error.code)
        ? { text: latest.current(error.code), signInAgain: false }
        : toNotice(error),
    [toNotice],
  );
}

/** Letter upload codes with their own sentence under `letters.errors`. */
export const LETTER_ERROR_CODES = [
  "register_not_confirmed",
  "duplicate",
  "too_large",
  "blank_title",
] as const;
/** Event and clock codes with their own sentence under `events.errors`. */
export const EVENT_ERROR_CODES = [
  "already_decided",
  "invalid_duty",
  "duty_required",
  "stale_duty",
  "start_date_required",
  "owner_required",
  "unknown_owner",
  "directory_unavailable",
  "date_out_of_range",
  "not_their_duty",
  "clock_required",
  "invalid_clock",
  // Also refused when recording their notice on a clock (clock errors fall back to these).
  "received_in_future",
  "received_on_required",
  "invalid_letter",
] as const;
const LETTER_CODES: readonly string[] = LETTER_ERROR_CODES;
const EVENT_CODES: readonly string[] = EVENT_ERROR_CODES;

/** Like useNoticeError, with the letter and event codes localised first. */
export function useEventError(): (error: unknown) => ErrorNotice {
  const toNotice = useNoticeError();
  const tLetters = useTranslations("letters.errors");
  const tEvents = useTranslations("events.errors");
  const latest = useRef({ tLetters, tEvents });
  latest.current = { tLetters, tEvents };
  return useCallback(
    (error) => {
      if (error instanceof ApiError) {
        // A proxy may refuse an oversize upload with a bare 413.
        const code = error.code ?? (error.status === 413 ? "too_large" : undefined);
        if (code && LETTER_CODES.includes(code)) {
          return { text: latest.current.tLetters(code), signInAgain: false };
        }
        if (code && EVENT_CODES.includes(code)) {
          return { text: latest.current.tEvents(code), signInAgain: false };
        }
      }
      return toNotice(error);
    },
    [toNotice],
  );
}

/** Clock action codes with their own sentence under `clock.errors`. */
export const CLOCK_ERROR_CODES = [
  "invalid_state",
  "reason_required",
  "sent_in_future",
  "invalid_document",
  "not_found",
  "clock_not_running",
  "duplicate_elsewhere",
  "not_our_notice",
  "not_their_notice",
] as const;
/** Draft action codes with their own sentence under `draft.errors`. */
export const DRAFT_ERROR_CODES = [
  "invalid_state",
  "invalid_language",
  "draft_in_progress",
  "invalid_addressee",
  "invalid_subject",
  "invalid_body",
  "not_found",
  "not_our_notice",
] as const;
/**
 * Every code a failed draft can carry, with its own sentence under `draft.failed` (no_source has
 * its own): drafting.py (no_source, invalid_output, document_unreadable, storage_unavailable,
 * timeout, ai_unavailable, refused), the AI gateway (ai_unavailable, document_too_large,
 * answer_cut_off, and no_ai_key, ai_off, spend_cap_reached when the company may not use the AI), the
 * AI router (provider_off, provider_not_passed, scanned_needs_claude), quote-and-verify
 * (answer_not_verified) and worker/ai_jobs.py (interrupted, internal_error). Any other code gets
 * the generic sentence.
 */
export const DRAFT_FAILURE_CODES = [
  "no_source",
  "invalid_output",
  "ai_unavailable",
  "no_ai_key",
  "ai_off",
  "spend_cap_reached",
  "storage_unavailable",
  "document_too_large",
  "document_unreadable",
  "answer_cut_off",
  "refused",
  "timeout",
  "interrupted",
  "internal_error",
  "answer_not_verified",
  "scanned_needs_claude",
  "provider_not_passed",
  "provider_off",
] as const;

function useCodedError(
  section: "clock.errors" | "draft.errors",
  codes: readonly string[],
): (error: unknown) => ErrorNotice {
  const toNotice = useEventError();
  const t = useTranslations(section);
  const latest = useRef(t);
  latest.current = t;
  return useCallback(
    (error) =>
      error instanceof ApiError && error.code && codes.includes(error.code)
        ? { text: latest.current(error.code), signInAgain: false }
        : toNotice(error),
    [toNotice, codes],
  );
}

/** Like useEventError, with the clock action codes localised first. */
export function useClockError(): (error: unknown) => ErrorNotice {
  return useCodedError("clock.errors", CLOCK_ERROR_CODES);
}

/** Like useEventError, with the draft action codes localised first. */
export function useDraftError(): (error: unknown) => ErrorNotice {
  return useCodedError("draft.errors", DRAFT_ERROR_CODES);
}

/** Why a letter's reading failed, with its own sentence under `letters.failed`. */
export const LETTER_FAILURE_CODES = [
  "ai_unavailable",
  "no_ai_key",
  "ai_off",
  "spend_cap_reached",
  "storage_unavailable",
  "document_too_large",
  "answer_cut_off",
  "refused",
  "timeout",
  "interrupted",
  "register_not_confirmed",
  "answer_not_verified",
  "scanned_needs_claude",
  "provider_not_passed",
  "provider_off",
] as const;
