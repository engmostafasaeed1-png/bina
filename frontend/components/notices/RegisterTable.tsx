"use client";

import { useTranslations } from "next-intl";

import { CitationList } from "@/components/documents/CitationList";
import { DOCUMENT_ROLES, isTheirs, type DutyView } from "@/lib/notices-api";

import { DutyReview } from "./DutyReview";

type Props = {
  duties: DutyView[];
  /** The user may confirm or reject (a UI hint: the API checks the role again). */
  canDecide: boolean;
  onDecided: (duty: DutyView) => void;
  /** Duties confirmed in earlier register versions: read only, labelled with their version. */
  previous?: boolean;
};

const COLUMNS = [
  "clause",
  "title",
  "kind",
  "period",
  "parties",
  "owedBy",
  "status",
  "source",
] as const;

/** "Us" or "Other side"; a duty whose owing party was not stated is said to be treated as ours. */
export function OwedByText({ duty }: { duty: Pick<DutyView, "owed_by" | "owing_party"> }) {
  const t = useTranslations("register.owedBy");
  return (
    <span data-testid="owed-by">
      {t(isTheirs(duty) ? "other_side" : "us")}
      {duty.owing_party === null && !isTheirs(duty) && (
        <span className="block text-xs text-muted">{t("notStated")}</span>
      )}
    </span>
  );
}
const KNOWN_ROLES: readonly string[] = DOCUMENT_ROLES;

const STATUS_CLASS: Record<DutyView["status"], string> = {
  proposed: "border-line text-muted",
  confirmed: "border-green text-on-green",
  rejected: "border-coral text-on-red",
};

export function usePeriodText(): (
  d: Pick<DutyView, "period_value" | "period_unit" | "month_calendar">,
) => string {
  const t = useTranslations("register");
  return (d) => {
    if (d.period_value === null || d.period_unit === null) return t("period.none");
    const period = t(`period.${d.period_unit}`, { count: d.period_value });
    return d.period_unit === "months" && d.month_calendar
      ? t("period.withCalendar", { period, calendar: t(`calendars.${d.month_calendar}`) })
      : period;
  };
}

/** The notice register: one row per duty, with its cited source and, for deciders, actions. */
export function RegisterTable({ duties, canDecide, onDecided, previous = false }: Props) {
  const t = useTranslations("register");
  const periodText = usePeriodText();
  const actions = canDecide && !previous;

  return (
    <div className="overflow-x-auto rounded-sm bg-surface">
      <table className="w-full text-start text-sm">
        <thead>
          <tr className="border-b border-line text-muted">
            {COLUMNS.map((c) => (
              <th key={c} scope="col" className="px-3 py-3 text-start font-medium">
                {t(`columns.${c}`)}
              </th>
            ))}
            {actions && (
              <th scope="col" className="px-3 py-3 text-start font-medium">
                {t("columns.actions")}
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {duties.map((d) => (
            <tr key={d.id} className="border-b border-line align-top last:border-b-0">
              <td className="px-3 py-3 font-medium whitespace-nowrap tabular-nums">
                {d.clause_ref}
              </td>
              <td className="px-3 py-3">
                <p dir="auto" className="font-medium">
                  {d.title}
                </p>
                {d.trigger_text && (
                  <p dir="auto" className="mt-1 text-muted">
                    {d.trigger_text}
                  </p>
                )}
                {d.awareness_rule && (
                  <p className="mt-1 text-xs text-muted">
                    {t("awareness")} <span dir="auto">{d.awareness_rule}</span>
                  </p>
                )}
                {d.consequence && (
                  <p className="mt-1 text-xs">
                    <span className="font-medium">{t("consequence")}</span>{" "}
                    <span dir="auto">{d.consequence}</span>
                  </p>
                )}
                {d.follow_on_refs.length > 0 && (
                  <p className="mt-1 text-xs text-muted">
                    {t("followOn")} <span dir="auto">{d.follow_on_refs.join(", ")}</span>
                  </p>
                )}
                {(d.legal_note_code || d.legal_note) && (
                  <p
                    data-testid="legal-note"
                    className="mt-1 rounded-sm border-s-4 border-s-lapis bg-page px-2 py-1 text-xs"
                  >
                    {d.legal_note_code ? (
                      t(`legalNote.${d.legal_note_code}`)
                    ) : (
                      <span dir="auto">{d.legal_note}</span>
                    )}
                  </p>
                )}
                <p className="mt-1 flex flex-wrap gap-1.5 text-xs">
                  {KNOWN_ROLES.includes(d.source_role) && (
                    <span className="text-muted">
                      {t("fromDocument", { role: t(`roles.${d.source_role}`) })}
                    </span>
                  )}
                  {d.standard_only && (
                    <span className="rounded-sm border border-amber px-1.5 text-text">
                      {t("standardOnly")}
                    </span>
                  )}
                </p>
              </td>
              <td className="px-3 py-3">{t(`kinds.${d.kind}`)}</td>
              <td className="px-3 py-3 whitespace-nowrap">{periodText(d)}</td>
              <td className="px-3 py-3">
                {t("parties", { from: d.from_party ?? "—", to: d.to_party ?? "—" })}
              </td>
              <td className="px-3 py-3">
                <OwedByText duty={d} />
              </td>
              <td className="px-3 py-3">
                <span
                  className={`rounded-sm border px-1.5 py-0.5 text-xs ${STATUS_CLASS[d.status]}`}
                >
                  {t(`statuses.${d.status}`)}
                </span>
                {previous && (
                  <p className="mt-1 text-xs text-muted">
                    {t("previousVersion", { version: d.version })}
                  </p>
                )}
                {d.status === "rejected" && d.reject_reason && (
                  <p dir="auto" className="mt-1 text-xs text-muted">
                    {t("rejectedBecause", { reason: d.reject_reason })}
                  </p>
                )}
              </td>
              <td className="px-3 py-3">
                {d.citations.length > 0 ? (
                  <CitationList citations={d.citations} openAtPage />
                ) : (
                  <span className="text-muted">{t("noSource")}</span>
                )}
              </td>
              {actions && (
                <td className="px-3 py-3">
                  {d.status === "proposed" && <DutyReview duty={d} onDecided={onDecided} />}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
