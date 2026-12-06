/**
 * The screens that carry a guide ("How this screen helps you") and where each step leads.
 * The words live in the messages under `guide.<key>`: `value`, `expect`, and `s1`..`s3` with
 * `s1Body`..`s3Body`. A step's link, when it has one, may need the project's id.
 */
export type GuideKey =
  | "portfolio"
  | "projects"
  | "deadlines"
  | "documents"
  | "register"
  | "overview"
  | "schedule"
  | "cost"
  | "changeRecords"
  | "correspondence"
  | "imports"
  | "contract"
  | "projectSettings"
  | "licence"
  | "platformAi"
  | "companies"
  | "importCheck"
  | "tenders"
  | "escrow"
  | "escalation";

type Href = string | ((projectId: string) => string);
export type GuideSpec = { steps: [Href | null, Href | null, Href | null] };

const imports = (id: string) => `/projects/${id}/imports`;
const settings = (id: string) => `/projects/${id}/settings`;
const escalationTab = (tab: string) => (id: string) => `/projects/${id}/escalation?tab=${tab}`;
const escrowTab = (tab: string) => (id: string) => `/projects/${id}/escrow?tab=${tab}`;

export const GUIDES: Record<GuideKey, GuideSpec> = {
  portfolio: { steps: ["/projects", null, null] },
  projects: { steps: [null, null, null] },
  deadlines: { steps: ["/documents", null, null] },
  documents: { steps: [null, null, null] },
  register: { steps: [null, null, "/notices"] },
  overview: { steps: [imports, imports, null] },
  schedule: { steps: [null, imports, null] },
  cost: { steps: [settings, null, imports] },
  changeRecords: { steps: [imports, null, null] },
  correspondence: { steps: [null, imports, null] },
  imports: { steps: [settings, null, null] },
  contract: { steps: [null, null, null] },
  projectSettings: { steps: [null, null, null] },
  licence: { steps: [null, null, null] },
  platformAi: { steps: [null, "/platform/ai/routing", "/platform/ai/usage"] },
  companies: { steps: [null, null, null] },
  importCheck: { steps: [null, null, null] },
  tenders: { steps: [null, null, null] },
  escrow: { steps: [escrowTab("setup"), imports, escrowTab("draws")] },
  escalation: {
    steps: [escalationTab("indices"), escalationTab("setup"), escalationTab("results")],
  },
};

/** A step's address, or null when it has none here (a project link outside a project). */
export function stepHref(href: Href | null, projectId?: string): string | null {
  if (href === null) return null;
  if (typeof href === "string") return href;
  return projectId ? href(projectId) : null;
}
