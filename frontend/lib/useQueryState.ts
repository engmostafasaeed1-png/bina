"use client";

import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";

export type QueryValues<K extends string> = Partial<Record<K, string>>;

/** The given keys' non-empty values from a query (other keys are ignored). */
export function readQuery<K extends string>(
  params: URLSearchParams | null | undefined,
  keys: readonly K[],
): QueryValues<K> {
  const out: QueryValues<K> = {};
  for (const k of keys) {
    const v = params?.get(k);
    if (v) out[k] = v;
  }
  return out;
}

/**
 * `?a=1&b=2` from `base` (the current query) with `changes` applied; an empty, null or undefined
 * value removes its key, so default values never show in the address. "" when nothing is left.
 */
export function withQuery(
  base: string | URLSearchParams,
  changes: Record<string, string | null | undefined>,
): string {
  const params = new URLSearchParams(base);
  for (const [k, v] of Object.entries(changes)) {
    if (v) params.set(k, v);
    else params.delete(k);
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

/**
 * A screen's state kept in the address's query (filters, search, page, selection), so a link
 * or a reload reproduces what the user saw and choosing a record keeps the list as it was.
 *
 * Read with `useSearchParams` (also after back and forward); `set` writes with
 * `history.replaceState`, which Next syncs into `useSearchParams` without a navigation (and
 * keeps the other keys of the query). A local copy answers at once, also where there is no
 * router (unit tests).
 */
export function useQueryState<K extends string>(keys: readonly K[]) {
  const params = useSearchParams();
  const fromAddress = params?.toString() ?? "";
  const [values, setValues] = useState<QueryValues<K>>(() => readQuery(params, keys));

  // The address changed (back, forward, a link to the same page): follow it.
  const keyList = keys.join(",");
  useEffect(() => {
    if (params === null) return;
    setValues(readQuery(new URLSearchParams(fromAddress), keyList.split(",") as K[]));
    // `params` is read through `fromAddress`, its stable text
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fromAddress, keyList]);

  const set = useCallback((changes: Partial<Record<K, string | null | undefined>>) => {
    setValues((current) => {
      const next = { ...current };
      for (const [k, v] of Object.entries(changes) as [K, string | null | undefined][]) {
        if (v) next[k] = v;
        else delete next[k];
      }
      return next;
    });
    const { pathname, search, hash } = window.location;
    window.history.replaceState(null, "", `${pathname}${withQuery(search, changes)}${hash}`);
  }, []);

  /** The query of these keys (for links that keep the state): `?…` or "". */
  const query = useMemo(() => withQuery("", values as Record<string, string>), [values]);

  return { values, set, query };
}
