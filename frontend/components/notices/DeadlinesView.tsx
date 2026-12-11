"use client";

import { useLocale, useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useContext, useEffect, useRef, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { EscrowWarningsLink } from "@/components/escrow/EscrowWarningsLink";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { useNoticesAccess } from "@/components/licence/useAccess";
import { DeadlineDetail } from "@/components/notices/DeadlineDetail";
import { byDueDate, DeadlineList, useDeadlineWords } from "@/components/notices/DeadlineList";
import { Alert } from "@/components/notices/EventReview";
import { FollowOnProposals } from "@/components/notices/FollowOnProposals";
import { PmoProjectContext } from "@/components/pmo/usePmoProject";
import { buttonClass } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { DateRange } from "@/components/ui/DateRange";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch, matchesSearch } from "@/components/ui/ListSearch";
import { MasterDetail } from "@/components/ui/MasterDetail";
import { NOTICE } from "@/components/ui/notice";
import { PageHeader } from "@/components/ui/PageHeader";
import { SkeletonCards } from "@/components/ui/Skeleton";
import { BarChart, Columns, RingChart, countBy } from "@/components/ui/Charts";
import { AGE_BANDS, ageBuckets, useWeekBucketsFn } from "@/components/ui/ChartsMore";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import { Link } from "@/i18n/navigation";
import { ApiError } from "@/lib/api";
import { projectHref } from "@/lib/nav";
import {
  isTheirs,
  noticesApi,
  useClockError,
  useOwnerNames,
  type ClockDetail,
  type DeadlineView,
  type DutyKind,
} from "@/lib/notices-api";
import {
  DEADLINE_FILTERS,
  dueBand,
  filterDeadlines,
  summariseDeadlines,
} from "@/lib/summaries/deadlines";
import { useListFilters } from "@/lib/useListFilters";
import { withQuery } from "@/lib/useQueryState";

type Props = {
  /** A project's own Deadlines screen: that project's list whatever the query says. */
  fixedProjectId?: string;
  /** The clock of the address (`/notices/[id]`), shown beside the list. */
  selectedId?: string;
};

/**
 * Deadlines (the home screen): our running clocks, the other side's periods we watch (with
 * their notices received lately), and proposed follow-ons to confirm, beside the chosen clock.
 * `?project=<id>` keeps one project's, with every notice of theirs received on it, behind a chip
 * that clears it. The filter follows the address (`useSearchParams`), also when only the query
 * changes (the menu's Deadlines item, back and forward), which keeps the page mounted. The
 * boundary lets the page render statically without the query.
 *
 * `fixedProjectId` (a project's own Deadlines screen) keeps that project's list whatever the
 * query says, and leaves out the chip: the page's header names the project. There a card selects
 * its clock with `?clock=<id>`, keeping the user in the project; elsewhere it opens
 * `/notices/[id]`. With no clock chosen, wide screens show the list's first clock beside it and
 * narrow ones the list alone.
 */
export function DeadlinesView(props: Props) {
  const t = useTranslations("deadlines");
  return (
    <Suspense fallback={<p className="text-muted">{t("loading")}</p>}>
      <Deadlines {...props} />
    </Suspense>
  );
}

function Deadlines({ fixedProjectId, selectedId }: Props) {
  const t = useTranslations("deadlines");
  const tc = useTranslations("clock");
  const tl = useTranslations("listDetail");
  const toNotice = useClockError();
  const { decide } = useNoticesAccess();
  const ownerNames = useOwnerNames();
  const words = useDeadlineWords();
  const [deadlines, setDeadlines] = useState<DeadlineView[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  // The filters are in the address, so choosing a card keeps them.
  const { filters, set } = useListFilters(DEADLINE_FILTERS);
  const search = filters.q ?? "";
  const tSummary = useTranslations("summary.deadlines");
  const tCharts = useTranslations("charts.titles");
  const tRegister = useTranslations("register");
  const weekBucketsOf = useWeekBucketsFn();
  const locale = useLocale();
  // Said here, not on the card: the reload moves a confirmed card out of its group.
  const [note, setNote] = useState<string | null>(null);
  const query = useSearchParams();
  const queryProject = filters.project ?? null;
  const projectId = fixedProjectId ?? queryProject;
  const chosen = selectedId ?? (fixedProjectId ? query?.get("clock") || null : null);
  const fixedProjectName = useContext(PmoProjectContext)?.project?.name;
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

  const clearProject = () => set({ project: null });

  const proposed = deadlines?.filter((d) => d.status === "proposed") ?? [];
  const placed = deadlines?.filter((d) => d.status !== "proposed") ?? [];
  const ours = byDueDate(placed.filter((d) => !isTheirs(d)));
  // The other side's periods: running ones first, then their notices received lately.
  const watching = byDueDate(placed.filter((d) => isTheirs(d) && d.status !== "received"));
  const received = placed.filter((d) => isTheirs(d) && d.status === "received");
  const matchesQ = (c: DeadlineView) =>
    matchesSearch(search, ...words(c, ownerNames[c.owner_user_id]));
  const found = (clocks: DeadlineView[]) => filterDeadlines(clocks, filters, matchesQ);
  const shownOurs = found(ours);
  const shownWatching = found(watching);
  const shownReceived = found(received);
  // The default clock is the first one the list shows, never a row the filters hide.
  const first = shownOurs[0] ?? shownWatching[0] ?? shownReceived[0] ?? null;
  // The default clock is pinned once found: a reload (which may reorder the list after an
  // action) never swaps the clock being worked on for another one. A new filter starts over.
  const [pinned, setPinned] = useState<{ projectId: string | null; id: string } | null>(null);
  const pinnedId = pinned && pinned.projectId === projectId ? pinned.id : null;
  const shownIds = new Set([...shownOurs, ...shownWatching, ...shownReceived].map((d) => d.id));
  const firstId = first?.id ?? null;
  useEffect(() => {
    if (!chosen && !pinnedId && firstId) setPinned({ projectId, id: firstId });
  }, [chosen, pinnedId, firstId, projectId]);
  const detailId = chosen ?? (pinnedId && shownIds.has(pinnedId) ? pinnedId : firstId);

  // Follow-ons the open clock offers to confirm show there only, not also in the group.
  const [detailFollowOns, setDetailFollowOns] = useState<string[]>([]);
  const groupProposals = proposed.filter((c) => !detailFollowOns.includes(c.id));
  // An action in the group on the open clock's family reloads the open clock.
  const [refresh, setRefresh] = useState(0);
  const onDetailFollowOns = useCallback((ids: string[]) => setDetailFollowOns(ids), []);
  const sayConfirmed = (clock: ClockDetail) =>
    setNote(
      t("confirmed", {
        date: (locale === "ar" ? clock.due_dual_ar : clock.due_dual_en) ?? "",
      }),
    );

  // The project is the list request's own (a chip), not one of these filters.
  const narrowed = Object.keys(filters).some((k) => k !== "project");
  const nothingFound =
    narrowed && shownOurs.length + shownWatching.length + shownReceived.length === 0;

  // Our cards: each ignores its own filter and follows the others, so a card's figure is the
  // number of rows the list shows once it is chosen.
  const noDue = summariseDeadlines(filterDeadlines(placed, filters, matchesQ, "due"), "ours");
  const noFailed = summariseDeadlines(filterDeadlines(placed, filters, matchesQ, "failed"), "ours");
  const toggle = (key: "due" | "failed", value: string) => () =>
    set({ [key]: filters[key] === value ? null : value });
  const cards: SummaryCard[] = [
    {
      key: "overdue",
      label: tSummary("overdue"),
      value: noDue.overdue,
      tone: "red",
      pressed: filters.due === "overdue",
      onToggle: toggle("due", "overdue"),
    },
    {
      key: "d7",
      label: tSummary("d7"),
      value: noDue.d7,
      tone: "amber",
      pressed: filters.due === "7d",
      onToggle: toggle("due", "7d"),
    },
    {
      key: "d30",
      label: tSummary("d30"),
      value: noDue.d30,
      tone: "lapis",
      pressed: filters.due === "30d",
      onToggle: toggle("due", "30d"),
    },
    {
      key: "failed",
      label: tSummary("failed"),
      value: noFailed.failed,
      tone: "red",
      pressed: filters.failed === "1",
      onToggle: toggle("failed", "1"),
    },
  ];

  // Selection keeps the user where they are: in the project, or on the filtered list, with the
  // search they typed.
  const keep = withQuery("", { ...filters, project: fixedProjectId ? null : queryProject });
  const listHref = fixedProjectId
    ? `${projectHref(fixedProjectId, "deadlines")}${keep}`
    : `/notices${keep}`;
  const hrefFor = (id: string) =>
    fixedProjectId
      ? `${projectHref(fixedProjectId, "deadlines")}${withQuery(keep, { clock: id })}`
      : `/notices/${encodeURIComponent(id)}${keep}`;
  const list = { ownerNames, selectedId: detailId, selectedWide: !chosen, hrefFor };
  const emptyList = deadlines !== null && placed.length === 0 && !chosen;

  return (
    <section>
      <SeatNotice module="notices_claims" />
      <PageHeader
        title={t("title")}
        sub={fixedProjectId ? fixedProjectName : t("intro")}
        guide={{ screen: "deadlines", projectId: fixedProjectId }}
      />
      <div className="mb-4 space-y-3 empty:hidden">
        {fixedProjectId && <p className="text-sm text-muted">{t("intro")}</p>}
        {fixedProjectId && <EscrowWarningsLink projectId={fixedProjectId} />}
        {projectId && projectMissing && (
          <p
            role="alert"
            data-testid="project-not-found"
            className={`flex flex-wrap items-center gap-3 ${NOTICE.error}`}
          >
            {t("projectNotFound")}
            {!fixedProjectId && (
              <button type="button" onClick={clearProject} className={buttonClass("ghost")}>
                {t("clearProject")}
              </button>
            )}
          </p>
        )}
        {projectId && !fixedProjectId && !projectMissing && (
          <p
            data-testid="project-filter"
            className="inline-flex items-center gap-2 rounded-full border border-line bg-surface py-1 ps-3 pe-1 text-sm font-medium"
          >
            <span dir="auto">{t("project", { name: listedName ?? projectName ?? "…" })}</span>
            <button
              type="button"
              aria-label={t("clearProject")}
              title={t("clearProject")}
              onClick={clearProject}
              className="min-h-11 min-w-11 rounded-full px-2 text-muted hover:bg-page hover:text-text focus-visible:outline-2 focus-visible:outline-lapis"
            >
              <span aria-hidden="true">×</span>
            </button>
          </p>
        )}
        {error && <Alert notice={error} />}
        {note && (
          <p
            role="status"
            data-testid="confirmed-note"
            className="text-sm font-medium text-on-green"
          >
            {note}
          </p>
        )}
        {deadlines && groupProposals.length > 0 && (
          <NeedsConfirmation collapsed={chosen !== null} count={groupProposals.length}>
            <FollowOnProposals
              clocks={groupProposals}
              canDecide={decide}
              ownerNames={ownerNames}
              onConfirmed={(clock) => {
                sayConfirmed(clock);
                void load();
                if (detailId && (clock.id === detailId || clock.parent_clock_id === detailId)) {
                  setRefresh((n) => n + 1);
                }
              }}
            />
          </NeedsConfirmation>
        )}
      </div>

      {/* A failed reload keeps the cards and the filters (the filters can still be cleared). */}
      {!projectMissing && (deadlines !== null || !error) && (
        <div className="mb-4 space-y-3">
          <SummaryStrip
            cards={cards}
            loading={deadlines === null}
            label={t("summaryLabel")}
            charts={{
              screen: "deadlines",
              title: tCharts("deadlinesByDue"),
              kind: "bars",
              extra: (
                <>
                  <RingChart
                    title={tCharts("deadlinesBySide")}
                    testId="chart-deadline-sides"
                    items={[
                      {
                        key: "ours",
                        label: tCharts("ours"),
                        value: shownOurs.length,
                        tone: "lapis",
                      },
                      {
                        key: "watching",
                        label: tCharts("theirsRunning"),
                        value: shownWatching.length,
                        tone: "amber",
                      },
                      {
                        key: "received",
                        label: tCharts("theirsReceived"),
                        value: shownReceived.length,
                        tone: "grey",
                      },
                    ]}
                  />
                  <Columns
                    title={tCharts("next8Weeks")}
                    testId="chart-deadline-weeks"
                    tone="amber"
                    buckets={weekBucketsOf(shownOurs.map((d) => d.due_date))}
                  />
                  <BarChart
                    title={tCharts("overdueAge")}
                    testId="chart-overdue-age"
                    items={(() => {
                      const age = ageBuckets(
                        shownOurs.filter((d) => dueBand(d) === "overdue").map((d) => d.due_date),
                      );
                      return AGE_BANDS.map((band, i) => ({
                        key: band,
                        label: tCharts(`age.${band}`),
                        value: age[band],
                        tone: (["amber", "red", "red", "red"] as const)[i],
                      }));
                    })()}
                  />
                  <RingChart
                    title={tCharts("deadlinesByKind")}
                    testId="chart-deadline-kinds"
                    items={[...countBy(shownOurs, (d) => d.kind)].map(([kind, value], i) => ({
                      key: kind,
                      label: tRegister(`kinds.${kind as DutyKind}`),
                      value,
                      tone: (["lapis", "green", "amber"] as const)[i % 3],
                    }))}
                  />
                </>
              ),
            }}
          />
          <FilterBar
            active={narrowed}
            onClear={() => set({ due: null, failed: null, from: null, to: null, q: null })}
            views={{ screen: "deadlines", keys: Object.keys(DEADLINE_FILTERS) }}
          >
            <DateRange
              label={t("dateRange")}
              from={filters.from}
              to={filters.to}
              onChange={(range) => set(range)}
            />
          </FilterBar>
        </div>
      )}
      {emptyList && <EmptyState title={t("empty")} />}
      {/* A failed reload keeps the list last loaded, under the notice. */}
      {!emptyList && (chosen || deadlines !== null || (!error && !projectMissing)) && (
        <MasterDetail
          listLabel={t("title")}
          narrow={chosen ? "detail" : "list"}
          back={
            <Link href={listHref} className="text-sm underline-offset-2 hover:underline">
              {tc("backToDeadlines")}
            </Link>
          }
          list={
            <>
              <ListSearch
                label={t("find")}
                value={search}
                onChange={(q) => set({ q: q || null })}
              />
              {deadlines === null ? (
                !error &&
                !projectMissing && (
                  <>
                    <p role="status" className="sr-only">
                      {t("loading")}
                    </p>
                    <SkeletonCards />
                  </>
                )
              ) : (
                <>
                  {nothingFound && <p className="text-sm text-muted">{tl("noMatches")}</p>}
                  {(!narrowed || shownOurs.length > 0) && (
                    <section aria-labelledby="our-deadlines" className="space-y-2">
                      <h2 id="our-deadlines" className="font-display text-lg font-medium">
                        {t("ours")}
                      </h2>
                      {ours.length === 0 ? (
                        <p className="text-sm text-muted">{t("empty")}</p>
                      ) : (
                        <DeadlineList clocks={shownOurs} keepOrder {...list} />
                      )}
                    </section>
                  )}
                  {/* Hidden when there is nothing to watch, e.g. a contractor's deadlines only. */}
                  {shownWatching.length + shownReceived.length > 0 && (
                    <section
                      aria-labelledby="watching-deadlines"
                      className="mt-2 space-y-2"
                      data-testid="watching"
                    >
                      <header className="space-y-1">
                        <h2 id="watching-deadlines" className="font-display text-lg font-medium">
                          {t("theirs")}
                        </h2>
                        <p className="text-sm text-muted">{t("theirsHint")}</p>
                      </header>
                      {shownWatching.length > 0 && (
                        <DeadlineList
                          clocks={shownWatching}
                          keepOrder
                          testId="watching-list"
                          {...list}
                        />
                      )}
                      {shownReceived.length > 0 && (
                        <>
                          <h3 className="font-medium">{t("theirsReceived")}</h3>
                          {projectId && (
                            <p className="text-sm text-muted">{t("allReceivedOnProject")}</p>
                          )}
                          <DeadlineList
                            clocks={shownReceived}
                            keepOrder
                            testId="received-list"
                            {...list}
                          />
                        </>
                      )}
                    </section>
                  )}
                </>
              )}
            </>
          }
          detail={
            detailId ? (
              <DeadlineDetail
                key={detailId}
                id={detailId}
                ownerNames={ownerNames}
                refresh={refresh}
                onChanged={() => void load()}
                onFollowOns={onDetailFollowOns}
                onFollowOnConfirmed={(clock) => {
                  sayConfirmed(clock);
                  void load();
                }}
              />
            ) : null
          }
        />
      )}
    </section>
  );
}

/**
 * The Needs confirmation group: open on the list's address; on a clock's address a closed
 * disclosure ("2 need confirmation"), so a deep link lands on its clock.
 */
function NeedsConfirmation({
  collapsed,
  count,
  children,
}: {
  collapsed: boolean;
  count: number;
  children: React.ReactNode;
}) {
  const t = useTranslations("deadlines");
  if (!collapsed) return <>{children}</>;
  return (
    <Card as="details" data-testid="needs-confirmation-disclosure">
      <summary className="flex min-h-11 cursor-pointer items-center px-3 font-medium focus-visible:outline-2 focus-visible:outline-lapis">
        {t("needConfirmationCount", { count })}
      </summary>
      <div className="p-3">{children}</div>
    </Card>
  );
}
