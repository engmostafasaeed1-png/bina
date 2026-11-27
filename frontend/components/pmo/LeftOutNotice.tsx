"use client";

import { useTranslations } from "next-intl";

/** Counts of `"<kind>.<flag>"` added up by flag (counts of lines, never amounts). */
export function countByFlag(leftOut: Record<string, number>): Record<string, number> {
  const byFlag: Record<string, number> = {};
  for (const [key, n] of Object.entries(leftOut)) {
    const flag = key.slice(key.indexOf(".") + 1);
    byFlag[flag] = (byFlag[flag] ?? 0) + n;
  }
  return byFlag;
}

/**
 * Says how many current lines the totals leave out, and why: no amount in the project currency,
 * or another currency. Each sentence shows only when its count is above 0.
 */
export function LeftOutNotice({ leftOut }: { leftOut: Record<string, number> }) {
  const t = useTranslations("pmo.cost.leftOut");
  const byFlag = countByFlag(leftOut);
  const noAmount = byFlag.no_project_amount ?? 0;
  const currency = byFlag.currency_mismatch ?? 0;
  if (noAmount <= 0 && currency <= 0) return null;
  return (
    <div className="space-y-1 rounded-[var(--radius-ctl)] border border-s-4 border-line border-s-lapis bg-tint-lapis p-3 text-sm text-on-lapis">
      {noAmount > 0 && <p data-testid="left-out-no-amount">{t("noAmount", { count: noAmount })}</p>}
      {currency > 0 && <p data-testid="left-out-currency">{t("currency", { count: currency })}</p>}
    </div>
  );
}
