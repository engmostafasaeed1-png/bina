import { useTranslations } from "next-intl";
import { useCallback, useEffect, useRef, useState } from "react";

import { useErrorNotice, type ErrorNotice } from "@/components/documents/useErrorNotice";
import { api, ApiError, request, requestBlob, type Citation, type DocumentView } from "@/lib/api";
import { getAccessToken } from "@/lib/auth";

// --- Shapes of backend/app/projects/router.py and backend/app/notices/router.py ------------

export type ProjectView = { id: string; name: string; code: string; created_at: string };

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

export const PERIOD_UNITS = ["calendar_days", "working_days", "months"] as const;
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
};

export type ChecklistGap = {
  key: string;
  clause_ref: string;
  title: string;
  kind: string;
  typical_period: string | null;
  note: string | null;
  message: string;
};

export type RegisterView = {
  contract_id: string;
  /** The latest register version; null before the contract was ever read. */
  register: RegisterSummary | null;
  duties: DutyView[];
  previous_confirmed: DutyView[];
  unmatched_checklist: ChecklistGap[];
  checklist_available: boolean;
  checklist_message: string | null;
  checklists_verified: boolean;
};

export type ConfirmIn = {
  period_value: number;
  period_unit: PeriodUnit;
  month_calendar: MonthCalendar | null;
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

export type EventKind = "trigger" | "received_notice";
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
  created_at: string;
  events: EventView[];
};

export type ManualEventIn = { duty_id: string; what: string; event_date: string };

export type ConfirmEventIn = {
  owner_user_id: string;
  start_date: string | null;
  /** Needed when the event has no matched duty. */
  duty_id: string | null;
};

/** The clock a confirmed event started (the fields this UI shows). */
export type ClockView = {
  id: string;
  duty_id: string;
  clause_ref: string;
  title: string;
  status: "proposed" | "running" | "sent" | "withdrawn";
  start_date: string;
  due_date: string;
  owner_user_id: string;
  days_left: number;
  due_dual_en: string;
  due_dual_ar: string;
  /** The stored calculation in words, e.g. "event 3 Mar 2027 + 28 calendar days = …". */
  explanation_en: string;
  explanation_ar: string;
  /** The due date is a weekend day or holiday: shown as is, with a warning. */
  falls_on_non_working_day: boolean;
};

export type DirectoryUser = { user_id: string; name: string; email: string; roles: string[] };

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
  createProject(body: { name: string; code: string }): Promise<ProjectView> {
    return request("/projects", json("POST", body));
  },
  listContracts(projectId: string): Promise<ContractView[]> {
    return request(`/projects/${id(projectId)}/contracts`);
  },
  createContract(projectId: string, body: ContractIn): Promise<ContractView> {
    return request(`/projects/${id(projectId)}/contracts`, json("POST", body));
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
    return request(`/contracts/${id(contractId)}/register`, { method: "POST" });
  },
  confirmDuty(dutyId: string, body: ConfirmIn): Promise<DutyView> {
    return request(`/duties/${id(dutyId)}/confirm`, json("POST", body));
  },
  rejectDuty(dutyId: string, reason: string): Promise<DutyView> {
    return request(`/duties/${id(dutyId)}/reject`, json("POST", { reason }));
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
    return request(`/projects/${id(projectId)}/letters`, { method: "POST", body: form });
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
    return request(`/contracts/${id(contractId)}/events`, json("POST", body));
  },
  dismissEvent(eventId: string, reason: string): Promise<EventView> {
    return request(`/events/${id(eventId)}/dismiss`, json("POST", { reason }));
  },
  confirmEvent(eventId: string, body: ConfirmEventIn): Promise<ClockView> {
    return request(`/events/${id(eventId)}/confirm`, json("POST", body));
  },
  listDirectoryUsers(): Promise<DirectoryUser[]> {
    return request("/directory/users");
  },
  dismissedCsvPath(contractId: string): string {
    return `/contracts/${id(contractId)}/events/dismissed.csv`;
  },
  /** Downloads the contract's dismissed events as a CSV file (the API needs the token). */
  async downloadDismissedCsv(contractId: string): Promise<void> {
    const blob = await requestBlob(noticesApi.dismissedCsvPath(contractId));
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `dismissed-events-${contractId}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000); // revoking at once can cancel it
  },
};

/**
 * The contract's current confirmed duties, as the backend reads letters and confirms events
 * against them: those of the latest register version that has any confirmed duty.
 */
export function currentConfirmedDuties(view: RegisterView): DutyView[] {
  const confirmed = [...view.duties, ...view.previous_confirmed].filter(
    (d) => d.status === "confirmed",
  );
  const latest = Math.max(...confirmed.map((d) => d.version));
  return confirmed.filter((d) => d.version === latest);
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

/** Why a letter's reading failed, with its own sentence under `letters.failed`. */
export const LETTER_FAILURE_CODES = [
  "ai_unavailable",
  "storage_unavailable",
  "document_too_large",
  "answer_cut_off",
  "refused",
  "timeout",
  "interrupted",
  "register_not_confirmed",
] as const;

// --- The project shown in the top bar -----------------------------------------------------

const PROJECT_KEY = "bina.projectId";
export const PROJECT_EVENT = "bina:project";

/** Remembers the project being worked on, so the top-bar switcher can show it. */
export function rememberProject(projectId: string): void {
  try {
    window.localStorage.setItem(PROJECT_KEY, projectId);
  } catch {
    // storage blocked: the switcher just shows no current project
  }
  window.dispatchEvent(new CustomEvent(PROJECT_EVENT, { detail: projectId }));
}

export function rememberedProject(): string | null {
  try {
    return window.localStorage.getItem(PROJECT_KEY);
  } catch {
    return null;
  }
}
