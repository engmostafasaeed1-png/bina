"use client";

import { useLocale, useTranslations } from "next-intl";

import { Link } from "@/i18n/navigation";
import type { DeadlineView, Urgency } from "@/lib/notices-api";

/** Urgency is never colour alone: each level has its words and an icon too. */
const URGENCY: Record<Urgency, { className: string; icon: string }> = {
  overdue: { className: "border-urgent bg-urgent text-white", icon: "⛔" },
  le7: { className: "border-urgent bg-surface text-urgent", icon: "⚠" },
  le14: { className: "border-soon bg-soon text-ink", icon: "⏳" },
  later: { className: "border-line bg-surface text-muted", icon: "○" },
};

const HAZARD =
  "repeating-linear-gradient(45deg, var(--color-safety) 0 7px, var(--color-ink) 7px 14px)";

/** The hazard edge marks urgent cards only: due today or within 7 days, not yet overdue. */
export function hasHazardEdge(daysLeft: number): boolean {
  return daysLeft >= 0 && daysLeft <= 7;
}

export function UrgencyBadge({ urgency }: { urgency: Urgency }) {
  const t = useTranslations("deadlines.urgency");
  const { className, icon } = URGENCY[urgency];
  return (
    <span
      data-testid="urgency"
      data-urgency={urgency}
      className={`inline-flex items-center gap-1 rounded-sm border px-1.5 py-0.5 text-xs font-medium ${className}`}
    >
      <span aria-hidden="true">{icon}</span>
      {t(urgency)}
    </span>
  );
}

/** A reminder of this clock gave up: said in words with an icon, never colour alone. */
export function ReminderFailedWarning({ count }: { count: number | undefined }) {
  const t = useTranslations("deadlines");
  if (!count) return null;
  return (
    <p data-testid="reminder-failed" role="status" className="text-sm font-medium text-urgent">
      <span aria-hidden="true">✉✕ </span>
      {t("reminderFailed", { count })}
    </p>
  );
}

/** "3 days left", "Due today" or "Overdue by 2 days". */
export function useDaysLeftText(): (daysLeft: number) => string {
  const t = useTranslations("deadlines");
  return (daysLeft) =>
    daysLeft < 0
      ? t("overdueBy", { count: -daysLeft })
      : daysLeft === 0
        ? t("dueToday")
        : t("daysLeft", { count: daysLeft });
}

type SummaryProps = {
  clock: DeadlineView;
  /** The owner's name from the user directory, if known. */
  ownerName?: string;
};

/**
 * What every deadline shows: clause and title, urgency in colour, words and icon, days left,
 * the due date in both calendars, the stored calculation and the non-working-day warning.
 */
export function DeadlineSummary({ clock, ownerName }: SummaryProps) {
  const t = useTranslations("deadlines");
  const locale = useLocale();
  const daysText = useDaysLeftText();
  return (
    <div className="space-y-1">
      <p className="flex flex-wrap items-center gap-2">
        <Link
          href={`/notices/${clock.id}`}
          className="font-medium text-steel underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-steel"
        >
          <span className="tabular-nums">{t("clause", { clause: clock.clause_ref })}</span>
          <span aria-hidden="true"> · </span>
          <bdi>{clock.title}</bdi>
        </Link>
        <UrgencyBadge urgency={clock.urgency} />
        <span
          data-testid="days-left"
          className={`text-sm font-medium tabular-nums ${clock.days_left < 0 ? "text-urgent" : ""}`}
        >
          {daysText(clock.days_left)}
        </span>
      </p>
      <p className="text-sm tabular-nums">
        {t("due", { date: locale === "ar" ? clock.due_dual_ar : clock.due_dual_en })}
      </p>
      <p className="text-xs text-muted">
        {locale === "ar" ? clock.explanation_ar : clock.explanation_en}
      </p>
      {clock.falls_on_non_working_day && (
        <p data-testid="non-working-day" className="text-sm font-medium">
          <span aria-hidden="true">⚠ </span>
          {t("nonWorkingDay")}
        </p>
      )}
      <ReminderFailedWarning count={clock.failed_reminders} />
      {ownerName && <p className="text-xs text-muted">{t("owner", { name: ownerName })}</p>}
    </div>
  );
}

type CardProps = SummaryProps & { children?: React.ReactNode };

/** One deadline card, with the hazard edge on its inline-start side when it is urgent. */
export function DeadlineCard({ clock, ownerName, children }: CardProps) {
  const hazard = hasHazardEdge(clock.days_left);
  return (
    <li
      data-testid={`deadline-${clock.id}`}
      className={`relative overflow-hidden rounded-sm border bg-surface p-4 ${
        clock.urgency === "overdue" ? "border-urgent" : "border-line"
      } ${hazard ? "ps-6" : ""}`}
    >
      {hazard && (
        <span
          aria-hidden="true"
          data-testid="hazard-edge"
          className="absolute inset-y-0 start-0 w-2"
          style={{ backgroundImage: HAZARD }}
        />
      )}
      <DeadlineSummary clock={clock} ownerName={ownerName} />
      {children}
    </li>
  );
}

/** Deadlines sorted by due date (soonest first; the API's order breaks ties). */
export function byDueDate<T extends { due_date: string }>(rows: T[]): T[] {
  return [...rows].sort((a, b) => a.due_date.localeCompare(b.due_date));
}

type ListProps = {
  clocks: DeadlineView[];
  ownerNames: Record<string, string>;
};

/** Running deadlines, soonest due first. */
export function DeadlineList({ clocks, ownerNames }: ListProps) {
  return (
    <ul className="space-y-3" data-testid="deadline-list">
      {byDueDate(clocks).map((c) => (
        <DeadlineCard key={c.id} clock={c} ownerName={ownerNames[c.owner_user_id]} />
      ))}
    </ul>
  );
}
