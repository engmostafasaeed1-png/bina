"use client";

import { ArrowDown, ArrowUp, ChevronsUpDown } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { Suspense, useMemo, type ReactNode } from "react";

import { Link } from "@/i18n/navigation";
import { useQueryState } from "@/lib/useQueryState";

export type SortValue = string | number | null | undefined;

export type Column<Row> = {
  key: string;
  /** Words; a visually hidden label (for an actions column) is a node. */
  header: ReactNode;
  cell: (row: Row) => ReactNode;
  align?: "start" | "end";
  /** Extra classes of the column's cells (`tabular-nums` for figures). */
  cellClass?: string;
  /**
   * What the column sorts by; with it, the header becomes a button that sorts the rows (up,
   * down, back to the list's own order). Dates as ISO text sort as text. Leave it out on a
   * list the server pages, where only the shown page would be sorted.
   */
  sortValue?: (row: Row) => SortValue;
};

/** The table's classes, exported so a table that cannot use `DataTable` looks the same. */
export const TABLE_CLASS = "w-full border-collapse text-sm";
export const TH_CLASS =
  "sticky top-0 whitespace-nowrap bg-surface-2 px-4 py-2 text-xs font-medium text-muted";
export const TD_CLASS = "border-t border-line px-4 py-3 align-top";
export const TR_CLASS = "hover:bg-surface-2";
export const TFOOT_ROW_CLASS = "border-t-2 border-line font-medium";

const alignClass = (a?: "start" | "end") => (a === "end" ? "text-end" : "text-start");

export type Sort = { key: string; desc: boolean };

/** `name` / `-name` from the address, kept only when it names a sortable column. */
export function parseSort(value: string | undefined, sortable: readonly string[]): Sort | null {
  if (!value) return null;
  const desc = value.startsWith("-");
  const key = desc ? value.slice(1) : value;
  return sortable.includes(key) ? { key, desc } : null;
}

/** The next state of a header's sort: up, then down, then the list's own order. */
export function nextSort(current: Sort | null, key: string): Sort | null {
  if (current?.key !== key) return { key, desc: false };
  return current.desc ? null : { key, desc: true };
}

/**
 * Rows ordered by a column's value; empty values always go last, words compare as a reader
 * expects (case-insensitive, "item 2" before "item 10"), and equal rows keep their order.
 */
export function sortRows<Row>(
  rows: readonly Row[],
  value: (row: Row) => SortValue,
  desc: boolean,
  locale: string,
): Row[] {
  const collator = new Intl.Collator(locale, { numeric: true, sensitivity: "base" });
  const empty = (v: SortValue) => v === null || v === undefined || v === "";
  return rows
    .map((row, i) => ({ row, i, v: value(row) }))
    .sort((a, b) => {
      if (empty(a.v) || empty(b.v)) {
        if (empty(a.v) && empty(b.v)) return a.i - b.i;
        return empty(a.v) ? 1 : -1;
      }
      const c =
        typeof a.v === "number" && typeof b.v === "number"
          ? a.v - b.v
          : collator.compare(String(a.v), String(b.v));
      return (desc ? -c : c) || a.i - b.i;
    })
    .map((x) => x.row);
}

type Props<Row> = {
  columns: Column<Row>[];
  rows: Row[];
  rowKey: (row: Row) => string;
  rowHref?: (row: Row) => string;
  caption: string;
  /** A `data-testid` for every body row, or one made from the row. */
  rowTestId?: string | ((row: Row) => string);
  /** Rows for a `<tfoot>` (totals), built with `TD_CLASS` / `TFOOT_ROW_CLASS`. */
  footer?: ReactNode;
  /** The address key holding the sort, for a screen with two sortable tables (default `sort`). */
  sortParam?: string;
};

export function DataTable<Row>(props: Props<Row>) {
  if (!props.columns.some((c) => c.sortValue)) return <Table {...props} />;
  // Reading the address needs a Suspense boundary on a page rendered ahead of time.
  return (
    <Suspense fallback={<Table {...props} />}>
      <SortableTable {...props} />
    </Suspense>
  );
}

function SortableTable<Row>(props: Props<Row>) {
  const param = props.sortParam ?? "sort";
  const keys = useMemo(() => [param], [param]);
  const { values, set } = useQueryState(keys);
  const locale = useLocale();
  const sortable = props.columns.filter((c) => c.sortValue).map((c) => c.key);
  const sort = parseSort(values[param], sortable);
  const column = sort ? props.columns.find((c) => c.key === sort.key) : undefined;
  const rows = useMemo(
    () =>
      column?.sortValue && sort
        ? sortRows(props.rows, column.sortValue, sort.desc, locale)
        : props.rows,
    [props.rows, column, sort?.desc, locale], // eslint-disable-line react-hooks/exhaustive-deps
  );
  return (
    <Table
      {...props}
      rows={rows}
      sort={sort}
      onSort={(key) => {
        const next = nextSort(sort, key);
        set({ [param]: next ? `${next.desc ? "-" : ""}${next.key}` : null });
      }}
    />
  );
}

function Table<Row>({
  columns,
  rows,
  rowKey,
  rowHref,
  caption,
  rowTestId,
  footer,
  sort,
  onSort,
}: Props<Row> & { sort?: Sort | null; onSort?: (key: string) => void }) {
  return (
    <div className="overflow-x-auto">
      <table className={TABLE_CLASS}>
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            {columns.map((c) => {
              const state = sort?.key === c.key ? (sort.desc ? "descending" : "ascending") : "none";
              return (
                <th
                  key={c.key}
                  scope="col"
                  aria-sort={c.sortValue ? state : undefined}
                  className={`${TH_CLASS} ${alignClass(c.align)}`}
                >
                  {c.sortValue ? (
                    <SortButton
                      state={state}
                      align={c.align}
                      onClick={onSort ? () => onSort(c.key) : undefined}
                    >
                      {c.header}
                    </SortButton>
                  ) : (
                    c.header
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr
              key={rowKey(row)}
              data-testid={typeof rowTestId === "function" ? rowTestId(row) : rowTestId}
              className={TR_CLASS}
            >
              {columns.map((c, i) => (
                <td
                  key={c.key}
                  className={`${TD_CLASS} ${alignClass(c.align)} ${c.cellClass ?? ""}`}
                >
                  {i === 0 && rowHref ? (
                    <Link
                      href={rowHref(row)}
                      className="inline-flex min-h-11 items-center hover:text-lapis focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis"
                    >
                      {c.cell(row)}
                    </Link>
                  ) : (
                    c.cell(row)
                  )}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
        {footer ? <tfoot>{footer}</tfoot> : null}
      </table>
    </div>
  );
}

function SortButton({
  state,
  align,
  onClick,
  children,
}: {
  state: "ascending" | "descending" | "none";
  align?: "start" | "end";
  onClick?: () => void;
  children: ReactNode;
}) {
  const t = useTranslations("filters.sort");
  const Icon =
    state === "ascending" ? ArrowUp : state === "descending" ? ArrowDown : ChevronsUpDown;
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={!onClick}
      title={t(state === "none" ? "by" : state === "ascending" ? "down" : "off")}
      className={`-mx-1 inline-flex min-h-8 items-center gap-1 rounded-ctl px-1 font-medium hover:text-text focus-visible:outline-2 focus-visible:outline-lapis ${
        align === "end" ? "flex-row-reverse" : ""
      } ${state === "none" ? "" : "text-text"}`}
    >
      {children}
      <Icon size={12} aria-hidden="true" className={state === "none" ? "opacity-50" : ""} />
    </button>
  );
}
