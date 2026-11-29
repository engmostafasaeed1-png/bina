"use client";

import { useTranslations } from "next-intl";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { useCostLabel } from "@/components/pmo/CostTable";
import { DualDate } from "@/components/pmo/DualDate";
import { EarnedValuePanel } from "@/components/pmo/EarnedValuePanel";
import { FinishTrend } from "@/components/pmo/FinishTrend";
import { LeftOutNotice } from "@/components/pmo/LeftOutNotice";
import { Money } from "@/components/pmo/Money";
import { usePmoText } from "@/components/pmo/reasonText";
import { cell } from "@/components/pmo/ui";
import { Link } from "@/i18n/navigation";
import { projectHref, toolShown } from "@/lib/nav";
import {
  isUnavailable,
  type ChangeRecordCounts,
  type OverviewCost,
  type ProjectOverview,
  type SourceHealth,
  type LinkCounts,
} from "@/lib/overview-api";
import { SNAPSHOT_KINDS, type ContractRole, type TrendPoint } from "@/lib/pmo-api";

import { Stat, Tile } from "./Tile";
import { TileChooser, useHiddenTiles } from "./TileChooser";

/** The cost columns the tile shows, in the Cost screen's order. */
const COST_FIGURES = ["budget", "committed", "actual", "supplier_invoiced"] as const;

function CostFigures({ cost, role }: { cost: OverviewCost; role: ContractRole }) {
  const t = useTranslations("pmo.cost");
  const label = useCostLabel(role);
  const budget = Number(cost.totals.budget);
  // How far each column has gone against the budget (a picture only: the amounts say it).
  const share = (column: (typeof COST_FIGURES)[number]) =>
    budget > 0 ? Math.min(100, Math.max(0, (Number(cost.totals[column]) / budget) * 100)) : 0;
  return (
    <>
      <dl className="grid gap-3 sm:grid-cols-2">
        {COST_FIGURES.map((column) => (
          <div key={column} className="min-w-0">
            <dt className="text-xs text-muted">{label(column)}</dt>
            <dd data-testid={`cost-${column}`} className="font-display text-lg font-medium">
              <Money amount={cost.totals[column]} currency={cost.currency} />
            </dd>
            {column !== "budget" && budget > 0 && (
              <div aria-hidden="true" className="mt-1 h-1.5 rounded-full bg-page">
                <div
                  className="h-1.5 rounded-full bg-lapis"
                  style={{ width: `${share(column).toFixed(1)}%` }}
                />
              </div>
            )}
          </div>
        ))}
      </dl>
      <p className="text-xs text-muted">
        {cost.currency ? t("currency", { currency: cost.currency }) : t("noCurrency")}
      </p>
      <dl className="flex flex-wrap gap-x-6 gap-y-1 text-xs">
        {SNAPSHOT_KINDS.map((kind) => (
          <div key={kind} className="flex gap-2">
            <dt className="text-muted">{t(`asOf.${kind}`)}</dt>
            <dd>{cost.as_of[kind] ? <DualDate value={cost.as_of[kind]} /> : t("notImported")}</dd>
          </div>
        ))}
      </dl>
      <LeftOutNotice leftOut={cost.left_out} />
    </>
  );
}

function ChangeRecords({ records }: { records: ChangeRecordCounts }) {
  const t = useTranslations("overview.tiles.changeRecords");
  if (records.by_status.length === 0) return <p className="text-sm text-muted">{t("empty")}</p>;
  return (
    <>
      <div>
        <p className="mb-1 text-xs text-muted">{t("byStatus")}</p>
        <ul className="divide-y divide-line text-sm">
          {records.by_status.map((s) => (
            <li
              key={s.status ?? ""}
              data-testid="status-row"
              className="flex items-baseline justify-between gap-3 py-1"
            >
              <span dir="auto">{s.status ?? t("noStatus")}</span>
              <span className="font-medium tabular-nums">{s.count}</span>
            </li>
          ))}
        </ul>
      </div>
      <dl className="grid gap-2 sm:grid-cols-2">
        <Stat name="approved" label={t("approved")} value={records.approved} />
        <div className="rounded-[var(--radius-ctl)] bg-page/60 px-3 py-2">
          <dt className="text-xs text-muted">{t("approvedValue")}</dt>
          {records.value.length === 0 ? (
            <dd className="text-sm text-muted">{t("noApprovedValue")}</dd>
          ) : (
            records.value.map((v) => (
              <dd
                key={v.currency ?? ""}
                data-testid="approved-value"
                className="font-display text-lg font-medium"
              >
                <Money amount={v.amount} currency={v.currency} />
              </dd>
            ))
          )}
        </div>
      </dl>
    </>
  );
}

function DataHealth({
  sources,
  links,
  linksHref,
}: {
  sources: readonly SourceHealth[];
  links: LinkCounts;
  linksHref: string;
}) {
  const t = useTranslations("overview.tiles.dataHealth");
  const text = usePmoText();
  return (
    <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
      {sources.length === 0 ? (
        <p className="text-sm text-muted">{t("empty")}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-start text-sm">
            <thead>
              <tr className="border-b border-line text-muted">
                {(["source", "lastImport", "skipped"] as const).map((c) => (
                  <th key={c} scope="col" className={`${cell} font-medium`}>
                    {t(c)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {sources.map((s) => (
                <tr
                  key={s.source}
                  data-testid="source-row"
                  data-source={s.source}
                  className="border-b border-line last:border-b-0"
                >
                  <th scope="row" className={`${cell} font-medium`}>
                    {text.source(s.source)}
                  </th>
                  <td className={cell}>
                    <DualDate value={s.last_import_at} timestamp />
                  </td>
                  <td className={`${cell} tabular-nums ${s.skipped ? "text-on-amber" : ""}`}>
                    {s.skipped ?? "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="space-y-2">
        <p className="text-xs text-muted">{t("links")}</p>
        <dl className="grid grid-cols-2 gap-2">
          <Stat name="proposed" label={t("proposed")} value={links.proposed} alert="soon" />
          <Stat name="confirmed" label={t("confirmed")} value={links.confirmed} />
        </dl>
        <Link
          data-testid="links-link"
          href={linksHref}
          className="inline-block text-sm font-medium text-lapis underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-lapis"
        >
          {t("viewLinks")}
        </Link>
      </div>
    </div>
  );
}

/**
 * The project's eight tiles in spec order (§7.2): finish date trend, earned value, cost against
 * budget, our deadlines, watching the other side, correspondence, change records and data
 * health. Each links to the screen behind it, whose components it reuses. A block the reader
 * may not see (its module not licensed, or cost for a viewer) is left out, with no message.
 */
export function ProjectDashboard({ view }: { view: ProjectOverview }) {
  const t = useTranslations("overview.tiles");
  const tool = (name: Parameters<typeof projectHref>[1]) => projectHref(view.project_id, name);
  // The Cost screen and its figures only for a reader who sees cost (not while loading).
  const costTool = toolShown("cost", useEntitlements().data);
  const cost = costTool && !isUnavailable(view.cost) ? view.cost : null;
  // The project's Deadlines screen (the Deadlines list kept to this project, ruling T8-R1)
  const deadlinesHref = tool("deadlines");
  const trend: TrendPoint[] | null = isUnavailable(view.finish_trend)
    ? null
    : view.finish_trend.map((p, i) => ({
        // the Schedule screen's update number: both come from list_updates' row_number
        number: i + 1,
        data_date: p.data_date,
        finish_date: p.finish,
        // FinishTrend reads the baseline from the first point that carries one
        baseline_finish_date:
          i === 0 && !isUnavailable(view.baseline_finish) ? view.baseline_finish : null,
      }));
  const currency = cost ? cost.currency : null;
  const deadlines = view.deadlines;
  const watching = view.watching;
  const mail = view.correspondence;
  const { hidden, update } = useHiddenTiles();
  const present: { name: string; title: string }[] = [
    trend !== null && "finish",
    !isUnavailable(view.earned_value) && "earnedValue",
    cost && "cost",
    !isUnavailable(deadlines) && "deadlines",
    !isUnavailable(watching) && "watching",
    !isUnavailable(mail) && "correspondence",
    !isUnavailable(view.change_records) && "changeRecords",
    !isUnavailable(view.data_health) && !isUnavailable(view.links) && "dataHealth",
  ]
    .filter((n): n is string => typeof n === "string")
    .map((name) => ({ name, title: t(`${name}.title`) }));
  // A tile hidden in this browser is left out; one that is not there any more is ignored.
  const show = (name: string) => !hidden.includes(name);

  return (
    <div className="space-y-3">
      {present.length > 1 && <TileChooser tiles={present} hidden={hidden} onChange={update} />}
      <div className="grid gap-4 lg:grid-cols-2">
        {trend !== null && show("finish") && (
          <Tile
            name="finish"
            title={t("finish.title")}
            screen={t("finish.screen")}
            href={tool("schedule")}
            wide
          >
            {trend.length > 0 ? (
              <FinishTrend points={trend} hideTitle />
            ) : (
              <p className="text-sm text-muted">{t("finish.empty")}</p>
            )}
          </Tile>
        )}
        {!isUnavailable(view.earned_value) && show("earnedValue") && (
          <Tile
            name="earnedValue"
            title={t("earnedValue.title")}
            screen={t("earnedValue.screen")}
            href={costTool ? tool("cost") : undefined}
          >
            <EarnedValuePanel
              ev={view.earned_value}
              currency={currency}
              hideTitle
              noCost={cost === null}
            />
          </Tile>
        )}
        {cost && show("cost") && (
          <Tile name="cost" title={t("cost.title")} screen={t("cost.screen")} href={tool("cost")}>
            <CostFigures cost={cost} role={view.contract_role} />
          </Tile>
        )}
        {!isUnavailable(deadlines) && show("deadlines") && (
          <Tile
            name="deadlines"
            title={t("deadlines.title")}
            screen={t("deadlines.screen")}
            href={deadlinesHref}
          >
            <dl className="grid grid-cols-2 gap-2">
              <Stat
                name="overdue"
                label={t("deadlines.overdue")}
                value={deadlines.overdue}
                alert="urgent"
              />
              <Stat name="d7" label={t("deadlines.d7")} value={deadlines.d7} alert="soon" />
              <Stat name="d14" label={t("deadlines.d14")} value={deadlines.d14} />
              <Stat name="d30" label={t("deadlines.d30")} value={deadlines.d30} />
            </dl>
            <p className="text-xs text-muted">{t("deadlines.cumulative")}</p>
          </Tile>
        )}
        {!isUnavailable(watching) && show("watching") && (
          <Tile
            name="watching"
            title={t("watching.title")}
            screen={t("watching.screen")}
            href={deadlinesHref}
          >
            <dl className="grid grid-cols-3 gap-2">
              <Stat name="running" label={t("watching.running")} value={watching.running} />
              <Stat name="received" label={t("watching.received")} value={watching.received} />
              <Stat name="late" label={t("watching.late")} value={watching.late} alert="soon" />
            </dl>
            <p className="text-xs text-muted">{t("watching.allReceived")}</p>
          </Tile>
        )}
        {!isUnavailable(mail) && show("correspondence") && (
          <Tile
            name="correspondence"
            title={t("correspondence.title")}
            screen={t("correspondence.screen")}
            href={tool("correspondence")}
          >
            <dl className="grid grid-cols-2 gap-2">
              <Stat
                name="awaiting"
                label={t("correspondence.awaiting")}
                value={mail.awaiting_reply}
              />
              <Stat
                name="mail-overdue"
                label={t("correspondence.overdue")}
                value={mail.overdue}
                alert="urgent"
              />
            </dl>
          </Tile>
        )}
        {!isUnavailable(view.change_records) && show("changeRecords") && (
          <Tile
            name="changeRecords"
            title={t("changeRecords.title")}
            screen={t("changeRecords.screen")}
            href={tool("change-records")}
          >
            <ChangeRecords records={view.change_records} />
          </Tile>
        )}
        {!isUnavailable(view.data_health) && !isUnavailable(view.links) && show("dataHealth") && (
          <Tile
            name="dataHealth"
            title={t("dataHealth.title")}
            screen={t("dataHealth.screen")}
            href={tool("imports")}
            wide
          >
            <DataHealth
              sources={view.data_health}
              links={view.links}
              linksHref={`${tool("imports")}?tab=links`}
            />
          </Tile>
        )}
      </div>
    </div>
  );
}
