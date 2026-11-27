import type { ReactNode } from "react";

import { Card } from "./Card";

/**
 * An empty page or list. `compact` is for an empty list inside a card that already has a
 * heading: no card of its own, less padding, and the sentence (`title`) as a paragraph.
 */
export function EmptyState({
  title,
  body,
  action,
  compact = false,
}: {
  title: string;
  body?: string;
  action?: ReactNode;
  compact?: boolean;
}) {
  if (compact) {
    return (
      <div className="flex flex-col items-center gap-2 px-4 py-6 text-center">
        <p className="max-w-prose text-muted">{title}</p>
        {body ? <p className="max-w-prose text-sm text-muted">{body}</p> : null}
        {action ? <div className="mt-1">{action}</div> : null}
      </div>
    );
  }
  return (
    <Card className="flex flex-col items-center gap-2 px-6 py-12 text-center">
      <h2 className="font-display text-lg font-semibold">{title}</h2>
      {body ? <p className="max-w-prose text-muted">{body}</p> : null}
      {action ? <div className="mt-2">{action}</div> : null}
    </Card>
  );
}
