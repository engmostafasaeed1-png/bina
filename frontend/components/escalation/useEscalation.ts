"use client";

import { useCallback, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import {
  escalationApi,
  useEscalationError,
  type EscalationView,
  type SeriesView,
} from "@/lib/escalation-api";
import { projectHref } from "@/lib/nav";

/** The escalation tool's address on a tab. */
export function escalationHref(projectId: string, tab: string): string {
  return `${projectHref(projectId, "escalation")}?tab=${tab}`;
}

/**
 * The project's escalation view (`GET /projects/{id}/escalation`), loaded once and read again
 * when `refresh` changes (the tab, so the results follow an index value changed on Indices). A
 * write hands back the new view through `setEscalation`.
 */
export function useEscalation(projectId: string, refresh?: string) {
  const toNotice = useEscalationError();
  const [escalation, setEscalation] = useState<EscalationView | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    escalationApi
      .getEscalation(projectId)
      .then((v) => {
        if (cancelled) return;
        setEscalation(v);
        setError(null);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [projectId, toNotice, refresh]);

  return { escalation, error, setEscalation };
}

/** The tenant's index library; `reload` reads it again after a change. `null`: still loading. */
export function useSeries() {
  const toNotice = useEscalationError();
  const [series, setSeries] = useState<SeriesView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let cancelled = false;
    escalationApi
      .listSeries()
      .then((list) => {
        if (cancelled) return;
        setSeries(list);
        setError(null);
      })
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [toNotice, version]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);
  return { series, error, reload };
}

/** The name of a series in the language of the screen. */
export function seriesName(s: { name_en: string; name_ar: string }, locale: string): string {
  return locale === "ar" ? s.name_ar : s.name_en;
}
