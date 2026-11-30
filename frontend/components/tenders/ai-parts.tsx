"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import { tendersApi, type RunView } from "@/lib/tenders-api";

/** "0.4012" → "0.40"; null when there is no price (the estimate is then hidden). */
export function estimateUsd(usd: string | null | undefined): string | null {
  if (usd == null) return null;
  const n = Number(usd);
  return Number.isFinite(n) ? n.toFixed(2) : null;
}

/** A tender is decided once awarded or cancelled: it takes no new AI run (the assistant aside). */
export const isDecided = (status: string) => status === "awarded" || status === "cancelled";

/**
 * The estimated cost of each AI button of a tender (`GET /tenders/{id}/ai-estimate`), as
 * "0.40" by kind; the bid kinds only with `bidId`. Empty until read, and when it can't be read
 * (no estimate is then shown).
 */
export function useAiEstimate(
  tenderId: string | null,
  bidId?: string,
): Record<string, string | null> {
  const [usd, setUsd] = useState<Record<string, string | null>>({});
  useEffect(() => {
    if (!tenderId) return;
    let cancelled = false;
    tendersApi
      .getAiEstimate(tenderId, bidId)
      .then((e) => {
        if (cancelled || !e?.kinds) return;
        setUsd(
          Object.fromEntries(Object.entries(e.kinds).map(([k, v]) => [k, estimateUsd(v?.usd)])),
        );
      })
      .catch(() => {}); // no estimate: the button shows none
    return () => {
      cancelled = true;
    };
  }, [tenderId, bidId]);
  return usd;
}

/** "≈ $0.40" beside an AI button; nothing without a price. */
export function Estimate({ usd }: { usd: string | null | undefined }) {
  const t = useTranslations("tenders.deep");
  if (usd == null) return null;
  return (
    <span
      className="text-sm text-muted tabular-nums"
      data-testid="estimate"
      title={t("estimateHint")}
    >
      {t("estimate", { usd })}
    </span>
  );
}

/** "N findings dropped by the checking pass", on a finished run that dropped any. */
export function Unverified({ run }: { run: RunView | null }) {
  const t = useTranslations("tenders.deep");
  if (!run || run.status !== "done" || !(run.unverified_count > 0)) return null;
  return (
    <span className="block text-sm text-muted" data-testid="unverified">
      {t("unverified", { n: run.unverified_count })}
    </span>
  );
}
