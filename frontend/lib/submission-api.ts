/**
 * The public sealed-submission route (backend/app/tenders/submission.py): no sign-in, the
 * secret token is the only key. It goes in the X-Submission-Token header, never in the API
 * path, so no access log or proxy log holds it. Never sends the session token or cookies.
 */

export type EnvelopeKind = "technical" | "commercial";

export type Receipt = {
  id: string;
  envelope: EnvelopeKind;
  filename: string;
  size_bytes: number;
  /** The SHA-256 of the file as the server received it (hex). */
  sha256: string;
  /** The server's time the file was received. */
  received_at: string;
};

export type UploadReceipt = Receipt & { server_time: string };

/** All the page gets: the tender's title and deadline, and the bidder's own receipts. */
export type SubmissionPage = {
  title: string;
  deadline: string | null;
  server_time: string;
  open: boolean;
  receipts: Receipt[];
};

/** Codes of the public route, each with its own sentence under `submission.errors`. */
export const SUBMISSION_ERROR_CODES = [
  "not_found",
  "rate_limited",
  "length_required",
  "too_large",
  "wrong_file_type",
  "too_many_files",
  "submission_closed",
] as const;
export type SubmissionErrorCode = (typeof SUBMISSION_ERROR_CODES)[number] | "generic";

export class SubmissionError extends Error {
  constructor(
    readonly status: number,
    readonly code: SubmissionErrorCode,
  ) {
    super(code);
    this.name = "SubmissionError";
  }
}

const KNOWN: readonly string[] = SUBMISSION_ERROR_CODES;
// A proxy may answer with a bare status and no body.
const BY_STATUS: Record<number, SubmissionErrorCode> = {
  404: "not_found",
  410: "submission_closed",
  413: "too_large",
  429: "rate_limited",
};

// What `secrets.token_urlsafe` makes. Anything else cannot be a link (and might not even be a
// valid header value), so it is the same "not valid" as an unknown token, without a request.
const TOKEN_SHAPE = /^[A-Za-z0-9_-]{1,256}$/;

async function send<T>(token: string, init: RequestInit = {}): Promise<T> {
  if (!TOKEN_SHAPE.test(token)) throw new SubmissionError(404, "not_found");
  let res: Response;
  try {
    res = await fetch("/api/submit", {
      ...init,
      headers: { "X-Submission-Token": token },
      cache: "no-store",
      credentials: "omit",
      referrerPolicy: "no-referrer",
    });
  } catch {
    throw new SubmissionError(0, "generic");
  }
  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as { code?: unknown } | null;
    const code =
      typeof body?.code === "string" && KNOWN.includes(body.code)
        ? (body.code as SubmissionErrorCode)
        : (BY_STATUS[res.status] ?? "generic");
    throw new SubmissionError(res.status, code);
  }
  return (await res.json()) as T;
}

export const submissionApi = {
  page(token: string): Promise<SubmissionPage> {
    return send(token);
  },
  upload(token: string, envelope: EnvelopeKind, file: File): Promise<UploadReceipt> {
    const form = new FormData();
    form.set("envelope", envelope);
    form.set("file", file);
    return send(token, { method: "POST", body: form });
  },
};
