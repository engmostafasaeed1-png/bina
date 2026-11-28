import type { ReactNode } from "react";

export function PageHeader({
  title,
  sub,
  actions,
  titleDir,
}: {
  title: string;
  /** One line under the title: words, or a node when the line carries pills or test ids. */
  sub?: ReactNode;
  actions?: ReactNode;
  /** `auto` when the title is a user's own text (a contract or letter title). */
  titleDir?: "auto";
}) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0">
        <h1
          dir={titleDir}
          className="font-display text-3xl font-semibold leading-tight"
          style={{ viewTransitionName: "page-title" }}
        >
          {title}
        </h1>
        {sub ? <div className="mt-1 text-muted">{sub}</div> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}
