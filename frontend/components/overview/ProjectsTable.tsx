"use client";

import { useTranslations } from "next-intl";

import { Avatar } from "@/components/ui/Avatar";
import { Card } from "@/components/ui/Card";
import { DataTable, type Column } from "@/components/ui/DataTable";
import { DRAW_STATUS_TONE } from "@/components/escrow/shared";
import { Pill } from "@/components/ui/Pill";
import { Segmented } from "@/components/ui/Segmented";
import { NavLink } from "@/components/ui/NavLink";
import { isUnavailable, type PortfolioRow } from "@/lib/overview-api";
import {
  cpiOf,
  daysUntil,
  dayTone,
  filterRows,
  scheduleStatus,
  indexString,
  indexText,
  isOverBudget,
  shownColumns,
  spiOf,
  waitingParts,
  waitingTotal,
  type TableFilter,
} from "@/lib/portfolio";
import { SEVERITY_TONE } from "@/components/escrow/EscrowOverview";
import { indexTone, type Tone } from "@/lib/status";

const BAR: Record<"red" | "amber" | "neutral", string> = {
  red: "bg-coral",
  amber: "bg-amber",
  neutral: "bg-green",
};

/** A small bar, `min(100, index x 100)` percent wide, in the index's tone. */
function Bar({ index, tone }: { index: number; tone: "red" | "amber" | "neutral" }) {
  return (
    <span
      aria-hidden="true"
      className="me-2 inline-block h-1.5 w-16 flex-none overflow-hidden rounded-full bg-line align-middle"
    >
      <i
        className={`block h-full rounded-full ${BAR[tone]}`}
        style={{ width: `${Math.max(0, Math.min(100, index * 100))}%` }}
      />
    </span>
  );
}

const ESCROW_RANK = { alert: 3, warn: 2, info: 1, none: 0 } as const;

const MUTED = <span className="text-muted">{"—"}</span>;

/** The projects, in the API's order (worst first), filtered. */
export function ProjectsTable({
  rows,
  filter,
  onFilter,
  now,
}: {
  rows: readonly PortfolioRow[];
  filter: TableFilter;
  onFilter: (filter: TableFilter) => void;
  now: Date;
}) {
  const t = useTranslations("portfolio.table");
  const tw = useTranslations("portfolio.waiting");
  const te = useTranslations("escrow");
  const ts = useTranslations("scheduleStatus");
  const shown = filterRows(rows, filter);
  const cols = shownColumns(rows);

  const scheduleCell = (r: PortfolioRow) => {
    if (isUnavailable(r.spi)) return MUTED;
    const spi = spiOf(r);
    const index = indexText(r.spi);
    const status = scheduleStatus(r);
    const words = status.wordsKey ? ts(status.wordsKey, { days: status.days ?? 0 }) : null;
    const text = words === null ? index : index ? ts("withIndex", { index, words }) : words;
    const figure: React.ReactNode = status.tone ? (
      <Pill tone={status.tone}>{text}</Pill>
    ) : spi === null ? (
      <span className="text-muted">{text}</span>
    ) : (
      text
    );
    return (
      <span className="inline-flex items-center tabular-nums">
        {spi !== null && <Bar index={spi} tone={indexTone(indexString(r.spi))} />}
        {figure}
      </span>
    );
  };

  const costCell = (r: PortfolioRow) => {
    const cpi = cpiOf(r);
    if (cpi === null) {
      return isUnavailable(r.cpi) ? MUTED : <span className="text-muted">{t("noCost")}</span>;
    }
    const tone = indexTone(indexString(r.cpi));
    const index = indexText(r.cpi);
    return (
      <span className="inline-flex items-center tabular-nums">
        <Bar index={cpi} tone={tone} />
        {isOverBudget(r) ? (
          <Pill tone={tone === "red" ? "red" : "amber"}>{t("overBudget", { index })}</Pill>
        ) : (
          index
        )}
      </span>
    );
  };

  const waitingCell = (r: PortfolioRow) => {
    if (waitingTotal(r.waiting) === 0) return <span className="text-muted">{t("nothing")}</span>;
    const first = waitingParts(r.waiting)[0];
    const due = r.waiting.next_due;
    const tone: Tone = due ? dayTone(daysUntil(due, now)) : "lapis";
    return <Pill tone={tone}>{tw(`parts.${first.kind}`, { count: first.count })}</Pill>;
  };

  const escrowCell = (r: PortfolioRow) => {
    const e = r.escrow;
    if (!e) return <span data-testid="escrow-cell">{MUTED}</span>;
    const known = (["info", "warn", "alert"] as const).includes(e.worst_warning?.severity as never);
    const code = e.worst_warning?.code ?? "";
    return (
      <span data-testid="escrow-cell" className="flex flex-wrap items-center gap-2">
        {e.next_draw_status ? (
          <Pill tone={DRAW_STATUS_TONE[e.next_draw_status]}>
            {te(`draws.statuses.${e.next_draw_status}`)}
          </Pill>
        ) : (
          <span className="text-muted">{t("noOpenDraw")}</span>
        )}
        {e.worst_warning && (
          <Pill tone={known ? SEVERITY_TONE[e.worst_warning.severity] : "lapis"}>
            {te(`severity.${known ? e.worst_warning.severity : "info"}`)}
            {": "}
            {te.has(`warnings.short.${code}`)
              ? te(`warnings.short.${code}`)
              : te("warnings.shortOther")}
          </Pill>
        )}
      </span>
    );
  };

  const columns: Column<PortfolioRow>[] = [
    {
      key: "project",
      header: t("columns.project"),
      cell: (r) => (
        <span className="flex items-center gap-3">
          <NavLink
            href={`/projects/${encodeURIComponent(r.project_id)}/overview`}
            transitionName="page-title"
            className="inline-flex min-h-11 items-center gap-3 font-medium hover:text-lapis focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
          >
            <span aria-hidden="true" className="flex-none">
              <Avatar name={r.name} size={36} />
            </span>
            <span dir="auto">{r.name}</span>
          </NavLink>
          <Pill tone="grey">{t(`roles.${r.contract_role}`)}</Pill>
        </span>
      ),
      sortValue: (r) => r.name,
    },
    ...(cols.schedule
      ? [{ key: "schedule", header: t("columns.schedule"), cell: scheduleCell, sortValue: spiOf }]
      : []),
    ...(cols.cost
      ? [{ key: "cost", header: t("columns.cost"), cell: costCell, sortValue: cpiOf }]
      : []),
    ...(cols.notices
      ? [
          {
            key: "notices",
            header: t("columns.notices"),
            cell: (r: PortfolioRow) =>
              typeof r.theirs_received === "number" ? (
                <span className="tabular-nums">{r.theirs_received}</span>
              ) : (
                MUTED
              ),
            sortValue: (r: PortfolioRow) =>
              typeof r.theirs_received === "number" ? r.theirs_received : null,
          },
        ]
      : []),
    ...(cols.escrow
      ? [
          {
            key: "escrow",
            header: t("columns.escrow"),
            cell: escrowCell,
            // The worse warning first; a project with no account goes last.
            sortValue: (r: PortfolioRow) =>
              r.escrow ? 3 - ESCROW_RANK[r.escrow.worst_warning?.severity ?? "none"] : null,
          },
        ]
      : []),
    {
      key: "waiting",
      header: t("columns.waiting"),
      cell: waitingCell,
      // Soonest due first; nothing waiting goes last.
      sortValue: (r) => (waitingTotal(r.waiting) === 0 ? null : (r.waiting.next_due ?? "9999")),
    },
  ];

  return (
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
        <h2 className="font-display text-lg font-semibold">
          {t("title")}{" "}
          {shown.length !== rows.length && (
            <span className="text-sm font-normal text-muted tabular-nums">
              ({t("shown", { shown: shown.length, total: rows.length })})
            </span>
          )}
        </h2>
        <Segmented<"all" | "attention" | "week">
          label={t("filter")}
          value={filter === "attention" || filter === "week" ? filter : "all"}
          options={[
            { value: "all", label: t("all") },
            { value: "attention", label: t("attention") },
            { value: "week", label: t("week") },
          ]}
          onChange={onFilter}
        />
      </div>
      {shown.length === 0 ? (
        <p className="px-5 pb-5 text-muted">{t("empty")}</p>
      ) : (
        <DataTable
          caption={t("caption")}
          columns={columns}
          rows={shown}
          rowKey={(r) => r.project_id}
        />
      )}
    </Card>
  );
}
