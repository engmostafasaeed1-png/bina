import { isReadable, type Entitlements, type ModuleKey } from "@/lib/entitlements";

/** The tools of one project, each at `/[locale]/projects/[id]/<tool>`. */
export const PROJECT_TOOLS = [
  "overview",
  "schedule",
  "cost",
  "change-records",
  "correspondence",
  "contract",
  "deadlines",
  "imports",
  "settings",
] as const;
export type ProjectTool = (typeof PROJECT_TOOLS)[number];

/** The locale-less address of a project's tool (for the locale-aware `Link` and `useRouter`). */
export function projectHref(id: string, tool: ProjectTool): string {
  return `/projects/${encodeURIComponent(id)}/${tool}`;
}

export type NavItem = {
  key: string;
  label: string;
  href: string;
  active: boolean;
  /** A name for the shell to map to an icon. */
  icon: string;
  badge?: number;
};

const ITEMS: readonly {
  key: string;
  href: string;
  icon: string;
  /** Other path prefixes that belong to the item. */
  also?: readonly string[];
  /** The licence module that owns the item; no module means Core (always shown). */
  module?: ModuleKey;
  adminOnly?: boolean;
  /** The platform console: shown to the platform owner, and to no one else. */
  platform?: boolean;
}[] = [
  { key: "portfolio", href: "/portfolio", icon: "grid" },
  { key: "projects", href: "/projects", icon: "building" },
  { key: "deadlines", href: "/notices", icon: "clock", module: "notices_claims" },
  { key: "documents", href: "/documents", icon: "file", also: ["/contracts", "/letters"] },
  { key: "preview", href: "/preview", icon: "sparkles", adminOnly: true },
  { key: "admin", href: "/admin/licence", icon: "shield", adminOnly: true },
  { key: "platformAi", href: "/platform/ai", icon: "settings", platform: true },
  { key: "platformCompanies", href: "/platform/companies", icon: "settings", platform: true },
  { key: "platformImportCheck", href: "/platform/import-check", icon: "settings", platform: true },
];

/** Slugs (under /[locale]/) that `[section]` renders as the "Coming soon" empty state. */
export const COMING_SOON_SLUGS: string[] = ["tenders", "quotes"];

/**
 * The company items this user may see: a module item only while the module is readable, the
 * admin items only for admins. Until the entitlements load, only Core items show.
 *
 * The platform owner sees only the platform console: their account lives in the Platform
 * tenant with no company role and no licence, so every company item would answer 403.
 */
export function buildNavItems(
  t: (key: string) => string,
  activeKey: string | undefined,
  ent: Entitlements | null,
): NavItem[] {
  const owner = ent?.is_platform_owner === true;
  return ITEMS.filter((i) => {
    if (owner || i.platform) return owner && i.platform === true;
    if (i.adminOnly) return ent?.is_admin === true;
    return !i.module || isReadable(ent, i.module);
  }).map(({ key, href, icon }) => ({
    key,
    href,
    icon,
    label: t(key),
    active: key === activeKey,
  }));
}

/** `module`: the licence module the tool belongs to; none means Core (always shown). */
const TOOLS: Record<ProjectTool, { icon: string; module?: ModuleKey }> = {
  overview: { icon: "layout" },
  schedule: { icon: "calendar", module: "pmo" },
  cost: { icon: "coins", module: "pmo" },
  "change-records": { icon: "swap", module: "pmo" },
  correspondence: { icon: "mail", module: "pmo" },
  contract: { icon: "book" },
  deadlines: { icon: "clock", module: "notices_claims" },
  imports: { icon: "upload", module: "pmo" },
  settings: { icon: "gear", module: "pmo" },
};

function toolShown(tool: ProjectTool, ent: Entitlements | null): boolean {
  const licenceModule = TOOLS[tool].module;
  return !licenceModule || isReadable(ent, licenceModule);
}

/** The tools of one project this user may see, in `PROJECT_TOOLS` order. */
export function buildProjectTools(
  t: (key: string) => string,
  projectId: string,
  activeTool: ProjectTool | undefined,
  ent: Entitlements | null,
): NavItem[] {
  return PROJECT_TOOLS.filter((tool) => toolShown(tool, ent)).map((tool) => ({
    key: tool,
    href: projectHref(projectId, tool),
    icon: TOOLS[tool].icon,
    label: t(`tools.${tool}`),
    active: tool === activeTool,
  }));
}

/** The same tool on another project when it is shown for this user, else that overview. */
export function switchProjectHref(
  toId: string,
  tool: ProjectTool,
  ent: Entitlements | null,
): string {
  return projectHref(toId, toolShown(tool, ent) ? tool : "overview");
}

/** The project and tool of a locale-less `/projects/[id]/<tool>` pathname; null elsewhere. */
export function projectFromPath(pathname: string): { id: string; tool: ProjectTool } | null {
  const [, root, rawId, rawTool] = pathname.split("/");
  if (root !== "projects" || !rawId) return null;
  let id: string;
  try {
    id = decodeURIComponent(rawId);
  } catch {
    return null;
  }
  const tool = PROJECT_TOOLS.find((x) => x === rawTool) ?? "overview";
  return { id, tool };
}

/**
 * Resolve the active nav key from a locale-less pathname. The home address is Deadlines for now
 * (it is today's home screen).
 */
export function activeKeyForPath(pathname: string): string | undefined {
  if (pathname === "/" || pathname === "") return "deadlines";
  const under = (prefix: string) => pathname === prefix || pathname.startsWith(prefix + "/");
  return ITEMS.find((i) => [i.href, ...(i.also ?? [])].some(under))?.key;
}
