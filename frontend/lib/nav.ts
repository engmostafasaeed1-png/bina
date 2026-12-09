import { isReadable, seesCost, type Entitlements, type ModuleKey } from "@/lib/entitlements";
import type { ContractRole, PmoProjectView } from "@/lib/pmo-api";

/** The tools of one project, each at `/[locale]/projects/[id]/<tool>`. */
export const PROJECT_TOOLS = [
  "overview",
  "schedule",
  "cost",
  "change-records",
  "correspondence",
  "contract",
  "tenders",
  "escrow",
  "escalation",
  "deadlines",
  "imports",
  "settings",
] as const;
export type ProjectTool = (typeof PROJECT_TOOLS)[number];

/** The locale-less address of a project's tool (for the locale-aware `Link` and `useRouter`). */
export function projectHref(id: string, tool: ProjectTool): string {
  return `/projects/${encodeURIComponent(id)}/${tool}`;
}

/** The project's Contract screen, Register tab, with this contract chosen. */
export function registerHref(projectId: string, contractId: string): string {
  return `${projectHref(projectId, "contract")}?tab=register&contract=${encodeURIComponent(contractId)}`;
}

/** One claim's review page (a developer project's claim). */
export function claimHref(projectId: string, claimId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/claims/${encodeURIComponent(claimId)}`;
}

export type NavItem = {
  key: string;
  label: string;
  href: string;
  active: boolean;
  /** A name for the shell to map to an icon. */
  icon: string;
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
  { key: "modules", href: "/modules", icon: "blocks" },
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

/**
 * `module`: the licence module the tool belongs to; none means Core (always shown).
 * `cost`: shown only to a user who sees cost figures (not a viewer; not while loading).
 * `employerOnly`: shown only on a project known to be the company's own as employer (the
 * developer; not the employer's agent), never while the role is unknown.
 */
const TOOLS: Record<
  ProjectTool,
  { icon: string; module?: ModuleKey; cost?: boolean; employerOnly?: boolean }
> = {
  overview: { icon: "layout" },
  schedule: { icon: "calendar", module: "pmo" },
  cost: { icon: "coins", module: "pmo", cost: true },
  "change-records": { icon: "swap", module: "pmo" },
  correspondence: { icon: "mail", module: "pmo" },
  contract: { icon: "book" },
  tenders: { icon: "scale", module: "tender_analysis" },
  escrow: { icon: "vault", module: "offplan_escrow", employerOnly: true },
  escalation: { icon: "trending-up", module: "price_escalation" },
  deadlines: { icon: "clock", module: "notices_claims" },
  imports: { icon: "upload", module: "pmo" },
  settings: { icon: "gear", module: "pmo" },
};

/**
 * The project tool is shown to this user (its module readable; Cost only if they see cost;
 * Escrow only on an employer project, `role` being the project's contract role when known).
 */
export function toolShown(
  tool: ProjectTool,
  ent: Entitlements | null,
  role?: ContractRole | null,
): boolean {
  const { module: licenceModule, cost, employerOnly } = TOOLS[tool];
  if (cost && !seesCost(ent)) return false;
  if (employerOnly && role !== "employer") return false;
  return !licenceModule || isReadable(ent, licenceModule);
}

/** The tools of one project this user may see, in `PROJECT_TOOLS` order. */
export function buildProjectTools(
  t: (key: string) => string,
  projectId: string,
  activeTool: ProjectTool | undefined,
  ent: Entitlements | null,
  role?: ContractRole | null,
): NavItem[] {
  return PROJECT_TOOLS.filter((tool) => toolShown(tool, ent, role)).map((tool) => ({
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
  role?: ContractRole | null,
): string {
  return projectHref(toId, toolShown(tool, ent, role) ? tool : "overview");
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

export type Home = "platform" | "portfolio" | "deadlines" | "core";

/**
 * Which screen is the home (`/`): the platform owner's console; else Portfolio when any project
 * is on the developer side (employer or employer's agent); else Deadlines while the notices
 * module is readable; else the Core landing. With no project list (still loading, or it
 * failed) the Portfolio test cannot be made, so the old rule applies.
 */
export function homeFor(ent: Entitlements | null, projects: readonly PmoProjectView[] | null): Home {
  if (ent?.is_platform_owner) return "platform";
  if (ent && projects?.some((p) => p.contract_role !== "contractor")) return "portfolio";
  return isReadable(ent, "notices_claims") ? "deadlines" : "core";
}

/**
 * Resolve the active nav key from a locale-less pathname. The home address (`/`) belongs to
 * whichever item is the home: Deadlines unless told it is Portfolio.
 */
export function activeKeyForPath(
  pathname: string,
  home: "portfolio" | "deadlines" = "deadlines",
): string | undefined {
  if (pathname === "/" || pathname === "") return home;
  const under = (prefix: string) => pathname === prefix || pathname.startsWith(prefix + "/");
  return ITEMS.find((i) => [i.href, ...(i.also ?? [])].some(under))?.key;
}
