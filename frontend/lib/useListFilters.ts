"use client";

import { useCallback, useMemo } from "react";

import { useQueryState, withQuery } from "./useQueryState";

export type FilterSpec = Record<
  string,
  { kind: "enum"; values: readonly string[] } | { kind: "date" } | { kind: "text" } | { kind: "flag" }
>;

export type ListFilters<S extends FilterSpec> = Partial<Record<keyof S, string>>;

const DEFAULT_RESET = ["offset", "page"] as const;

/** True for a real calendar day written `YYYY-MM-DD`. */
export function isDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const d = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === value;
}

export function accepts(rule: FilterSpec[string], value: string): boolean {
  switch (rule.kind) {
    case "enum":
      return rule.values.includes(value);
    case "date":
      return isDate(value);
    case "flag":
      return value === "1";
    case "text":
      // A control character (a null, a tab) never belongs in a search, and the database
      // refuses a null byte outright. Spaces only are no search at all. (The value is kept as
      // typed otherwise: the search box shows it, so a space between words must survive.)
      return value.trim().length > 0 && !/[\u0000-\u001f\u007f]/.test(value);
  }
}

/**
 * The address's values as a screen's spec takes them: a value that does not fit its rule is
 * dropped, and so are both ends of a range (`range`, default `from`/`to`) whose start is after
 * its end. For screens that keep their own form instead of `useListFilters`.
 */
export function cleanFilters<S extends FilterSpec>(
  spec: S,
  values: Partial<Record<string, string>>,
  range: readonly [string, string] = ["from", "to"],
): ListFilters<S> {
  const out: Record<string, string> = {};
  for (const k of Object.keys(spec)) {
    const v = values[k];
    if (v !== undefined && accepts(spec[k], v)) out[k] = v;
  }
  const [from, to] = range;
  if (out[from] && out[to] && out[from] > out[to]) {
    delete out[from];
    delete out[to];
  }
  return out as ListFilters<S>;
}

/** The values of `keys` in order as one text, "" for a missing one: to compare them, or key by. */
export function filtersText(
  keys: readonly string[],
  values: Partial<Record<string, string>>,
): string {
  return JSON.stringify(keys.map((k) => values[k] || ""));
}

/**
 * The set values of `keys`, as one object kept while they are unchanged (so an effect that reads
 * it runs again only when one of them changes), and their `filtersText`. `keys` must be stable.
 */
export function usePicked<K extends string>(
  values: Partial<Record<K, string>>,
  keys: readonly K[],
): { picked: Partial<Record<K, string>>; text: string } {
  const text = filtersText(keys, values);
  const picked = useMemo(() => {
    const list = JSON.parse(text) as string[];
    return Object.fromEntries(keys.flatMap((k, i) => (list[i] ? [[k, list[i]]] : []))) as Partial<
      Record<K, string>
    >;
  }, [text, keys]);
  return { picked, text };
}

/**
 * A list screen's filters kept in the address. Values that do not fit the spec (an unknown enum
 * value, a malformed date, a flag other than "1") and a range whose `from` is after its `to`
 * are ignored as if absent. Any change goes back to the first page (`resetKeys` are removed).
 */
export function useListFilters<S extends FilterSpec>(
  spec: S,
  opts?: { resetKeys?: readonly string[] },
) {
  const specKeys = useMemo(() => Object.keys(spec) as (keyof S & string)[], [spec]);
  const resetKeys = opts?.resetKeys ?? DEFAULT_RESET;
  const { values, set: setQuery } = useQueryState(specKeys);

  const filters = useMemo(() => {
    return cleanFilters(spec, values);
  }, [values, spec]);

  const resetCsv = resetKeys.join(",");
  const reset = useMemo(
    () => Object.fromEntries(resetCsv.split(",").filter(Boolean).map((k) => [k, null])),
    [resetCsv],
  );

  const set = useCallback(
    (changes: Partial<Record<keyof S, string | null>>) => {
      setQuery({ ...reset, ...changes } as Partial<Record<keyof S & string, string | null>>);
    },
    [setQuery, reset],
  );

  const clear = useCallback(() => {
    setQuery({
      ...reset,
      ...Object.fromEntries(specKeys.map((k) => [k, null])),
    } as Partial<Record<keyof S & string, string | null>>);
  }, [setQuery, reset, specKeys]);

  const active = Object.keys(filters).length > 0;
  const query = useMemo(() => withQuery("", filters as Record<string, string>), [filters]);

  return { filters, set, clear, active, query };
}
