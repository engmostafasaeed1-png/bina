import type { ReactNode } from "react";

import { NavLink } from "@/components/ui/NavLink";

/**
 * One selectable card of a list-and-detail screen's list: a link to the record, marked
 * `aria-current` when it is the record shown beside the list. The title truncates on one line
 * (its full text in `title`); the sub line and any extra lines sit under it. `selected="wide"`
 * is the record shown by default on wide screens only: it looks selected from `lg` up (narrow
 * screens show the list alone, so nothing there looks chosen) and is not `aria-current`, which
 * marks only a record the user chose.
 */
export function ListCard({
  href,
  selected = false,
  leading,
  title,
  sub,
  trailing,
  children,
  borderClass = "border-line",
  testId,
}: {
  href: string;
  selected?: boolean | "wide";
  leading?: ReactNode;
  title: string;
  sub?: ReactNode;
  trailing?: ReactNode;
  /** Further lines under the sub line (warnings, flags). */
  children?: ReactNode;
  /** The border when not selected (selection always shows the lapis border). */
  borderClass?: string;
  testId?: string;
}) {
  return (
    <li data-testid={testId} className="list-none">
      <NavLink
        href={href}
        aria-current={selected === true ? "true" : undefined}
        className={`relative flex min-h-11 items-center gap-3 overflow-hidden rounded-[var(--radius-ctl)] border p-3 text-start focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lapis ${
          selected === true
            ? "border-lapis bg-lapis/8"
            : `${borderClass} bg-surface hover:bg-surface-2 ${selected === "wide" ? "lg:border-lapis lg:bg-lapis/8" : ""}`
        }`}
      >
        {leading ? <span className="flex flex-none items-center">{leading}</span> : null}
        <div className="min-w-0 flex-1">
          <span dir="auto" title={title} className="block truncate font-medium">
            {title}
          </span>
          {sub ? <div className="text-xs text-muted">{sub}</div> : null}
          {children}
        </div>
        {trailing ? <span className="flex flex-none items-center">{trailing}</span> : null}
      </NavLink>
    </li>
  );
}
