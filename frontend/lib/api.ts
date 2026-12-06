import { getAccessToken, signIn } from "@/lib/auth";

export type DocumentKind = "contract" | "tender" | "correspondence" | "other";

export type DocumentSummary = {
  id: string;
  title: string;
  kind: string;
  page_count: number;
  has_text_layer: boolean;
};

export type DocumentView = DocumentSummary & { size_bytes: number; uploaded_at: string };

export type Citation = {
  document_id: string;
  document_title: string;
  start_page: number;
  /** Inclusive. */
  end_page: number;
  cited_text: string;
};

export type AnswerPart = { text: string; citations: Citation[] };

/** Why a question ended in status "error"; the UI says it in the user's language. */
export const QUESTION_ERROR_CODES = [
  "ai_unavailable",
  "no_ai_key",
  "ai_off",
  "spend_cap_reached",
  "storage_unavailable",
  "document_too_large",
  "answer_cut_off",
  // Plan 08: a quote not found in the page text, a scanned PDF only Claude can read, and the
  // company's AI service for the job switched off or not cleared for it.
  "answer_not_verified",
  "scanned_needs_claude",
  "provider_not_passed",
  "provider_off",
] as const;

/**
 * How an AI result's citations were checked: by the provider's own document citations
 * ("native") or by finding each quoted passage in the page text ("quotes").
 */
export type AiVerification = "native" | "quotes";

export type QuestionView = {
  id: string;
  status: "answered" | "no_source" | "refused" | "error";
  parts: AnswerPart[];
  /** English fallback sentence from the backend. */
  message: string | null;
  /** Set for status "error" (see QUESTION_ERROR_CODES); absent on older answers. */
  code?: string | null;
  /** The display name of the provider that answered; only on an answer, else null. */
  ai_provider: string | null;
  /** How the answer's citations were checked; only on an answer, else null. */
  ai_verification: AiVerification | null;
};

/** API error codes the UI has its own (localised) sentence for. */
export const API_ERROR_CODES = [
  "not_pdf",
  "too_large",
  "too_many_pages",
  "duplicate",
  "no_company",
  "sign_in_unavailable",
  "forbidden",
  "module_not_licensed",
  "no_seat",
  "licence_expired_read_only",
] as const;

/**
 * A non-2xx API response. `detail` is the backend's English sentence: the UI shows a localised
 * sentence for a known `code` and falls back to `detail` only when it has none. `detail` is
 * null when the body has no string detail (for example FastAPI validation errors).
 */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: string | null,
    readonly code?: string,
    readonly existingId?: string,
    /** The status of the record that already exists (a PMO link: `existing_status`). */
    readonly existingStatus?: string,
    /** The error body as the API sent it (a CSV refusal lists its bad `rows` in it). */
    readonly body?: Record<string, unknown>,
  ) {
    super(detail ?? `Request failed with status ${status}`);
    this.name = "ApiError";
  }
}

/** The session ended; sign-in has been restarted automatically. */
export const SESSION_EXPIRED = "session_expired";
/** The session ended again right after signing in: the user restarts sign-in by hand. */
export const SIGN_IN_AGAIN = "sign_in_again";

// Set when sign-in is started; cleared by the next successful API call. A 401 while it is
// fresh means signing in did not help (for example a token the API rejects), so redirecting
// again would loop: the UI offers a "Sign in again" button instead.
const SIGN_IN_MARKER = "bina.signInStartedAt";
const SIGN_IN_LOOP_WINDOW_MS = 2 * 60 * 1000;

let signingIn = false;

/** Test hook: lets a new sign-in start after a previous one in the same page. */
export function resetSignInGuard(): void {
  signingIn = false;
}

function storage(): Storage | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

function justSignedIn(): boolean {
  const startedAt = Number(storage()?.getItem(SIGN_IN_MARKER));
  return (
    Number.isFinite(startedAt) && startedAt > 0 && Date.now() - startedAt < SIGN_IN_LOOP_WINDOW_MS
  );
}

/** Starts sign-in (once), returning to the current page in the current locale. */
export function signInAgain(): void {
  if (signingIn) return;
  signingIn = true;
  storage()?.setItem(SIGN_IN_MARKER, String(Date.now()));
  const [, locale = "en", ...rest] = window.location.pathname.split("/");
  signIn({ locale, returnTo: "/" + rest.join("/") }).catch(() => {
    signingIn = false;
  });
}

/** The error for a missing or rejected session: redirects to sign-in unless that would loop. */
function sessionError(): ApiError {
  if (!signingIn && justSignedIn()) return new ApiError(401, null, SIGN_IN_AGAIN);
  signInAgain(); // the only automatic sign-in start, keeping locale and page
  return new ApiError(401, null, SESSION_EXPIRED); // never show the backend text
}

/** Codes for auth failures that are not a session problem (see backend app/auth.py). */
const STATUS_CODES: Record<number, string> = { 403: "no_company", 503: "sign_in_unavailable" };

/** Calls the API with the session token; a non-2xx response throws an `ApiError`. */
export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await send(path, init);
  if (res.status === 204) return undefined as T; // no body (for example a detach)
  return (await res.json()) as T;
}

/** Like `request`, for a file response (for example a CSV export). */
export async function requestBlob(path: string, init: RequestInit = {}): Promise<Blob> {
  return (await send(path, init)).blob();
}

/** Like `request`, for a streamed response (for example server-sent events): the caller reads
 * the body. A non-2xx response throws an `ApiError`, as for `request`. */
export function requestResponse(path: string, init: RequestInit = {}): Promise<Response> {
  return send(path, init);
}

async function send(path: string, init: RequestInit): Promise<Response> {
  const headers = new Headers(init.headers);
  let token: string;
  try {
    token = await getAccessToken(); // rejects when there is no valid session
  } catch {
    throw sessionError();
  }
  headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(`/api${path}`, { ...init, headers });
  if (res.status === 401) throw sessionError();
  if (!res.ok) {
    const body: unknown = await res.json().catch(() => null);
    const b = (body ?? {}) as {
      detail?: unknown;
      code?: unknown;
      id?: unknown;
      existing_import_id?: unknown;
      existing_link_id?: unknown;
      existing_status?: unknown;
    };
    // The record that already exists: `id` (documents), `existing_import_id` (a PMO import),
    // `existing_link_id` (a PMO link, with its `existing_status`).
    const existing = typeof b.id === "string" ? b.id : (b.existing_import_id ?? b.existing_link_id);
    throw new ApiError(
      res.status,
      typeof b.detail === "string" ? b.detail : null,
      typeof b.code === "string" ? b.code : STATUS_CODES[res.status],
      typeof existing === "string" ? existing : undefined,
      typeof b.existing_status === "string" ? b.existing_status : undefined,
      body && typeof body === "object" ? (body as Record<string, unknown>) : undefined,
    );
  }
  storage()?.removeItem(SIGN_IN_MARKER); // signed in and accepted: no loop
  return res;
}

export const api = {
  uploadDocument(file: File, title: string, kind: DocumentKind): Promise<DocumentSummary> {
    const form = new FormData();
    form.set("file", file);
    form.set("title", title);
    form.set("kind", kind);
    return request("/documents", { method: "POST", body: form });
  },
  listDocuments(): Promise<DocumentView[]> {
    return request("/documents");
  },
  getDocument(id: string): Promise<DocumentView> {
    return request(`/documents/${encodeURIComponent(id)}`);
  },
  ask(id: string, question: string): Promise<QuestionView> {
    return request(`/documents/${encodeURIComponent(id)}/questions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
  },
};

export type ErrorMessages = {
  generic: string;
  sessionExpired: string;
  /** The localised sentence for an API error code, if there is one. */
  byCode: (code: string) => string | undefined;
};

/** The sentence to show for a failed call: localised by code, else the backend sentence. */
export function errorText(error: unknown, messages: ErrorMessages): string {
  if (error instanceof ApiError) {
    if (error.code === SESSION_EXPIRED || error.code === SIGN_IN_AGAIN) {
      return messages.sessionExpired;
    }
    const localised = error.code ? messages.byCode(error.code) : undefined;
    if (localised) return localised;
    if (error.detail) return error.detail;
  }
  return messages.generic;
}

/** True when the user must restart sign-in by hand (an automatic redirect would loop). */
export function needsManualSignIn(error: unknown): boolean {
  return error instanceof ApiError && error.code === SIGN_IN_AGAIN;
}
