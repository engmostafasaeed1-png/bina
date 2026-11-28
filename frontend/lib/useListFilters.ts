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

function accepts(rule: FilterSpec[string], value: string): boolean {
  switch (rule.kind) {
    case "enum":
      return rule.values.includes(value);
    case "date":
      return isDate(value);
    case "flag":
      return value === "1";
    case "text":
      return value.length > 0;
  }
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
    const out: ListFilters<S> = {};
    for (const k of specKeys) {
      const v = values[k];
      if (v !== undefined && accepts(spec[k], v)) out[k] = v;
    }
    const f = out as Record<string, string | undefined>;
    if (f.from && f.to && f.from > f.to) {
      delete f.from;
      delete f.to;
    }
    return out;
  }, [values, specKeys, spec]);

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
