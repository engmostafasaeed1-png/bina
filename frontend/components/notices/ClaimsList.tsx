"use client";

import { useTranslations } from "next-intl";
import { useEffect, useMemo, useState } from "react";

import { SignInAgainButton } from "@/components/documents/SignInAgainButton";
import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { SeatNotice } from "@/components/licence/SeatNotice";
import { DualDate } from "@/components/pmo/DualDate";
import { Card } from "@/components/ui/Card";
import { BarChart, ChartPanel, Columns, RingChart, countBy } from "@/components/ui/Charts";
import { useWeekBucketsFn } from "@/components/ui/ChartsMore";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { Field } from "@/components/ui/Field";
import { FilterBar } from "@/components/ui/FilterBar";
import { ListSearch } from "@/components/ui/ListSearch";
import { NOTICE } from "@/components/ui/notice";
import { Pill } from "@/components/ui/Pill";
import { Skeleton } from "@/components/ui/Skeleton";
import { SummaryStrip, type SummaryCard } from "@/components/ui/SummaryStrip";
import { Link } from "@/i18n/navigation";
import { claimHref } from "@/lib/nav";
import {
  CLAIM_STATUSES,
  noticesApi,
  useEventError,
  type ClaimStatus,
  type ClaimSummary,
} from "@/lib/notices-api";
import type { Tone } from "@/lib/status";
import { useListFilters, type FilterSpec } from "@/lib/useListFilters";

/** The claims list's filters, kept in the address (`due`: a response falls due within 7 days). */
export const CLAIM_FILTERS = {
  q: { kind: "text" },
  status: { kind: "enum", values: CLAIM_STATUSES },
  late: { kind: "flag" },
  due: { kind: "flag" },
} as const satisfies FilterSpec;

/** The days ahead the "responses due" card looks at. */
export const DUE_SOON_DAYS = 7;

export const STATUS_TONE: Record<ClaimStatus, Tone> = {
  open: "amber",
  under_review: "lapis",
  responded: "green",
  closed: "grey",
};

const isLate = (c: ClaimSummary) => c.late_by_days !== null && c.late_by_days > 0;
const isDueSoon = (c: ClaimSummary) =>
  (c.status === "open" || c.status === "under_review") &&
  c.next_due_days !== null &&
  c.next_due_days >= 0 &&
  c.next_due_days <= DUE_SOON_DAYS;

/** The claims a list's filters keep: title search, status, notified late, response due soon. */
export function filterClaims(
  claims: readonly ClaimSummary[],
  f: Partial<Record<keyof typeof CLAIM_FILTERS, string>>,
): ClaimSummary[] {
  const q = f.q?.trim().toLocaleLowerCase();
  return claims.filter(
    (c) =>
      (!q || c.title.toLocaleLowerCase().includes(q)) &&
      (!f.status || c.status === f.status) &&
      (!f.late || isLate(c)) &&
      (!f.due || isDueSoon(c)),
  );
}

const link =
  "text-lapis underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis";

function Alert({ notice }: { notice: ErrorNotice }) {
  return (
    <p role="alert" dir="auto" className={NOTICE.error}>
      {notice.text}
      {notice.signInAgain && <SignInAgainButton />}
    </p>
  );
}

/**
 * A developer project's claims, the other side's notices to review (the Claims tab of the
 * Contract screen): the figures, the charts, the filters and the table. Days late and dates are
 * evidence; the screen never calls a claim valid or out of time.
 */
export function ClaimsList({ projectId }: { projectId: string }) {
  const t = useTranslations("claims");
  const tc = useTranslations("charts.titles");
  const tFilters = useTranslations("filters");
  const tDeadlines = useTranslations("deadlines");
  const toNotice = useEventError();
  const weekBucketsOf = useWeekBucketsFn();
  const { filters, set, clear, active } = useListFilters(CLAIM_FILTERS);
  const [claims, setClaims] = useState<ClaimSummary[] | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);

  useEffect(() => {
    let cancelled = false;
    noticesApi
      .listClaims(projectId)
      .then((list) => !cancelled && setClaims(list))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [projectId, toNotice]);

  const shown = useMemo(() => filterClaims(claims ?? [], filters), [claims, filters]);
  // The cards count over the claims the search keeps, ignoring their own filters.
  const base = useMemo(() => filterClaims(claims ?? [], { q: filters.q }), [claims, filters.q]);
  const toggle = (name: "status" | "late" | "due", value: string) =>
    set({
      status: null,
      late: null,
      due: null,
      [name]: filters[name] === value ? null : value,
    });

  const summary: SummaryCard[] = [
    {
      key: "open",
      label: t("summary.open"),
      value: base.filter((c) => c.status === "open").length,
      tone: "amber",
      hint: t("summary.openHint"),
      pressed: filters.status === "open",
      onToggle: () => toggle("status", "open"),
    },
    {
      key: "late",
      label: t("summary.late"),
      value: base.filter(isLate).length,
      tone: "red",
      hint: t("summary.lateHint"),
      pressed: filters.late === "1",
      onToggle: () => toggle("late", "1"),
    },
    {
      key: "due",
      label: t("summary.due", { days: DUE_SOON_DAYS }),
      value: base.filter(isDueSoon).length,
      tone: "lapis",
      hint: t("summary.dueHint"),
      pressed: filters.due === "1",
      onToggle: () => toggle("due", "1"),
    },
    {
      key: "days",
      label: t("summary.days"),
      value: base.reduce((n, c) => n + (c.claimed_days ?? 0), 0),
      tone: "grey",
      hint: t("summary.daysHint"),
    },
  ];

  const columns: Column<ClaimSummary>[] = [
    {
      key: "title",
      header: t("columns.title"),
      cell: (c) => (
        <Link href={claimHref(projectId, c.id)} dir="auto" className={link}>
          {c.title}
        </Link>
      ),
      sortValue: (c) => c.title,
    },
    {
      key: "received",
      header: t("columns.received"),
      cell: (c) => (c.received_on ? <DualDate value={c.received_on} /> : t("notStated")),
      cellClass: "tabular-nums",
      sortValue: (c) => c.received_on,
    },
    {
      key: "late",
      header: t("columns.late"),
      cell: (c) =>
        c.late_by_days === null ? (
          <span className="text-muted">{t("notStated")}</span>
        ) : c.late_by_days > 0 ? (
          <Pill tone="amber">{t("daysLate", { count: c.late_by_days })}</Pill>
        ) : (
          <span>{t("daysEarly", { count: Math.abs(c.late_by_days) })}</span>
        ),
      cellClass: "tabular-nums",
      sortValue: (c) => c.late_by_days,
    },
    {
      key: "claimed",
      header: t("columns.claimed"),
      cell: (c) =>
        c.claimed_days === null ? t("notStated") : t("days", { count: c.claimed_days }),
      cellClass: "tabular-nums",
      sortValue: (c) => c.claimed_days,
    },
    {
      key: "next",
      header: t("columns.next"),
      cell: (c) =>
        c.next_due ? (
          <>
            <DualDate value={c.next_due} />
            {c.next_due_days !== null && (
              <span className="block text-xs text-muted">
                {c.next_due_days < 0
                  ? tDeadlines("overdueBy", { count: -c.next_due_days })
                  : c.next_due_days === 0
                    ? tDeadlines("dueToday")
                    : tDeadlines("daysLeft", { count: c.next_due_days })}
              </span>
            )}
          </>
        ) : (
          <span className="text-muted">{t("noResponseDue")}</span>
        ),
      cellClass: "tabular-nums",
      sortValue: (c) => c.next_due,
    },
    {
      key: "status",
      header: t("columns.status"),
      cell: (c) => <Pill tone={STATUS_TONE[c.status]}>{t(`statuses.${c.status}`)}</Pill>,
      sortValue: (c) => CLAIM_STATUSES.indexOf(c.status),
    },
  ];

  return (
    <section className="space-y-6">
      <SeatNotice module="notices_claims" />
      {error && <Alert notice={error} />}
      {!error && claims === null && (
        <Card className="p-4">
          <p role="status" className="sr-only">
            {t("loading")}
          </p>
          <Skeleton lines={4} />
        </Card>
      )}
      {claims && (
        <Card className="overflow-hidden">
          <div className="p-4">
            <h2 className="font-display text-lg font-semibold">{t("title")}</h2>
            <p className="mt-1 text-sm text-muted">{t("intro")}</p>
            {claims.length === 0 && <EmptyState compact title={t("empty")} />}
            {claims.length > 0 && (
              <div className="mt-4 space-y-4">
                <SummaryStrip cards={summary} label={t("summary.label")} />
                <ChartPanel screen="claims">
                  <RingChart
                    title={tc("claimsByStatus")}
                    centre={tc("claims")}
                    testId="chart-claim-status"
                    items={[...countBy(base, (c) => c.status)].map(([status, value]) => ({
                      key: status,
                      label: t(`statuses.${status as ClaimStatus}`),
                      value,
                      tone: STATUS_TONE[status as ClaimStatus],
                      pressed: filters.status === status,
                      onSelect: () => toggle("status", status),
                    }))}
                  />
                  <BarChart
                    title={tc("claimsDaysLate")}
                    testId="chart-claim-late"
                    additive={false}
                    items={base.filter(isLate).map((c) => ({
                      key: c.id,
                      label: c.title,
                      value: c.late_by_days ?? 0,
                      tone: "amber" as const,
                    }))}
                  />
                  <Columns
                    title={tc("claimsDueByWeek")}
                    testId="chart-claim-due"
                    buckets={weekBucketsOf(base.map((c) => c.next_due))}
                  />
                </ChartPanel>
                <FilterBar
                  active={active}
                  onClear={clear}
                  views={{ screen: "claims", keys: [...Object.keys(CLAIM_FILTERS), "sort"] }}
                >
                  <ListSearch
                    label={t("filters.search")}
                    value={filters.q ?? ""}
                    onChange={(q) => set({ q: q || null })}
                  />
                  <Field
                    as="select"
                    label={t("columns.status")}
                    value={filters.status ?? ""}
                    onChange={(e) => set({ status: e.target.value || null })}
                  >
                    <option value="">{tFilters("any")}</option>
                    {CLAIM_STATUSES.map((s) => (
                      <option key={s} value={s}>
                        {t(`statuses.${s}`)}
                      </option>
                    ))}
                  </Field>
                  <label className="flex min-h-11 items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={filters.late === "1"}
                      onChange={(e) => set({ late: e.target.checked ? "1" : null })}
                      className="size-4 accent-lapis"
                    />
                    {t("filters.late")}
                  </label>
                </FilterBar>
                {active && (
                  <p role="status" className="text-sm text-muted tabular-nums">
                    {shown.length === 0
                      ? t("filters.noMatch")
                      : t("filters.shown", { shown: shown.length, total: claims.length })}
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
              rowKey={(c) => c.id}
            />
          )}
        </Card>
      )}
    </section>
  );
}
