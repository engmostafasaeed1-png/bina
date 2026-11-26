"use client";

import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { useNoticesAccess } from "@/components/licence/useAccess";
import { DeadlineList } from "@/components/notices/DeadlineList";
import { Alert } from "@/components/notices/EventReview";
import { FollowOnProposals } from "@/components/notices/FollowOnProposals";
import {
  isTheirs,
  noticesApi,
  useClockError,
  useOwnerNames,
  type DeadlineView,
} from "@/lib/notices-api";

/** The `?project=` of the address (the Overview's tiles link with it), or null. */
function projectOfAddress(): string | null {
  return new URLSearchParams(window.location.search).get("project") || null;
}

/**
 * Deadlines (the home screen): our running clocks, the other side's periods we watch (with
 * their notices received lately), and proposed follow-ons to confirm. `?project=<id>` keeps
 * one project's, with every notice of theirs received on it, behind a chip that clears it.
 */
export default function DeadlinesPage() {
  const t = useTranslations("deadlines");
  const toNotice = useClockError();
  const { decide } = useNoticesAccess();
  const ownerNames = useOwnerNames();
  const [deadlines, setDeadlines] = useState<DeadlineView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const locale = useLocale();
  // Said here, not on the card: the reload moves a confirmed card out of its group.
  const [note, setNote] = useState<string | null>(null);
  // undefined until the address is read (in the browser, after the first render)
  const [projectId, setProjectId] = useState<string | null | undefined>(undefined);
  const [projectName, setProjectName] = useState<string | null>(null);

  useEffect(() => {
    setProjectId(projectOfAddress());
  }, []);

  const load = useCallback(async () => {
    if (projectId === undefined) return;
    try {
      setDeadlines(
        await (projectId
          ? noticesApi.listDeadlines(undefined, projectId)
          : noticesApi.listDeadlines()),
      );
      setError(null);
    } catch (err) {
      setError(toNotice(err));
    }
  }, [toNotice, projectId]);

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

  const clearProject = () => {
    window.history.replaceState(null, "", window.location.pathname);
    setDeadlines(null);
    setProjectName(null);
    setProjectId(null);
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
      {projectId && (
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
            className="rounded-sm px-2 text-muted hover:bg-concrete hover:text-text focus-visible:outline-2 focus-visible:outline-steel"
          >
            <span aria-hidden="true">×</span>
          </button>
        </p>
      )}
      {error && <Alert notice={error} />}
      {note && (
        <p role="status" data-testid="confirmed-note" className="text-sm font-medium text-done">
          {note}
        </p>
      )}
      {!error && deadlines === null && <p className="text-muted">{t("loading")}</p>}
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
