import type { ReactNode } from "react";

/**
 * A list beside the chosen record's detail (from `lg` up), stacked below. `narrow` picks the one
 * pane shown below `lg` (CSS only: both are rendered): the list on a list address, the detail on
 * a detail address, where `back` (a link to the list) shows above it.
 */
export function MasterDetail({
  list,
  detail,
  listLabel,
  narrow,
  back,
}: {
  list: ReactNode;
  detail: ReactNode;
  listLabel: string;
  narrow?: "list" | "detail";
  back?: ReactNode;
}) {
  return (
    <div className="grid gap-4 lg:grid-cols-[280px_1fr]">
      <div
        role="region"
        aria-label={listLabel}
        className={`min-w-0 flex-col gap-2 ${narrow === "detail" ? "hidden lg:flex" : "flex"}`}
      >
        {list}
      </div>
      <div className={`min-w-0 ${narrow === "list" ? "hidden lg:block" : ""}`}>
        {narrow === "detail" && back ? <div className="mb-3 lg:hidden">{back}</div> : null}
        {detail}
      </div>
    </div>
  );
}
