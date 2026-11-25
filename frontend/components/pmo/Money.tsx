"use client";

import { useLocale } from "next-intl";

/**
 * An amount from a decimal string (the API never sends floats) in its currency. Digits stay
 * Latin in Arabic too, as on every other screen.
 */
export function Money({
  amount,
  currency,
}: {
  amount: string | null | undefined;
  currency: string | null | undefined;
}) {
  const locale = useLocale();
  if (amount === null || amount === undefined) return null;
  const value = Number(amount);
  if (!currency || !/^[A-Z]{3}$/.test(currency) || !Number.isFinite(value)) {
    return <span dir="ltr">{currency ? `${amount} ${currency}` : amount}</span>;
  }
  const text = new Intl.NumberFormat(`${locale}-u-nu-latn`, {
    style: "currency",
    currency,
  }).format(value);
  return <span className="tabular-nums">{text}</span>;
}
