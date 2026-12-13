"use client";

import { useCallback, useEffect, useState } from "react";

/**
 * A screen's summary (the figures of its cards), loaded beside its list from `load`, again each
 * time `load` changes (keep it in a `useCallback` of what it reads), while `enabled`. `summary`
 * is null until the first figures are in; `failed` once a load failed, until one succeeds. With
 * `clearOnChange` a new load shows the cards loading again, never the previous filter's figures.
 * `reload` loads again now (as after an upload), enabled or not.
 */
export function useSummary<T>(
  load: () => Promise<T>,
  { enabled = true, clearOnChange = false }: { enabled?: boolean; clearOnChange?: boolean } = {},
) {
  const [summary, setSummary] = useState<T | null>(null);
  const [failed, setFailed] = useState(false);

  const fetchInto = useCallback(
    (isCancelled: () => boolean = () => false) =>
      load()
        .then((s) => {
          if (isCancelled()) return;
          setSummary(s);
          setFailed(false);
        })
        .catch(() => !isCancelled() && setFailed(true)),
    [load],
  );

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    if (clearOnChange) setSummary(null);
    void fetchInto(() => cancelled);
    return () => {
      cancelled = true;
    };
  }, [fetchInto, enabled, clearOnChange]);

  const reload = useCallback(() => void fetchInto(), [fetchInto]);

  return { summary, failed, reload };
}

/** A card's own filters are exactly the cards' filters set: none of another card's is. */
export function cardsMatch(
  cardKeys: readonly string[],
  filters: Partial<Record<string, string>>,
  own: Record<string, string>,
): boolean {
  return cardKeys.every((k) => (filters[k] ?? "") === (own[k] ?? ""));
}

/**
 * The address change of a card's click: every card's filter cleared, then (unless the card was
 * `pressed`, which a click lets go) the card's own set, so the list shows exactly its figure.
 */
export function cardChange(
  cardKeys: readonly string[],
  own: Record<string, string>,
  pressed: boolean,
): Record<string, string | null> {
  return { ...Object.fromEntries(cardKeys.map((k) => [k, null])), ...(pressed ? {} : own) };
}
