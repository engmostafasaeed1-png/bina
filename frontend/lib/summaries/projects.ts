import type { ProjectView } from "@/lib/notices-api";
import type { ContractRole } from "@/lib/pmo-api";

/** The Projects screen's filters in the address: `behind=1` keeps the late projects. */
export const PROJECT_FILTERS = {
  role: { kind: "enum", values: ["contractor", "developer"] },
  behind: { kind: "flag" },
  q: { kind: "text" },
} as const;

/** Our side of a project: contractor, or developer (employer or its agent). */
export const sideOf = (p: ProjectView): "contractor" | "developer" =>
  roleOf(p) === "contractor" ? "contractor" : "developer";

export type ProjectFilters = { role?: string; behind?: string; q?: string };

/** An older response carries no role: then contractor. */
export const roleOf = (p: ProjectView): ContractRole => p.contract_role ?? "contractor";

export type ProjectsSummary = {
  total: number;
  contractor: number;
  developer: number;
  /** Projects running late; null when the schedule module is not licensed (no card). */
  behind: number | null;
};

/**
 * The cards' figures for these projects. `late` holds the ids of the late projects, or is null
 * when they are not known (not licensed): then there is no "behind" figure.
 */
export function summariseProjects(
  rows: readonly ProjectView[],
  late: ReadonlySet<string> | null,
): ProjectsSummary {
  const contractor = rows.filter((p) => roleOf(p) === "contractor").length;
  return {
    total: rows.length,
    contractor,
    developer: rows.length - contractor,
    behind: late === null ? null : rows.filter((p) => late.has(p.id)).length,
  };
}

/** Rows whose name or code holds the search; an empty search keeps all. */
export function searchProjects(rows: readonly ProjectView[], q: string | undefined): ProjectView[] {
  const needle = q?.trim().toLocaleLowerCase() ?? "";
  if (!needle) return [...rows];
  return rows.filter(
    (p) =>
      p.name.toLocaleLowerCase().includes(needle) || p.code.toLocaleLowerCase().includes(needle),
  );
}

/** The projects the filters keep; `behind` is ignored while the late projects are not known. */
export function filterProjects(
  rows: readonly ProjectView[],
  filters: ProjectFilters,
  late: ReadonlySet<string> | null,
): ProjectView[] {
  return searchProjects(rows, filters.q).filter(
    (p) =>
      (!filters.role || sideOf(p) === filters.role) &&
      (filters.behind !== "1" || late === null || late.has(p.id)),
  );
}
