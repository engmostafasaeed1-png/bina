import type { ReactNode } from "react";

import { Link } from "@/i18n/navigation";

export type Column<Row> = {
  key: string;
  /** Words; a visually hidden label (for an actions column) is a node. */
  header: ReactNode;
  cell: (row: Row) => ReactNode;
  align?: "start" | "end";
  /** Extra classes of the column's cells (`tabular-nums` for figures). */
  cellClass?: string;
};

/** The table's classes, exported so a table that cannot use `DataTable` looks the same. */
export const TABLE_CLASS = "w-full border-collapse text-sm";
export const TH_CLASS =
  "sticky top-0 whitespace-nowrap bg-surface-2 px-4 py-2 text-xs font-medium text-muted";
export const TD_CLASS = "border-t border-line px-4 py-3 align-top";
export const TR_CLASS = "hover:bg-surface-2";
export const TFOOT_ROW_CLASS = "border-t-2 border-line font-medium";

const alignClass = (a?: "start" | "end") => (a === "end" ? "text-end" : "text-start");

export function DataTable<Row>({
  columns,
  rows,
  rowKey,
  rowHref,
  caption,
  rowTestId,
  footer,
}: {
  columns: Column<Row>[];
  rows: Row[];
  rowKey: (row: Row) => string;
  rowHref?: (row: Row) => string;
  caption: string;
  /** A `data-testid` for every body row, or one made from the row. */
  rowTestId?: string | ((row: Row) => string);
  /** Rows for a `<tfoot>` (totals), built with `TD_CLASS` / `TFOOT_ROW_CLASS`. */
  footer?: ReactNode;
}) {
  return (
    <div className="overflow-x-auto">
      <table className={TABLE_CLASS}>
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.key} scope="col" className={`${TH_CLASS} ${alignClass(c.align)}`}>
                {c.header}
              </th>
            ))}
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
