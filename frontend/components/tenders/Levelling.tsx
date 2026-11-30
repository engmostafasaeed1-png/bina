"use client";

import { useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import { DualDate } from "@/components/pmo/DualDate";
import { Money } from "@/components/pmo/Money";
import { Notice } from "@/components/pmo/ui";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { BarChart } from "@/components/ui/Charts";
import { GroupedBars, StackedBars } from "@/components/ui/ChartsMore";
import { TABLE_CLASS, TD_CLASS, TFOOT_ROW_CLASS, TH_CLASS } from "@/components/ui/DataTable";
import { SkeletonCards } from "@/components/ui/Skeleton";
import { useOwnerNames } from "@/lib/notices-api";
import type { Tone } from "@/lib/status";
import {
  tendersApi,
  useTenderError,
  worstFlag,
  type BidColumn,
  type Flag,
  type LevellingItem,
  type LevellingView,
  type PlugBasis,
  type PlugCell,
  type PlugView,
  type RateCell,
  type Severity,
  type TenderView,
} from "@/lib/tenders-api";

import { ExplainOutliers } from "./ExplainOutliers";
import { BenchmarkSource, SeverityPill, useNumber, useRankingCheckText } from "./parts";

/** A cell's tone from its worst flag: high red, medium amber, low a subtle tint. */
export const FLAG_CELL: Record<Severity, string> = {
  high: "bg-tint-red text-on-red",
  medium: "bg-tint-amber text-on-amber",
  low: "bg-tint-grey",
};

const SECTION_TONES: readonly Tone[] = ["lapis", "green", "amber", "grey", "red"];

/** A missing rate, as the rules see it: a quantity above 0 and no rate (blank or text). */
export const isMissing = (item: LevellingItem, cell: RateCell | undefined) =>
  Number(item.quantity ?? 0) > 0 && (cell === undefined || cell.rate === null);

/** A manual plug's rate as typed: up to 4 decimal places, not negative. */
const RATE_PATTERN = /^\d+(\.\d{1,4})?$/;

type PlugTarget = { item: LevellingItem; bid: BidColumn };
type PlugActions = {
  canEdit: boolean;
  busy: boolean;
  onPlug: (target: PlugTarget) => void;
  onRemove: (plug: PlugCell) => void;
};

/** The flags that still count on a whole bid or a cell (a dismissed finding does not). */
const counted = (flags: readonly Flag[] | undefined) =>
  (flags ?? []).filter((f) => f.status !== "dismissed");

/**
 * The levelling table: one row per BOQ item, one rate column per bid (a cell takes the tone of
 * its worst flag, and its tooltip gives the figures), the bidders' median and the benchmark
 * with its source. Below it the stated, corrected and normalised totals and the findings on a
 * whole bid, then the charts. Every figure comes from the API (`app/tenders/rules.py`); an
 * editor runs the rules again with "Run rules".
 *
 * An editor can plug a missing rate (from the item's median, its benchmark, or a typed rate
 * with a note) and remove the plug. A plugged cell shows the plug in italics with a "plugged"
 * marker, never as the bid's rate; the plugs count in the normalised total only. Once the
 * tender is awarded or cancelled its plugs are final (ruling R14). Under the table every reader
 * sees the plug history: who plugged or removed what, and when.
 */
export function LevellingTab({ tender, canEdit }: { tender: TenderView; canEdit: boolean }) {
  const t = useTranslations("tenders.levelling");
  const toNotice = useTenderError();
  const [view, setView] = useState<LevellingView | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const [running, setRunning] = useState(false);
  const [target, setTarget] = useState<PlugTarget | null>(null);
  const [plugBusy, setPlugBusy] = useState(false);
  // Each request for the table takes the next number; only the latest one may set the view or
  // the error, so a first load that answers after "Run rules" never replaces the newer run.
  const latest = useRef(0);

  useEffect(() => {
    const mine = ++latest.current;
    tendersApi
      .getLevelling(tender.id)
      .then((v) => mine === latest.current && setView(v))
      .catch((err) => mine === latest.current && setError(toNotice(err)));
    return () => {
      if (mine === latest.current) latest.current += 1; // unmounted or a new tender: ignore it
    };
  }, [tender.id, toNotice]);

  /** Set the view from `call` unless a newer request was made meanwhile. */
  const load = async (call: () => Promise<LevellingView>): Promise<boolean> => {
    const mine = ++latest.current;
    setError(null);
    try {
      const v = await call();
      if (mine !== latest.current) return false;
      setView(v);
      return true;
    } catch (err) {
      if (mine === latest.current) setError(toNotice(err));
      return false;
    }
  };

  const run = async () => {
    setRunning(true);
    try {
      await load(() => tendersApi.runLevelling(tender.id));
    } finally {
      setRunning(false);
    }
  };

  const plugWith = async (call: () => Promise<LevellingView>) => {
    setPlugBusy(true);
    try {
      if (await load(call)) setTarget(null);
    } finally {
      setPlugBusy(false);
    }
  };

  const decided = tender.status === "awarded" || tender.status === "cancelled";
  const canPlug = canEdit && !decided;
  const actions: PlugActions = {
    canEdit: canPlug,
    busy: plugBusy,
    onPlug: (next) => {
      setError(null);
      setTarget(next);
    },
    onRemove: (plug) => void plugWith(() => tendersApi.removePlug(plug.id)),
  };

  return (
    <div className="space-y-4">
      <Card as="section" className="space-y-4 p-5" aria-labelledby="levelling-heading">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-prose space-y-1">
            <h2 id="levelling-heading" className="font-display text-lg font-semibold">
              {t("heading")}
            </h2>
            <p className="text-sm text-muted">{t("intro")}</p>
          </div>
          {canEdit && !decided && (
            <Button
              kind="brass"
              onClick={run}
              disabled={running || view === null || view.bids.length === 0}
            >
              {running ? t("running") : t("run")}
            </Button>
          )}
        </div>
        {error && <Notice notice={error} />}
        {view === null && !error && (
          <>
            <p role="status" className="sr-only">
              {t("loading")}
            </p>
            <SkeletonCards />
          </>
        )}
        {view !== null && view.bids.length === 0 && (
          <p className="text-sm text-muted">{t("noBids")}</p>
        )}
        {view !== null && view.bids.length > 0 && (
          <>
            <p className="text-sm text-muted" role="status">
              {t("open", { n: String(view.open_findings) })}
            </p>
            {canPlug && target && (
              <PlugForm
                key={`${target.item.id}:${target.bid.bid_id}`}
                target={target}
                busy={plugBusy}
                onCancel={() => setTarget(null)}
                onSave={(basis, rate, note) =>
                  void plugWith(() =>
                    tendersApi.addPlug(tender.id, {
                      bid_id: target.bid.bid_id,
                      boq_item_id: target.item.id,
                      basis,
                      ...(basis === "manual" ? { rate, note } : {}),
                    }),
                  )
                }
              />
            )}
            <LevellingTable view={view} actions={actions} />
            <PlugHistory tenderId={tender.id} view={view} />
          </>
        )}
      </Card>
      {view !== null && view.bids.length > 0 && (
        <ExplainOutliers tender={tender} canEdit={canEdit} />
      )}
      {view !== null && view.bids.length > 0 && <LevellingCharts view={view} />}
    </div>
  );
}

/**
 * Every plug of the tender, removed ones too, newest first: who plugged which cell at what
 * rate, and who removed it ("system" when a bid import priced the cell). People are named
 * from the user directory, never by id or email (as ruling R17). Read again whenever the table
 * changes.
 */
function PlugHistory({ tenderId, view }: { tenderId: string; view: LevellingView }) {
  const t = useTranslations("tenders.levelling.history");
  const tBasis = useTranslations("tenders.plugBasis");
  const number = useNumber();
  const owners = useOwnerNames();
  const [plugs, setPlugs] = useState<PlugView[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    tendersApi
      .listPlugs(tenderId)
      .then((p) => !cancelled && setPlugs(p))
      .catch(() => !cancelled && setPlugs(null));
    return () => {
      cancelled = true;
    };
  }, [tenderId, view]);

  if (plugs === null) return null;
  const names = new Map(view.bids.map((b) => [b.bid_id, b.name]));
  const items = new Map(view.items.map((i) => [i.id, i.ref ?? number(i.seq)]));
  const who = (user: string | null) =>
    user === "system" ? t("system") : (user && owners[user]) || t("someone");
  return (
    <section aria-labelledby="plug-history-heading" className="space-y-2">
      <h3 id="plug-history-heading" className="text-sm font-semibold">
        {t("heading")}
      </h3>
      {plugs.length === 0 ? (
        <p className="text-sm text-muted">{t("empty")}</p>
      ) : (
        <ul className="space-y-1 text-sm" data-testid="plug-history">
          {[...plugs].reverse().map((p) => (
            <li key={p.id} data-testid="plug-history-entry" className="space-y-0.5">
              <p>
                <span dir="auto">
                  {t("added", {
                    who: who(p.created_by),
                    name: names.get(p.bid_id) ?? "",
                    item: items.get(p.boq_item_id) ?? "",
                    rate: number(p.rate),
                    basis: tBasis(p.basis),
                  })}
                </span>
                {" · "}
                <DualDate value={p.created_at} timestamp />
              </p>
              {p.note && (
                <p dir="auto" className="text-xs text-muted">
                  {p.note}
                </p>
              )}
              {p.removed_at && (
                <p className="text-xs text-muted">
                  {t("removed", { who: who(p.removed_by) })}
                  {" · "}
                  <DualDate value={p.removed_at} timestamp />
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** The plug of one missing rate: its basis, and for a manual plug the rate and a note. */
function PlugForm({
  target,
  busy,
  onCancel,
  onSave,
}: {
  target: PlugTarget;
  busy: boolean;
  onCancel: () => void;
  onSave: (basis: PlugBasis, rate: string, note: string) => void;
}) {
  const t = useTranslations("tenders.levelling.plug");
  const tBasis = useTranslations("tenders.plugBasis");
  const number = useNumber();
  const { item, bid } = target;
  const benchmark =
    item.benchmark && item.benchmark.source !== "ai_estimate" ? item.benchmark : null;
  const offered: { basis: PlugBasis; rate: string | null }[] = [
    { basis: "median", rate: item.median },
    { basis: "benchmark", rate: benchmark?.rate ?? null },
    { basis: "manual", rate: null },
  ];
  const [basis, setBasis] = useState<PlugBasis>(
    item.median !== null ? "median" : benchmark ? "benchmark" : "manual",
  );
  const [rate, setRate] = useState("");
  const [note, setNote] = useState("");
  const [invalid, setInvalid] = useState(false);

  const save = () => {
    if (basis === "manual" && (!RATE_PATTERN.test(rate.trim()) || note.trim() === "")) {
      setInvalid(true);
      return;
    }
    setInvalid(false);
    onSave(basis, rate.trim(), note.trim());
  };

  return (
    <div
      role="group"
      aria-labelledby="plug-heading"
      className="space-y-3 rounded-[var(--radius-ctl)] border border-line bg-surface-2 p-4"
      data-testid="plug-form"
    >
      <p id="plug-heading" className="font-medium">
        {t("heading", { name: bid.name, item: item.ref ?? number(item.seq) })}
      </p>
      <p className="text-sm text-muted">{t("intro")}</p>
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium">{t("basis")}</legend>
        {offered.map((o) => {
          const unavailable = o.basis !== "manual" && o.rate === null;
          return (
            <label key={o.basis} className="flex items-center gap-2 text-sm">
              <input
                type="radio"
                name="plug-basis"
                value={o.basis}
                checked={basis === o.basis}
                disabled={unavailable}
                onChange={() => setBasis(o.basis)}
              />
              <span>
                {tBasis(o.basis)}
                {o.rate !== null && (
                  <span className="text-muted tabular-nums"> · {number(o.rate)}</span>
                )}
                {unavailable && <span className="text-muted"> · {t("unavailable")}</span>}
              </span>
            </label>
          );
        })}
      </fieldset>
      {basis === "manual" && (
        <div className="flex flex-wrap items-start gap-3">
          <Field
            label={t("rate")}
            type="text"
            inputMode="decimal"
            value={rate}
            onChange={(e) => setRate(e.target.value)}
            wrapperClassName="max-w-40"
          />
          <Field
            as="textarea"
            label={t("note")}
            hint={t("noteHint")}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            maxLength={1000}
            rows={2}
            wrapperClassName="min-w-64 flex-1"
          />
        </div>
      )}
      {invalid && (
        <p role="alert" className="text-sm text-on-red">
          {t("invalid")}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button kind="brass" onClick={save} disabled={busy}>
          {busy ? t("saving") : t("save")}
        </Button>
        <Button kind="ghost" onClick={onCancel} disabled={busy}>
          {t("cancel")}
        </Button>
      </div>
    </div>
  );
}

function LevellingTable({ view, actions }: { view: LevellingView; actions: PlugActions }) {
  const t = useTranslations("tenders.levelling");
  const tKinds = useTranslations("tenders.kinds");
  const rankingText = useRankingCheckText();
  /** An unbalanced flag's tooltip: the ranking check, when the API gives one for the bid. */
  const flagTip = (f: Flag, b: BidColumn) => {
    const check = f.kind === "unbalanced" ? view.ranking_checks?.[b.bid_id] : undefined;
    if (!check) return undefined;
    const { line, totals } = rankingText(check, b.name, view.currency);
    return `${line}\n${totals}`;
  };
  return (
    <div className="overflow-x-auto">
      <table className={TABLE_CLASS} data-testid="levelling-table">
        <caption className="sr-only">{t("caption")}</caption>
        <thead>
          <tr>
            <th scope="col" className={TH_CLASS}>
              {t("columns.item")}
            </th>
            <th scope="col" className={TH_CLASS}>
              {t("columns.description")}
            </th>
            <th scope="col" className={`${TH_CLASS} text-end`}>
              {t("columns.quantity")}
            </th>
            {view.bids.map((b) => (
              <th key={b.bid_id} scope="col" className={`${TH_CLASS} text-end`}>
                <span dir="auto">{b.name}</span>
              </th>
            ))}
            <th scope="col" className={`${TH_CLASS} text-end`}>
              {t("columns.median")}
            </th>
            <th scope="col" className={TH_CLASS}>
              {t("columns.benchmark")}
            </th>
          </tr>
        </thead>
        <tbody>
          {view.items.map((item) => (
            <ItemRow key={item.id} item={item} bids={view.bids} actions={actions} />
          ))}
        </tbody>
        <tfoot>
          <tr className={TFOOT_ROW_CLASS}>
            <th scope="row" colSpan={3} className={`${TD_CLASS} text-start`}>
              {t("stated")}
            </th>
            {view.bids.map((b) => (
              <td key={b.bid_id} className={`${TD_CLASS} text-end`} data-testid="total-stated">
                <Money amount={view.totals[b.bid_id]?.stated} currency={view.currency} />
              </td>
            ))}
            <td className={TD_CLASS} colSpan={2} />
          </tr>
          <tr className={TFOOT_ROW_CLASS}>
            <th scope="row" colSpan={3} className={`${TD_CLASS} text-start`}>
              {t("corrected")}
            </th>
            {view.bids.map((b) => (
              <td key={b.bid_id} className={`${TD_CLASS} text-end`} data-testid="total-corrected">
                <Money amount={view.totals[b.bid_id]?.corrected} currency={view.currency} />
              </td>
            ))}
            <td className={TD_CLASS} colSpan={2} />
          </tr>
          <tr className={TFOOT_ROW_CLASS}>
            <th scope="row" colSpan={3} className={`${TD_CLASS} text-start`}>
              {t("normalised")}
              <span className="block text-xs font-normal text-muted">{t("normalisedHint")}</span>
            </th>
            {view.bids.map((b) => (
              <td key={b.bid_id} className={`${TD_CLASS} text-end`} data-testid="total-normalised">
                <Money amount={view.totals[b.bid_id]?.normalised} currency={view.currency} />
              </td>
            ))}
            <td className={TD_CLASS} colSpan={2} />
          </tr>
          <tr>
            <th scope="row" colSpan={3} className={`${TD_CLASS} text-start font-normal`}>
              {t("bidFlags")}
            </th>
            {view.bids.map((b) => (
              <td key={b.bid_id} className={`${TD_CLASS} text-end`}>
                <span className="flex flex-wrap justify-end gap-1">
                  {counted(view.bid_flags[b.bid_id]).map((f) => (
                    <span
                      key={f.finding_id}
                      className="inline-flex items-center gap-1 text-xs"
                      title={flagTip(f, b)}
                      data-testid="bid-flag"
                    >
                      <SeverityPill severity={f.severity} />
                      {tKinds(f.kind)}
                    </span>
                  ))}
                </span>
              </td>
            ))}
            <td className={TD_CLASS} colSpan={2} />
          </tr>
        </tfoot>
      </table>
    </div>
  );
}

function ItemRow({
  item,
  bids,
  actions,
}: {
  item: LevellingItem;
  bids: BidColumn[];
  actions: PlugActions;
}) {
  const t = useTranslations("tenders.levelling");
  const tBasis = useTranslations("tenders.plugBasis");
  const tKinds = useTranslations("tenders.kinds");
  const tSeverity = useTranslations("tenders.severity");
  const number = useNumber();
  const source = item.benchmark?.source ?? null;
  return (
    <tr data-testid="levelling-row">
      <td className={TD_CLASS}>{item.ref ?? number(item.seq)}</td>
      <td className={TD_CLASS}>
        <span dir="auto">{item.description}</span>
        {item.section && (
          <span dir="auto" className="block text-xs text-muted">
            {item.section}
          </span>
        )}
      </td>
      <td className={`${TD_CLASS} text-end tabular-nums`}>
        {number(item.quantity)} {item.unit ? <span dir="auto">{item.unit}</span> : null}
      </td>
      {bids.map((b) => {
        const cell = item.rates[b.bid_id];
        const flags = counted(item.flags[b.bid_id]);
        const worst = worstFlag(flags, source);
        const missing = isMissing(item, cell);
        const plug = missing ? (item.plugs[b.bid_id] ?? null) : null;
        const tip = [
          `${t("tip.rate")}: ${cell?.rate != null ? number(cell.rate) : (cell?.note ?? t("tip.none"))}`,
          cell?.amount != null ? `${t("tip.amount")}: ${number(cell.amount)}` : null,
          cell?.corrected_amount != null
            ? `${t("tip.corrected")}: ${number(cell.corrected_amount)}`
            : null,
          item.median != null ? `${t("tip.median")}: ${number(item.median)}` : null,
          item.benchmark ? `${t("tip.benchmark")}: ${number(item.benchmark.rate)}` : null,
          plug ? `${t("tip.plugged", { basis: tBasis(plug.basis) })}: ${number(plug.rate)}` : null,
          plug?.note ? `${t("tip.plugNote")}: ${plug.note}` : null,
          ...flags.map((f) => `${tKinds(f.kind)} (${tSeverity(f.severity)})`),
        ]
          .filter(Boolean)
          .join("\n");
        return (
          <td
            key={b.bid_id}
            className={`${TD_CLASS} text-end tabular-nums ${worst ? FLAG_CELL[worst] : ""}`}
            title={tip}
            data-testid="rate-cell"
            data-flag={worst ?? undefined}
            data-plugged={plug ? plug.basis : undefined}
          >
            {cell?.rate != null ? (
              number(cell.rate)
            ) : cell?.note ? (
              <span dir="auto" className="text-xs">
                {cell.note}
              </span>
            ) : plug ? null : (
              <span aria-label={t("tip.none")}>—</span>
            )}
            {plug && (
              <span className="block" data-testid="plugged-rate">
                <span className="italic">{number(plug.rate)}</span>{" "}
                <span className="text-xs text-muted">
                  {t("plug.marker", { basis: tBasis(plug.basis) })}
                </span>
              </span>
            )}
            {missing && actions.canEdit && (
              <button
                type="button"
                className="block w-full cursor-pointer text-end text-xs text-lapis underline disabled:cursor-not-allowed disabled:opacity-50"
                disabled={actions.busy}
                onClick={() => (plug ? actions.onRemove(plug) : actions.onPlug({ item, bid: b }))}
                aria-label={t(plug ? "plug.removeFor" : "plug.plugFor", {
                  name: b.name,
                  item: item.ref ?? number(item.seq),
                })}
              >
                {t(plug ? "plug.remove" : "plug.action")}
              </button>
            )}
          </td>
        );
      })}
      <td className={`${TD_CLASS} text-end tabular-nums`}>{number(item.median)}</td>
      {/* The benchmark is never coloured: it is the reference, not a finding. */}
      <td className={TD_CLASS} data-testid="benchmark-cell">
        {item.benchmark ? (
          <span className="flex flex-col">
            <span className="tabular-nums">{number(item.benchmark.rate)}</span>
            <BenchmarkSource source={item.benchmark.source} asOf={item.benchmark.as_of} />
          </span>
        ) : (
          <span className="text-muted">{t("noBenchmark")}</span>
        )}
      </td>
    </tr>
  );
}

function LevellingCharts({ view }: { view: LevellingView }) {
  const t = useTranslations("tenders.levelling.charts");
  const number = useNumber();
  const tSections = useTranslations("tenders.levelling");
  const totals = view.bids.map((b) => ({
    key: b.bid_id,
    label: b.name,
    values: [
      Number(view.totals[b.bid_id]?.stated ?? 0),
      Number(view.totals[b.bid_id]?.corrected ?? 0),
      Number(view.totals[b.bid_id]?.normalised ?? 0),
    ],
  }));
  const sections = view.sections.map((s, i) => ({
    key: `${s.first_seq}`,
    label: s.section ?? tSections("noSection"),
    tone: SECTION_TONES[i % SECTION_TONES.length],
  }));
  const bySection = view.bids.map((b) => ({
    key: b.bid_id,
    label: b.name,
    values: view.sections.map((s) => Number(s.totals[b.bid_id] ?? 0)),
  }));
  const findings = view.bids.map((b) => ({
    key: b.bid_id,
    label: b.name,
    tone: "amber" as Tone,
    value:
      counted(view.bid_flags[b.bid_id]).length +
      view.items.reduce((n, i) => n + counted(i.flags[b.bid_id]).length, 0),
  }));
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <GroupedBars
        title={t("totals")}
        testId="chart-totals"
        series={[
          { key: "stated", label: t("stated"), tone: "grey" },
          { key: "corrected", label: t("corrected"), tone: "lapis" },
          { key: "normalised", label: t("normalised"), tone: "amber" },
        ]}
        rows={totals}
        format={(v) => number(v)}
      />
      <StackedBars
        title={t("sections")}
        testId="chart-sections"
        series={sections}
        rows={bySection}
      />
      <BarChart title={t("findings")} testId="chart-findings" items={findings} />
      {view.sections.length > 0 && <SectionIndexTable view={view} />}
    </div>
  );
}

/** Each bid's section total over the section's median (1 is the median). */
function SectionIndexTable({ view }: { view: LevellingView }) {
  const t = useTranslations("tenders.levelling");
  const number = useNumber();
  return (
    <Card className="overflow-x-auto p-4 lg:col-span-3">
      <table className={TABLE_CLASS}>
        <caption className="pb-2 text-start font-semibold">{t("sectionIndex")}</caption>
        <thead>
          <tr>
            <th scope="col" className={TH_CLASS}>
              {t("columns.section")}
            </th>
            {view.bids.map((b) => (
              <th key={b.bid_id} scope="col" className={`${TH_CLASS} text-end`}>
                <span dir="auto">{b.name}</span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {view.sections.map((s) => (
            <tr key={s.first_seq}>
              <th scope="row" className={`${TD_CLASS} text-start font-normal`}>
                <span dir="auto">{s.section ?? t("noSection")}</span>
              </th>
              {view.bids.map((b) => (
                <td key={b.bid_id} className={`${TD_CLASS} text-end tabular-nums`}>
                  {number(s.index[b.bid_id])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}
