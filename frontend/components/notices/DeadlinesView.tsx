"use client";

import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { useNoticesAccess } from "@/components/licence/useAccess";
import { DeadlineList } from "@/components/notices/DeadlineList";
import { Alert } from "@/components/notices/EventReview";
import { FollowOnProposals } from "@/components/notices/FollowOnProposals";
import { ApiError } from "@/lib/api";
import {
  isTheirs,
  noticesApi,
  useClockError,
  useOwnerNames,
  type DeadlineView,
} from "@/lib/notices-api";

/**
 * Deadlines (the home screen): our running clocks, the other side's periods we watch (with
 * their notices received lately), and proposed follow-ons to confirm. `?project=<id>` keeps
 * one project's, with every notice of theirs received on it, behind a chip that clears it.
 * The filter follows the address (`useSearchParams`), also when only the query changes (the
 * menu's Deadlines item, back and forward), which keeps the page mounted. The boundary lets
 * the page render statically without the query.
 *
 * `fixedProjectId` (a project's own Deadlines screen) keeps that project's list whatever the
 * query says, and leaves out the chip: the project's header already names it.
 */
export function DeadlinesView({ fixedProjectId }: { fixedProjectId?: string }) {
  const t = useTranslations("deadlines");
  return (
    <Suspense fallback={<p className="text-muted">{t("loading")}</p>}>
      <Deadlines fixedProjectId={fixedProjectId} />
    </Suspense>
  );
}

function Deadlines({ fixedProjectId }: { fixedProjectId?: string }) {
  const t = useTranslations("deadlines");
  const toNotice = useClockError();
  const { decide } = useNoticesAccess();
  const ownerNames = useOwnerNames();
  const [deadlines, setDeadlines] = useState<DeadlineView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const locale = useLocale();
  // Said here, not on the card: the reload moves a confirmed card out of its group.
  const [note, setNote] = useState<string | null>(null);
  const queryProject = useSearchParams()?.get("project") || null;
  const projectId = fixedProjectId ?? queryProject;
  const [projectName, setProjectName] = useState<string | null>(null);
  // The address names a project the company does not have (the list answered 404).
  const [projectMissing, setProjectMissing] = useState(false);
  // Only the answer to the latest request is shown (the filter may change meanwhile).
  const latest = useRef(0);

  const load = useCallback(async () => {
    const request = ++latest.current;
    try {
      const list = await (projectId
        ? noticesApi.listDeadlines(undefined, projectId)
        : noticesApi.listDeadlines());
      if (request !== latest.current) return;
      setDeadlines(list);
      setError(null);
    } catch (err) {
      if (request !== latest.current) return;
      if (projectId && err instanceof ApiError && err.status === 404) setProjectMissing(true);
      else setError(toNotice(err));
    }
  }, [toNotice, projectId]);

  // A new filter starts from nothing shown: no list, name or error of the previous one.
  useEffect(() => {
    setDeadlines(null);
    setError(null);
    setProjectName(null);
    setProjectMissing(false);
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  // The chip's name: from a listed clock, else (nothing listed) from the projects.
  const listedName = projectId
    ? (deadlines?.find((d) => d.project_id === projectId)?.project_name ?? null)
    : null;
  const lookUpName = !!projectId && deadlines !== null && listedName === null;
  useEffect(() => {
    if (!lookUpName) return;
    let cancelled = false;
    noticesApi
      .listProjects()
      .then((list) => {
        if (!cancelled) setProjectName(list.find((p) => p.id === projectId)?.name ?? null);
      })
      .catch(() => {}); // the chip then shows no name; the list itself is unaffected
    return () => {
      cancelled = true;
    };
  }, [lookUpName, projectId]);

  // Next syncs a replaced address into useSearchParams, so the filter clears from it.
  const clearProject = () => {
    window.history.replaceState(null, "", window.location.pathname);
  };

  const proposed = deadlines?.filter((d) => d.status === "proposed") ?? [];
  const placed = deadlines?.filter((d) => d.status !== "proposed") ?? [];
  const ours = placed.filter((d) => !isTheirs(d));
  // The other side's periods: running ones first, then their notices received lately.
  const watching = placed.filter((d) => isTheirs(d) && d.status !== "received");
  const received = placed.filter((d) => isTheirs(d) && d.status === "received");

  return (
    <section className="space-y-6">
      <SeatNotice module="notices_claims" />
      <header className="space-y-1">
        <h1 className="font-display text-2xl font-medium">{t("title")}</h1>
        <p className="text-sm text-muted">{t("intro")}</p>
      </header>
      {projectId && projectMissing && (
        <p
          role="alert"
          data-testid="project-not-found"
          className="flex flex-wrap items-center gap-3 rounded-sm border-s-4 border-s-coral bg-surface p-2 text-sm"
        >
          {t("projectNotFound")}
          {!fixedProjectId && (
            <button
              type="button"
              onClick={clearProject}
              className="rounded-sm border border-line px-3 py-1 hover:border-ink focus-visible:outline-2 focus-visible:outline-lapis"
            >
              {t("clearProject")}
            </button>
          )}
        </p>
      )}
      {projectId && !fixedProjectId && !projectMissing && (
        <p
          data-testid="project-filter"
          className="inline-flex items-center gap-2 rounded-sm border border-line bg-surface py-1 ps-3 pe-1 text-sm font-medium"
        >
          <span dir="auto">{t("project", { name: listedName ?? projectName ?? "…" })}</span>
          <button
            type="button"
            aria-label={t("clearProject")}
            title={t("clearProject")}
            onClick={clearProject}
            className="rounded-sm px-2 text-muted hover:bg-page hover:text-text focus-visible:outline-2 focus-visible:outline-lapis"
          >
            <span aria-hidden="true">×</span>
          </button>
        </p>
      )}
      {error && <Alert notice={error} />}
      {note && (
        <p role="status" data-testid="confirmed-note" className="text-sm font-medium text-on-green">
          {note}
        </p>
      )}
      {!error && !projectMissing && deadlines === null && (
        <p className="text-muted">{t("loading")}</p>
      )}
      {deadlines && (
        <>
          <FollowOnProposals
            clocks={proposed}
            canDecide={decide}
            ownerNames={ownerNames}
            onConfirmed={(clock) => {
              setNote(
                t("confirmed", {
                  date: (locale === "ar" ? clock.due_dual_ar : clock.due_dual_en) ?? "",
                }),
              );
              void load();
            }}
          />
          <section aria-labelledby="our-deadlines" className="space-y-3">
            <h2 id="our-deadlines" className="font-display text-lg font-medium">
              {t("ours")}
            </h2>
            {ours.length === 0 ? (
              <p className="text-muted">{t("empty")}</p>
            ) : (
              <DeadlineList clocks={ours} ownerNames={ownerNames} />
            )}
          </section>
          {/* Hidden when there is nothing to watch, e.g. a contractor's deadlines only. */}
          {watching.length + received.length > 0 && (
            <section
              aria-labelledby="watching-deadlines"
              className="space-y-3"
              data-testid="watching"
            >
              <header className="space-y-1">
                <h2 id="watching-deadlines" className="font-display text-lg font-medium">
                  {t("theirs")}
                </h2>
                <p className="text-sm text-muted">{t("theirsHint")}</p>
              </header>
              {watching.length > 0 && (
                <DeadlineList clocks={watching} ownerNames={ownerNames} testId="watching-list" />
              )}
              {received.length > 0 && (
                <>
                  <h3 className="font-medium">{t("theirsReceived")}</h3>
                  {projectId && <p className="text-sm text-muted">{t("allReceivedOnProject")}</p>}
                  <DeadlineList
                    clocks={received}
                    ownerNames={ownerNames}
                    keepOrder
                    testId="received-list"
                  />
                </>
              )}
            </section>
          )}
        </>
      )}
    </section>
  );
}
