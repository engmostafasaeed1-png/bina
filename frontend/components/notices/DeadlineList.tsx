"use client";

import { Inbox } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";

import { Card } from "@/components/ui/Card";
import { ListCard } from "@/components/ui/ListCard";
import { Pill } from "@/components/ui/Pill";
import { Link } from "@/i18n/navigation";
import { isTheirs, type DeadlineView, type Urgency } from "@/lib/notices-api";

import { useDualDate } from "./EventReview";

/** Urgency is never colour alone: each level has its words and an icon too. */
const URGENCY: Record<Urgency, { className: string; icon: string }> = {
  overdue: { className: "border-on-red bg-on-red text-white", icon: "⛔" },
  le7: { className: "border-coral bg-surface text-on-red", icon: "⚠" },
  le14: { className: "border-amber bg-amber text-ink", icon: "⏳" },
  later: { className: "border-line bg-surface text-muted", icon: "○" },
  // Due at once from its event: no countdown, so never "overdue" by days.
  immediate: { className: "border-on-red bg-surface text-on-red", icon: "⚡" },
};

const HAZARD =
  "repeating-linear-gradient(45deg, var(--color-lapis) 0 7px, var(--color-ink) 7px 14px)";

/** The hazard edge marks urgent cards only: due today or within 7 days, not yet overdue. */
export function hasHazardEdge(daysLeft: number | null): boolean {
  return daysLeft !== null && daysLeft >= 0 && daysLeft <= 7;
}

type BadgeProps = {
  urgency: Urgency;
  /** The other side's period: past due it says the period ended, not that we are late. */
  theirs?: boolean;
};

export function UrgencyBadge({ urgency, theirs = false }: BadgeProps) {
  const t = useTranslations("deadlines");
  const { className, icon } = URGENCY[urgency];
  return (
    <span
      data-testid="urgency"
      data-urgency={urgency}
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-medium ${className}`}
    >
      <span aria-hidden="true">{icon}</span>
      {theirs && urgency === "overdue" ? t("periodEnded") : t(`urgency.${urgency}`)}
    </span>
  );
}

/** A reminder of this clock gave up: said in words with an icon, never colour alone. */
export function ReminderFailedWarning({ count }: { count: number | undefined }) {
  const t = useTranslations("deadlines");
  if (!count) return null;
  return (
    <p data-testid="reminder-failed" role="status" className="text-sm font-medium text-on-red">
      <span aria-hidden="true">✉✕ </span>
      {t("reminderFailed", { count })}
    </p>
  );
}

/**
 * "3 days left", "Due today" or "Overdue by 2 days"; past the other side's due date, "Their
 * period ended 2 days ago. No notice recorded." (ruling F14).
 */
export function useDaysLeftText(): (daysLeft: number, theirs?: boolean) => string {
  const t = useTranslations("deadlines");
  return (daysLeft, theirs = false) =>
    daysLeft < 0
      ? t(theirs ? "theirPeriodEnded" : "overdueBy", { count: -daysLeft })
      : daysLeft === 0
        ? t("dueToday")
        : t("daysLeft", { count: daysLeft });
}

/**
 * When the other side's notice came against the end of their period: a count of calendar
 * days, never a verdict. A null `lateBy` means there is no start date to work it out from.
 */
export function useLatenessText(): (lateBy: number | null | undefined) => string {
  const t = useTranslations("clock.lateness");
  return (lateBy) =>
    lateBy === null || lateBy === undefined
      ? t("unknown")
      : lateBy > 0
        ? t("after", { count: lateBy })
        : lateBy < 0
          ? t("before", { count: -lateBy })
          : t("lastDay");
}

/** The lateness line of a received notice, with the advice to check it. */
export function LatenessNote({ lateBy }: { lateBy: number | null | undefined }) {
  const t = useTranslations("clock.lateness");
  const text = useLatenessText();
  return (
    <p data-testid="lateness" className="text-sm">
      <span className="font-medium">{text(lateBy)}</span> {t("check")}
    </p>
  );
}

type SummaryProps = {
  clock: DeadlineView;
  /** The owner's name from the user directory, if known. */
  ownerName?: string;
};

// --- The lines a deadline shows, shared by the summary card and the list's selectable card ---

/** The hazard edge on the inline-start side: it says "act now" (ours, due within 7 days). */
export function HazardEdge({ clock }: { clock: DeadlineView }) {
  // The other side's period never gets it.
  if (isTheirs(clock) || !hasHazardEdge(clock.days_left)) return null;
  return (
    <span
      aria-hidden="true"
      data-testid="hazard-edge"
      className="absolute inset-y-0 start-0 w-2"
      style={{ backgroundImage: HAZARD }}
    />
  );
}

/** The urgency badge and the days left in words (the parent lays them out on one line). */
export function UrgencyAndDaysLeft({ clock }: { clock: DeadlineView }) {
  const daysText = useDaysLeftText();
  const theirs = isTheirs(clock);
  return (
    <>
      {clock.urgency && <UrgencyBadge urgency={clock.urgency} theirs={theirs} />}
      {clock.days_left !== null && (
        <span
          data-testid="days-left"
          className={`text-sm font-medium tabular-nums ${clock.days_left < 0 ? "text-on-red" : ""}`}
        >
          {daysText(clock.days_left, theirs)}
        </span>
      )}
    </>
  );
}

/** A received notice of theirs: when it came, and how that compares with their period. */
export function ReceivedLines({ clock }: { clock: DeadlineView }) {
  const t = useTranslations("deadlines");
  const dual = useDualDate();
  const receivedOn = clock.status === "received" ? (clock.received_on ?? null) : null;
  if (!receivedOn) return null;
  return (
    <>
      <p className="text-sm tabular-nums">
        {t("receivedOn", { date: dual(receivedOn) ?? receivedOn })}
      </p>
      <LatenessNote lateBy={clock.late_by_days} />
    </>
  );
}

export function ProjectLine({ clock }: { clock: DeadlineView }) {
  const t = useTranslations("deadlines");
  if (!clock.project_name) return null;
  return (
    <p data-testid="project-name" className="text-xs text-muted">
      {t("project", { name: clock.project_name })}
    </p>
  );
}

export function OwnerLine({ name }: { name?: string }) {
  const t = useTranslations("deadlines");
  if (!name) return null;
  return <p className="text-xs text-muted">{t("owner", { name })}</p>;
}

/** The due date falls on a non-working day: in words with an icon. */
export function NonWorkingDayWarning({ clock }: { clock: DeadlineView }) {
  const t = useTranslations("deadlines");
  if (!clock.falls_on_non_working_day) return null;
  return (
    <p data-testid="non-working-day" className="text-sm font-medium">
      <span aria-hidden="true">⚠ </span>
      {t("nonWorkingDay")}
    </p>
  );
}

/**
 * What every deadline shows: clause and title, urgency in colour, words and icon, days left,
 * the due date in both calendars, the stored calculation and the non-working-day warning. A
 * received notice of the other side's shows when it came and how that compares with the end
 * of their period instead of a countdown.
 */
export function DeadlineSummary({ clock, ownerName }: SummaryProps) {
  const t = useTranslations("deadlines");
  const locale = useLocale();
  const due = locale === "ar" ? clock.due_dual_ar : clock.due_dual_en;
  return (
    <div className="space-y-1">
      <p className="flex flex-wrap items-center gap-2">
        <Link
          href={`/notices/${clock.id}`}
          className="font-medium text-lapis underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-lapis"
        >
          <span className="tabular-nums">{t("clause", { clause: clock.clause_ref })}</span>
          <span aria-hidden="true"> · </span>
          <bdi>{clock.title}</bdi>
        </Link>
        <UrgencyAndDaysLeft clock={clock} />
      </p>
      <ProjectLine clock={clock} />
      <ReceivedLines clock={clock} />
      <p className="text-sm tabular-nums">{due ? t("due", { date: due }) : t("noStart")}</p>
      <p className="text-xs text-muted">
        {locale === "ar" ? clock.explanation_ar : clock.explanation_en}
      </p>
      <NonWorkingDayWarning clock={clock} />
      <ReminderFailedWarning count={clock.failed_reminders} />
      <OwnerLine name={ownerName} />
    </div>
  );
}

type CardProps = SummaryProps & { children?: React.ReactNode };

/** One deadline card, with the hazard edge on its inline-start side when it is urgent. */
export function DeadlineCard({ clock, ownerName, children }: CardProps) {
  const hazard = !isTheirs(clock) && hasHazardEdge(clock.days_left);
  return (
    <Card
      as="li"
      data-testid={`deadline-${clock.id}`}
      className={`relative overflow-hidden p-4 ${clock.urgency === "overdue" ? "border-coral!" : ""} ${
        hazard ? "ps-6" : ""
      }`}
    >
      <HazardEdge clock={clock} />
      <DeadlineSummary clock={clock} ownerName={ownerName} />
      {children}
    </Card>
  );
}

/**
 * Deadlines sorted by due date (soonest first; the API's order breaks ties), those with no due
 * date last.
 */
export function byDueDate<T extends { due_date: string | null }>(rows: T[]): T[] {
  return [...rows].sort((a, b) =>
    a.due_date === null || b.due_date === null
      ? Number(a.due_date === null) - Number(b.due_date === null)
      : a.due_date.localeCompare(b.due_date),
  );
}

/** The words a deadline's card shows, for the search above the list. */
export function useDeadlineWords(): (
  clock: DeadlineView,
  ownerName?: string,
) => (string | null | undefined)[] {
  const t = useTranslations("deadlines");
  const locale = useLocale();
  const daysText = useDaysLeftText();
  return (clock, ownerName) => {
    const theirs = isTheirs(clock);
    return [
      clock.title,
      t("clause", { clause: clock.clause_ref }),
      clock.project_name,
      ownerName,
      locale === "ar" ? clock.due_dual_ar : clock.due_dual_en,
      clock.urgency
        ? theirs && clock.urgency === "overdue"
          ? t("periodEnded")
          : t(`urgency.${clock.urgency}`)
        : null,
      clock.days_left !== null ? daysText(clock.days_left, theirs) : null,
    ];
  };
}

/**
 * The days-left badge leading a card: the count in the urgency's tones (the words follow on the
 * card, so the badge itself is not read out). A received notice of theirs shows an inbox.
 */
function DaysBadge({ clock }: { clock: DeadlineView }) {
  const tone = clock.urgency
    ? URGENCY[clock.urgency].className
    : "border-line bg-surface text-muted";
  return (
    <span
      aria-hidden="true"
      data-testid="days-badge"
      className={`flex size-11 flex-none items-center justify-center rounded-[var(--radius-ctl)] border text-sm font-semibold tabular-nums ${tone}`}
    >
      {clock.days_left !== null ? (
        Math.abs(clock.days_left)
      ) : clock.status === "received" ? (
        <Inbox className="size-4" />
      ) : (
        "—"
      )}
    </span>
  );
}

type ListCardProps = {
  clock: DeadlineView;
  ownerName?: string;
  href: string;
  selected: boolean | "wide";
};

/** A clock that no longer counts down says so in words (sent, withdrawn). */
const SHOWN_STATUSES: readonly DeadlineView["status"][] = ["sent", "withdrawn"];

/**
 * One deadline as a selectable card: the days-left badge (with the hazard edge when urgent),
 * the title, clause and due date, then the lines every deadline shows (urgency and days left,
 * when their notice came, project, owner and the warnings). The stored calculation is on the
 * clock's General tab.
 */
export function DeadlineListCard({ clock, ownerName, href, selected }: ListCardProps) {
  const t = useTranslations("deadlines");
  const tc = useTranslations("clock.statuses");
  const locale = useLocale();
  const due = locale === "ar" ? clock.due_dual_ar : clock.due_dual_en;
  const counting = clock.urgency !== null || clock.days_left !== null;
  return (
    <ListCard
      testId={`deadline-${clock.id}`}
      href={href}
      selected={selected}
      borderClass={clock.urgency === "overdue" ? "border-coral" : "border-line"}
      leading={
        <>
          <HazardEdge clock={clock} />
          <DaysBadge clock={clock} />
        </>
      }
      title={clock.title}
      sub={
        <span className="tabular-nums">
          {t("clause", { clause: clock.clause_ref })}
          <span aria-hidden="true"> · </span>
          {due ? t("due", { date: due }) : t("noStart")}
        </span>
      }
    >
      <div className="mt-1 flex flex-col gap-1 text-xs">
        {(counting || SHOWN_STATUSES.includes(clock.status)) && (
          <div className="flex flex-wrap items-center gap-2">
            {SHOWN_STATUSES.includes(clock.status) && (
              <span data-testid="card-status">
                <Pill tone={clock.status === "sent" ? "green" : "grey"}>
                  {tc(clock.status)}
                </Pill>
              </span>
            )}
            <UrgencyAndDaysLeft clock={clock} />
          </div>
        )}
        <ReceivedLines clock={clock} />
        <ProjectLine clock={clock} />
        <OwnerLine name={ownerName} />
        <NonWorkingDayWarning clock={clock} />
        <ReminderFailedWarning count={clock.failed_reminders} />
      </div>
    </ListCard>
  );
}

type ListProps = {
  clocks: DeadlineView[];
  ownerNames: Record<string, string>;
  /** Keep the API's order (received notices come newest first) instead of the due date's. */
  keepOrder?: boolean;
  testId?: string;
  /** The clock shown beside the list. */
  selectedId: string | null;
  /** The selection is the default first one, shown beside the list on wide screens only. */
  selectedWide?: boolean;
  /** A card's link: the clock's address, or its selection on a project's Deadlines. */
  hrefFor: (id: string) => string;
};

/** Deadlines as selectable cards, soonest due first unless `keepOrder`. */
export function DeadlineList({
  clocks,
  ownerNames,
  keepOrder = false,
  testId = "deadline-list",
  selectedId,
  selectedWide = false,
  hrefFor,
}: ListProps) {
  return (
    <ul className="flex flex-col gap-2" data-testid={testId}>
      {(keepOrder ? clocks : byDueDate(clocks)).map((c) => (
        <DeadlineListCard
          key={c.id}
          clock={c}
          ownerName={ownerNames[c.owner_user_id]}
          href={hrefFor(c.id)}
          selected={c.id === selectedId && (selectedWide ? "wide" : true)}
        />
      ))}
    </ul>
  );
}
