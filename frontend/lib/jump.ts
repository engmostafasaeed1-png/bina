import { projectHref, type NavItem } from "@/lib/nav";

export type JumpResult = { kind: "project" | "tool" | "screen"; label: string; href: string };

const MAX_RESULTS = 8;

/**
 * Jump-to matches: a case-insensitive substring of a project name or code, a tool label or a
 * company screen label. Projects first, then the current project tools, then company screens;
 * at most eight. A blank query matches nothing.
 */
export function jumpResults(
  query: string,
  projects: { id: string; name: string; code?: string | null }[],
  toolsOfCurrentProject: NavItem[],
  companyItems: NavItem[],
): JumpResult[] {
  const q = query.trim().toLowerCase();
  if (!q) return [];
  const has = (text: string | null | undefined) => !!text && text.toLowerCase().includes(q);
  const results: JumpResult[] = [
    ...projects
      .filter((p) => has(p.name) || has(p.code))
      .map((p) => ({
        kind: "project" as const,
        label: p.name,
        href: projectHref(p.id, "overview"),
      })),
    ...toolsOfCurrentProject
      .filter((i) => has(i.label))
      .map((i) => ({ kind: "tool" as const, label: i.label, href: i.href })),
    ...companyItems
      .filter((i) => has(i.label))
      .map((i) => ({ kind: "screen" as const, label: i.label, href: i.href })),
  ];
  return results.slice(0, MAX_RESULTS);
}
