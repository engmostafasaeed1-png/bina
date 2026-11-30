"use client";

import { useLocale, useTranslations } from "next-intl";
import { useMemo } from "react";

import { Card } from "@/components/ui/Card";
import { Pill } from "@/components/ui/Pill";
import { canDecide, useRoles } from "@/lib/notices-api";
import type { Tone } from "@/lib/status";
import type { Severity, TenderStatus } from "@/lib/tenders-api";

export const STATUS_TONE: Record<TenderStatus, Tone> = {
  draft: "grey",
  issued: "lapis",
  evaluating: "amber",
  awarded: "green",
  cancelled: "red",
};

const SEVERITY_TONE: Record<Severity, Tone> = { high: "red", medium: "amber", low: "grey" };

export function StatusPill({ status }: { status: TenderStatus }) {
  const t = useTranslations("tenders.status");
  return <Pill tone={STATUS_TONE[status] ?? "grey"}>{t(status)}</Pill>;
}

export function SeverityPill({ severity }: { severity: Severity }) {
  const t = useTranslations("tenders.severity");
  return <Pill tone={SEVERITY_TONE[severity] ?? "grey"}>{t(severity)}</Pill>;
}

/** Whole numbers and decimal strings in Latin digits, as on every other screen. */
export function useNumber(): (value: number | string | null | undefined) => string {
  const locale = useLocale();
  return useMemo(() => {
    const format = new Intl.NumberFormat(`${locale}-u-nu-latn`, { maximumFractionDigits: 4 });
    return (value) => {
      if (value === null || value === undefined || value === "") return "";
      const n = Number(value);
      return Number.isFinite(n) ? format.format(n) : String(value);
    };
  }, [locale]);
}

/**
 * Whether this user may change tenders (import, attach, run checks): the contracts manager or
 * an admin, as the API's `CAN_DECIDE`. A hint only: the API enforces it. False until known.
 */
export function useCanEditTenders(): boolean {
  return canDecide(useRoles());
}

/** A tab of the tender page that the next step builds (Levelling, Findings, Recommendation). */
export function NextStepTab() {
  const t = useTranslations("tenders.next");
  return (
    <Card className="space-y-1 p-5" data-testid="tender-next-step">
      <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
      <p className="text-muted">{t("body")}</p>
    </Card>
  );
}
