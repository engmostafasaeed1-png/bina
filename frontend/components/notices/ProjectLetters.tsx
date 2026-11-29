"use client";

import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useMemo, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { useNoticesAccess } from "@/components/licence/useAccess";
import { EventCard } from "@/components/notices/EventReview";
import { LetterStatusBadge, LetterUpload } from "@/components/notices/LetterUpload";
import { ManualEvent } from "@/components/notices/ManualEvent";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Field } from "@/components/ui/Field";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch } from "@/components/ui/ListSearch";
import {
  BarChart,
  ChartPanel,
  MonthColumns,
  RingChart,
  cardsAsItems,
  countBy,
  monthBuckets,
  useMonthName,
} from "@/components/ui/Charts";
import { StackedBars } from "@/components/ui/ChartsMore";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import { NOTICE } from "@/components/ui/notice";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
import { Link } from "@/i18n/navigation";
import { ApiError } from "@/lib/api";
import { formatDualTimestamp } from "@/lib/hijri";
import {
  noticesApi,
  useEventError,
  type ClockView,
  type ContractView,
  type EventView,
  type LetterFiledView,
  type LetterSummary,
  type ProjectView,
  type ReadingStatus,
} from "@/lib/notices-api";
import { useListFilters, type FilterSpec } from "@/lib/useListFilters";

const STATUSES: readonly ReadingStatus[] = ["queued", "reading", "done", "failed"];

/** The letters list's filters, kept in the address. */
export const LETTER_FILTERS = {
  q: { kind: "text" },
  contract: { kind: "text" },
  status: { kind: "enum", values: STATUSES },
  decide: { kind: "flag" },
} as const satisfies FilterSpec;

/** The letters a list's filters keep: title search, contract, reading status, events to decide. */
export function filterLetters(
  letters: readonly LetterSummary[],
  f: Partial<Record<keyof typeof LETTER_FILTERS, string>>,
): LetterSummary[] {
  const q = f.q?.trim().toLocaleLowerCase();
  return letters.filter(
    (l) =>
      (!q || l.title.toLocaleLowerCase().includes(q)) &&
      (!f.contract || l.contract_id === f.contract) &&
      (!f.status || l.reading_status === f.status) &&
      (!f.decide || l.proposed_count > 0),
  );
}

function Alert({ notice }: { notice: ErrorNotice }) {
  return (
    <p role="alert" dir="auto" className={NOTICE.error}>
      {notice.text}
      {notice.signInAgain && <SignInAgainButton />}
    </p>
  );
}

const link =
  "text-lapis underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis";

/**
 * A project's letters: upload, the list, events waiting for a decision (the Letters tab of the
 * Contract screen).
 */
export function ProjectLetters({ id }: { id: string }) {
  const t = useTranslations("letters");
  const tc = useTranslations("charts.titles");
  const monthName = useMonthName();
  const tp = useTranslations("projects");
  const te = useTranslations("events");
  const locale = useLocale() === "ar" ? "ar" : "en";
  const toNotice = useEventError();
  const { decide, upload, roleDecide } = useNoticesAccess();
  const tFilters = useTranslations("filters");
  const { filters, set, clear, active } = useListFilters(LETTER_FILTERS);
  const [project, setProject] = useState<ProjectView | null | undefined>(undefined);
  const [contracts, setContracts] = useState<ContractView[]>([]);
  const [letters, setLetters] = useState<LetterSummary[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [actionError, setActionError] = useState<ErrorNotice | null>(null);
  const [filed, setFiled] = useState<LetterFiledView | null>(null);
  const [logging, setLogging] = useState(false);
  const [logged, setLogged] = useState(false);
  // Events waiting for a decision (from letters or logged by hand), and those decided here.
  const [pending, setPending] = useState<{ event: EventView; clock?: ClockView }[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      noticesApi.listProjects(),
      noticesApi.listContracts(id),
      noticesApi.listLetters(id),
    ])
      .then(([projects, contractList, letterList]) => {
        if (cancelled) return;
        setProject(projects.find((p) => p.id === id) ?? null);
        setContracts(contractList);
        setLetters(letterList);
        return Promise.all(contractList.map((c) => noticesApi.listEvents(c.id, "proposed")))
          .then((lists) => {
            if (cancelled) return;
            const events = lists.flat().sort((a, b) => b.created_at.localeCompare(a.created_at));
            setPending(events.map((event) => ({ event })));
          })
          .catch((err) => !cancelled && setActionError(toNotice(err)));
      })
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 404) setProject(null);
        else setError(toNotice(err));
      });
    return () => {
      cancelled = true;
    };
  }, [id, toNotice]);

  const reloadLetters = useCallback(async () => {
    try {
      setLetters(await noticesApi.listLetters(id));
    } catch (err) {
      setActionError(toNotice(err));
    }
  }, [id, toNotice]);

  async function downloadCsv(e: React.MouseEvent, contractId: string) {
    e.preventDefault(); // the API needs the session token, which a plain link can't send
    setActionError(null);
    try {
      await noticesApi.downloadDismissedCsv(contractId);
    } catch (err) {
      setActionError(toNotice(err));
    }
  }

  const shown = useMemo(() => filterLetters(letters ?? [], filters), [letters, filters]);
  // The cards count over the letters the search and contract keep, ignoring their own filters.
  const base = useMemo(
    () => filterLetters(letters ?? [], { q: filters.q, contract: filters.contract }),
    [letters, filters.q, filters.contract],
  );
  const toggleStatus = (status: ReadingStatus) =>
    set({ status: filters.status === status ? null : status, decide: null });
  const summary: SummaryCard[] = [
    {
      key: "done",
      label: t("summary.read"),
      value: base.filter((l) => l.reading_status === "done").length,
      tone: "green",
      hint: t("summary.ofTotal", { total: base.length }),
      pressed: filters.status === "done",
      onToggle: () => toggleStatus("done"),
    },
    {
      key: "reading",
      label: t("summary.reading"),
      value: base.filter((l) => l.reading_status === "queued" || l.reading_status === "reading")
        .length,
      tone: "lapis",
      hint: t("summary.readingHint"),
    },
    {
      key: "failed",
      label: t("summary.failed"),
      value: base.filter((l) => l.reading_status === "failed").length,
      tone: "red",
      hint: t("summary.failedHint"),
      pressed: filters.status === "failed",
      onToggle: () => toggleStatus("failed"),
    },
    {
      key: "decide",
      label: t("summary.decide"),
      value: base.filter((l) => l.proposed_count > 0).length,
      tone: "amber",
      hint: t("summary.decideHint", {
        events: base.reduce((n, l) => n + l.proposed_count, 0),
      }),
      pressed: filters.decide === "1",
      onToggle: () => set({ decide: filters.decide === "1" ? null : "1", status: null }),
    },
  ];

  const contractTitle = (contractId: string) =>
    contracts.find((c) => c.id === contractId)?.title ?? "";
  const columns: Column<LetterSummary>[] = [
    {
      key: "title",
      header: t("columns.title"),
      cell: (l) => (
        <Link href={`/letters/${l.id}`} dir="auto" className={link}>
          {l.title}
        </Link>
      ),
      sortValue: (l) => l.title,
    },
    {
      key: "contract",
      header: t("columns.contract"),
      cell: (l) => <span dir="auto">{contractTitle(l.contract_id)}</span>,
      sortValue: (l) => contractTitle(l.contract_id),
    },
    {
      key: "uploaded",
      header: t("columns.uploaded"),
      cell: (l) => formatDualTimestamp(l.created_at, locale),
      cellClass: "tabular-nums",
      sortValue: (l) => l.created_at,
    },
    {
      key: "status",
      header: t("columns.status"),
      cell: (l) => <LetterStatusBadge status={l.reading_status} />,
      sortValue: (l) => STATUSES.indexOf(l.reading_status),
    },
    {
      key: "events",
      header: t("columns.events"),
      cell: (l) => (
        <>
          <span>{t("eventCount", { count: l.event_count })}</span>
          {l.proposed_count > 0 && (
            <span className="ms-2">
              <Pill tone="amber">{t("toDecide", { count: l.proposed_count })}</Pill>
            </span>
          )}
        </>
      ),
      // Most to decide first reads best descending; the count of events breaks ties.
      sortValue: (l) => l.proposed_count * 10_000 + l.event_count,
    },
  ];

  return (
    <section className="space-y-6">
      <SeatNotice module="notices_claims" />
      {error && <Alert notice={error} />}
      {!error && project === null && (
        <Alert notice={{ text: tp("notFound"), signInAgain: false }} />
      )}
      {!error && project === undefined && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={4} />
        </Card>
      )}
      {project && letters && (
        <>
          {actionError && <Alert notice={actionError} />}

          {upload && contracts.length > 0 && (
            <LetterUpload
              projectId={id}
              contracts={contracts}
              onUploaded={(f) => {
                setFiled(f);
                void reloadLetters();
              }}
            />
          )}
          {filed && (
            <p role="status" className={NOTICE.ok}>
              {t("upload.done")}{" "}
              <Link href={`/letters/${filed.letter_id}`} className={link}>
                {t("upload.openLetter")}
              </Link>
            </p>
          )}

          <Card className="overflow-hidden">
            <div className="p-4">
              <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
              <p dir="auto" className="mt-1 text-muted">
                {project.name}
              </p>
              {letters.length === 0 && <EmptyState compact title={t("empty")} />}
              {letters.length > 0 && (
                <div className="mt-4 space-y-4">
                  <SummaryStrip cards={summary} label={t("summary.label")} />
                  <ChartPanel screen="letters">
                    <RingChart
                      title={tc("lettersByReading")}
                      centre={tc("letters")}
                      testId="chart-letter-reading"
                      items={cardsAsItems(summary.filter((c) => c.key !== "decide"))}
                    />
                    <MonthColumns
                      title={tc("lettersPerMonth")}
                      dates={base.map((l) => l.created_at)}
                    />
                    <StackedBars
                      title={tc("lettersMonthByReading")}
                      testId="chart-letters-months"
                      series={[
                        { key: "done", label: t("summary.read"), tone: "green" },
                        { key: "reading", label: t("summary.reading"), tone: "amber" },
                        { key: "failed", label: t("summary.failed"), tone: "red" },
                      ]}
                      rows={monthBuckets([], 6).map((m) => {
                        const inMonth = base.filter((l) => l.created_at.slice(0, 7) === m.key);
                        return {
                          key: m.key,
                          label: monthName(m.key),
                          values: [
                            inMonth.filter((l) => l.reading_status === "done").length,
                            inMonth.filter(
                              (l) =>
                                l.reading_status === "queued" || l.reading_status === "reading",
                            ).length,
                            inMonth.filter((l) => l.reading_status === "failed").length,
                          ],
                        };
                      })}
                    />
                    <BarChart
                      title={tc("toDecideByContract")}
                      testId="chart-letters-decide"
                      items={contracts
                        .map((c) => ({
                          key: c.id,
                          label: c.title,
                          value: base
                            .filter((l) => l.contract_id === c.id)
                            .reduce((n, l) => n + l.proposed_count, 0),
                          tone: "amber" as const,
                          pressed: filters.contract === c.id && filters.decide === "1",
                          onSelect: () =>
                            set(
                              filters.contract === c.id && filters.decide === "1"
                                ? { contract: null, decide: null }
                                : { contract: c.id, decide: "1", status: null },
                            ),
                        }))
                        .filter((x) => x.value > 0)}
                    />
                    {contracts.length > 1 && (
                      <BarChart
                        title={tc("lettersByContract")}
                        items={[
                          ...countBy(
                            filterLetters(letters, { q: filters.q }),
                            (l) => l.contract_id,
                          ),
                        ].map(([id, value]) => ({
                          key: id,
                          label: contracts.find((c) => c.id === id)?.title ?? id,
                          value,
                          tone: "lapis",
                          pressed: filters.contract === id,
                          onSelect: () => set({ contract: filters.contract === id ? null : id }),
                        }))}
                      />
                    )}
                  </ChartPanel>
                  <FilterBar
                    active={active}
                    onClear={clear}
                    views={{ screen: "letters", keys: [...Object.keys(LETTER_FILTERS), "sort"] }}
                  >
                    <ListSearch
                      label={t("filters.search")}
                      value={filters.q ?? ""}
                      onChange={(q) => set({ q: q || null })}
                    />
                    {contracts.length > 1 && (
                      <Field
                        as="select"
                        label={t("columns.contract")}
                        value={filters.contract ?? ""}
                        onChange={(e) => set({ contract: e.target.value || null })}
                      >
                        <option value="">{tFilters("any")}</option>
                        {contracts.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.title}
                          </option>
                        ))}
                      </Field>
                    )}
                    <Field
                      as="select"
                      label={t("columns.status")}
                      value={filters.status ?? ""}
                      onChange={(e) => set({ status: e.target.value || null })}
                    >
                      <option value="">{tFilters("any")}</option>
                      {STATUSES.map((s) => (
                        <option key={s} value={s}>
                          {t(`statuses.${s}`)}
                        </option>
                      ))}
                    </Field>
                    <label className="flex min-h-11 items-center gap-2 text-sm">
                      <input
                        type="checkbox"
                        checked={filters.decide === "1"}
                        onChange={(e) => set({ decide: e.target.checked ? "1" : null })}
                        className="size-4 accent-lapis"
                      />
                      {t("filters.toDecide")}
                    </label>
                  </FilterBar>
                  {active && (
                    <p role="status" className="mt-3 text-sm text-muted tabular-nums">
                      {shown.length === 0
                        ? t("filters.noMatch")
                        : t("filters.shown", { shown: shown.length, total: letters.length })}
                    </p>
                  )}
                </div>
              )}
            </div>
            {shown.length > 0 && (
              <DataTable
                caption={t("tableCaption")}
                columns={columns}
                rows={shown}
                rowKey={(l) => l.id}
              />
            )}
          </Card>

          {upload && contracts.length > 0 && !logging && (
            <div>
              <Button kind="ghost" onClick={() => setLogging(true)}>
                {te("manual.open")}
              </Button>
            </div>
          )}
          {upload && logging && (
            <ManualEvent
              contracts={contracts}
              onCreated={(event) => {
                setLogged(true);
                setPending((list) => [{ event }, ...(list ?? [])]);
              }}
              onCancel={() => setLogging(false)}
            />
          )}
          {logged && (
            <p role="status" className="text-sm text-muted">
              {te("manual.added")}
            </p>
          )}
          {pending && (
            <Card data-testid="pending-events" className="space-y-3 p-4">
              <h2 className="font-display text-lg font-semibold">{t("pendingTitle")}</h2>
              {pending.length === 0 ? (
                <p className="text-muted">{t("pendingEmpty")}</p>
              ) : (
                <ul className="space-y-3">
                  {pending.map(({ event, clock }) => (
                    <EventCard
                      key={event.id}
                      event={event}
                      canDecide={decide}
                      clock={clock}
                      showLetter
                      onDecided={(decided, started) =>
                        setPending((list) =>
                          (list ?? []).map((item) =>
                            item.event.id === decided.id
                              ? { event: decided, clock: started }
                              : item,
                          ),
                        )
                      }
                    />
                  ))}
                </ul>
              )}
            </Card>
          )}

          {roleDecide && contracts.length > 0 && (
            <Card className="space-y-2 p-4">
              <h2 className="font-display text-lg font-semibold">{t("contractsTitle")}</h2>
              <ul className="space-y-1 text-sm">
                {contracts.map((c) => (
                  <li key={c.id} className="flex min-h-11 flex-wrap items-center gap-3">
                    <span dir="auto">{c.title}</span>
                    <a
                      href={`/api${noticesApi.dismissedCsvPath(c.id)}`}
                      onClick={(e) => void downloadCsv(e, c.id)}
                      className={link}
                    >
                      {t("dismissedCsv")}
                    </a>
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </>
      )}
    </section>
  );
}
