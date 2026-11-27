import type { ReactNode } from "react";

export function MasterDetail({
  list,
  detail,
  listLabel,
}: {
  list: ReactNode;
  detail: ReactNode;
  listLabel: string;
}) {
  return (
    <div className="grid gap-4 lg:grid-cols-[280px_1fr]">
      <div role="region" aria-label={listLabel} className="flex min-w-0 flex-col gap-2">
        {list}
      </div>
      <div className="min-w-0">{detail}</div>
    </div>
  );
}
