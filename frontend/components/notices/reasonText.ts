"use client";

import { useTranslations } from "next-intl";

import type { ReasonCode } from "@/lib/notices-api";

// The reason codes this UI can say (backend notices/reasons.py), under `clock.reasons`.
const KNOWN = new Set([
  "event_date",
  "entered_when_confirming",
  "follow_on",
  "received_follow_on",
  "no_start",
  "watching",
  "started_after_step",
  "start_changed",
  "notice_sent",
  "withdrawn",
  "not_running",
  "maybe_delivered",
  "resent",
  "owner_missing",
  "owner_no_email",
  "no_recipients",
  "directory_unavailable",
  "send_failed",
  "worker_error",
  "will_retry",
  "gave_up",
  "interrupted_last_attempt",
  "may_not_have_been_sent",
]);

/**
 * Says a reason in the user's language from its codes. A reason without codes (a person's own
 * words), or with a code this UI does not know, is shown as the backend wrote it.
 */
export function useReasonText(): (
  text: string | null,
  codes: ReasonCode[] | null | undefined,
) => string | null {
  const t = useTranslations("clock.reasons");
  return (text, codes) => {
    if (!codes || codes.length === 0 || codes.some((c) => !KNOWN.has(c.code))) return text;
    return codes
      .map((c) => {
        const said =
          c.code === "gave_up"
            ? t("gave_up", { count: c.count ?? 0 })
            : c.code === "follow_on" || c.code === "received_follow_on"
              ? t(c.code, { clause: c.clause_ref ?? "" })
              : t(c.code);
        return c.attempt ? t("attempt", { text: said, number: c.attempt }) : said;
      })
      .join(t("separator"));
  };
}
