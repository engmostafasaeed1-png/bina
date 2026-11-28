"use client";

import { useLocale } from "next-intl";

// One formatter per locale and currency: building one is slow, and a cost page shows hundreds.
const formatters = new Map<string, Intl.NumberFormat>();

function formatter(locale: string, currency: string): Intl.NumberFormat {
  const key = `${locale}|${currency}`;
  let found = formatters.get(key);
  if (!found) {
    found = new Intl.NumberFormat(`${locale}-u-nu-latn`, { style: "currency", currency });
    formatters.set(key, found);
  }
  return found;
}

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
  const text = formatter(locale, currency).format(value);
  return <span className="tabular-nums">{text}</span>;
}
