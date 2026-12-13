"use client";

import { useTranslations } from "next-intl";

import { CitationList } from "@/components/documents/CitationList";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { Pill } from "@/components/ui/Pill";
import type { Tone } from "@/lib/status";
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

const STATUS_TONE: Record<DutyView["status"], Tone> = {
  proposed: "grey",
  confirmed: "green",
  rejected: "red",
};

export function usePeriodText(): (
  d: Pick<DutyView, "period_value" | "period_unit" | "month_calendar"> & {
    immediate?: boolean;
  },
) => string {
  const t = useTranslations("register");
  return (d) => {
    if (d.immediate) return t("period.immediate");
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
  // The other side's duties read from our side: "Notice they must send", not "Notice to send"
  const kindText = (d: DutyView) => t(isTheirs(d) ? `theirKinds.${d.kind}` : `kinds.${d.kind}`);
  const periodText = usePeriodText();
  const actions = canDecide && !previous;

  const columns: Column<DutyView>[] = [
    {
      key: "clause",
      header: t("columns.clause"),
      cell: (d) => <span className="font-medium whitespace-nowrap">{d.clause_ref}</span>,
      cellClass: "tabular-nums",
      sortValue: (d) => d.clause_ref,
    },
    {
      key: "title",
      header: t("columns.title"),
      cell: (d) => (
        <>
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
              className="mt-1 rounded-[var(--radius-ctl)] border border-s-4 border-line border-s-lapis bg-surface-2 px-2 py-1 text-xs"
            >
              {d.legal_note_code ? (
                t(`legalNote.${d.legal_note_code}`)
              ) : (
                <span dir="auto">{d.legal_note}</span>
              )}
            </p>
          )}
          <p className="mt-1 flex flex-wrap items-center gap-1.5 text-xs">
            {KNOWN_ROLES.includes(d.source_role) && (
              <span className="text-muted">
                {t("fromDocument", { role: t(`roles.${d.source_role}`) })}
              </span>
            )}
            {d.standard_only && <Pill tone="amber">{t("standardOnly")}</Pill>}
          </p>
        </>
      ),
      sortValue: (d) => d.title,
    },
    {
      key: "kind",
      header: t("columns.kind"),
      cell: (d) => kindText(d),
      sortValue: (d) => kindText(d),
    },
    {
      key: "period",
      header: t("columns.period"),
      cell: (d) => <span className="whitespace-nowrap">{periodText(d)}</span>,
    },
    {
      key: "parties",
      header: t("columns.parties"),
      cell: (d) => t("parties", { from: d.from_party ?? "—", to: d.to_party ?? "—" }),
    },
    { key: "owedBy", header: t("columns.owedBy"), cell: (d) => <OwedByText duty={d} /> },
    {
      key: "status",
      header: t("columns.status"),
      cell: (d) => (
        <>
          <Pill tone={STATUS_TONE[d.status]}>{t(`statuses.${d.status}`)}</Pill>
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
        </>
      ),
      sortValue: (d) => t(`statuses.${d.status}`),
    },
    {
      key: "source",
      header: t("columns.source"),
      cell: (d) =>
        d.citations.length > 0 ? (
          <CitationList citations={d.citations} openAtPage />
        ) : (
          <span className="text-muted">{t("noSource")}</span>
        ),
    },
    ...(actions
      ? [
          {
            key: "actions",
            header: t("columns.actions"),
            cell: (d: DutyView) =>
              d.status === "proposed" ? <DutyReview duty={d} onDecided={onDecided} /> : null,
          } satisfies Column<DutyView>,
        ]
      : []),
  ];

  return (
    <DataTable
      caption={previous ? t("previousTitle") : t("tableCaption")}
      columns={columns}
      rows={duties}
      rowKey={(d) => d.id}
      sortParam={previous ? "previousSort" : "sort"}
    />
  );
}
