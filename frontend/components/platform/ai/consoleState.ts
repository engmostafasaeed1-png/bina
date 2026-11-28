"use client";

import { createContext, useContext } from "react";

import type { Provider } from "@/lib/platform-api";

/**
 * What the AI console's tabs tell its frame: the providers as the Providers tab last showed
 * them, so the master switch card can say when no provider is switched on without reading
 * the list again after every edit.
 */
export const ProvidersReport = createContext<(rows: Provider[]) => void>(() => {});

export function useProvidersReport(): (rows: Provider[]) => void {
  return useContext(ProvidersReport);
}
