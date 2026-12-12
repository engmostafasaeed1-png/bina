import { request } from "@/lib/api";

/**
 * The AI status summary of a project (backend `app/overview/status/api.py`): queue one, list
 * them, open one. Timestamps are ISO strings. A summary's Arabic is written in the style asked
 * for when it was queued.
 */

export type Headline = "on_track" | "at_risk" | "late" | "not_available";
export type SummaryStatus = "queued" | "running" | "done" | "failed" | "skipped";
export type SectionKey = "headline" | "schedule_cost" | "contract" | "changes";
/** How the Arabic is written: Modern Standard Arabic (the default), Saudi or Egyptian. */
export type ArabicStyle = "msa" | "saudi" | "egyptian";
export const ARABIC_STYLES: readonly ArabicStyle[] = ["msa", "saudi", "egyptian"];
/** The `lang` of Arabic text in each style. */
export const ARABIC_LANG: Record<ArabicStyle, string> = {
  msa: "ar",
  saudi: "ar-SA",
  egyptian: "ar-EG",
};

export type SummaryItem = {
  id: string;
  status: SummaryStatus;
  error_code: string | null;
  created_at: string;
  finished_at: string | null;
  headline: Headline | null;
  needs_review: boolean;
  arabic_style: ArabicStyle;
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
  request: (projectId: string, arabicStyle: ArabicStyle = "msa") =>
    request<SummaryItem>(base(projectId), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ arabic_style: arabicStyle }),
    }),
};
