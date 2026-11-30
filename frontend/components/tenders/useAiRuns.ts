"use client";

import { useCallback, useEffect, useState } from "react";

import {
  mergeRuns,
  POLL_FAILURE_LIMIT,
  RUN_POLL_MS,
  RUN_RUNNING,
  tendersApi,
  type RunKind,
  type RunView,
} from "@/lib/tenders-api";

/**
 * A tender's latest AI runs (`GET /tenders/{id}/ai-runs`), polled every `RUN_POLL_MS` while a
 * run of one of `kinds` is queued or running. The timer is cleared when the runs end and when
 * the component goes away. After `POLL_FAILURE_LIMIT` failed reads in a row polling stops and
 * `stalled` is true, until `resume` is called; a good read resets the count.
 */
export function useAiRuns(tenderId: string, kinds: readonly RunKind[]) {
  const [runs, setRuns] = useState<RunView[] | null>(null);
  const [failures, setFailures] = useState(0);
  const kindsKey = kinds.join(",");

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .listAiRuns(tenderId)
      .then((list) => {
        if (cancelled) return;
        setRuns((known) => mergeRuns(known ?? [], list));
        setFailures(0);
      })
      .catch(() => !cancelled && setFailures((n) => n + 1));
    return () => {
      cancelled = true;
    };
  }, [tenderId]);

  const stalled = failures >= POLL_FAILURE_LIMIT;
  const watched = kindsKey.split(",");
  const running = (runs ?? []).some(
    (r) => watched.includes(r.kind) && RUN_RUNNING.includes(r.status),
  );
  // Until the first read works, keep trying (it is what tells whether a run is going).
  const waiting = running || (runs === null && failures > 0);

  useEffect(() => {
    if (!waiting || stalled) return;
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const list = await tendersApi.listAiRuns(tenderId);
        if (cancelled) return;
        setRuns((known) => mergeRuns(known ?? [], list));
        setFailures(0);
      } catch {
        if (!cancelled) setFailures((n) => n + 1);
      }
    }, RUN_POLL_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [waiting, stalled, runs, failures, tenderId]);

  /** Show a run just started (or refused as already running) before the next read. */
  const put = useCallback((run: RunView) => {
    setRuns((known) => mergeRuns(known ?? [], [run]));
  }, []);
  const refresh = useCallback(async () => {
    try {
      const list = await tendersApi.listAiRuns(tenderId);
      setRuns((known) => mergeRuns(known ?? [], list));
      setFailures(0);
    } catch {
      setFailures((n) => n + 1);
    }
  }, [tenderId]);
  const resume = useCallback(() => setFailures(0), []);

  return { runs, put, refresh, stalled, resume };
}
