"use client";

import { createContext, useContext, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { pmoApi, type PmoProjectView } from "@/lib/pmo-api";

import { usePmoErrorNotice } from "./reasonText";

export type PmoProjectState = {
  /** undefined while loading, null when the project does not exist. */
  project: PmoProjectView | null | undefined;
  setProject: (p: PmoProjectView) => void;
  error: ErrorNotice | null;
};

/** The project of the PMO layout, shared with its pages so a saved role shows everywhere. */
export const PmoProjectContext = createContext<PmoProjectState | null>(null);

/** Loads the project from GET /projects (there is no GET /projects/{id}); `skip` loads nothing. */
export function usePmoProject(projectId: string, skip = false): PmoProjectState {
  const toNotice = usePmoErrorNotice();
  const [project, setProject] = useState<PmoProjectView | null | undefined>(undefined);
  const [error, setError] = useState<ErrorNotice | null>(null);
  useEffect(() => {
    if (skip) return;
    let cancelled = false;
    pmoApi
      .listProjects()
      .then((list) => !cancelled && setProject(list.find((p) => p.id === projectId) ?? null))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [projectId, skip, toNotice]);
  return { project, setProject, error };
}

/** The layout's project when there is one, else the page loads it itself. */
export function useCurrentPmoProject(projectId: string): PmoProjectState {
  const shared = useContext(PmoProjectContext);
  const own = usePmoProject(projectId, shared !== null);
  return shared ?? own;
}
