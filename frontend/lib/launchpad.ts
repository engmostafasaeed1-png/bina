import { isReadable, seesCost, type Entitlements, type ModuleKey } from "@/lib/entitlements";
import { projectHref, type ProjectTool } from "@/lib/nav";

/**
 * The Home launchpad: the platform's modules as tiles, each with its main functions, and the
 * job roles a person picks to bring their modules first. A function either opens a company
 * screen (`href`) or a screen of one project (`tool`, with an optional query), which needs a
 * project chosen on Home.
 */

export type LaunchFunction = {
  key: string;
  /** A company screen (locale-less), or… */
  href?: string;
  /** …a screen of the chosen project, with what follows its address (`?tab=…`). */
  tool?: ProjectTool;
  rest?: string;
  /** Only for a developer project (employer or employer agent) once its role is known. */
  developerOnly?: boolean;
  /** Only for the developer itself (employer, not its agent) once the role is known. */
  employerOnly?: boolean;
};

export type LaunchModule = {
  key: string;
  icon: string;
  /** The licence module that owns it; none means Core. */
  module?: ModuleKey;
  /** Shown only to a reader who sees cost figures. */
  cost?: boolean;
  adminOnly?: boolean;
  functions: readonly LaunchFunction[];
};

export const LAUNCH_MODULES: readonly LaunchModule[] = [
  {
    key: "portfolio",
    icon: "grid",
    functions: [
      { key: "dashboard", href: "/portfolio" },
      { key: "attention", href: "/portfolio?attention=attention" },
      { key: "behind", href: "/portfolio?attention=behind" },
    ],
  },
  {
    key: "projects",
    icon: "building",
    functions: [
      { key: "all", href: "/projects" },
      { key: "overview", tool: "overview" },
      { key: "settings", tool: "settings" },
    ],
  },
  {
    key: "schedule",
    icon: "calendar",
    module: "pmo",
    functions: [
      { key: "updates", tool: "schedule" },
      { key: "critical", tool: "schedule", rest: "?path=critical" },
      { key: "importP6", tool: "imports" },
    ],
  },
  {
    key: "cost",
    icon: "coins",
    module: "pmo",
    cost: true,
    functions: [
      { key: "elements", tool: "cost" },
      { key: "importErp", tool: "imports" },
    ],
  },
  {
    key: "contract",
    icon: "book",
    module: "notices_claims",
    functions: [
      { key: "deadlines", href: "/notices" },
      { key: "register", tool: "contract", rest: "?tab=register" },
      { key: "letters", tool: "contract", rest: "?tab=letters" },
      { key: "claims", tool: "contract", rest: "?tab=claims", developerOnly: true },
      { key: "contractDocs", tool: "contract", rest: "?tab=documents" },
    ],
  },
  {
    key: "tenders",
    icon: "scale",
    module: "tender_analysis",
    functions: [
      { key: "all", tool: "tenders" },
      // The list opens each tender on its Findings tab.
      { key: "findings", tool: "tenders", rest: "?tab=findings" },
      { key: "library", href: "/admin/rate-library" },
    ],
  },
  {
    key: "escrow",
    icon: "vault",
    module: "offplan_escrow",
    functions: [
      {
        key: "overview",
        tool: "escrow",
        rest: "?tab=overview",
        developerOnly: true,
        employerOnly: true,
      },
      { key: "draws", tool: "escrow", rest: "?tab=draws", developerOnly: true, employerOnly: true },
      { key: "setup", tool: "escrow", rest: "?tab=setup", developerOnly: true, employerOnly: true },
    ],
  },
  {
    key: "escalation",
    icon: "trending-up",
    module: "price_escalation",
    functions: [
      { key: "results", tool: "escalation" },
      { key: "indices", tool: "escalation", rest: "?tab=indices" },
    ],
  },
  {
    key: "correspondence",
    icon: "mail",
    module: "pmo",
    functions: [
      { key: "all", tool: "correspondence" },
      { key: "awaiting", tool: "correspondence", rest: "?status=awaiting" },
    ],
  },
  {
    key: "changeRecords",
    icon: "swap",
    module: "pmo",
    functions: [
      { key: "all", tool: "change-records" },
      { key: "open", tool: "change-records", rest: "?open=1" },
      { key: "overdue", tool: "change-records", rest: "?overdue=1" },
    ],
  },
  {
    key: "documents",
    icon: "file",
    functions: [{ key: "all", href: "/documents" }],
  },
  {
    key: "integrations",
    icon: "upload",
    module: "pmo",
    functions: [
      { key: "imports", tool: "imports" },
      { key: "links", tool: "imports", rest: "?tab=links" },
    ],
  },
  {
    key: "admin",
    icon: "shield",
    adminOnly: true,
    functions: [{ key: "licence", href: "/admin/licence" }],
  },
];

/** Job roles, each with its modules in the order that role reaches for them. */
export const JOB_ROLES = {
  developmentDirector: ["portfolio", "cost", "contract", "projects"],
  projectDirector: ["portfolio", "schedule", "contract", "changeRecords"],
  contractsClaims: ["contract", "correspondence", "documents", "changeRecords"],
  costManager: ["cost", "changeRecords", "integrations"],
  planningManager: ["schedule", "integrations", "projects"],
  documentController: ["documents", "correspondence", "contract"],
  admin: ["admin", "integrations", "projects"],
  // Supervision roles: shown only to a company that supervises contractors for a developer.
  residentEngineer: ["schedule", "documents", "correspondence", "contract"],
  contractsEngineer: ["contract", "correspondence", "changeRecords", "documents"],
  planningEngineer: ["schedule", "integrations", "projects"],
  quantitySurveyor: ["cost", "changeRecords", "contract"],
} as const satisfies Record<string, readonly string[]>;
export type JobRole = keyof typeof JOB_ROLES;
export const JOB_ROLE_KEYS = Object.keys(JOB_ROLES) as JobRole[];

/** The roles for supervising contractors on a developer's behalf. */
export const SUPERVISION_ROLE_KEYS: readonly JobRole[] = [
  "residentEngineer",
  "contractsEngineer",
  "planningEngineer",
  "quantitySurveyor",
];

/** The roles on offer: the developer ones, plus the supervision ones when a project is supervised. */
export function jobRoleKeys(projects: readonly { contract_role?: string }[]): JobRole[] {
  const supervises = projects.some((p) => p.contract_role === "employer_agent");
  return JOB_ROLE_KEYS.filter((k) => supervises || !SUPERVISION_ROLE_KEYS.includes(k));
}

export function isJobRole(value: unknown): value is JobRole {
  return typeof value === "string" && (JOB_ROLE_KEYS as string[]).includes(value);
}

export type ModuleAccess = "open" | "locked";

/**
 * The modules this person may see on Home, and whether each is open or locked (its licence
 * module not readable). Admin modules only for admins; Cost only for those who see cost.
 */
export function launchModules(
  ent: Entitlements | null,
): { module: LaunchModule; access: ModuleAccess }[] {
  return LAUNCH_MODULES.filter((m) => {
    if (m.adminOnly) return ent?.is_admin === true;
    if (m.cost) return seesCost(ent);
    return true;
  }).map((module) => ({
    module,
    access: !module.module || isReadable(ent, module.module) ? "open" : "locked",
  }));
}

/** The modules in the role's order first (marked), then the rest in their usual order. */
export function orderForRole<T extends { module: LaunchModule }>(
  modules: readonly T[],
  role: JobRole | null,
): (T & { forRole: boolean })[] {
  const mine: readonly string[] = role ? JOB_ROLES[role] : [];
  const rank = (m: T) => {
    const i = mine.indexOf(m.module.key);
    return i === -1 ? mine.length : i;
  };
  return modules
    .map((m, i) => ({ m, i }))
    .sort((a, b) => rank(a.m) - rank(b.m) || a.i - b.i)
    .map(({ m }) => ({ ...m, forRole: mine.includes(m.module.key) }));
}

/**
 * Whether a function shows for the chosen project: a developer-only one hides on a known
 * contractor project, unless that project already has claims (kept after a role switch); an
 * employer-only one (escrow) hides on any known role but employer.
 */
export function functionShown(
  f: LaunchFunction,
  project: { contract_role?: string; has_claims?: boolean } | null | undefined,
): boolean {
  if (f.employerOnly && project?.contract_role) return project.contract_role === "employer";
  if (!f.developerOnly || !project?.contract_role || project.has_claims) return true;
  return project.contract_role === "employer" || project.contract_role === "employer_agent";
}

/** Where a function goes: its company screen, or its screen of the project (null without one). */
export function functionHref(f: LaunchFunction, projectId: string | null): string | null {
  if (f.href) return f.href;
  if (!f.tool || !projectId) return null;
  return `${projectHref(projectId, f.tool)}${f.rest ?? ""}`;
}

const ROLE_KEY = "manara.home.role";

export function loadRole(): JobRole | null {
  try {
    const v = window.localStorage.getItem(ROLE_KEY);
    return isJobRole(v) ? v : null;
  } catch {
    return null;
  }
}

export function saveRole(role: JobRole | null): void {
  try {
    if (role) window.localStorage.setItem(ROLE_KEY, role);
    else window.localStorage.removeItem(ROLE_KEY);
  } catch {
    // Blocked storage: the role lasts for this visit.
  }
}
