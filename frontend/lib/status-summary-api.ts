import { request } from "@/lib/api";

/**
 * The AI status summary of a project (backend `app/overview/status/api.py`): queue one, list
 * them, open one. Timestamps are ISO strings.
 */

export type Headline = "on_track" | "at_risk" | "late" | "not_available";
export type SummaryStatus = "queued" | "running" | "done" | "failed" | "skipped";
export type SectionKey = "headline" | "schedule_cost" | "contract" | "changes";

export type SummaryItem = {
  id: string;
  status: SummaryStatus;
  error_code: string | null;
  created_at: string;
  finished_at: string | null;
  headline: Headline | null;
  needs_review: boolean;
};

/** One section in both languages; `available` is false for "Not available." text. */
export type SectionText = { en: string; ar: string; available: boolean };

export type SummaryDetail = SummaryItem & {
  /** Null when the caller does not see cost (`withheld`) or the summary was not written. */
  sections: Record<SectionKey, SectionText> | null;
  decisions: { figure: string; en: string; ar: string }[];
  freshness: { source: string; as_of: string | null }[];
  /** Numbers in the text that no overview figure backs: the summary needs review. */
  unmatched: string[];
  withheld: boolean;
};

const base = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/status-summaries`;

export const statusSummaryApi = {
  list: (projectId: string) => request<SummaryItem[]>(base(projectId)),
  get: (projectId: string, id: string) =>
    request<SummaryDetail>(`${base(projectId)}/${encodeURIComponent(id)}`),
  request: (projectId: string) => request<SummaryItem>(base(projectId), { method: "POST" }),
};
