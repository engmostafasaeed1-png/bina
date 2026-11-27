"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";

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
  return (
    <section data-testid="bulk-bar" aria-label={t("label")}>
      <Card className="space-y-3 p-3 text-sm">
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-medium">{t("selected", { count })}</span>
          {(canConfirm || relink) && (
            <Button kind="brass" disabled={busy} onClick={onConfirm}>
              {busy ? t("saving") : relink ? t("relink") : t("confirm")}
            </Button>
          )}
          {!rejecting && !relink && (
            <Button kind="ghost" disabled={busy} onClick={() => setRejecting(true)}>
              {t("reject")}
            </Button>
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
            <Field
              as="textarea"
              label={t("reason")}
              hint={t("reasonHint")}
              dir="auto"
              rows={2}
              required
              maxLength={MAX_REASON}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
            <div className="flex gap-3">
              <Button kind="dark" type="submit" disabled={busy || !trimmed}>
                {busy ? t("saving") : t("rejectSend")}
              </Button>
              <Button
                kind="ghost"
                onClick={() => {
                  setRejecting(false);
                  setReason("");
                }}
              >
                {t("cancel")}
              </Button>
            </div>
          </form>
        )}
      </Card>
    </section>
  );
}
