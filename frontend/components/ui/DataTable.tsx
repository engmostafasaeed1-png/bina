import type { ReactNode } from "react";

import { Link } from "@/i18n/navigation";

export type Column<Row> = {
  key: string;
  header: string;
  cell: (row: Row) => ReactNode;
  align?: "start" | "end";
};

const alignClass = (a?: "start" | "end") => (a === "end" ? "text-end" : "text-start");

export function DataTable<Row>({
  columns,
  rows,
  rowKey,
  rowHref,
  caption,
}: {
  columns: Column<Row>[];
  rows: Row[];
  rowKey: (row: Row) => string;
  rowHref?: (row: Row) => string;
  caption: string;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            {columns.map((c) => (
              <th
                key={c.key}
                scope="col"
                className={`sticky top-0 whitespace-nowrap bg-surface-2 px-4 py-2 text-xs font-medium text-muted ${alignClass(c.align)}`}
              >
                {c.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={rowKey(row)} className="hover:bg-surface-2">
              {columns.map((c, i) => (
                <td key={c.key} className={`border-t border-line px-4 py-3 ${alignClass(c.align)}`}>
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
      </table>
    </div>
  );
}
