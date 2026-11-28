"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { fetchEntitlements, type Entitlements } from "@/lib/entitlements";

type Value = {
  /** Null until the first answer (and when the call failed). */
  data: Entitlements | null;
  error: unknown;
  /** Reads the entitlements again (after an upload, a seat change or a denial). */
  refresh: () => Promise<void>;
};

const EntitlementsContext = createContext<Value>({
  data: null,
  error: null,
  refresh: async () => {},
});

/**
 * Holds the signed-in user's entitlements: fetched once per page load and on `refresh()`.
 * `initial` (tests) supplies them without a fetch.
 */
export function EntitlementsProvider({
  children,
  initial,
}: {
  children: React.ReactNode;
  initial?: Entitlements | null;
}) {
  const [data, setData] = useState<Entitlements | null>(initial ?? null);
  const [error, setError] = useState<unknown>(null);

  const refresh = useCallback(async () => {
    try {
      setData(await fetchEntitlements());
      setError(null);
    } catch (err) {
      setError(err); // keep what was known: a failed refresh must not unlock or hide anything
    }
  }, []);

  const preset = initial !== undefined;
  useEffect(() => {
    if (!preset) void refresh();
  }, [preset, refresh]);

  const value = useMemo(() => ({ data, error, refresh }), [data, error, refresh]);
  return <EntitlementsContext.Provider value={value}>{children}</EntitlementsContext.Provider>;
}

export function useEntitlements(): Value {
  return useContext(EntitlementsContext);
}
