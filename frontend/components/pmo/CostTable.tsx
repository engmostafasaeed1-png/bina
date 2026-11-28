"use client";

import { useLocale, useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import type { ErrorNotice } from "@/components/documents/useErrorNotice";
import {
  COLUMN_KIND,
  COST_COLUMNS,
  PAGE_SIZE,
  SNAPSHOT_KINDS,
  pmoApi,
  type ContractRole,
  type CostColumn,
  type CostElementTotals,
  type CostElementsView,
  type CostLineView,
  type SnapshotLineView,
} from "@/lib/pmo-api";

import { DualDate, dualDateText } from "./DualDate";
import { Money } from "./Money";
import { usePmoErrorNotice, usePmoText } from "./reasonText";
import { Notice, Pager, cell, field } from "./ui";

/** Columns whose words change when we are the developer (employer) or work for one. */
const DEVELOPER_WORDS: ReadonlySet<CostColumn> = new Set([
  "committed",
  "supplier_invoiced",
  "billed",
  "received",
]);

/**
 * The label of a cost column for the project's contract role. The data and kinds are the same
 * for every role; only the words change (a developer awards contracts and bills buyers).
 */
export function useCostLabel(role: ContractRole): (column: CostColumn) => string {
  const t = useTranslations("pmo.cost");
  return (column) =>
    role !== "contractor" && DEVELOPER_WORDS.has(column)
      ? t(`developerColumns.${column}` as `developerColumns.committed`)
      : t(`columns.${column}`);
}

/**
 * One row per cost element of the page (code, name and the six amounts in the project
 * currency), the totals row the backend summed over every element, and the pager. A row's
 * button opens its lines.
 */
export function CostTable({
  view,
  role,
  offset,
  onPage,
  onOpen,
}: {
  view: CostElementsView;
  role: ContractRole;
  offset: number;
  onPage: (offset: number) => void;
  onOpen: (element: CostElementTotals) => void;
}) {
  const t = useTranslations("pmo.cost");
  const label = useCostLabel(role);
  const { currency } = view;
  return (
    <div className="overflow-x-auto rounded-sm bg-surface">
      <table className="w-full text-start text-sm">
        <caption className="sr-only">{t("tableCaption")}</caption>
        <thead>
          <tr className="border-b border-line text-muted">
            <th scope="col" className={`${cell} font-medium`}>
              {t("columns.code")}
            </th>
            <th scope="col" className={`${cell} font-medium`}>
              {t("columns.name")}
            </th>
            {COST_COLUMNS.map((c) => (
              <th key={c} scope="col" className={`${cell} text-end font-medium`}>
                {label(c)}
              </th>
            ))}
            <th scope="col" className={`${cell} font-medium`}>
              {t("columns.lines")}
            </th>
          </tr>
        </thead>
        <tbody>
          {view.items.map((e) => (
            <tr
              key={e.cost_element_id}
              data-testid="cost-row"
              className="border-b border-line last:border-b-0"
            >
              <td className={`${cell} tabular-nums`} dir="auto">
                {e.code}
              </td>
              <td className={cell} dir="auto">
                {e.name}
              </td>
              {COST_COLUMNS.map((c) => (
                <td key={c} className={`${cell} text-end`}>
                  <Money amount={e[c]} currency={currency} />
                </td>
              ))}
              <td className={cell}>
                <button
                  type="button"
                  aria-label={t("linesOf", { code: e.code })}
                  className="text-sm underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-steel"
                  onClick={() => onOpen(e)}
                >
                  {t("showLines")}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr data-testid="totals-row" className="border-t-2 border-line font-medium">
            <td className={cell} colSpan={2}>
              {t("total")}
            </td>
            {COST_COLUMNS.map((c) => (
              <td key={c} className={`${cell} text-end`}>
                <Money amount={view.totals[c]} currency={currency} />
              </td>
            ))}
            <td className={cell} />
          </tr>
        </tfoot>
      </table>
      <div className="p-2">
        <Pager total={view.total} offset={offset} pageSize={PAGE_SIZE} onChange={onPage} />
      </div>
    </div>
  );
}

type Lines =
  | { snapshot: false; items: CostLineView[]; total: number }
  | { snapshot: true; asOf: string | null; items: SnapshotLineView[] };

/**
 * The current lines of one element, one kind at a time: the budget or commitment snapshot's
 * lines, or the actual cost, invoice and receipt lines (a page at a time, newest first).
 */
export function ElementLines({
  element,
  role,
  onClose,
}: {
  element: CostElementTotals;
  role: ContractRole;
  onClose: () => void;
}) {
  const t = useTranslations("pmo.cost.lines");
  const label = useCostLabel(role);
  const text = usePmoText();
  const toNotice = usePmoErrorNotice();
  const locale = useLocale() === "ar" ? "ar" : "en";
  const [column, setColumn] = useState<CostColumn>("actual");
  const [offset, setOffset] = useState(0);
  const [lines, setLines] = useState<Lines | null>(null);
  const [error, setError] = useState<ErrorNotice | null>(null);
  const kind = COLUMN_KIND[column];
  const id = element.cost_element_id;

  useEffect(() => {
    let cancelled = false;
    setLines(null);
    setError(null);
    const load: Promise<Lines> = (SNAPSHOT_KINDS as readonly string[]).includes(kind)
      ? pmoApi
          .listElementSnapshotLines(id, kind)
          .then((s) => ({ snapshot: true, asOf: s.as_of, items: s.items }))
      : pmoApi
          .listElementLines(id, kind, offset)
          .then((p) => ({ snapshot: false, items: p.items, total: p.total }));
    load
      .then((l) => !cancelled && setLines(l))
      .catch((err) => !cancelled && setError(toNotice(err)));
    return () => {
      cancelled = true;
    };
  }, [id, kind, offset, toNotice]);

  const title = element.name ? `${element.code} — ${element.name}` : element.code;
  return (
    <section
      data-testid="element-lines"
      aria-labelledby="pmo-element-lines"
      className="space-y-3 rounded-sm bg-surface p-3 text-sm"
    >
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h3 id="pmo-element-lines" dir="auto" className="font-display text-base font-medium">
          {t("title", { element: title })}
        </h3>
        <button
          type="button"
          className="text-sm underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-steel"
          onClick={onClose}
        >
          {t("close")}
        </button>
      </div>
      <label className="flex w-fit flex-col gap-1">
        {t("kind")}
        <select
          className={field}
          value={column}
          onChange={(e) => {
            setColumn(e.target.value as CostColumn);
            setOffset(0);
          }}
        >
          {COST_COLUMNS.map((c) => (
            <option key={c} value={c}>
              {label(c)}
            </option>
          ))}
        </select>
      </label>
      {error && <Notice notice={error} />}
      {lines === null && !error && <p className="text-muted">{t("loading")}</p>}
      {lines?.snapshot && lines.asOf && (
        <p className="text-muted">
          {t(kind === "budget" ? "asOfBudget" : "asOfCommitment", {
            date: dualDateText(lines.asOf, locale),
          })}
        </p>
      )}
      {lines && lines.items.length === 0 && <p className="text-muted">{t("empty")}</p>}
      {lines && lines.items.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-start text-sm">
            <thead>
              <tr className="border-b border-line text-muted">
                {(["ref", "description", "party", "date", "amount", "txn", "flag"] as const)
                  .filter((c) => !(lines.snapshot && c === "date"))
                  .map((c) => (
                    <th key={c} scope="col" className={`${cell} font-medium`}>
                      {t(`columns.${c}`)}
                    </th>
                  ))}
              </tr>
            </thead>
            <tbody>
              {lines.items.map((l) => (
                <tr
                  key={l.id}
                  data-testid="line-row"
                  className="border-b border-line last:border-b-0"
                >
                  <td className={`${cell} tabular-nums`} dir="auto">
                    {"posting_date" in l ? (l.document_ref ?? l.erp_line_id) : l.erp_ref}
                  </td>
                  <td className={cell} dir="auto">
                    {l.description}
                  </td>
                  <td className={cell} dir="auto">
                    {l.party}
                  </td>
                  {"posting_date" in l && (
                    <td className={cell}>
                      <DualDate value={l.posting_date} />
                    </td>
                  )}
                  <td className={`${cell} text-end`}>
                    <Money amount={l.amount_project} currency={l.project_currency} />
                  </td>
                  <td className={`${cell} text-end`}>
                    <Money amount={l.amount_txn} currency={l.txn_currency} />
                  </td>
                  <td className={cell}>{l.flag ? text.flag(l.flag) : null}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {lines && !lines.snapshot && (
        <Pager total={lines.total} offset={offset} pageSize={PAGE_SIZE} onChange={setOffset} />
      )}
    </section>
  );
}
