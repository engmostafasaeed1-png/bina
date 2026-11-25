"use client";

import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { pmoApi, type PmoProjectView } from "@/lib/pmo-api";

import { usePmoErrorNotice } from "./reasonText";

/** The project of a PMO screen: undefined while loading, null when it does not exist. */
export function usePmoProject(projectId: string) {
  const toNotice = usePmoErrorNotice();
  const [project, setProject] = useState<PmoProjectView | null | undefined>(undefined);
  const [error, setError] = useState<ErrorNotice | null>(null);
  useEffect(() => {
    let cancelled = false;
    pmoApi
      .listProjects()
      .then((list) => !cancelled && setProject(list.find((p) => p.id === projectId) ?? null))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [projectId, toNotice]);
  return { project, setProject, error };
}
