"use client";

import { useLocale, useTranslations } from "next-intl";
import { useMemo } from "react";

import { DualDate } from "@/components/pmo/DualDate";
import { Pill } from "@/components/ui/Pill";
import { canDecide, useRoles } from "@/lib/notices-api";
import type { Tone } from "@/lib/status";
import type {
  ImportWarning,
  LibrarySource,
  RankingCheck,
  Severity,
  TenderStatus,
} from "@/lib/tenders-api";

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

/**
 * An import's warnings, each from its code in the reader's language (with its row); a code the
 * screens don't know yet shows the backend's English sentence.
 */
export function ImportWarnings({
  warnings,
  heading,
}: {
  warnings: ImportWarning[];
  heading: string;
}) {
  const t = useTranslations("tenders.importWarnings");
  const number = useNumber();
  if (warnings.length === 0) return null;
  return (
    <div className="space-y-1" data-testid="import-warnings">
      <h3 className="text-sm font-semibold">{heading}</h3>
      <ul className="list-disc space-y-1 ps-5 text-sm text-muted">
        {warnings.map((w, i) => (
          <li key={i} dir="auto">
            {t.has(w.code)
              ? t(w.code as "quantity_not_number", { row: number(w.row ?? null) })
              : w.text}
          </li>
        ))}
      </ul>
    </div>
  );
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
 * A ranking check (`rules.rerank_at_median`) in words: "Ranking would change: <bidder> moves
 * from #2 to #1 if priced at median section rates" or "Ranking holds: ...", and its two totals.
 * Every figure is the API's.
 */
export function useRankingCheckText(): (
  check: RankingCheck,
  name: string,
  currency: string,
) => { line: string; totals: string } {
  const t = useTranslations("tenders.rankingCheck");
  const number = useNumber();
  return (check, name, currency) => {
    const rank = (n: number | null) => (n === null ? "—" : number(n));
    const money = (amount: string) => `${number(amount)} ${currency}`;
    return {
      line: check.changed
        ? t("changed", { name, from: rank(check.rank_now), to: rank(check.rank_at_median) })
        : t("holds", { name, rank: rank(check.rank_now) }),
      totals: t("totals", { now: money(check.total_now), atMedian: money(check.total_at_median) }),
    };
  };
}

/**
 * Whether this user may change tenders (import, attach, run checks): the contracts manager or
 * an admin, as the API's `CAN_DECIDE`. A hint only: the API enforces it. False until known.
 */
export function useCanEditTenders(): boolean {
  return canDecide(useRoles());
}

export const SOURCE_TONE: Record<LibrarySource, Tone> = {
  history: "green",
  market: "lapis",
  ai_estimate: "amber",
};

/**
 * Where a benchmark rate comes from: "History", "Market", or for an AI estimate always the
 * fixed words "AI estimate — not a market price" (never the entry's own reference). `pill`
 * shows the words as a coloured pill (the rate library's source column), without the date.
 */
export function BenchmarkSource({
  source,
  asOf = null,
  pill = false,
}: {
  source: LibrarySource;
  asOf?: string | null;
  pill?: boolean;
}) {
  const t = useTranslations("tenders.benchmark");
  if (pill) {
    return (
      <Pill tone={SOURCE_TONE[source] ?? "grey"} data-testid="benchmark-source">
        {t(source)}
      </Pill>
    );
  }
  return (
    <span className="text-xs text-muted" data-testid="benchmark-source">
      {t(source)}
      {asOf && source !== "ai_estimate" ? (
        <>
          {" · "}
          <DualDate value={asOf} />
        </>
      ) : null}
    </span>
  );
}
