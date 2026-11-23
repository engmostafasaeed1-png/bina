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

export type QuestionView = {
  id: string;
  status: "answered" | "no_source" | "refused" | "error";
  parts: AnswerPart[];
  message: string | null;
};

/**
 * A non-2xx API response. `detail` is the backend's user-facing sentence, shown verbatim;
 * it is null when the body has no string detail (for example FastAPI validation errors),
 * so the UI shows its own generic sentence.
 */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: string | null,
    readonly code?: string,
    readonly existingId?: string,
  ) {
    super(detail ?? `Request failed with status ${status}`);
    this.name = "ApiError";
  }
}

export const SESSION_EXPIRED = "session_expired";

let signingIn = false;

/** Test hook: lets a new sign-in start after a previous one in the same page. */
export function resetSignInGuard(): void {
  signingIn = false;
}

/** Starts sign-in again (once), returning to the current page in the current locale. */
function restartSignIn(): void {
  if (signingIn) return;
  signingIn = true;
  const [, locale = "en", ...rest] = window.location.pathname.split("/");
  signIn({ locale, returnTo: "/" + rest.join("/") }).catch(() => {
    signingIn = false;
  });
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  let token: string;
  try {
    token = await getAccessToken(); // starts sign-in itself when there is no valid session
  } catch {
    restartSignIn(); // getAccessToken's own redirect carries no state; this one keeps the page
    throw new ApiError(401, null, SESSION_EXPIRED);
  }
  headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(`/api${path}`, { ...init, headers });
  if (res.status === 401) {
    restartSignIn();
    throw new ApiError(401, null, SESSION_EXPIRED); // never show the backend text
  }
  if (!res.ok) {
    const body: unknown = await res.json().catch(() => null);
    const b = (body ?? {}) as { detail?: unknown; code?: unknown; id?: unknown };
    throw new ApiError(
      res.status,
      typeof b.detail === "string" ? b.detail : null,
      typeof b.code === "string" ? b.code : undefined,
      typeof b.id === "string" ? b.id : undefined,
    );
  }
  return (await res.json()) as T;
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

/** The sentence to show for a failed call: the backend sentence, else a localised one. */
export function errorText(
  error: unknown,
  messages: { generic: string; sessionExpired: string },
): string {
  if (error instanceof ApiError) {
    if (error.code === SESSION_EXPIRED) return messages.sessionExpired;
    if (error.detail) return error.detail;
  }
  return messages.generic;
}
