import type { ReactNode } from "react";

import { Card } from "./Card";

export function EmptyState({ title, body, action }: { title: string; body?: string; action?: ReactNode }) {
  return (
    <Card className="flex flex-col items-center gap-2 px-6 py-12 text-center">
      <h2 className="font-display text-lg font-semibold">{title}</h2>
      {body ? <p className="max-w-prose text-muted">{body}</p> : null}
      {action ? <div className="mt-2">{action}</div> : null}
    </Card>
  );
}
