import type { ReactNode } from "react";

import { Card } from "./Card";

/**
 * The header card of a record shown beside its list: the record's title (an `<h2>`: the page's
 * `<h1>` is the screen's name), its pills, a meta line and its actions.
 */
export function DetailHeader({
  title,
  titleText,
  pills,
  meta,
  actions,
  children,
}: {
  title: ReactNode;
  /** The title's full text, for the tooltip when it is cut short. */
  titleText?: string;
  pills?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  /** Lines under the meta line (notes about the record). */
  children?: ReactNode;
}) {
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start gap-4">
        <div className="min-w-[200px] flex-1">
          <h2
            title={titleText}
            className="font-display line-clamp-2 text-2xl font-semibold leading-tight break-words"
          >
            {title}
          </h2>
          {pills ? <div className="mt-2 flex flex-wrap items-center gap-1.5">{pills}</div> : null}
          {meta ? <div className="mt-2 text-sm text-muted">{meta}</div> : null}
          {children}
        </div>
        {actions ? <div className="flex max-w-full flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
    </Card>
  );
}
