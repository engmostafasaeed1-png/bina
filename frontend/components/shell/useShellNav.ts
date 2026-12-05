"use client";

import { useTranslations } from "next-intl";

import { useEntitlements } from "@/components/licence/EntitlementsProvider";
import { usePathname } from "@/i18n/navigation";
import {
  activeKeyForPath,
  buildNavItems,
  buildProjectTools,
  homeFor,
  projectFromPath,
  type NavItem,
  type ProjectTool,
} from "@/lib/nav";
import type { PmoProjectView } from "@/lib/pmo-api";

import { useProjects } from "./useProjects";

export type ShellNav = {
  pathname: string;
  owner: boolean;
  /** The company items; inside a project none is current (the tool is). */
  items: NavItem[];
  /** The project of the address (never for the platform owner), with its tools. */
  project: { id: string; tool: ProjectTool; name: string | null; tools: NavItem[] } | null;
  /** The company's projects: [] while loading and for the platform owner. */
  projects: PmoProjectView[];
  loaded: boolean;
};

/** Where the user is, in menu terms: shared by the side menu, the trail and the jump box. */
export function useShellNav(): ShellNav {
  const t = useTranslations("nav");
  const pathname = usePathname();
  const { data: ent } = useEntitlements();
  const list = useProjects();
  const owner = ent?.is_platform_owner === true;
  const at = owner ? null : projectFromPath(pathname);
  const home = homeFor(ent, list) === "portfolio" ? "portfolio" : "deadlines";
  const items = buildNavItems((k) => t(k), at || (list === null && (pathname === "/" || pathname === "")) ? undefined : activeKeyForPath(pathname, home), ent);
  const projects = list ?? [];
  const listed = at ? projects.find((p) => p.id === at.id) : undefined;
  const project = at && {
    ...at,
    name: listed?.name ?? null,
    tools: buildProjectTools((k) => t(k), at.id, at.tool, ent, listed?.contract_role),
  };
  return { pathname, owner, items, project, projects, loaded: list !== null };
}
