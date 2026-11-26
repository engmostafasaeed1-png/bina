"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { field, primary } from "./ui";

/** The backend's limit on a reject reason (`links_api.MAX_REASON`). */
export const MAX_REASON = 500;

/**
 * What to do with the selected links: Confirm (proposed links only), and Reject, which asks why
 * first; the reason is required and is kept with every rejected link. Rejected links offer only
 * Link again, which confirms them once more.
 */
export function LinkBulkBar({
  count,
  canConfirm,
  relink = false,
  busy,
  onConfirm,
  onReject,
}: {
  count: number;
  canConfirm: boolean;
  /** The selection is of rejected links: Link again, and no Reject. */
  relink?: boolean;
  busy: boolean;
  onConfirm: () => void;
  onReject: (reason: string) => void;
}) {
  const t = useTranslations("pmo.links.bulk");
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const trimmed = reason.trim();
  const secondary =
    "rounded-sm border border-line px-3 py-1.5 text-sm focus-visible:outline-2 focus-visible:outline-steel disabled:opacity-50";
  return (
    <section
      data-testid="bulk-bar"
      aria-label={t("label")}
      className="space-y-2 rounded-sm border border-line bg-surface p-3 text-sm"
    >
      <div className="flex flex-wrap items-center gap-3">
        <span className="font-medium">{t("selected", { count })}</span>
        {(canConfirm || relink) && (
          <button type="button" className={primary} disabled={busy} onClick={onConfirm}>
            {busy ? t("saving") : relink ? t("relink") : t("confirm")}
          </button>
        )}
        {!rejecting && !relink && (
          <button
            type="button"
            className={secondary}
            disabled={busy}
            onClick={() => setRejecting(true)}
          >
            {t("reject")}
          </button>
        )}
      </div>
      {rejecting && (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (trimmed) onReject(trimmed);
          }}
        >
          <label className="flex flex-col gap-1">
            {t("reason")}
            <textarea
              className={field}
              dir="auto"
              rows={2}
              required
              maxLength={MAX_REASON}
              aria-describedby="pmo-reject-hint"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </label>
          <p id="pmo-reject-hint" className="text-xs text-muted">
            {t("reasonHint")}
          </p>
          <div className="flex gap-3">
            <button type="submit" className={primary} disabled={busy || !trimmed}>
              {busy ? t("saving") : t("rejectSend")}
            </button>
            <button
              type="button"
              className={secondary}
              onClick={() => {
                setRejecting(false);
                setReason("");
              }}
            >
              {t("cancel")}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
